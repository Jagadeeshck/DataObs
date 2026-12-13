"""Pure state-machine, policy and strong-auth proof for privileged access (no I/O)."""

from datetime import datetime, timedelta, timezone

import pytest

from src.security.permissions import Permission
from src.security.privileged_access import (
    NON_DELEGABLE_PERMISSIONS,
    BreakGlassGrant,
    BreakGlassState,
    GrantKind,
    PrivilegedAccessError,
    PrivilegedAccessPolicy,
    StrongAuthEvidence,
)

NOW = datetime(2030, 1, 1, 12, tzinfo=timezone.utc)
POLICY = PrivilegedAccessPolicy()
GOOD = StrongAuthEvidence(NOW - timedelta(minutes=1), "urn:dataobs:loa:2", frozenset(), True)


def grant(kind=GrantKind.BREAK_GLASS, **overrides):
    values = dict(
        requester="alice",
        requester_issuer="idp",
        tenant_id="t1",
        environment="prod",
        justification="Restore credential availability",
        change_reference="INC-123",
        starts_at=NOW,
        duration=timedelta(minutes=30),
        kind=kind,
    )
    if kind == GrantKind.BREAK_GLASS:
        values["permissions"] = {Permission.CREDENTIALS_ROTATE}
    else:
        values.update(permissions=set(), roles={"security_auditor"})
    values.update(overrides)
    return BreakGlassGrant.request(**values)


def reason_of(call):
    with pytest.raises(PrivilegedAccessError) as caught:
        call()
    return caught.value.reason


def active(**overrides):
    return (
        grant(**overrides).approve("bob", NOW, approver_issuer="idp").activate("alice", GOOD, NOW, actor_issuer="idp")
    )


# ------------------------------------------------------------------------------------------- request bounds
@pytest.mark.parametrize(
    "overrides,code",
    [
        ({"tenant_id": "*"}, "scope_invalid"),
        ({"environment": "*"}, "scope_invalid"),
        ({"environment": ""}, "scope_invalid"),
        ({"justification": " TODO "}, "justification_invalid"),
        ({"justification": "x" * 1001}, "justification_invalid"),
        ({"change_reference": ""}, "change_reference_invalid"),
        ({"change_reference": "-bad"}, "change_reference_invalid"),
        ({"risk": "low"}, "risk_invalid"),
        ({"duration": timedelta(0)}, "duration_out_of_bounds"),
        ({"duration": timedelta(hours=2, seconds=1)}, "duration_out_of_bounds"),
        ({"permissions": {Permission.BREAK_GLASS_APPROVE}}, "permission_not_eligible"),
        ({"permissions": set()}, "permission_not_eligible"),
        ({"roles": {"security_auditor"}}, "permission_not_eligible"),
        ({"now": NOW, "starts_at": NOW + timedelta(hours=24, seconds=1)}, "start_out_of_bounds"),
        ({"now": NOW, "starts_at": NOW - timedelta(minutes=2)}, "start_out_of_bounds"),
    ],
)
def test_break_glass_request_bounds(overrides, code):
    with pytest.raises(PrivilegedAccessError) as caught:
        grant(**overrides)
    assert caught.value.code == code


def test_privileged_role_kind_has_its_own_bounds():
    assert grant(GrantKind.PRIVILEGED_ROLE, duration=timedelta(hours=8)).kind == GrantKind.PRIVILEGED_ROLE
    with pytest.raises(PrivilegedAccessError):
        grant(GrantKind.PRIVILEGED_ROLE, duration=timedelta(hours=8, seconds=1))
    with pytest.raises(PrivilegedAccessError):
        grant(GrantKind.PRIVILEGED_ROLE, roles={"not_a_role"})
    with pytest.raises(PrivilegedAccessError):
        grant(GrantKind.PRIVILEGED_ROLE, permissions={Permission.IAM_WRITE})
    assert POLICY.default_duration(GrantKind.PRIVILEGED_ROLE) == timedelta(hours=4)
    assert POLICY.default_duration(GrantKind.BREAK_GLASS) == timedelta(hours=2)


def test_grant_id_is_deterministic_and_bound_to_issuer_kind_and_idempotency_key():
    assert grant().grant_id == grant().grant_id
    assert grant().grant_id != grant(idempotency_key="other").grant_id
    assert grant().grant_id != grant(requester_issuer="idp2").grant_id


def test_document_round_trip_is_strict_and_lossless():
    ended = active().revoke(NOW).settle_review()
    document = ended.document()
    assert BreakGlassGrant.from_document(document) == ended
    assert BreakGlassGrant.from_document(document).document() == document
    assert "justification" not in ended.view(NOW, include_justification=False)


# ------------------------------------------------------------------------------------------- approve / reject
def test_requester_cannot_approve_or_reject_even_with_same_issuer():
    assert reason_of(lambda: grant().approve("alice", NOW, approver_issuer="idp")) == "self_approval"
    assert reason_of(lambda: grant().reject("alice", NOW, approver_issuer="idp")) == "self_approval"
    # Same subject under a different issuer is a different identity.
    assert grant().approve("alice", NOW, approver_issuer="other-idp").state == BreakGlassState.APPROVED


def test_approval_threshold_duplicate_and_state_rules():
    critical = grant(risk="critical")
    first = critical.approve("bob", NOW, approver_issuer="idp")
    assert first.state == BreakGlassState.REQUESTED
    assert reason_of(lambda: first.approve("bob", NOW, approver_issuer="idp")) == "duplicate_approver"
    approved = first.approve("carol", NOW, approver_issuer="idp")
    assert approved.state == BreakGlassState.APPROVED and approved.revision == 3
    assert reason_of(lambda: approved.approve("dave", NOW, approver_issuer="idp")) == "invalid_state"
    assert grant(GrantKind.PRIVILEGED_ROLE, roles={"platform_admin"}).approvals_required == 2


def test_approve_is_denied_at_and_after_expiry_boundary():
    pending = grant()
    assert reason_of(lambda: pending.approve("bob", pending.expires_at)) == "expired"
    assert pending.approve("bob", pending.expires_at - timedelta(seconds=1)).state == BreakGlassState.APPROVED


def test_reject_is_terminal_and_immutable():
    rejected = grant().reject("bob", NOW)
    assert rejected.state == BreakGlassState.REJECTED and rejected.ended_reason == "rejected"
    for call in (
        lambda: rejected.approve("carol", NOW),
        lambda: rejected.reject("carol", NOW),
        lambda: rejected.revoke(NOW),
        lambda: rejected.review("carol", NOW),
        lambda: rejected.close("carol", NOW),
    ):
        assert reason_of(call) in {"terminal", "invalid_state"}


# ------------------------------------------------------------------------------------------- strong auth matrix
@pytest.mark.parametrize(
    "evidence,expected",
    [
        (StrongAuthEvidence(None, "urn:dataobs:loa:2", frozenset(), True), "missing_auth_time"),
        (StrongAuthEvidence(NOW, None, frozenset(), True), "acr_not_accepted"),
        (StrongAuthEvidence(NOW, "urn:dataobs:loa:1", frozenset(), True), "acr_not_accepted"),
        (StrongAuthEvidence(NOW - timedelta(minutes=10, seconds=1), "aal2", frozenset(), True), "stale"),
        (StrongAuthEvidence(NOW + timedelta(hours=1), "aal2", frozenset(), True), "stale"),
        (StrongAuthEvidence(NOW, "aal2", frozenset(), False), "mfa_absent"),
    ],
)
def test_strong_auth_failure_matrix_never_defaults_to_allow(evidence, expected):
    assert POLICY.strong_auth_failure(evidence, NOW) == expected
    approved = grant().approve("bob", NOW, approver_issuer="idp")
    with pytest.raises(PrivilegedAccessError) as caught:
        approved.activate("alice", evidence, NOW, actor_issuer="idp")
    assert (caught.value.code, caught.value.reason) == ("strong_auth_required", expected)


def test_strong_auth_boundaries_and_amr_policy():
    assert (
        POLICY.strong_auth_failure(StrongAuthEvidence(NOW - timedelta(minutes=10), "aal2", frozenset(), True), NOW)
        is None
    )
    assert (
        POLICY.strong_auth_failure(StrongAuthEvidence(NOW + timedelta(seconds=30), "aal2", frozenset(), True), NOW)
        is None
    )
    strict = PrivilegedAccessPolicy(amr_required=True)
    without = StrongAuthEvidence.from_claims(authenticated_at=NOW, acr="aal2", amr=frozenset({"pwd"}), policy=strict)
    with_otp = StrongAuthEvidence.from_claims(
        authenticated_at=NOW, acr="aal2", amr=frozenset({"pwd", "otp"}), policy=strict
    )
    assert strict.strong_auth_failure(without, NOW) == "mfa_absent"
    assert strict.strong_auth_failure(with_otp, NOW) is None
    relaxed = StrongAuthEvidence.from_claims(authenticated_at=NOW, acr="aal2", amr=frozenset(), policy=POLICY)
    assert POLICY.strong_auth_failure(relaxed, NOW) is None
    empty_acr = PrivilegedAccessPolicy(accepted_acr=frozenset())
    assert empty_acr.strong_auth_failure(relaxed, NOW) == "acr_not_accepted"


# ------------------------------------------------------------------------------------------- activate
def test_activation_rules():
    approved = grant().approve("bob", NOW, approver_issuer="idp")
    assert reason_of(lambda: grant().activate("alice", GOOD, NOW, actor_issuer="idp")) == "invalid_state"
    assert reason_of(lambda: approved.activate("bob", GOOD, NOW, actor_issuer="idp")) == "not_requester"
    assert reason_of(lambda: approved.activate("alice", GOOD, NOW, actor_issuer="other")) == "not_requester"
    future = grant(starts_at=NOW + timedelta(hours=1)).approve("bob", NOW, approver_issuer="idp")
    assert reason_of(lambda: future.activate("alice", GOOD, NOW, actor_issuer="idp")) == "not_started"
    assert reason_of(lambda: approved.activate("alice", GOOD, approved.expires_at, actor_issuer="idp")) == "expired"
    activated = approved.activate("alice", GOOD, NOW, actor_issuer="idp")
    assert activated.state == BreakGlassState.ACTIVE and activated.expires_at == approved.expires_at
    assert activated.activated_at == NOW
    assert reason_of(lambda: activated.activate("alice", GOOD, NOW, actor_issuer="idp")) == "invalid_state"


# ------------------------------------------------------------------------------------------- authorisation
def test_authorizes_requires_exact_scope_identity_state_and_wall_clock():
    current = active()
    args = dict(
        principal="alice", issuer="idp", tenant_id="t1", environment="prod", permission=Permission.CREDENTIALS_ROTATE
    )
    assert current.authorizes(now=NOW, **args)
    assert not current.authorizes(now=current.expires_at, **args)
    assert not current.authorizes(now=NOW - timedelta(seconds=1), **args)
    for key, value in (
        ("principal", "mallory"),
        ("issuer", "evil"),
        ("tenant_id", "t2"),
        ("environment", "staging"),
        ("permission", Permission.IAM_WRITE),
    ):
        assert not current.authorizes(now=NOW, **{**args, key: value})
    assert not grant().authorizes(now=NOW, **args)  # requested, not active


def test_role_elevation_excludes_non_delegable_authority():
    admin = grant(GrantKind.PRIVILEGED_ROLE, roles={"platform_admin"}, risk="high")
    activated = (
        admin.approve("bob", NOW, approver_issuer="idp")
        .approve("carol", NOW, approver_issuer="idp")
        .activate("alice", GOOD, NOW, actor_issuer="idp")
    )
    granted = activated.elevated_permissions(NOW)
    assert Permission.IAM_WRITE in granted
    assert not (granted & NON_DELEGABLE_PERMISSIONS)
    assert activated.elevated_permissions(activated.expires_at) == frozenset()
    approver_cover = grant(GrantKind.PRIVILEGED_ROLE, roles={"privileged_access_approver"}).approve(
        "bob", NOW, approver_issuer="idp"
    )
    covered = approver_cover.activate("alice", GOOD, NOW, actor_issuer="idp")
    assert covered.elevated_permissions(NOW) == {Permission.AUTH_READ} and covered.elevated_roles(NOW) == frozenset()


# ------------------------------------------------------------------------------------------- revoke / expire / review / close
def test_revoke_rules_and_review_settlement():
    pending = grant()
    assert pending.revoke(NOW).settle_review().state == BreakGlassState.REVOKED
    live = active()
    assert live.revoke(NOW).state == BreakGlassState.REVOKED
    settled = live.revoke(NOW).settle_review()
    assert (settled.state, settled.ended_reason, settled.ended_at) == (BreakGlassState.REVIEW_REQUIRED, "revoked", NOW)
    role_grant = active(kind=GrantKind.PRIVILEGED_ROLE, permissions=set(), roles={"security_auditor"})
    assert role_grant.revoke(NOW).settle_review().state == BreakGlassState.REVOKED
    assert reason_of(lambda: settled.revoke(NOW)) == "terminal"


def test_expire_is_lazy_wall_clock_and_settles_review_for_used_break_glass():
    live = active()
    assert reason_of(lambda: live.expire(live.expires_at - timedelta(seconds=1))) == "invalid_state"
    assert live.lapsed(live.expires_at - timedelta(seconds=1)) is None
    lapsed = live.lapsed(live.expires_at)
    assert (lapsed.state, lapsed.ended_reason, lapsed.ended_at) == (
        BreakGlassState.REVIEW_REQUIRED,
        "expired",
        live.expires_at,
    )
    unused = grant().lapsed(grant().expires_at)
    assert unused.state == BreakGlassState.EXPIRED
    assert grant().approve("bob", NOW).lapsed(NOW + timedelta(hours=1)).state == BreakGlassState.EXPIRED
    assert reason_of(lambda: unused.revoke(NOW)) == "terminal"
    assert unused.lapsed(NOW + timedelta(days=1)) is None


def test_review_and_close_rules_and_overdue_flag():
    ended = active().revoke(NOW).settle_review()
    assert reason_of(lambda: ended.close("carol", NOW, closer_issuer="idp")) == "invalid_state"
    assert reason_of(lambda: ended.review("alice", NOW, reviewer_issuer="idp")) == "self_approval"
    reviewed = ended.review("carol", NOW + timedelta(hours=1), reviewer_issuer="idp")
    assert reviewed.reviewed_by.endswith("carol") and reviewed.state == BreakGlassState.REVIEW_REQUIRED
    assert reason_of(lambda: reviewed.review("dave", NOW, reviewer_issuer="idp")) == "invalid_state"
    assert reason_of(lambda: reviewed.close("alice", NOW, closer_issuer="idp")) == "self_approval"
    closed = reviewed.close("dave", NOW, closer_issuer="idp")
    assert closed.state == BreakGlassState.CLOSED and closed.closed_by.endswith("dave")
    assert reason_of(lambda: closed.close("dave", NOW, closer_issuer="idp")) == "terminal"
    assert not ended.review_overdue(NOW + timedelta(hours=24))
    assert ended.review_overdue(NOW + timedelta(hours=24, seconds=1))
    late_review = ended.review("carol", NOW + timedelta(hours=30), reviewer_issuer="idp")
    assert late_review.review_overdue(NOW + timedelta(hours=31))
    assert not closed.review_overdue(NOW + timedelta(days=9))


def test_legacy_default_identity_semantics_without_issuer_still_hold():
    legacy = BreakGlassGrant.request(
        requester="alice",
        tenant_id="t1",
        environment="prod",
        permissions={Permission.CREDENTIALS_ROTATE},
        justification="Restore credential availability",
        change_reference="INC-123",
        starts_at=NOW,
        duration=timedelta(minutes=30),
    )
    assert reason_of(lambda: legacy.approve("alice", NOW)) == "self_approval"
    assert legacy.approve("bob", NOW).state == BreakGlassState.APPROVED


def test_read_alternate_is_get_only_and_limited_to_request_routes():
    from src.security.route_policy import permission_for_route, read_alternate_for_route

    for family in ("break-glass", "privileged-access"):
        for template in (f"/api/v1/iam/{family}/requests", f"/api/v1/iam/{family}/requests/{{request_id}}"):
            assert permission_for_route("GET", template) == Permission.BREAK_GLASS_REQUEST
            assert read_alternate_for_route("GET", template) == Permission.BREAK_GLASS_APPROVE
            assert read_alternate_for_route("POST", template) is None
    assert read_alternate_for_route("GET", "/api/v1/iam/role-bindings") is None
    assert (
        permission_for_route("POST", "/api/v1/iam/privileged-access/requests/{request_id}/activate")
        == Permission.BREAK_GLASS_ACTIVATE
    )

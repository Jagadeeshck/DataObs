"""Fail-closed privileged-access domain rules (SEC-PRIV-001 role elevation, SEC-PRIV-002 break-glass).

This module is storage-neutral: production adapters persist each projection with OCC and append every
decision to the security event stream. One state machine serves both grant kinds; ``kind`` selects policy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from hashlib import sha256
from typing import Any

from .permissions import Permission
from .roles import permissions_for_roles


class PrivilegedAccessError(ValueError):
    """A bounded, safe policy failure. ``reason`` is a stable enum-like value, never a claim or token value."""

    def __init__(self, message: str, *, code: str = "grant_policy_violation", reason: str = "policy") -> None:
        super().__init__(message)
        self.code = code
        self.reason = reason


class BreakGlassState(StrEnum):
    REQUESTED = "requested"
    APPROVED = "approved"
    REJECTED = "rejected"
    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"
    REVIEW_REQUIRED = "review_required"
    CLOSED = "closed"


class GrantKind(StrEnum):
    PRIVILEGED_ROLE = "privileged_role"
    BREAK_GLASS = "break_glass"


ELIGIBLE_PERMISSIONS = frozenset(
    {Permission.IAM_WRITE, Permission.SERVICE_PRINCIPALS_WRITE, Permission.CREDENTIALS_ROTATE}
)
# Authority that can never be obtained through elevation: this prevents elevation chains.
NON_DELEGABLE_PERMISSIONS = frozenset(
    {
        Permission.BREAK_GLASS_REQUEST,
        Permission.BREAK_GLASS_APPROVE,
        Permission.BREAK_GLASS_ACTIVATE,
        Permission.BREAK_GLASS_REVOKE,
        Permission.PRIVILEGED_OPERATIONS_APPROVE,
        Permission.CREDENTIALS_APPROVE,
    }
)
PRIVILEGED_ROLE_SET = frozenset(
    {"platform_admin", "tenant_admin", "privileged_access_approver", "credential_approver", "security_auditor"}
)
APPROVER_ROLE = "privileged_access_approver"
# Roles a grant may cover (decision d1 binds role-binding creation to a covering grant). Approver roles carry only
# non-delegable authority, so a grant covering them never confers approval power (see elevated_roles).
ELIGIBLE_ROLES = PRIVILEGED_ROLE_SET
NON_DELEGABLE_ROLES = frozenset({APPROVER_ROLE, "credential_approver"})
_OPEN_STATES = frozenset({"requested", "approved", "active"})
_JUSTIFICATION_BLOCKLIST = frozenset({"", "n/a", "test", "todo"})
_CHANGE_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")


def identity_key(issuer: str | None, subject: str) -> str:
    """Identity comparison key: ``(issuer, subject)`` collapsed to one string (subject alone when no issuer)."""
    return f"{issuer}\x1f{subject}" if issuer else subject


def subject_of(key: str) -> str:
    return key.rsplit("\x1f", 1)[-1]


@dataclass(frozen=True)
class PrivilegedAccessPolicy:
    """Bounds for both grant kinds. Defaults are the owner-approved v1.0.0 values (decisions a-c)."""

    max_duration_privileged: timedelta = timedelta(hours=8)
    default_duration_privileged: timedelta = timedelta(hours=4)
    max_duration_break_glass: timedelta = timedelta(hours=2)
    max_start_delay: timedelta = timedelta(hours=24)
    start_skew: timedelta = timedelta(seconds=60)
    review_window: timedelta = timedelta(hours=24)
    accepted_acr: frozenset[str] = frozenset({"urn:dataobs:loa:2", "aal2"})
    accepted_amr: frozenset[str] = frozenset({"mfa", "otp"})
    amr_required: bool = False
    max_auth_age: timedelta = timedelta(minutes=10)
    auth_clock_skew: timedelta = timedelta(seconds=30)
    eligible_permissions: frozenset[Permission] = ELIGIBLE_PERMISSIONS
    eligible_roles: frozenset[str] = ELIGIBLE_ROLES
    max_open_requests: int = 5

    def max_duration(self, kind: GrantKind) -> timedelta:
        return self.max_duration_break_glass if kind == GrantKind.BREAK_GLASS else self.max_duration_privileged

    def default_duration(self, kind: GrantKind) -> timedelta:
        return min(self.default_duration_privileged, self.max_duration(kind))

    def elevatable_permissions(self) -> frozenset[Permission]:
        return (self.eligible_permissions | permissions_for_roles(self.eligible_roles)) - NON_DELEGABLE_PERMISSIONS

    def strong_auth_failure(self, evidence: "StrongAuthEvidence", now: datetime) -> str | None:
        return evidence.failure_reason(
            now,
            accepted_acr=self.accepted_acr,
            max_age=self.max_auth_age,
            skew=self.auth_clock_skew,
        )


DEFAULT_POLICY = PrivilegedAccessPolicy()


@dataclass(frozen=True)
class StrongAuthEvidence:
    authenticated_at: datetime | None
    acr: str | None
    amr: frozenset[str]
    mfa_present: bool

    @classmethod
    def from_claims(
        cls,
        *,
        authenticated_at: datetime | None,
        acr: str | None,
        amr: frozenset[str],
        policy: PrivilegedAccessPolicy,
    ) -> "StrongAuthEvidence":
        # ACR alone proves MFA unless the IdP is configured as emitting amr (DATAOBS_PRIVILEGED_AMR_REQUIRED).
        mfa = bool(amr & policy.accepted_amr) if policy.amr_required else True
        return cls(authenticated_at, acr, amr, mfa)

    def failure_reason(
        self,
        now: datetime,
        *,
        accepted_acr: frozenset[str],
        max_age: timedelta,
        skew: timedelta = timedelta(0),
    ) -> str | None:
        """Return a stable reason, or None when the evidence is acceptable. Missing evidence never passes."""
        if self.authenticated_at is None:
            return "missing_auth_time"
        if not self.acr or self.acr not in accepted_acr:
            return "acr_not_accepted"
        age = now - self.authenticated_at
        if age < -skew or age > max_age:
            return "stale"
        if not self.mfa_present:
            return "mfa_absent"
        return None

    def valid(self, now: datetime, *, accepted_acr: frozenset[str], max_age: timedelta) -> bool:
        return self.failure_reason(now, accepted_acr=accepted_acr, max_age=max_age) is None


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if value else None


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)


def _denied(message: str, reason: str) -> PrivilegedAccessError:
    return PrivilegedAccessError(message, code="grant_transition_denied", reason=reason)


@dataclass(frozen=True)
class BreakGlassGrant:
    grant_id: str
    requester: str
    tenant_id: str
    environment: str
    permissions: frozenset[Permission]
    justification: str
    change_reference: str
    starts_at: datetime
    expires_at: datetime
    risk: str
    approvals: tuple[str, ...] = ()
    state: BreakGlassState = BreakGlassState.REQUESTED
    revision: int = 1
    policy_version: str = "privileged-access-v1"
    kind: GrantKind = GrantKind.BREAK_GLASS
    requester_issuer: str = ""
    roles: frozenset[str] = frozenset()
    requested_at: datetime | None = None
    activated_at: datetime | None = None
    ended_at: datetime | None = None
    ended_reason: str | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    closed_by: str | None = None
    last_request_id: str = field(default="", compare=False)

    @classmethod
    def request(
        cls,
        *,
        requester: str,
        tenant_id: str,
        environment: str,
        permissions: set[Permission],
        justification: str,
        change_reference: str,
        starts_at: datetime,
        duration: timedelta,
        risk: str = "high",
        kind: GrantKind = GrantKind.BREAK_GLASS,
        roles: set[str] | frozenset[str] = frozenset(),
        requester_issuer: str = "",
        idempotency_key: str = "",
        policy: PrivilegedAccessPolicy = DEFAULT_POLICY,
        now: datetime | None = None,
    ) -> "BreakGlassGrant":
        if not tenant_id or not environment or "*" in {tenant_id, environment}:
            raise PrivilegedAccessError("bounded tenant and environment are required", code="scope_invalid")
        if justification.strip().lower() in _JUSTIFICATION_BLOCKLIST or len(justification) > 1000:
            raise PrivilegedAccessError("meaningful bounded justification is required", code="justification_invalid")
        if not _CHANGE_REFERENCE.fullmatch(change_reference or ""):
            raise PrivilegedAccessError("change reference is required", code="change_reference_invalid")
        if risk not in {"high", "critical"}:
            raise PrivilegedAccessError("risk must be high or critical", code="risk_invalid")
        if duration <= timedelta(0) or duration > policy.max_duration(kind):
            raise PrivilegedAccessError("duration is outside the permitted bound", code="duration_out_of_bounds")
        if kind == GrantKind.BREAK_GLASS:
            if roles or not permissions or not permissions <= policy.eligible_permissions:
                raise PrivilegedAccessError("permission is not break-glass eligible", code="permission_not_eligible")
        else:
            if permissions or not roles or not frozenset(roles) <= policy.eligible_roles:
                raise PrivilegedAccessError("role is not eligible for elevation", code="role_not_eligible")
        if len(permissions) > 3 or len(roles) > 3:
            raise PrivilegedAccessError("too many permissions or roles", code="permission_not_eligible")
        if now is not None and not (now - policy.start_skew <= starts_at <= now + policy.max_start_delay):
            raise PrivilegedAccessError("start time is outside the permitted window", code="start_out_of_bounds")
        digest = sha256(
            "\0".join(
                (
                    kind.value,
                    requester_issuer,
                    requester,
                    tenant_id,
                    environment,
                    starts_at.isoformat(),
                    change_reference,
                    idempotency_key,
                )
            ).encode()
        ).hexdigest()[:32]
        return cls(
            digest,
            requester,
            tenant_id,
            environment,
            frozenset(permissions),
            justification,
            change_reference,
            starts_at,
            starts_at + duration,
            risk,
            kind=kind,
            requester_issuer=requester_issuer,
            roles=frozenset(roles),
            requested_at=now,
        )

    # ------------------------------------------------------------------ derived values
    @property
    def etag(self) -> str:
        return '"' + sha256(f"{self.grant_id}:{self.revision}".encode()).hexdigest() + '"'

    @property
    def requester_key(self) -> str:
        return identity_key(self.requester_issuer, self.requester)

    @property
    def approvals_required(self) -> int:
        return 2 if self.risk == "critical" or "platform_admin" in self.roles else 1

    def review_deadline(self, policy: PrivilegedAccessPolicy = DEFAULT_POLICY) -> datetime | None:
        return self.ended_at + policy.review_window if self.ended_at else None

    def review_overdue(self, now: datetime, policy: PrivilegedAccessPolicy = DEFAULT_POLICY) -> bool:
        """Overdue until closed once the review (or now, if unreviewed) is later than the window."""
        deadline = self.review_deadline(policy)
        if self.state != BreakGlassState.REVIEW_REQUIRED or deadline is None:
            return False
        return (self.reviewed_at or now) > deadline

    def is_open(self) -> bool:
        return self.state.value in _OPEN_STATES

    def _key(self, subject: str, issuer: str | None) -> str:
        return identity_key(self.requester_issuer if issuer is None else issuer, subject)

    def _require_mutable(self) -> None:
        if self.state in {BreakGlassState.REJECTED, BreakGlassState.CLOSED}:
            raise _denied("terminal grant is immutable", "terminal")

    def _next(self, **changes: Any) -> "BreakGlassGrant":
        return replace(self, revision=self.revision + 1, **changes)

    # ------------------------------------------------------------------ transitions
    def approve(self, approver: str, now: datetime, *, approver_issuer: str | None = None) -> "BreakGlassGrant":
        if self.state not in {BreakGlassState.REQUESTED, BreakGlassState.APPROVED}:
            raise _denied("grant is not approvable", "invalid_state")
        if now >= self.expires_at:
            raise _denied("grant is not approvable", "expired")
        key = self._key(approver, approver_issuer)
        if key == self.requester_key:
            raise _denied("requester cannot approve their own grant", "self_approval")
        if key in self.approvals:
            raise _denied("duplicate approver", "duplicate_approver")
        if self.state == BreakGlassState.APPROVED:
            raise _denied("grant is not approvable", "invalid_state")
        approvals = (*self.approvals, key)
        state = BreakGlassState.APPROVED if len(approvals) >= self.approvals_required else BreakGlassState.REQUESTED
        return self._next(approvals=approvals, state=state)

    def reject(self, approver: str, now: datetime, *, approver_issuer: str | None = None) -> "BreakGlassGrant":
        self._require_mutable()
        if self.state not in {BreakGlassState.REQUESTED, BreakGlassState.APPROVED}:
            raise _denied("grant is not rejectable", "invalid_state")
        if self._key(approver, approver_issuer) == self.requester_key:
            raise _denied("requester cannot reject their own grant", "self_approval")
        return self._next(state=BreakGlassState.REJECTED, ended_at=now, ended_reason="rejected")

    def activate(
        self,
        actor: str,
        evidence: StrongAuthEvidence,
        now: datetime,
        *,
        actor_issuer: str | None = None,
        policy: PrivilegedAccessPolicy = DEFAULT_POLICY,
    ) -> "BreakGlassGrant":
        if self._key(actor, actor_issuer) != self.requester_key:
            raise _denied("only the requester may activate", "not_requester")
        if self.state != BreakGlassState.APPROVED:
            raise _denied("grant is not activatable", "invalid_state")
        if now >= self.expires_at:
            raise _denied("grant is not activatable", "expired")
        if now < self.starts_at:
            raise _denied("grant is not activatable", "not_started")
        failure = policy.strong_auth_failure(evidence, now)
        if failure is not None:
            raise PrivilegedAccessError(
                "recent strong authentication is required", code="strong_auth_required", reason=failure
            )
        return self._next(state=BreakGlassState.ACTIVE, activated_at=now)

    def elevated_permissions(self, now: datetime) -> frozenset[Permission]:
        """Permissions usable right now. Wall-clock authority: stored state alone never grants anything."""
        if self.state != BreakGlassState.ACTIVE or now >= self.expires_at or now < self.starts_at:
            return frozenset()
        return (self.permissions | permissions_for_roles(self.roles)) - NON_DELEGABLE_PERMISSIONS

    def elevated_roles(self, now: datetime) -> frozenset[str]:
        if self.state != BreakGlassState.ACTIVE or now >= self.expires_at or now < self.starts_at:
            return frozenset()
        return self.roles - NON_DELEGABLE_ROLES

    def authorizes(
        self,
        *,
        principal: str,
        tenant_id: str,
        environment: str,
        permission: Permission,
        now: datetime,
        issuer: str | None = None,
    ) -> bool:
        return bool(
            principal == self.requester
            and (not self.requester_issuer or issuer == self.requester_issuer)
            and tenant_id == self.tenant_id
            and environment == self.environment
            and permission in self.elevated_permissions(now)
        )

    def revoke(self, now: datetime | None = None) -> "BreakGlassGrant":
        if self.state in {
            BreakGlassState.REJECTED,
            BreakGlassState.REVOKED,
            BreakGlassState.CLOSED,
            BreakGlassState.EXPIRED,
            BreakGlassState.REVIEW_REQUIRED,
        }:
            raise _denied("terminal grant is immutable", "terminal")
        return self._next(state=BreakGlassState.REVOKED, ended_at=now or utcnow(), ended_reason="revoked")

    def expire(self, now: datetime) -> "BreakGlassGrant":
        if self.state.value not in _OPEN_STATES or now < self.expires_at:
            raise _denied("grant cannot expire", "invalid_state")
        return self._next(state=BreakGlassState.EXPIRED, ended_at=self.expires_at, ended_reason="expired")

    def settle_review(self) -> "BreakGlassGrant":
        """Move an ended, previously activated break-glass grant to review_required (same write as the end)."""
        if (
            self.kind == GrantKind.BREAK_GLASS
            and self.activated_at is not None
            and self.state in {BreakGlassState.REVOKED, BreakGlassState.EXPIRED}
        ):
            return replace(self, state=BreakGlassState.REVIEW_REQUIRED)
        return self

    def lapsed(self, now: datetime) -> "BreakGlassGrant | None":
        """Return the lazily expired projection when wall-clock expiry has passed, else None."""
        if self.state.value in _OPEN_STATES and now >= self.expires_at:
            return self.expire(now).settle_review()
        return None

    def review(self, reviewer: str, now: datetime, *, reviewer_issuer: str | None = None) -> "BreakGlassGrant":
        self._require_mutable()
        if self.state != BreakGlassState.REVIEW_REQUIRED or self.reviewed_by is not None:
            raise _denied("grant is not reviewable", "invalid_state")
        key = self._key(reviewer, reviewer_issuer)
        if key == self.requester_key:
            raise _denied("requester cannot review their own grant", "self_approval")
        return self._next(reviewed_by=key, reviewed_at=now)

    def close(self, closer: str, now: datetime, *, closer_issuer: str | None = None) -> "BreakGlassGrant":
        self._require_mutable()
        if self.state != BreakGlassState.REVIEW_REQUIRED or self.reviewed_by is None:
            raise _denied("grant is not closable", "invalid_state")
        key = self._key(closer, closer_issuer)
        if key == self.requester_key:
            raise _denied("requester cannot close their own grant", "self_approval")
        return self._next(state=BreakGlassState.CLOSED, closed_by=key)

    # ------------------------------------------------------------------ serialisation
    def document(self) -> dict[str, Any]:
        """Strict storage projection (exactly the fields mapped by migration 0041)."""
        value: dict[str, Any] = {
            "grant_id": self.grant_id,
            "kind": self.kind.value,
            "tenant_id": self.tenant_id,
            "environment": self.environment,
            "state": self.state.value,
            "requester_issuer": self.requester_issuer,
            "requester": self.requester,
            "permissions": sorted(p.value for p in self.permissions),
            "roles": sorted(self.roles),
            "justification": self.justification,
            "change_reference": self.change_reference,
            "risk": self.risk,
            "approvals": list(self.approvals),
            "starts_at": _iso(self.starts_at),
            "expires_at": _iso(self.expires_at),
            "requested_at": _iso(self.requested_at),
            "activated_at": _iso(self.activated_at),
            "ended_at": _iso(self.ended_at),
            "ended_reason": self.ended_reason,
            "reviewed_by": self.reviewed_by,
            "reviewed_at": _iso(self.reviewed_at),
            "closed_by": self.closed_by,
            "revision": self.revision,
            "etag": self.etag,
            "policy_version": self.policy_version,
            "last_request_id": self.last_request_id,
        }
        return {k: v for k, v in value.items() if v is not None}

    @classmethod
    def from_document(cls, doc: dict[str, Any]) -> "BreakGlassGrant":
        return cls(
            grant_id=doc["grant_id"],
            requester=doc["requester"],
            tenant_id=doc["tenant_id"],
            environment=doc["environment"],
            permissions=frozenset(Permission(p) for p in doc.get("permissions", [])),
            justification=doc.get("justification", ""),
            change_reference=doc["change_reference"],
            starts_at=_parse(doc["starts_at"]),  # type: ignore[arg-type]
            expires_at=_parse(doc["expires_at"]),  # type: ignore[arg-type]
            risk=doc["risk"],
            approvals=tuple(doc.get("approvals", [])),
            state=BreakGlassState(doc["state"]),
            revision=int(doc["revision"]),
            policy_version=doc.get("policy_version", "privileged-access-v1"),
            kind=GrantKind(doc["kind"]),
            requester_issuer=doc.get("requester_issuer", ""),
            roles=frozenset(doc.get("roles", [])),
            requested_at=_parse(doc.get("requested_at")),
            activated_at=_parse(doc.get("activated_at")),
            ended_at=_parse(doc.get("ended_at")),
            ended_reason=doc.get("ended_reason"),
            reviewed_by=doc.get("reviewed_by"),
            reviewed_at=_parse(doc.get("reviewed_at")),
            closed_by=doc.get("closed_by"),
            last_request_id=doc.get("last_request_id", ""),
        )

    def view(
        self, now: datetime, *, include_justification: bool, policy: PrivilegedAccessPolicy = DEFAULT_POLICY
    ) -> dict[str, Any]:
        """API representation. Justification is only disclosed to the requester and reviewers."""
        value = self.document()
        for internal in ("last_request_id", "reviewed_by", "closed_by", "requester_issuer"):
            value.pop(internal, None)
        value["approvals"] = [subject_of(a) for a in self.approvals]
        value["approvals_required"] = self.approvals_required
        if self.reviewed_by:
            value["reviewed_by"] = subject_of(self.reviewed_by)
        if self.closed_by:
            value["closed_by"] = subject_of(self.closed_by)
        if not include_justification:
            value.pop("justification", None)
        if self.state == BreakGlassState.REVIEW_REQUIRED:
            deadline = self.review_deadline(policy)
            value["review_due_at"] = _iso(deadline)
            value["review_overdue"] = self.review_overdue(now, policy)
        return value


def utcnow() -> datetime:
    return datetime.now(timezone.utc)

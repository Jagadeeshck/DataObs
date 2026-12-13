"""Privileged-access lifecycle routes (SEC-PRIV-001 role elevation, SEC-PRIV-002 break-glass).

Two route families share one engine: ``/iam/privileged-access`` (kind ``privileged_role``) and
``/iam/break-glass`` (kind ``break_glass``). Tenant and environment come only from the validated request
context, never from the body. Every transition is audited through the fail-closed audit callback.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from services.security.privileged_access_repository import GrantConflict, GrantNotFound
from src.security.permissions import Permission
from src.security.privileged_access import (
    APPROVER_ROLE,
    BreakGlassGrant,
    BreakGlassState,
    GrantKind,
    PrivilegedAccessError,
    PrivilegedAccessPolicy,
    StrongAuthEvidence,
    identity_key,
    utcnow,
)

logger = logging.getLogger(__name__)

RecordEvent = Callable[..., None]
_STATES = frozenset(state.value for state in BreakGlassState)


class PrivilegedAccessRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    permissions: list[str] = Field(default_factory=list, max_length=3)
    roles: list[str] = Field(default_factory=list, max_length=3)
    justification: str = Field(min_length=1, max_length=1000)
    change_reference: str = Field(min_length=1, max_length=128)
    starts_at: datetime | None = None
    duration_minutes: int | None = Field(default=None, ge=1)
    risk: Literal["high", "critical"] = "high"


def _error(status: int, code: str, message: str, **details: Any) -> HTTPException:
    detail: dict[str, Any] = {"code": code, "message": message}
    if details:
        detail["details"] = details
    return HTTPException(status_code=status, detail=detail)


def create_privileged_access_router(require_auth: Callable[..., Any], record_event: RecordEvent) -> APIRouter:
    router = APIRouter(dependencies=[Depends(require_auth)], tags=["privileged-access"])

    # ------------------------------------------------------------------ shared helpers
    def policy_of(request: Request) -> PrivilegedAccessPolicy:
        return request.app.state.privileged_access_policy

    def repo_of(request: Request) -> Any:
        return request.app.state.privileged_access_repository

    def scope(request: Request) -> tuple[Any, str, str]:
        principal = request.state.principal
        environment = request.state.environment
        if not environment:
            raise _error(400, "environment_selection_required", "An explicit authorised environment is required")
        return principal, request.state.tenant_id, environment

    def template(request: Request) -> str:
        return getattr(request.scope.get("route"), "path", request.url.path)

    def audit(
        request: Request,
        action: str,
        grant: BreakGlassGrant | None,
        *,
        reason: str,
        outcome: str = "success",
        from_state: str | None = None,
        to_state: str | None = None,
        required: bool = True,
        **extra: Any,
    ) -> None:
        kind_value = extra.pop("grant_kind", None)
        record_event(
            request,
            action=action,
            reason_code=reason,
            category="privileged_access",
            route=template(request),
            outcome=outcome,
            required=required,
            grant_id=grant.grant_id if grant else None,
            grant_kind=grant.kind.value if grant else kind_value,
            from_state=from_state,
            to_state=to_state,
            **extra,
        )

    def store(call: Callable[[], Any]) -> Any:
        try:
            return call()
        except GrantNotFound as exc:
            raise _error(404, "grant_not_found", "Privileged access request not found") from exc
        except GrantConflict as exc:
            raise _error(409, "etag_mismatch", "Privileged access request was modified concurrently") from exc
        except HTTPException:
            raise
        except Exception as exc:
            logger.error("privileged access store failure error=%s", type(exc).__name__)
            raise _error(503, "privileged_access_store_unavailable", "Privileged access store is unavailable") from exc

    def deny(request: Request, grant: BreakGlassGrant | None, exc: PrivilegedAccessError) -> HTTPException:
        status = {"grant_transition_denied": 409, "strong_auth_required": 403}.get(exc.code, 422)
        action = (
            "privileged_access_strong_auth_failed" if exc.code == "strong_auth_required" else "privileged_access_denied"
        )
        audit(
            request,
            action,
            grant,
            reason=exc.reason if status != 422 else exc.code,
            outcome="denied",
            from_state=grant.state.value if grant else None,
            required=False,
        )
        if status == 422:
            return _error(422, exc.code, str(exc))
        return _error(status, exc.code, str(exc), reason=exc.reason)

    def require_reviewer_role(request: Request, grant: BreakGlassGrant | None = None) -> None:
        if APPROVER_ROLE not in request.state.principal.roles:
            audit(
                request,
                "privileged_access_denied",
                grant,
                reason="approver_role_required",
                outcome="denied",
                required=False,
                grant_kind=None,
            )
            raise _error(403, "approver_role_required", "The privileged access approver role is required")

    def strong_auth(request: Request, grant: BreakGlassGrant | None, now: datetime) -> tuple[StrongAuthEvidence, int]:
        principal, policy = request.state.principal, policy_of(request)
        evidence = StrongAuthEvidence.from_claims(
            authenticated_at=principal.authentication_time, acr=principal.acr, amr=principal.amr, policy=policy
        )
        failure = policy.strong_auth_failure(evidence, now)
        if failure is not None:
            # Reason code only: the acr/auth_time values are never copied into the audit event or the response.
            audit(
                request,
                "privileged_access_strong_auth_failed",
                grant,
                reason=failure,
                outcome="denied",
                from_state=grant.state.value if grant else None,
                required=False,
            )
            raise _error(403, "strong_auth_required", "Recent strong authentication is required", reason=failure)
        age = int((now - evidence.authenticated_at).total_seconds()) if evidence.authenticated_at else 0
        return evidence, max(age, 0)

    def is_reviewer(request: Request) -> bool:
        return APPROVER_ROLE in request.state.principal.roles

    def is_requester(request: Request, grant: BreakGlassGrant) -> bool:
        principal = request.state.principal
        return identity_key(principal.issuer, principal.subject) == grant.requester_key

    def settle(request: Request, grant: BreakGlassGrant, now: datetime) -> BreakGlassGrant:
        """Lazy wall-clock expiry: best-effort OCC transition, audited. Never extends authority."""
        lapsed = grant.lapsed(now)
        if lapsed is None:
            return grant
        lapsed = replace(lapsed, last_request_id=getattr(request.state, "request_id", ""))
        try:
            stored = repo_of(request).update(lapsed, grant.etag)
        except GrantConflict:
            try:
                return repo_of(request).get(grant.grant_id, grant.tenant_id)
            except Exception:
                return grant
        except Exception as exc:
            logger.error("privileged access expiry persistence failed error=%s", type(exc).__name__)
            return lapsed
        audit(
            request,
            "privileged_access_expired",
            stored,
            reason="wall_clock_expiry",
            from_state=grant.state.value,
            to_state=stored.state.value,
            required=False,
        )
        return stored

    def load(request: Request, grant_id: str, kind: GrantKind, now: datetime) -> BreakGlassGrant:
        principal, tenant, environment = scope(request)
        repo = repo_of(request)
        try:
            grant = repo.get(grant_id, tenant)
        except GrantNotFound:
            owner = store(lambda: repo.locate(grant_id))
            audit(
                request,
                "privileged_access_denied",
                None,
                reason="cross_tenant" if owner and owner != tenant else "grant_not_found",
                outcome="denied",
                required=False,
                grant_kind=kind.value,
            )
            raise _error(404, "grant_not_found", "Privileged access request not found") from None
        except Exception as exc:
            logger.error("privileged access store failure error=%s", type(exc).__name__)
            raise _error(503, "privileged_access_store_unavailable", "Privileged access store is unavailable") from exc
        if grant.kind != kind or grant.environment != environment:
            audit(
                request,
                "privileged_access_denied",
                None,
                reason="out_of_scope",
                outcome="denied",
                required=False,
                grant_kind=kind.value,
            )
            raise _error(404, "grant_not_found", "Privileged access request not found")
        if not (is_reviewer(request) or is_requester(request, grant)):
            raise _error(404, "grant_not_found", "Privileged access request not found")
        return settle(request, grant, now)

    def reject_if_lapsed(request: Request, grant: BreakGlassGrant) -> None:
        if grant.ended_reason == "expired":
            raise deny(
                request,
                grant,
                PrivilegedAccessError("grant has expired", code="grant_transition_denied", reason="expired"),
            )

    def check_if_match(grant: BreakGlassGrant, if_match: str | None) -> None:
        if not if_match:
            raise _error(428, "if_match_required", "If-Match is required")
        if if_match.strip() != grant.etag:
            raise _error(409, "etag_mismatch", "Privileged access request was modified concurrently")

    def commit(
        request: Request,
        current: BreakGlassGrant,
        new: BreakGlassGrant,
        action: str,
        *,
        grants_authority: bool,
        reason: str,
        **extra: Any,
    ) -> BreakGlassGrant:
        """Persist with OCC, then audit.

        Authority-granting transitions (request, approve, activate) are compensated by an immediate revoke when the
        audit write fails. Authority-removing/bookkeeping transitions (reject, revoke, review, close) stand and the
        503 reports ``applied=true``; the unpersisted event is retained and surfaced as degraded by the audit hook.
        """
        new = replace(new, last_request_id=getattr(request.state, "request_id", ""))
        stored = store(lambda: repo_of(request).update(new, current.etag))
        try:
            audit(
                request,
                action,
                stored,
                reason=reason,
                from_state=current.state.value,
                to_state=stored.state.value,
                **extra,
            )
        except HTTPException as failure:
            if failure.status_code != 503:
                raise
            if not grants_authority:
                raise _error(
                    503, "audit_unavailable", "Security audit record could not be persisted", applied=True
                ) from failure
            compensated = False
            try:
                undone = replace(stored.revoke(utcnow()), last_request_id=getattr(request.state, "request_id", ""))
                repo_of(request).update(undone, stored.etag)
                compensated = True
                audit(
                    request,
                    "privileged_access_revoked",
                    undone,
                    reason="audit_compensation",
                    from_state=stored.state.value,
                    to_state=undone.state.value,
                    required=False,
                )
            except Exception as exc:
                logger.error("privileged access audit compensation failed error=%s", type(exc).__name__)
            raise _error(
                503,
                "audit_unavailable",
                "Security audit record could not be persisted",
                applied=False,
                compensated=compensated,
            ) from failure
        return stored

    def respond(request: Request, response: Response, grant: BreakGlassGrant, now: datetime) -> dict[str, Any]:
        response.headers["ETag"] = grant.etag
        return grant.view(now, include_justification=True, policy=policy_of(request))

    # ------------------------------------------------------------------ routes
    def register(family: str, kind: GrantKind) -> None:
        base = f"/api/v1/iam/{family}/requests"

        @router.post(base, status_code=201, name=f"create_{kind.value}_request")
        async def create_request(
            payload: PrivilegedAccessRequestCreate,
            request: Request,
            response: Response,
            idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        ) -> dict[str, Any]:
            principal, tenant, environment = scope(request)
            if not idempotency_key or len(idempotency_key) > 128:
                raise _error(400, "idempotency_key_required", "A bounded Idempotency-Key is required")
            if principal.is_service:
                audit(
                    request,
                    "privileged_access_denied",
                    None,
                    reason="service_principal",
                    outcome="denied",
                    required=False,
                    grant_kind=kind.value,
                )
                raise _error(403, "permission_denied", "Service principals cannot request privileged access")
            policy, now, repo = policy_of(request), utcnow(), repo_of(request)
            starts_at = payload.starts_at or now
            if starts_at.tzinfo is None:
                raise _error(422, "start_out_of_bounds", "starts_at must be an RFC 3339 UTC timestamp")
            starts_at = starts_at.astimezone(timezone.utc)
            duration = (
                timedelta(minutes=payload.duration_minutes)
                if payload.duration_minutes is not None
                else policy.default_duration(kind)
            )
            try:
                permissions = {Permission(value) for value in payload.permissions}
            except ValueError:
                raise _error(422, "permission_not_eligible", "A requested permission is not eligible") from None
            try:
                grant = BreakGlassGrant.request(
                    requester=principal.subject,
                    requester_issuer=principal.issuer,
                    tenant_id=tenant,
                    environment=environment,
                    permissions=permissions,
                    roles=set(payload.roles),
                    justification=payload.justification,
                    change_reference=payload.change_reference,
                    starts_at=starts_at,
                    duration=duration,
                    risk=payload.risk,
                    kind=kind,
                    idempotency_key=idempotency_key,
                    policy=policy,
                    now=now,
                )
            except PrivilegedAccessError as exc:
                raise deny(request, None, exc) from exc
            grant = replace(grant, last_request_id=getattr(request.state, "request_id", ""))
            try:
                existing = repo.get(grant.grant_id, tenant)
            except GrantNotFound:
                existing = None
            except Exception as exc:
                logger.error("privileged access store failure error=%s", type(exc).__name__)
                raise _error(
                    503, "privileged_access_store_unavailable", "Privileged access store is unavailable"
                ) from exc
            if existing is None:
                mine, _ = store(
                    lambda: repo.list(tenant, states=None, requester=(principal.issuer, principal.subject), limit=200)
                )
                if kind == GrantKind.BREAK_GLASS and any(g.review_overdue(now, policy) for g in mine):
                    audit(
                        request,
                        "privileged_access_denied",
                        None,
                        reason="review_overdue",
                        outcome="denied",
                        required=False,
                        grant_kind=kind.value,
                    )
                    raise _error(409, "review_overdue", "A previous break-glass review is overdue")
                if sum(g.state.value in {"requested", "approved"} for g in mine) >= policy.max_open_requests:
                    raise _error(409, "grant_limit_reached", "Too many open privileged access requests")
            try:
                stored, created = store(lambda: repo.create(grant))
            except HTTPException as conflict:
                if conflict.status_code == 409:
                    raise _error(
                        409, "idempotency_conflict", "Idempotency-Key was reused with a different request"
                    ) from None
                raise
            if created:
                stored = commit_created(request, stored)
            else:
                response.status_code = 200
            return respond(request, response, stored, now)

        def commit_created(request: Request, stored: BreakGlassGrant) -> BreakGlassGrant:
            try:
                audit(request, "privileged_access_requested", stored, reason="request_created", to_state="requested")
            except HTTPException as failure:
                if failure.status_code != 503:
                    raise
                compensated = False
                try:
                    undone = replace(stored.revoke(utcnow()), last_request_id=getattr(request.state, "request_id", ""))
                    repo_of(request).update(undone, stored.etag)
                    compensated = True
                except Exception as exc:
                    logger.error("privileged access audit compensation failed error=%s", type(exc).__name__)
                raise _error(
                    503,
                    "audit_unavailable",
                    "Security audit record could not be persisted",
                    applied=False,
                    compensated=compensated,
                ) from failure
            return stored

        @router.get(base, name=f"list_{kind.value}_requests")
        async def list_requests(
            request: Request,
            state: str | None = Query(default=None),
            requester: str | None = Query(default=None, max_length=256),
            limit: int = Query(100, ge=1, le=200),
            cursor: str | None = Query(default=None, max_length=64),
        ) -> dict[str, Any]:
            principal, tenant, environment = scope(request)
            if state is not None and state not in _STATES:
                raise _error(422, "state_invalid", "Unknown state filter")
            reviewer, now, policy = is_reviewer(request), utcnow(), policy_of(request)
            if reviewer:
                who = (principal.issuer, requester) if requester else None
            else:
                who = (principal.issuer, principal.subject)
            items, next_cursor = store(
                lambda: repo_of(request).list(
                    tenant,
                    environment=environment,
                    states=frozenset({state}) if state else None,
                    requester=who,
                    limit=limit,
                    after=cursor,
                )
            )
            views = []
            for item in items:
                if item.kind != kind:
                    continue
                settled = settle(request, item, now)
                if state and settled.state.value != state:
                    continue
                views.append(
                    settled.view(
                        now,
                        include_justification=reviewer or is_requester(request, settled),
                        policy=policy,
                    )
                )
            return {"items": views, "next_cursor": next_cursor}

        @router.get(base + "/{request_id}", name=f"get_{kind.value}_request")
        async def get_request(request_id: str, request: Request, response: Response) -> dict[str, Any]:
            now = utcnow()
            grant = load(request, request_id, kind, now)
            response.headers["ETag"] = grant.etag
            return grant.view(now, include_justification=True, policy=policy_of(request))

        @router.post(base + "/{request_id}/approve", name=f"approve_{kind.value}_request")
        async def approve_request(
            request_id: str,
            request: Request,
            response: Response,
            if_match: str | None = Header(default=None, alias="If-Match"),
        ) -> dict[str, Any]:
            principal = request.state.principal
            require_reviewer_role(request)
            now = utcnow()
            current = load(request, request_id, kind, now)
            reject_if_lapsed(request, current)
            check_if_match(current, if_match)
            if current.roles & principal.roles:
                raise deny(
                    request,
                    current,
                    PrivilegedAccessError(
                        "approver holds the requested role",
                        code="grant_transition_denied",
                        reason="approver_holds_role",
                    ),
                )
            evidence, age = strong_auth(request, current, now)
            try:
                new = current.approve(principal.subject, now, approver_issuer=principal.issuer)
            except PrivilegedAccessError as exc:
                raise deny(request, current, exc) from exc
            stored = commit(
                request,
                current,
                new,
                "privileged_access_approved",
                grants_authority=True,
                reason="approval_recorded" if new.state != BreakGlassState.APPROVED else "approval_threshold_met",
                approver_subject=principal.subject,
                acr=evidence.acr,
                auth_age_seconds=age,
            )
            return respond(request, response, stored, now)

        @router.post(base + "/{request_id}/reject", name=f"reject_{kind.value}_request")
        async def reject_request(
            request_id: str,
            request: Request,
            response: Response,
            if_match: str | None = Header(default=None, alias="If-Match"),
        ) -> dict[str, Any]:
            principal = request.state.principal
            require_reviewer_role(request)
            now = utcnow()
            current = load(request, request_id, kind, now)
            reject_if_lapsed(request, current)
            check_if_match(current, if_match)
            try:
                new = current.reject(principal.subject, now, approver_issuer=principal.issuer)
            except PrivilegedAccessError as exc:
                raise deny(request, current, exc) from exc
            stored = commit(
                request,
                current,
                new,
                "privileged_access_rejected",
                grants_authority=False,
                reason="request_rejected",
                approver_subject=principal.subject,
            )
            return respond(request, response, stored, now)

        @router.post(base + "/{request_id}/activate", name=f"activate_{kind.value}_request")
        async def activate_request(
            request_id: str,
            request: Request,
            response: Response,
            if_match: str | None = Header(default=None, alias="If-Match"),
        ) -> dict[str, Any]:
            principal, tenant, _ = scope(request)
            now, policy = utcnow(), policy_of(request)
            current = load(request, request_id, kind, now)
            reject_if_lapsed(request, current)
            check_if_match(current, if_match)
            evidence, age = strong_auth(request, current, now)
            others, _ = store(
                lambda: repo_of(request).list(
                    tenant,
                    states=frozenset({"active"}),
                    requester=(principal.issuer, principal.subject),
                    limit=200,
                )
            )
            if any(g.grant_id != current.grant_id and g.expires_at > now for g in others):
                raise _error(409, "grant_limit_reached", "An active privileged access grant already exists")
            try:
                new = current.activate(principal.subject, evidence, now, actor_issuer=principal.issuer, policy=policy)
            except PrivilegedAccessError as exc:
                raise deny(request, current, exc) from exc
            stored = commit(
                request,
                current,
                new,
                "privileged_access_activated",
                grants_authority=True,
                reason="activated",
                acr=evidence.acr,
                auth_age_seconds=age,
            )
            return respond(request, response, stored, now)

        @router.post(base + "/{request_id}/revoke", name=f"revoke_{kind.value}_request")
        async def revoke_request(
            request_id: str,
            request: Request,
            response: Response,
            if_match: str | None = Header(default=None, alias="If-Match"),
        ) -> dict[str, Any]:
            require_reviewer_role(request)
            now = utcnow()
            current = load(request, request_id, kind, now)
            reject_if_lapsed(request, current)
            check_if_match(current, if_match)
            try:
                new = current.revoke(now).settle_review()
            except PrivilegedAccessError as exc:
                raise deny(request, current, exc) from exc
            stored = commit(
                request,
                current,
                new,
                "privileged_access_revoked",
                grants_authority=False,
                reason="revoked",
                approver_subject=request.state.principal.subject,
            )
            return respond(request, response, stored, now)

        @router.post(base + "/{request_id}/review", name=f"review_{kind.value}_request")
        async def review_request(
            request_id: str,
            request: Request,
            response: Response,
            if_match: str | None = Header(default=None, alias="If-Match"),
        ) -> dict[str, Any]:
            principal = request.state.principal
            require_reviewer_role(request)
            now = utcnow()
            current = load(request, request_id, kind, now)
            check_if_match(current, if_match)
            try:
                new = current.review(principal.subject, now, reviewer_issuer=principal.issuer)
            except PrivilegedAccessError as exc:
                raise deny(request, current, exc) from exc
            stored = commit(
                request,
                current,
                new,
                "privileged_access_reviewed",
                grants_authority=False,
                reason="reviewed",
                approver_subject=principal.subject,
            )
            return respond(request, response, stored, now)

        @router.post(base + "/{request_id}/close", name=f"close_{kind.value}_request")
        async def close_request(
            request_id: str,
            request: Request,
            response: Response,
            if_match: str | None = Header(default=None, alias="If-Match"),
        ) -> dict[str, Any]:
            principal = request.state.principal
            require_reviewer_role(request)
            now = utcnow()
            current = load(request, request_id, kind, now)
            check_if_match(current, if_match)
            try:
                new = current.close(principal.subject, now, closer_issuer=principal.issuer)
            except PrivilegedAccessError as exc:
                raise deny(request, current, exc) from exc
            stored = commit(
                request,
                current,
                new,
                "privileged_access_closed",
                grants_authority=False,
                reason="closed",
                approver_subject=principal.subject,
            )
            return respond(request, response, stored, now)

    register("break-glass", GrantKind.BREAK_GLASS)
    register("privileged-access", GrantKind.PRIVILEGED_ROLE)
    return router

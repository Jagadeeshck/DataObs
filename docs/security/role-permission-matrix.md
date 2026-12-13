# Role-permission matrix

The executable registry is `src/security/roles.py`. `viewer` receives domain reads; `operator` adds operational mutations and execution but not approval/IAM; `investigator` adds incident annotation; `monitor_editor` manages quality and monitors; `workflow_approver` adds workflow approval; `tenant_admin` receives tenant permissions but not `platform:admin`; `platform_admin` receives all registered permissions; `collector` receives only self-inspection and `collection:ingest`.

Unknown roles and unmapped groups grant nothing. Tenant administrators cannot grant platform administration or operate outside their active authorised tenant.

## Privileged-access lifecycle

No role was added or changed for SEC-PRIV-001/002. The `/api/v1/iam/break-glass/requests` and `/api/v1/iam/privileged-access/requests` families use the existing `break_glass:*` permissions. In addition the handlers require the `privileged_access_approver` role for approve, reject, revoke, review and close, and only the requester may activate. Elevation never confers `break_glass:*`, `privileged_operations:approve` or `credentials:approve`, and never the `privileged_access_approver` or `credential_approver` roles. Role-binding POST/PATCH of `platform_admin`, `tenant_admin`, `privileged_access_approver`, `credential_approver` or `security_auditor` returns 403 `privileged_role_requires_grant` without an active covering grant. Role bindings are inert for request authorization (see known limitations).

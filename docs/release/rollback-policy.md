# Rollback policy

Rollback states are `supported`, `application_only`, `blocked_by_migration`, `blocked_by_configuration`, `not_applicable`, and `unvalidated`. Image rollback never proves system rollback. A rollback barrier is reported before upgrade; destructive reverse migrations are never automatic. The first release is `not_applicable`; unknown historical migration metadata remains `unvalidated`.
A path that adds migrations is `blocked_by_migration` (v1.0.2 -> v1.0.3 adds 0042 and 0043); it is never recorded as `application_only_*`. Manual recovery is in `known-limitations.md`.

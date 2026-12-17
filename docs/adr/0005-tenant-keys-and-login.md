# 0005: Tenant keys, database roles and login

**Status:** accepted, 2026-12-17

**Context.** Clients create IDs, and at login the organization is not known yet.

**Decision.**
- Primary keys of tenant tables start with `org_id`, so IDs of two organizations cannot collide.
- Row-level security is enabled and forced. The service connects as `cloneledger_app`, which
  cannot bypass it and has no UPDATE or DELETE on `production_event`. A trigger blocks those for
  the owner as well. `/health/ready` fails if the service connects with a role that bypasses
  row-level security.
- Login sets `app.login_email` for one transaction. A read-only policy opens the one account with
  that email. Email is therefore unique across organizations, and a user has one organization.
- Access tokens carry only the organization and user ID. Role and active state are read from the
  database on every request, so a deactivated user is locked out at once.

**Consequences.** Someone who works for two labs needs two emails. Badge and PIN login for
technicians, phone OTP and login rate limits are still to be built in Phase 1, before any
deployment.

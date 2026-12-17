"""Who may do what. The only place permissions are decided; tested as a matrix."""

from enum import StrEnum

from cloneledger.domain.enums import Role


class Permission(StrEnum):
    MANAGE_ORGANIZATION = "manage_organization"
    MANAGE_USERS = "manage_users"
    MANAGE_SETUP = "manage_setup"
    MANAGE_GERMPLASM = "manage_germplasm"
    MANAGE_RECIPES = "manage_recipes"
    RECORD_PRODUCTION = "record_production"
    CORRECT_EVENTS = "correct_events"
    RESOLVE_RECONCILIATION = "resolve_reconciliation"
    MANAGE_QUARANTINE = "manage_quarantine"
    OVERRIDE_GENERATION_CAP = "override_generation_cap"
    VIEW_PRODUCTION = "view_production"
    VIEW_WORKER_METRICS = "view_worker_metrics"
    """Per-worker results: supervisors and above only (R7)."""
    VERIFY_AUDIT_CHAIN = "verify_audit_chain"
    MANAGE_ORDERS = "manage_orders"
    EXPORT_DATA = "export_data"


_P = Permission

_SUPERVISOR = frozenset(
    {
        _P.MANAGE_GERMPLASM,
        _P.MANAGE_RECIPES,
        _P.RECORD_PRODUCTION,
        _P.CORRECT_EVENTS,
        _P.RESOLVE_RECONCILIATION,
        _P.MANAGE_QUARANTINE,
        _P.OVERRIDE_GENERATION_CAP,
        _P.VIEW_PRODUCTION,
        _P.VIEW_WORKER_METRICS,
    }
)
_LAB_MANAGER = _SUPERVISOR | {
    _P.MANAGE_USERS,
    _P.MANAGE_SETUP,
    _P.VERIFY_AUDIT_CHAIN,
    _P.MANAGE_ORDERS,
    _P.EXPORT_DATA,
}

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.OWNER: _LAB_MANAGER | {_P.MANAGE_ORGANIZATION},
    Role.LAB_MANAGER: _LAB_MANAGER,
    Role.SUPERVISOR: _SUPERVISOR,
    Role.TECHNICIAN: frozenset({_P.RECORD_PRODUCTION, _P.VIEW_PRODUCTION}),
    Role.QA_OFFICER: frozenset(
        {_P.RECORD_PRODUCTION, _P.VIEW_PRODUCTION, _P.MANAGE_QUARANTINE, _P.VERIFY_AUDIT_CHAIN}
    ),
    Role.SALES_DISPATCH: frozenset({_P.VIEW_PRODUCTION, _P.MANAGE_ORDERS}),
    Role.AUDITOR: frozenset({_P.VIEW_PRODUCTION, _P.VERIFY_AUDIT_CHAIN}),
}


def is_allowed(role: Role, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[role]

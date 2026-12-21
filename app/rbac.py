"""Roles and permissions. The same table is used by the web app AND by the ERP MCP server,
so a tool refuses an action even if the web layer forgot to check."""

ROLES = ["Analyst", "Manager"]

PERMISSIONS = {
    # Analyst: can upload + analyse invoices and read ERP data. Cannot change the ERP.
    "Analyst": {"erp.read", "case.analyze"},
    # Manager: everything an Analyst can do, plus approve changes to the ERP.
    "Manager": {"erp.read", "case.analyze", "case.approve", "erp.write"},
}


class PermissionDenied(Exception):
    pass


def can(role: str, permission: str) -> bool:
    return permission in PERMISSIONS.get(role, set())


def require(role: str, permission: str) -> None:
    if role not in PERMISSIONS:
        raise PermissionDenied(f"Unknown role '{role}'.")
    if permission not in PERMISSIONS[role]:
        raise PermissionDenied(f"Role '{role}' is not allowed to do '{permission}'.")

"""Owner scope and resource references for policy decisions."""

from __future__ import annotations

from .config import LEGACY_DEMO_USER_ID
from .schemas import Principal, ResourceRef


class OwnershipError(Exception):
    """Resource missing or not owned by the acting principal."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def policy_owner_scope(principal: Principal) -> int:
    """The ``owner_id`` value that scopes every business query.

    Simulated principals map to their own ``user_id``.  The legacy V1 demo
    principal maps to ``0``: a disjoint owner scope that never contains
    simulated-user data.
    """
    if principal is None:
        raise OwnershipError("principal_required", "缺少服务器端身份")
    if principal.kind == "legacy_demo":
        return LEGACY_DEMO_USER_ID
    return int(principal.user_id)


def resource_refs_for_decision(
    principal: Principal, action: str, arguments: dict
) -> list[ResourceRef]:
    """Best-effort structured resource summary for the policy decision record."""
    refs: list[ResourceRef] = []
    mapping = {
        "from_card_id": "card",
        "card_id": "card",
        "recipient_id": "recipient",
        "subscription_id": "subscription",
        "holding_id": "wealth_holding",
        "product_id": "wealth_product",
    }
    for key, kind in mapping.items():
        value = (arguments or {}).get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            refs.append(ResourceRef(kind=kind, object_id=value, label=key))
    return refs

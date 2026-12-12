"""Premium access boundary for future extension-store subscriptions."""
import json
import os
from pathlib import Path

# Keep the purchase and token checks ready for a later release.
# Switch this on when paid access is launched.
SCANNER_GATE_ENABLED = False


def scanner_gate_enabled():
    return SCANNER_GATE_ENABLED


def _state_dir():
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_STATE_HOME")
    return (Path(base) if base else Path.home() / ".local/state") / "onewallet"


def has_developer_access():
    """A local developer override; never use this as a customer purchase receipt."""
    try:
        data = json.loads((_state_dir() / "developer-access.json").read_text(encoding="utf-8"))
        return data.get("developer_access") is True
    except (OSError, ValueError, TypeError):
        return False


def has_premium_subscription():
    """Future store integration: verify a purchase on a server, then return its active entitlement.

    Chrome, Firefox, and Safari purchase identifiers should map to one account
    entitlement. Never trust a client-stored boolean or an unverified receipt.
    """
    return False


def has_scanner_access():
    return has_developer_access() or has_premium_subscription()

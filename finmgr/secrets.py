"""Statement passwords and the Anthropic API key live in the macOS Keychain, never in
the database or on disk."""

import os

import keyring
from keyring.errors import KeyringError

from .config import KEYCHAIN_SERVICE

PDF_SLOTS = ["hsbc", "kotak", "kotak_cc", "yes", "yes_cc", "cas", "default"]
API_KEY_SLOT = "anthropic_api_key"


def _get(name: str) -> str | None:
    try:
        return keyring.get_password(KEYCHAIN_SERVICE, name)
    except KeyringError:
        return None


def set_secret(name: str, value: str | None):
    if value:
        keyring.set_password(KEYCHAIN_SERVICE, name, value)
    else:
        try:
            keyring.delete_password(KEYCHAIN_SERVICE, name)
        except KeyringError:
            pass


def status() -> dict:
    out = {f"pdf:{s}": bool(_get(f"pdf:{s}")) for s in PDF_SLOTS}
    out[API_KEY_SLOT] = bool(_get(API_KEY_SLOT) or os.environ.get("ANTHROPIC_API_KEY"))
    return out


def pdf_password_candidates(institution: str | None) -> list[str]:
    order = []
    if institution:
        order += [institution, f"{institution}_cc"]
    order += [s for s in PDF_SLOTS if s not in order]
    seen, out = set(), []
    for slot in order:
        pw = _get(f"pdf:{slot}")
        if pw and pw not in seen:
            seen.add(pw)
            out.append(pw)
    return out


def anthropic_api_key() -> str | None:
    return os.environ.get("ANTHROPIC_API_KEY") or _get(API_KEY_SLOT)

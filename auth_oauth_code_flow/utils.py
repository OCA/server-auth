# Copyright 2026 KOBROS-TECH LTD <https://www.kobros-tech.com>
# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Pure helpers shared by the login controller and the res.users override."""

import base64
import hashlib
import time

SESSION_KEY = "auth_oauth_code_flow_transactions"
MAX_TRANSACTIONS = 30
TRANSACTION_TTL = 3600  # seconds


def pkce_challenge(verifier):
    """S256 code challenge (RFC 7636 section 4.2) for ``verifier``."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def store_transaction(session, provider_id, nonce, verifier=None):
    """Remember one authorization attempt in the browser's server-side session.

    The nonce travels in the OAuth ``state`` parameter. The PKCE verifier never
    leaves the server. Each login-page render creates its own entry, so
    concurrent attempts never share a verifier.
    """
    now = time.time()
    transactions = {
        key: value
        for key, value in (session.get(SESSION_KEY) or {}).items()
        if now - value.get("ts", 0) < TRANSACTION_TTL
    }
    transactions[nonce] = {"provider": provider_id, "verifier": verifier, "ts": now}
    if len(transactions) > MAX_TRANSACTIONS:
        newest = sorted(transactions.items(), key=lambda kv: kv[1]["ts"])
        transactions = dict(newest[-MAX_TRANSACTIONS:])
    # reassign: mutating the nested dict would not mark the session as dirty
    session[SESSION_KEY] = transactions


def pop_transaction(session, provider_id, nonce):
    """Consume (single use) the transaction for ``nonce``; None if invalid."""
    if not nonce or not isinstance(nonce, str):
        return None
    transactions = dict(session.get(SESSION_KEY) or {})
    transaction = transactions.pop(nonce, None)
    if transaction is None:
        return None
    session[SESSION_KEY] = transactions
    if transaction.get("provider") != provider_id:
        return None
    if time.time() - transaction.get("ts", 0) >= TRANSACTION_TTL:
        return None
    return transaction


def select_verified_email(entries):
    """Pick an email out of a provider's "list of emails" response.

    Prefers the primary address, requires ``verified`` to be true, and ignores
    ``visibility`` (private addresses are fine). Returns None if nothing fits.
    """
    if isinstance(entries, dict):
        entries = [entries]
    if not isinstance(entries, list):
        return None
    verified = [
        entry
        for entry in entries
        if isinstance(entry, dict)
        and entry.get("verified") is True
        and isinstance(entry.get("email"), str)
        and entry["email"].strip()
    ]
    for entry in verified:
        if entry.get("primary") is True:
            return entry["email"].strip()
    return verified[0]["email"].strip() if verified else None

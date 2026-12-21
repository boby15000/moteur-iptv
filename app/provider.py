"""Accès à l'API Xtream du fournisseur.

Ménage le fournisseur : 4 s minimum entre deux demandes, et en cas de refus temporaire
(429 « trop de demandes », 503…) on attend puis on réessaie, au lieu d'abandonner.
"""
import logging
import re
import threading
import time

import httpx

from . import config

log = logging.getLogger("moteur.fournisseur")

RETRY_CODES = {429, 502, 503, 504, 509, 520, 521, 522, 523, 524}
WAITS = (30, 90, 240)   # attentes successives (secondes) avant de réessayer
MIN_GAP = 4.0           # écart minimum entre deux demandes à l'API

_gap_lock = threading.Lock()
_last_call = 0.0


class ProviderError(Exception):
    """Erreur du fournisseur, sans codes dans le message."""

    def __init__(self, message: str, status: int | None = None, action: str | None = None):
        super().__init__(message)
        self.status = status
        self.action = action


def redact(text: str) -> str:
    """Retire l'identifiant et le mot de passe du fournisseur d'un texte (alertes, journaux)."""
    text = str(text)
    for secret in (config.PROVIDER_PASS, config.PROVIDER_USER):
        if secret and len(secret) >= 3:
            text = text.replace(secret, "***")
    return re.sub(r"(username|password)=[^&\s'\"]+", r"\1=***", text)


class RedactFilter(logging.Filter):
    """Masque les codes du fournisseur dans tous les journaux."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.msg = record.getMessage()
            record.args = ()
        record.msg = redact(record.msg)
        return True


def api_url() -> str:
    return f"{config.PROVIDER_URL}/player_api.php"


def base_params() -> dict:
    return {"username": config.PROVIDER_USER, "password": config.PROVIDER_PASS}


def _space() -> None:
    global _last_call
    with _gap_lock:
        wait = _last_call + MIN_GAP - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_call = time.time()


def get(action: str | None = None, timeout: float = 300, retries: bool = True, **params):
    query = base_params()
    if action:
        query["action"] = action
    query.update({k: v for k, v in params.items() if v is not None})
    label = action or "connexion"
    waits = WAITS if retries else ()
    for attempt in range(len(waits) + 1):
        _space()
        try:
            with httpx.Client(timeout=timeout, follow_redirects=True) as client:
                r = client.get(api_url(), params=query)
        except httpx.HTTPError as e:
            if attempt < len(waits):
                log.warning("Fournisseur injoignable (%s), nouvel essai dans %d s", label, waits[attempt])
                time.sleep(waits[attempt])
                continue
            raise ProviderError(f"Fournisseur injoignable ({label}) : {type(e).__name__}", None, action) from None
        if r.status_code in RETRY_CODES and attempt < len(waits):
            wait = waits[attempt]
            try:
                wait = max(wait, min(int(r.headers.get("Retry-After", "0")), 900))
            except ValueError:
                pass
            log.warning("Fournisseur : HTTP %s (%s), nouvel essai dans %d s", r.status_code, label, wait)
            _note(r.status_code)
            time.sleep(wait)
            continue
        if r.status_code >= 400:
            _note(r.status_code)
            raise ProviderError(f"Le fournisseur a répondu HTTP {r.status_code} ({label})", r.status_code, action)
        try:
            return r.json()
        except ValueError:
            raise ProviderError(f"Réponse illisible du fournisseur ({label})", None, action) from None
    raise ProviderError(f"Le fournisseur refuse encore après plusieurs essais ({label})", None, action)


def _note(code: int) -> None:
    from . import health  # import tardif (health dépend de ce module)
    if code in health.BLOCK_CODES:
        health.record("synchro", code)


async def aget(action: str, **params):
    query = base_params()
    query["action"] = action
    query.update({k: v for k, v in params.items() if v is not None})
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        r = await client.get(api_url(), params=query)
        r.raise_for_status()
        return r.json()


def stream_url(kind: str, stream_file: str) -> str:
    """kind = live | movie | series ; stream_file = '4521.ts' par ex."""
    return f"{config.PROVIDER_URL}/{kind}/{config.PROVIDER_USER}/{config.PROVIDER_PASS}/{stream_file}"

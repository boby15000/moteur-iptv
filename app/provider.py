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
_last_call: dict[int, float] = {}

# ---------------------------------------------------------------- plusieurs abonnements
# L'abonnement principal (n° 0) garde ses numéros ; ceux des abonnements supplémentaires (n° 1, 2…)
# sont décalés de n × BASE, pour que deux fournisseurs n'aient jamais le même numéro de chaîne ou de film.
BASE = 1_000_000_000


def sources() -> list[dict]:
    """[{n, nom, url, user, pwd}] : le principal d'abord, puis les supplémentaires configurés."""
    from . import settings  # import tardif
    out = []
    if config.provider_ready():
        out.append({"n": 0, "nom": settings.get("nom_principal") or "Principal",
                    "url": config.PROVIDER_URL, "user": config.PROVIDER_USER, "pwd": config.PROVIDER_PASS})
    if out:
        for a in settings.get("abonnements", []) or []:
            if a.get("url") and a.get("identifiant") and a.get("mot_de_passe") and int(a.get("n", 0)) > 0:
                out.append({"n": int(a["n"]), "nom": a.get("nom") or f"Abonnement {a['n']}",
                            "url": a["url"].strip().rstrip("/"), "user": a["identifiant"].strip(),
                            "pwd": a["mot_de_passe"].strip()})
    return out


def source(n: int) -> dict:
    for s in sources():
        if s["n"] == n:
            return s
    return {"n": n, "nom": "?", "url": config.PROVIDER_URL, "user": config.PROVIDER_USER, "pwd": config.PROVIDER_PASS}


def gid(n: int, raw) -> str:
    """Numéro vu par les applis pour l'élément `raw` de l'abonnement n."""
    if not n:
        return str(raw)
    try:
        return str(n * BASE + int(raw))
    except (TypeError, ValueError):
        return f"{n}_{raw}"


def gidv(n: int, raw):
    """Comme gid, mais garde un nombre quand le fournisseur donnait un nombre (format Xtream habituel)."""
    g = gid(n, raw)
    return int(g) if isinstance(raw, int) and g.isdigit() else g


def split(g) -> tuple[int, str]:
    """Inverse de gid : (abonnement, numéro chez le fournisseur)."""
    s = str(g)
    if "_" in s and s.split("_", 1)[0].isdigit():
        n, raw = s.split("_", 1)
        return int(n), raw
    try:
        v = int(s)
    except ValueError:
        return 0, s
    return (v // BASE, str(v % BASE)) if v >= BASE else (0, s)


class ProviderError(Exception):
    """Erreur du fournisseur, sans codes dans le message."""

    def __init__(self, message: str, status: int | None = None, action: str | None = None):
        super().__init__(message)
        self.status = status
        self.action = action


def redact(text: str) -> str:
    """Retire l'identifiant et le mot de passe du fournisseur d'un texte (alertes, journaux)."""
    text = str(text)
    secrets = [config.PROVIDER_PASS, config.PROVIDER_USER]
    try:
        from . import settings
        for a in settings.get("abonnements", []) or []:
            secrets += [a.get("mot_de_passe", ""), a.get("identifiant", "")]
    except Exception:
        pass
    for secret in secrets:
        if secret and len(secret) >= 3:
            text = text.replace(secret.strip(), "***")
    return re.sub(r"(username|password)=[^&\s'\"]+", r"\1=***", text)


class RedactFilter(logging.Filter):
    """Masque les codes du fournisseur dans tous les journaux."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.msg = record.getMessage()
            record.args = ()
        record.msg = redact(record.msg)
        return True


def api_url(src: int = 0) -> str:
    return f"{source(src)['url']}/player_api.php"


def base_params(src: int = 0) -> dict:
    s = source(src)
    return {"username": s["user"], "password": s["pwd"]}


def _space(src: int = 0) -> None:
    with _gap_lock:  # chaque fournisseur a son propre écart de 4 s
        wait = _last_call.get(src, 0.0) + MIN_GAP - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_call[src] = time.time()


def get(action: str | None = None, timeout: float = 300, retries: bool = True, src: int = 0, **params):
    query = base_params(src)
    if action:
        query["action"] = action
    query.update({k: v for k, v in params.items() if v is not None})
    label = action or "connexion"
    waits = WAITS if retries else ()
    for attempt in range(len(waits) + 1):
        _space(src)
        try:
            with httpx.Client(timeout=timeout, follow_redirects=True) as client:
                r = client.get(api_url(src), params=query)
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
            _note(r.status_code, src)
            time.sleep(wait)
            continue
        if r.status_code >= 400:
            _note(r.status_code, src)
            raise ProviderError(f"Le fournisseur a répondu HTTP {r.status_code} ({label})", r.status_code, action)
        try:
            return r.json()
        except ValueError:
            raise ProviderError(f"Réponse illisible du fournisseur ({label})", None, action) from None
    raise ProviderError(f"Le fournisseur refuse encore après plusieurs essais ({label})", None, action)


def _note(code: int, src: int = 0) -> None:
    from . import health  # import tardif (health dépend de ce module)
    if code in health.BLOCK_CODES and not src:  # l'état détaillé ne suit que l'abonnement principal
        health.record("synchro", code)


async def aget(action: str, src: int = 0, **params):
    query = base_params(src)
    query["action"] = action
    query.update({k: v for k, v in params.items() if v is not None})
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        r = await client.get(api_url(src), params=query)
        r.raise_for_status()
        return r.json()


def stream_url(kind: str, stream_file: str) -> str:
    """kind = live | movie | series ; stream_file = '4521.ts' par ex. (numéro vu par les applis)."""
    sid, dot, ext = stream_file.partition(".")
    n, raw = split(sid)
    s = source(n)
    return f"{s['url']}/{kind}/{s['user']}/{s['pwd']}/{raw}{dot}{ext}"


def base_url(n: int = 0) -> tuple[str, str, str]:
    s = source(n)
    return s["url"], s["user"], s["pwd"]

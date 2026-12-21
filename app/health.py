"""État du fournisseur : normal, blocage partiel ou blocage total.

- total   : l'API du fournisseur refuse ou ne répond plus, ou le compte n'est plus actif ;
- partiel : l'API répond, mais des flux sont refusés (507, 458, 429…) ou la limite de connexions est atteinte.

Sources : une vérification légère du compte toutes les 10 min (connexions utilisées, statut),
et les refus vus par le moteur (tests de nuit, vérification avant zapping, fiches transmises).
"""
import json
import logging
import threading
import time
from collections import deque

import httpx

from . import alerts, config, db

log = logging.getLogger("moteur.fournisseur")

# Codes renvoyés par les fournisseurs quand ils limitent ou bloquent un compte
BLOCK_CODES = {401, 403, 405, 423, 429, 451, 456, 458, 461, 503, 507, 509, 512, 551}
PARTIAL_WINDOW = 20 * 60   # un refus de flux compte pendant 20 min
PAUSE_TESTS = 30 * 60      # pause des tests de nuit après un refus

_lock = threading.Lock()
_events: deque = deque(maxlen=50)  # (horodatage, source, code)


def record(source: str, code: int, detail: str = "") -> None:
    """Note un refus du fournisseur (code HTTP) vu par le moteur."""
    with _lock:
        _events.append((time.time(), source, int(code)))
    log.warning("Refus du fournisseur : HTTP %s (%s) %s", code, source, detail)
    if source in ("tests", "synchro"):
        with db.session() as conn:
            db.set_meta(conn, "tests_pause", str(int(time.time()) + PAUSE_TESTS))


def tests_paused() -> bool:
    until = db.get_meta("tests_pause")
    return bool(until) and int(until) > time.time()


def poll() -> dict:
    """Vérification légère du compte (une seule demande, sans flux vidéo)."""
    if not config.provider_ready():
        return {}
    url = f"{config.PROVIDER_URL}/player_api.php"
    params = {"username": config.PROVIDER_USER, "password": config.PROVIDER_PASS}
    state: dict = {"at": int(time.time())}
    try:
        r = httpx.get(url, params=params, timeout=15, follow_redirects=True)
        state["http"] = r.status_code
        if r.status_code == 200:
            info = (r.json() or {}).get("user_info") or {}
            state.update({
                "auth": str(info.get("auth", "1")),
                "status": str(info.get("status", "")),
                "active": int(info.get("active_cons") or 0),
                "max": int(info.get("max_connections") or 0),
            })
    except Exception as e:
        state["erreur"] = str(e)[:120]
    with db.session() as conn:
        db.set_meta(conn, "fournisseur_etat", json.dumps(state))
    _alert(state)
    return state


def _alert(state: dict) -> None:
    level, title, _ = status()
    if level == "total":
        alerts.send("blocage_total", "Fournisseur bloqué ⛔", title, 6)
    elif level == "ok":
        alerts.clear("blocage_total")


def status() -> tuple[str, str, str]:
    """(niveau, titre, explication) ; niveau = ok | partiel | total | inconnu."""
    if not config.provider_ready():
        return "inconnu", "Fournisseur non configuré", ""
    st = json.loads(db.get_meta("fournisseur_etat", "{}") or "{}")
    if not st:
        return "inconnu", "État du fournisseur pas encore vérifié", ""
    if "erreur" in st:
        return "total", "Fournisseur injoignable", "Le serveur ne répond pas. Panne chez le fournisseur ou adresse modifiée."
    if st.get("http") in BLOCK_CODES:
        return "total", f"Accès bloqué par le fournisseur (HTTP {st['http']})", \
            "Le fournisseur refuse toutes les demandes. Souvent temporaire : attends 30 min à quelques heures sans insister."
    if st.get("http") != 200:
        return "total", f"Réponse anormale du fournisseur (HTTP {st.get('http')})", ""
    if st.get("auth") == "0":
        return "total", "Identifiants refusés par le fournisseur", "Vérifie tes codes dans l'onglet Comptes."
    if st.get("status") and st["status"].lower() != "active":
        return "total", f"Compte {st['status']}", "Ton abonnement n'est plus actif (expiré, suspendu ou banni)."

    with _lock:
        recent = [e for e in _events if time.time() - e[0] < PARTIAL_WINDOW]
    used = f"{st.get('active', 0)}/{st.get('max') or '?'} connexion(s) utilisée(s)"
    if recent:
        codes = sorted({str(e[2]) for e in recent})
        why = "limite de connexions atteinte" if "507" in codes or "458" in codes else "certains flux sont refusés"
        return "partiel", f"Blocage partiel : {why} (HTTP {', '.join(codes)})", \
            f"{used}. Ferme les autres lecteurs, puis attends une minute avant de relancer. Les tests de nuit se mettent en pause."
    if st.get("max") and st.get("active", 0) >= st["max"]:
        return "partiel", "Limite de connexions atteinte", \
            f"{used}. Une nouvelle lecture sera refusée tant qu'une autre est en cours."
    return "ok", "Fournisseur disponible", used


def connections() -> tuple[int, int]:
    st = json.loads(db.get_meta("fournisseur_etat", "{}") or "{}")
    return int(st.get("active") or 0), int(st.get("max") or 0)


def zap_check_allowed() -> bool:
    """Vérifier une version avant de l'envoyer ouvre une connexion : seulement s'il en reste une libre."""
    mode = str(config.ZAP_CHECK).lower()
    if mode in ("false", "0", "non"):
        return False
    if mode in ("true", "1", "oui"):
        return True
    _, max_cons = connections()
    return max_cons >= 2  # « auto » : jamais avec un abonnement à une seule connexion

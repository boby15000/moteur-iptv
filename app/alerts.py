"""Alertes envoyées sur le téléphone via ntfy (https://ntfy.sh)."""
import logging
import time
from urllib.parse import urlparse

import httpx

from . import config, db

log = logging.getLogger("moteur.alertes")


def send(key: str, title: str, message: str, every_hours: float = 24) -> None:
    """Envoie une alerte, au plus une fois toutes les `every_hours` heures pour la même clé."""
    if not config.NTFY_URL:
        return
    last = db.get_meta(f"alerte_{key}")
    if last and time.time() - float(last) < every_hours * 3600:
        return
    from .provider import redact
    title, message = redact(title), redact(message)  # jamais les codes du fournisseur dans une alerte
    u = urlparse(config.NTFY_URL)
    server, topic = f"{u.scheme}://{u.netloc}", u.path.strip("/")
    try:
        httpx.post(server, json={
            "topic": topic, "title": title, "message": message,
            "tags": ["tv"], "priority": 4,
        }, timeout=15).raise_for_status()
    except Exception as e:
        log.warning("Alerte non envoyée : %s", e)
        return
    with db.session() as conn:
        db.set_meta(conn, f"alerte_{key}", str(time.time()))
    log.info("Alerte envoyée : %s", title)


def clear(key: str) -> None:
    """Le problème est résolu : la prochaine panne sera signalée tout de suite."""
    with db.session() as conn:
        conn.execute("DELETE FROM meta WHERE key = ?", (f"alerte_{key}",))

"""Miroir de secours : le NAS exporte son catalogue, le VPS le copie régulièrement."""
import logging
import os
import sqlite3
import tarfile
import tempfile

import httpx

from . import alerts, cache, config, db, refdata, settings

log = logging.getLogger("moteur.miroir")

FIXED = {"moteur.db", "reglages.json", "ordre_chaines.txt", "radios.txt",
         "ref_chaines.json", "ref_radios.json", "epg.xml.gz"}

_failures = 0


def _data_dir() -> str:
    return os.path.dirname(config.DB_PATH)


def export() -> str:
    """Côté NAS : archive cohérente de la base + fichiers de réglages."""
    tmpdir = tempfile.mkdtemp()
    snap = os.path.join(tmpdir, "moteur.db")
    src = db.connect()
    dst = sqlite3.connect(snap)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
    finally:
        dst.close()
        src.close()

    archive = os.path.join(tmpdir, "export.tar.gz")
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(snap, arcname="moteur.db")
        for name in FIXED - {"moteur.db"}:
            p = os.path.join(_data_dir(), name)
            if os.path.exists(p):
                tar.add(p, arcname=name)
    os.unlink(snap)
    return archive


def pull() -> bool:
    """Côté VPS : télécharge l'export du NAS et le met en service."""
    global _failures
    url = f"{config.MASTER_URL}/admin/export"
    params = {"username": config.MOTEUR_USER, "password": config.MOTEUR_PASS}
    try:
        with tempfile.TemporaryDirectory(dir=_data_dir()) as tmp:
            archive = os.path.join(tmp, "export.tar.gz")
            with httpx.stream("GET", url, params=params, timeout=300) as r:
                r.raise_for_status()
                with open(archive, "wb") as f:
                    for chunk in r.iter_bytes():
                        f.write(chunk)

            with tarfile.open(archive, "r:gz") as tar:
                for m in tar.getmembers():
                    if m.isfile() and m.name in FIXED:
                        tar.extract(m, tmp, filter="data")

            for name in FIXED:
                p = os.path.join(tmp, name)
                if os.path.exists(p):
                    dest = config.DB_PATH if name == "moteur.db" else os.path.join(_data_dir(), name)
                    os.replace(p, dest)
            for suffix in ("-wal", "-shm"):
                stale = config.DB_PATH + suffix
                if os.path.exists(stale):
                    os.unlink(stale)
    except Exception as e:
        _failures += 1
        log.warning("Copie depuis le NAS impossible (%d) : %s", _failures, e)
        if _failures >= 3:
            alerts.send("nas", "NAS injoignable",
                        "Le miroir du VPS n'arrive plus à joindre le NAS : il sert la dernière copie.", 6)
        return False

    if _failures >= 3:
        alerts.clear("nas")
    _failures = 0
    db.init()
    settings.load()
    refdata.load()
    cache.rebuild()
    log.info("Copie du NAS mise en service")
    return True

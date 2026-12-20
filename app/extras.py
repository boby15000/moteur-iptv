"""Liste de souhaits, rapport hebdomadaire, sauvegardes et historique des versions."""
import datetime as dt
import io
import json
import logging
import os
import re
import sqlite3
import time
import zipfile

from . import alerts, cache, config, db, rules, settings

log = logging.getLogger("moteur.extras")


def _data_dir() -> str:
    return os.path.dirname(config.DB_PATH)


# ================================================================ liste de souhaits

def _key(title: str) -> str:
    """Clé de comparaison d'un titre : sans année, qualité, accents ni ponctuation."""
    t = re.sub(r"\(\s*(19|20)\d{2}\s*\).*$", "", title or "")
    t = re.sub(r"\s·\s.*$", "", t)
    return rules.norm(t)


def wishes() -> list[dict]:
    return settings.get("souhaits", [])


def add_wish(title: str, year: str, kind: str) -> None:
    lst = list(wishes())
    lst.append({"titre": title.strip(), "annee": year.strip(), "type": "series" if kind == "series" else "vod",
                "ajoute": int(time.time()), "trouve": None})
    settings.put("souhaits", lst)


def remove_wish(index: int) -> None:
    lst = list(wishes())
    if 0 <= index < len(lst):
        lst.pop(index)
        settings.put("souhaits", lst)


def check_wishes() -> int:
    """Cherche les souhaits dans le catalogue ; prévient par ntfy dès qu'un titre arrive."""
    lst = list(wishes())
    if not lst:
        return 0
    found = 0
    index: dict[str, dict[str, list[str]]] = {}
    for kind in ("vod", "series"):
        _, items = cache.structured(kind)
        idx: dict[str, list[str]] = {}
        for it in items:
            idx.setdefault(_key(str(it.get("name", ""))), []).append(str(it.get("name", "")))
        index[kind] = idx
    for w in lst:
        if w.get("trouve"):
            continue
        names = index[w["type"]].get(rules.norm(w["titre"]), [])
        if w.get("annee"):
            names = [n for n in names if w["annee"] in n] or []
        if names:
            w["trouve"] = {"nom": names[0], "date": int(time.time())}
            found += 1
            what = "La série" if w["type"] == "series" else "Le film"
            alerts.send(f"souhait_{rules.norm(w['titre'])}_{w.get('annee', '')}", "Souhait disponible 🎬",
                        f"{what} « {names[0]} » est maintenant dans ton catalogue.", 24 * 365)
    if found:
        settings.put("souhaits", lst)
    return found


# ================================================================ rapport hebdomadaire

def weekly_report(force: bool = False) -> str | None:
    """Le lundi à partir de 9 h : résumé de la semaine envoyé par ntfy (une fois par semaine)."""
    now = dt.datetime.now()
    if not force and (now.weekday() != 0 or now.hour < 9):
        return None
    week = now.strftime("%G-%V")
    if not force and db.get_meta("rapport_semaine") == week:
        return None

    since = int(time.time()) - 7 * 86400
    with db.session() as conn:
        first = conn.execute("SELECT MIN(first_seen) FROM streams").fetchone()[0] or 0
        new = {r["type"]: r["n"] for r in conn.execute(
            "SELECT type, COUNT(*) AS n FROM streams WHERE keep = 1 AND first_seen >= ? GROUP BY type", (since,))}
        dead = conn.execute(
            "SELECT COUNT(*) FROM streams WHERE status = 'dead' AND checked_at >= ?", (since,)).fetchone()[0]
    info = json.loads(db.get_meta("user_info", "{}") or "{}")
    exp = info.get("exp_date")

    lines = []
    if first >= since:
        lines.append("Première semaine : le catalogue complet vient d'être inventorié.")
    else:
        lines.append(f"Nouveautés : {new.get('vod', 0)} films, {new.get('series', 0)} séries, {new.get('live', 0)} chaînes.")
    lines.append(f"Flux en panne retirés : {dead}.")
    got = [w for w in wishes() if w.get("trouve") and w["trouve"]["date"] >= since]
    if got:
        lines.append("Souhaits arrivés : " + ", ".join(w["trouve"]["nom"] for w in got) + ".")
    if str(exp or "").isdigit():
        days = int((int(exp) - time.time()) / 86400)
        lines.append(f"Abonnement : encore {days} jours (jusqu'au {time.strftime('%d/%m/%Y', time.localtime(int(exp)))}).")
    msg = "\n".join(lines)

    if config.NTFY_URL:
        alerts.send(f"rapport_{week}" if not force else f"rapport_test_{time.time()}", "Ta semaine IPTV 📺", msg, 0)
    with db.session() as conn:
        db.set_meta(conn, "rapport_semaine", week)
    return msg


# ================================================================ sauvegardes

BACKUP_DIR = "sauvegardes"
KEEP_BACKUPS = 14
FILES = ("reglages.json", "ordre_chaines.txt", "radios.txt")
TABLES = ("tmdb", "mdblist")


def backup_dir() -> str:
    d = os.path.join(_data_dir(), BACKUP_DIR)
    os.makedirs(d, exist_ok=True)
    return d


def backups() -> list[dict]:
    d = backup_dir()
    out = []
    for name in sorted(os.listdir(d), reverse=True):
        if name.endswith(".zip"):
            p = os.path.join(d, name)
            out.append({"nom": name, "taille": os.path.getsize(p), "date": os.path.getmtime(p)})
    return out


def make_backup() -> str:
    """Réglages + fiches TMDB et notes (longues à refaire) dans un zip daté ; garde les 14 derniers."""
    name = time.strftime("moteur-sauvegarde-%Y%m%d-%H%M.zip")
    path = os.path.join(backup_dir(), name)
    with zipfile.ZipFile(path + ".tmp", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("version.txt", config.VERSION)
        for f in FILES:
            p = os.path.join(_data_dir(), f)
            if os.path.exists(p):
                z.write(p, f)
        with db.session() as conn:
            for t in TABLES:
                try:
                    rows = [dict(r) for r in conn.execute(f"SELECT * FROM {t}")]
                except sqlite3.OperationalError:
                    continue
                z.writestr(f"{t}.json", json.dumps(rows, ensure_ascii=False))
    os.replace(path + ".tmp", path)
    for old in backups()[KEEP_BACKUPS:]:
        os.unlink(os.path.join(backup_dir(), old["nom"]))
    log.info("Sauvegarde créée : %s", name)
    return name


def daily_backup() -> None:
    today = time.strftime("%Y%m%d")
    if not any(b["nom"].startswith(f"moteur-sauvegarde-{today}") for b in backups()):
        make_backup()


def restore(data: bytes) -> str:
    """Restaure une sauvegarde (zip) : réglages, ordre des chaînes, radios, fiches et notes."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        names = set(z.namelist())
    except zipfile.BadZipFile:
        raise ValueError("Ce fichier n'est pas une sauvegarde du moteur.")
    if not names & set(FILES):
        raise ValueError("Ce fichier n'est pas une sauvegarde du moteur.")
    make_backup()  # filet de sécurité : l'état actuel est sauvegardé avant d'être remplacé
    for f in FILES:
        if f in names:
            with open(os.path.join(_data_dir(), f), "wb") as out:
                out.write(z.read(f))
    with db.session() as conn:
        for t in TABLES:
            if f"{t}.json" not in names:
                continue
            rows = json.loads(z.read(f"{t}.json"))
            if rows:
                cols = list(rows[0].keys())
                conn.executemany(
                    f"INSERT OR REPLACE INTO {t} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                    [tuple(r.get(c) for c in cols) for r in rows],
                )
    settings.load()
    with db.session() as conn:
        for kind in ("live", "vod", "series"):
            db.recompute(conn, kind)
    return z.read("version.txt").decode() if "version.txt" in names else "?"


# ================================================================ historique des versions

def changelog(limit: int = 30) -> list[tuple[str, list[str]]]:
    """Modifications récentes (écrites à la construction de l'image) : [(date, [messages])]."""
    path = os.path.join(os.path.dirname(__file__), "changelog.txt")
    try:
        with open(path, encoding="utf-8") as f:
            lines = [l.rstrip("\n") for l in f if "|" in l][:limit]
    except OSError:
        return []
    out: list[tuple[str, list[str]]] = []
    for line in lines:
        day, _, msg = line.partition("|")
        if out and out[-1][0] == day:
            out[-1][1].append(msg)
        else:
            out.append((day, [msg]))
    return out


def new_version_seen() -> str | None:
    """Retourne l'ancienne version si une mise à jour vient d'être installée (affichée une fois)."""
    seen = db.get_meta("version_vue")
    if seen == config.VERSION:
        return None
    with db.session() as conn:
        db.set_meta(conn, "version_vue", config.VERSION)
    return seen or ""

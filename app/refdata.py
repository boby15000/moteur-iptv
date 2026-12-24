"""Référentiels externes, rafraîchis chaque semaine :
- chaînes françaises + logos (base ouverte iptv-org)
- radios françaises les plus écoutées + logos (Radio Browser)
"""
import json
import logging
import os
import time

import httpx

from . import config, rules

log = logging.getLogger("moteur.ref")

IPTV_ORG = "https://iptv-org.github.io/api"
RADIO_SERVERS = ["de1", "nl1", "at1", "fr1"]
REFRESH_DAYS = 7
RADIO_BASE = 9_000_000  # identifiants virtuels des radios

_channels: dict[str, dict] = {}   # norm(nom) -> {name, categories, logo}
_radios: list[dict] = []          # [{stream_id, name, url, logo}]


def _path(name: str) -> str:
    return os.path.join(os.path.dirname(config.DB_PATH), name)


def _fresh(path: str) -> bool:
    return os.path.exists(path) and time.time() - os.path.getmtime(path) < REFRESH_DAYS * 86400


# ---------------------------------------------------------------- chaînes

def _refresh_channels() -> None:
    path = _path("ref_chaines.json")
    if _fresh(path):
        return
    with httpx.Client(timeout=60, follow_redirects=True) as c:
        channels = c.get(f"{IPTV_ORG}/channels.json").json()
        logos = c.get(f"{IPTV_ORG}/logos.json").json()

    best_logo: dict[str, tuple] = {}
    for l in logos:
        if not l.get("url") or l.get("feed"):
            continue
        fmt = (l.get("format") or "").upper()
        score = (fmt != "SVG", bool(l.get("in_use", True)), l.get("width") or 0)
        cur = best_logo.get(l["channel"])
        if cur is None or score > cur[0]:
            best_logo[l["channel"]] = (score, l["url"])

    out = {}
    for ch in channels:
        if ch.get("country") != "FR" or ch.get("closed") or ch.get("is_nsfw"):
            continue
        entry = {
            "name": ch["name"],
            "categories": ch.get("categories") or [],
            "logo": best_logo.get(ch["id"], (None, None))[1],
        }
        for n in [ch["name"], *(ch.get("alt_names") or [])]:
            key = rules.norm(n)
            if key:
                out.setdefault(key, entry)

    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    log.info("Référentiel chaînes : %d noms", len(out))


# ---------------------------------------------------------------- radios

def _radio_api(client: httpx.Client, path: str, params: dict):
    for srv in RADIO_SERVERS:
        try:
            r = client.get(f"https://{srv}.api.radio-browser.info/json/{path}", params=params)
            r.raise_for_status()
            return r.json()
        except Exception:
            continue
    raise RuntimeError("Radio Browser injoignable")


# Article Wikipédia de chaque radio connue : son image principale est le logo officiel
WIKI_TITLES = {
    "france inter": "France Inter", "franceinfo": "Franceinfo (radio)", "france culture": "France Culture",
    "france musique": "France Musique", "fip": "FIP (radio)", "mouv": "Mouv'", "ici": "Ici (réseau de radios)",
    "rtl": "RTL (radio)", "rtl2": "RTL2", "fun radio": "Fun Radio", "europe 1": "Europe 1", "europe 2": "Europe 2",
    "rmc": "RMC (radio)", "bfm radio": "BFM Radio", "sud radio": "Sud Radio", "nrj": "NRJ (radio)",
    "nostalgie": "Nostalgie (radio)", "cherie fm": "Chérie FM", "rire et chansons": "Rire et Chansons",
    "skyrock": "Skyrock", "rfm": "RFM (radio)", "radio classique": "Radio Classique", "radio nova": "Radio Nova",
    "tsf jazz": "TSF Jazz", "jazz radio": "Jazz Radio", "oui fm": "Oüi FM", "radio fg": "Radio FG",
    "m radio": "M Radio", "latina": "Latina (radio)", "radio meuh": "Radio Meuh",
}
WIKI_API = "https://fr.wikipedia.org/w/api.php"


def _wiki_logos(client: httpx.Client, names: list[str]) -> dict[str, str]:
    """Logo (image principale de l'article Wikipédia, en PNG 300 px) pour chaque radio ; recherche si l'article est inconnu."""
    out: dict[str, str] = {}
    base = {"action": "query", "format": "json", "prop": "pageimages", "piprop": "thumbnail", "pithumbsize": "300"}
    by_norm = {rules.norm(k): v for k, v in WIKI_TITLES.items()}
    titles = {rules.norm(n): by_norm.get(rules.norm(n)) for n in names}
    known = [t for t in titles.values() if t]
    by_title: dict[str, str] = {}
    try:
        for i in range(0, len(known), 40):
            r = client.get(WIKI_API, params={**base, "redirects": "1", "titles": "|".join(known[i:i + 40])}).json()
            q = r.get("query", {})
            alias = {a["from"]: a["to"] for a in q.get("normalized", []) + q.get("redirects", [])}
            pages = {p.get("title"): (p.get("thumbnail") or {}).get("source") for p in q.get("pages", {}).values()}
            for t in known[i:i + 40]:
                dest = alias.get(alias.get(t, t), alias.get(t, t))
                if pages.get(dest):
                    by_title[t] = pages[dest]
    except Exception as e:
        log.warning("Logos Wikipédia indisponibles : %s", e)
        return out
    for n in names:
        key = rules.norm(n)
        logo = by_title.get(titles[key] or "")
        if not logo:  # radio ajoutée par toi : on cherche son article
            try:
                r = client.get(WIKI_API, params={**base, "generator": "search", "gsrlimit": "1",
                                                 "gsrsearch": f"{n} station de radio"}).json()
                pages = list(r.get("query", {}).get("pages", {}).values())
                logo = pages and (pages[0].get("thumbnail") or {}).get("source")
            except Exception:
                logo = None
        if logo:
            out[key] = logo
    return out


def _refresh_radios() -> None:
    path = _path("ref_radios2.json")
    if _fresh(path) and os.path.getmtime(path) >= os.path.getmtime(_path("radios.txt")):
        return
    # « Nom | adresse du logo » dans la liste : logo choisi à la main
    wanted, manual = [], {}
    for line in rules.radio_list():
        name, _, logo = line.partition("|")
        name = name.strip()
        wanted.append(name)
        if logo.strip().startswith("http"):
            manual[rules.norm(name)] = logo.strip()
    headers = {"User-Agent": "moteur-iptv/1.0 (https://github.com/boby15000/moteur-iptv)"}
    with httpx.Client(timeout=30, follow_redirects=True, headers=headers) as c:
        stations = _radio_api(c, "stations/search", {
            "countrycode": "FR", "order": "clickcount", "reverse": "true",
            "hidebroken": "true", "limit": "1000",
        })
        wiki = _wiki_logos(c, [n for n in wanted if rules.norm(n) not in manual])

    by_norm: dict[str, dict] = {}
    for s in stations:  # déjà triées par popularité : on garde la plus écoutée
        by_norm.setdefault(rules.norm(s.get("name", "")), s)

    out = []
    for i, name in enumerate(wanted):
        key = rules.norm(name)
        st = by_norm.get(key) or next(
            (s for k, s in by_norm.items() if k.startswith(key)), None
        )
        if not st or not st.get("url_resolved"):
            log.info("Radio introuvable : %s", name)
            continue
        out.append({
            "stream_id": RADIO_BASE + i + 1,
            "name": name,
            "url": st["url_resolved"],
            "logo": manual.get(key) or wiki.get(key) or st.get("favicon") or "",
        })

    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    log.info("Radios : %d sur %d trouvées", len(out), len(wanted))


# ---------------------------------------------------------------- accès

def refresh() -> None:
    """Met à jour les référentiels (sans bloquer si un site est indisponible)."""
    rules.radio_list()  # crée radios.txt si absent
    for fn in (_refresh_channels, _refresh_radios):
        try:
            fn()
        except Exception as e:
            log.warning("Référentiel non mis à jour (%s) : %s", fn.__name__, e)
    load()


def load() -> None:
    global _channels, _radios
    try:
        with open(_path("ref_chaines.json"), encoding="utf-8") as f:
            _channels = json.load(f)
    except (OSError, ValueError):
        _channels = {}
    try:
        with open(_path("ref_radios2.json"), encoding="utf-8") as f:
            _radios = json.load(f)
    except (OSError, ValueError):
        _radios = []


def channel(name: str) -> dict | None:
    key = rules.norm(name)
    if not key:
        return None
    return _channels.get(key)  # égalité stricte : « tf1seriesfilms » ne matche pas « tf1 »


def radios() -> list[dict]:
    return _radios


def radio_url(stream_id: int) -> str | None:
    for r in _radios:
        if r["stream_id"] == stream_id:
            return r["url"]
    return None

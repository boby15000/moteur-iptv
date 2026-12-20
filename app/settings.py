"""Réglages modifiables depuis la page web (data/reglages.json)."""
import json
import os
import threading

from . import config

DEFAULT_KIDS_GROUPS = ["Jeunesse", "Documentaires", "Radios"]

_lock = threading.Lock()
_data: dict = {}


def _path() -> str:
    return os.path.join(os.path.dirname(config.DB_PATH), "reglages.json")


def _apply() -> None:
    f = _data.get("fournisseur")
    if f and f.get("url"):
        config.PROVIDER_URL = f["url"].strip().rstrip("/")
        config.PROVIDER_USER = f.get("identifiant", "").strip()
        config.PROVIDER_PASS = f.get("mot_de_passe", "").strip()
    keys = _data.get("cles") or {}
    if keys.get("tmdb"):
        config.TMDB_API_KEY = keys["tmdb"].strip()
    if keys.get("mdblist"):
        config.MDBLIST_API_KEY = keys["mdblist"].strip()
    if keys.get("ntfy"):
        config.NTFY_URL = keys["ntfy"].strip()
    words = _data.get("mots_cles")
    if words is not None:
        config.KEEP_KEYWORDS[:] = [w.strip().lower() for w in words if w.strip()]


def load() -> None:
    global _data
    try:
        with open(_path(), encoding="utf-8") as f:
            _data = json.load(f)
    except (OSError, ValueError):
        _data = {}
    _apply()


def get(key: str, default=None):
    with _lock:
        return _data.get(key, default)


def put(key: str, value) -> None:
    with _lock:
        _data[key] = value
        tmp = _path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, _path())
        _apply()


def profiles() -> list[dict]:
    """Profils secondaires : [{nom, identifiant, mot_de_passe, age_max, groupes}]."""
    return get("profils", [])


def tmdb_override(kind: str, sid: str) -> int | None:
    return get("tmdb_force", {}).get(f"{kind}:{sid}")

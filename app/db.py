import sqlite3
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS categories (
    type        TEXT NOT NULL,          -- live | vod | series
    id          TEXT NOT NULL,          -- category_id du fournisseur
    name        TEXT NOT NULL,
    lang        TEXT NOT NULL,          -- fr | unsure | other
    keep        INTEGER NOT NULL,
    PRIMARY KEY (type, id)
);

CREATE TABLE IF NOT EXISTS streams (
    type        TEXT NOT NULL,          -- live | vod | series
    id          TEXT NOT NULL,          -- stream_id ou series_id
    name        TEXT NOT NULL,
    category_id TEXT,
    lang        TEXT NOT NULL,          -- fr | unsure | other
    keep        INTEGER NOT NULL,
    raw         TEXT NOT NULL,          -- JSON d'origine du fournisseur
    first_seen  INTEGER NOT NULL,
    PRIMARY KEY (type, id)
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    if config.MODE != "miroir":  # le miroir remplace sa base à chaque copie
        conn.execute("PRAGMA journal_mode=WAL")
    return conn


@contextmanager
def session():
    conn = connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# Colonnes ajoutées pour le test des flux
MIGRATIONS = {
    "status": "TEXT",                      # ok | dead | NULL (pas encore testé)
    "fail_count": "INTEGER NOT NULL DEFAULT 0",
    "probe_lang": "TEXT",                  # fr | other | unsure | NULL
    "checked_at": "INTEGER",
    "audio": "TEXT",                       # langues des pistes audio, dans l'ordre (JSON)
    "src": "INTEGER NOT NULL DEFAULT 0",   # abonnement d'origine (0 = principal)
}


def init() -> None:
    with session() as conn:
        conn.executescript(SCHEMA)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(streams)")}
        for col, decl in MIGRATIONS.items():
            if col not in cols:
                conn.execute(f"ALTER TABLE streams ADD COLUMN {col} {decl}")
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(categories)")}
        if "src" not in cols:
            conn.execute("ALTER TABLE categories ADD COLUMN src INTEGER NOT NULL DEFAULT 0")


def recompute(conn: sqlite3.Connection, kind: str) -> None:
    """Décide ce qui est gardé : flux non morts, en français (ou douteux si autorisé)."""
    # Chaînes thématiques (Marvel, Star Wars...) gardées quelle que soit la langue
    words = config.KEEP_KEYWORDS if kind == "live" else []
    forced = " OR ".join(["LOWER(name) LIKE ?"] * len(words)) or "0"
    # Choix manuels (onglet Recherche) : « masquer » et « garder quand même »
    from . import settings
    choix = settings.get("forces", {})
    hide = [k.split(":", 1)[1] for k in choix.get("masquer", []) if k.startswith(kind + ":")]
    keep = [k.split(":", 1)[1] for k in choix.get("garder", []) if k.startswith(kind + ":")]
    in_hide = f"id IN ({','.join('?' * len(hide))})" if hide else "0"
    in_keep = f"id IN ({','.join('?' * len(keep))})" if keep else "0"
    conn.execute(
        "UPDATE streams SET keep = CASE "
        f"  WHEN {in_hide} THEN 0 "
        "  WHEN status = 'dead' THEN 0 "
        f"  WHEN {in_keep} THEN 1 "
        f"  WHEN ({forced}) THEN 1 "
        "  WHEN COALESCE(probe_lang, lang) = 'fr' THEN 1 "
        "  WHEN COALESCE(probe_lang, lang) = 'unsure' AND ? THEN 1 "
        "  ELSE 0 END "
        "WHERE type = ?",
        (*hide, *keep, *[f"%{w}%" for w in words], 1 if config.KEEP_UNSURE else 0, kind),
    )
    # Une catégorie n'est gardée que si elle contient au moins un élément gardé
    conn.execute(
        "UPDATE categories SET keep = EXISTS ("
        "  SELECT 1 FROM streams s WHERE s.type = categories.type "
        "  AND s.category_id = categories.id AND s.keep = 1"
        ") WHERE type = ?",
        (kind,),
    )


def get_meta(key: str, default: str | None = None) -> str | None:
    with session() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )

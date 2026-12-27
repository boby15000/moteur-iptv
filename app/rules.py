"""Règles de rangement : nettoyage des noms, groupes, ordre des chaînes, radios."""
import os
import re
import unicodedata

from . import config

# ---------------------------------------------------------------- normalisation

PREFIX = re.compile(r"^\s*[\[\(|]?\s*[A-Z]{2,3}\s*[\]\)|:\-]+\s*", re.I)
QUALITY = re.compile(
    r"\b(FULL\s?HD|UHD|FHD|HD\+?|SD|4K|8K|2160[PI]|1080[PI]|720[PI]|576[PI]|480[PI]|HEVC|H\.?265|H\.?264|"
    r"50FPS|60FPS|HDR|RAW|BACKUP|BK|VIP|LQ|HQ|LOW)(?=\W|$)|[¹²³⁴⁸ᴴᴰᶠᵁᴷˢ]+",
    re.I,
)
QUALITY_RANK = {"8K": 0, "4K": 1, "UHD": 1, "FHD": 2, "HD": 3, "SD": 4}


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def norm(name: str) -> str:
    """Clé de comparaison : 'FR: Canal+ Sport HD' -> 'canalplussport'."""
    s = PREFIX.sub("", name or "")
    s = QUALITY.sub(" ", s)
    s = strip_accents(s).lower().replace("+", "plus").replace("&", "et")
    return re.sub(r"[^a-z0-9]", "", s)


def display_name(name: str) -> str:
    """Nom affiché : préfixe pays retiré, qualité conservée."""
    s = PREFIX.sub("", name or "").strip(" -|:")
    return re.sub(r"\s{2,}", " ", s) or name


def quality_label(name: str) -> str:
    """Qualité lue dans le nom d'une chaîne : « 4K », « FHD », « HD », « SD », ou « » si rien n'est indiqué."""
    n = name or ""
    found = set()
    for m in QUALITY.finditer(n):
        t = m.group(0).upper().replace(" ", "")
        if t in ("8K", "4K", "UHD", "2160P", "2160I") or "ᵁ" in t or "⁴" in t or "⁸" in t:
            found.add("4K")
        elif t in ("FHD", "FULLHD", "1080P", "1080I") or "ᶠ" in t:
            found.add("FHD")
        elif t in ("HD", "HD+", "720P", "720I") or "ᴴ" in t:
            found.add("HD")
        elif t in ("SD", "LQ", "LOW", "576P", "576I", "480P", "480I") or "ˢ" in t:
            found.add("SD")
    for q in ("4K", "FHD", "HD", "SD"):
        if q in found:
            return q
    return ""


LIVE_LABELS = {"4K": "4K", "FHD": "Full HD", "HD": "HD", "SD": "SD", "": "Standard"}
# Ordre des versions d'une chaîne selon la qualité préférée (la première est jouée par défaut).
# Full HD par défaut : la 4K demande beaucoup de débit et saccade souvent.
LIVE_ORDER = {
    "4K": ["4K", "FHD", "HD", "", "SD"],
    "FHD": ["FHD", "HD", "", "4K", "SD"],
    "HD": ["HD", "", "FHD", "SD", "4K"],
    "SD": ["SD", "HD", "", "FHD", "4K"],
}


def live_rank(label: str, pref: str = "FHD") -> int:
    order = LIVE_ORDER.get(pref, LIVE_ORDER["FHD"])
    return order.index(label) if label in order else len(order)


def quality(name: str) -> int:
    m = QUALITY.findall(name or "")
    ranks = [QUALITY_RANK.get(q.upper(), 5) for q in m if q]
    return min(ranks) if ranks else 5


# ---------------------------------------------------------------- groupes du direct

GROUPS = [
    ("1001", "TNT"),
    ("1002", "Info"),
    ("1003", "Sport"),
    ("1004", "Cinéma"),
    ("1005", "Séries"),
    ("1006", "Jeunesse"),
    ("1007", "Documentaires"),
    ("1008", "Musique"),
    ("1009", "Divertissement"),
    ("1010", "Sagas 24/7"),
    ("1011", "Autres"),
    ("1099", "Radios"),
]
GROUP_ID = {name: gid for gid, name in GROUPS}

# Catégories iptv-org -> nos groupes
REF_CATEGORIES = {
    "news": "Info", "business": "Info", "weather": "Info", "legislative": "Info",
    "sports": "Sport",
    "movies": "Cinéma", "classic": "Cinéma",
    "series": "Séries",
    "kids": "Jeunesse", "animation": "Jeunesse", "family": "Jeunesse",
    "documentary": "Documentaires", "education": "Documentaires", "science": "Documentaires",
    "travel": "Documentaires", "outdoor": "Documentaires", "auto": "Documentaires",
    "music": "Musique",
    "entertainment": "Divertissement", "comedy": "Divertissement", "lifestyle": "Divertissement",
    "cooking": "Divertissement", "culture": "Divertissement", "general": "Divertissement",
}

# Mots-clés de secours (nom de la chaîne ou de sa catégorie d'origine)
KEYWORDS = [
    ("Sport", r"sport|bein|eurosport|equipe|golf|foot|ligue ?1|dazn|rmc ?sport|automoto|infosport"),
    ("Info", r"info|news|bfm|cnews|lci|euronews|france ?24|franceinfo"),
    ("Cinéma", r"cine|cinema|film|movie|ocs|tcm|paramount|action|polar|frisson"),
    ("Séries", r"serie|series|13e ?rue|syfy|warner|novo19"),
    ("Jeunesse", r"kid|enfant|jeunesse|junior|gulli|disney|nickelodeon|nick|cartoon|boomerang|piwi|tiji|canal ?j|boing|tfou|mangas"),
    ("Documentaires", r"docu|discovery|national ?geo|nat ?geo|histoire|history|planete|ushuaia|science|animaux|animal|voyage|trek|rmc ?decouverte|toute ?l.?histoire"),
    ("Musique", r"music|musique|mtv|mcm|trace|clubbing|melody|mezzo|nrj ?hits|m6 ?music|rfm ?tv|virgin"),
]


def is_saga(name: str) -> bool:
    n = strip_accents(name or "").lower()
    return any(k and k in n for k in config.KEEP_KEYWORDS)


def group_for(name: str, ref: dict | None, category_name: str, tnt_rank: int | None) -> str:
    if is_saga(name):
        return "Sagas 24/7"
    if tnt_rank is not None:
        return "TNT"
    if ref:
        for c in ref.get("categories") or []:
            if c in REF_CATEGORIES:
                return REF_CATEGORIES[c]
    text = strip_accents(f"{name} {category_name}").lower()
    for group, pattern in KEYWORDS:
        if re.search(pattern, text):
            return group
    return "Autres"


def is_radio_category(category_name: str) -> bool:
    return bool(re.search(r"radio", category_name or "", re.I))


def is_replay_category(category_name: str) -> bool:
    return bool(re.search(r"replay|rattrapage", category_name or "", re.I))


# ---------------------------------------------------------------- ordre des chaînes (modifiable)

DEFAULT_ORDER = """# Ordre d'affichage des chaînes (une par ligne, nom simple).
# Les chaînes listées ici vont dans le groupe TNT, dans cet ordre.
TF1
France 2
France 3
Canal+
France 5
M6
Arte
LCP
W9
TMC
TFX
France 4
BFM TV
CNews
Gulli
TF1 Séries Films
L'Équipe
6ter
RMC Story
RMC Découverte
Chérie 25
LCI
franceinfo
T18
Novo19
"""

DEFAULT_RADIOS = """# Radios à garder (une par ligne, dans l'ordre d'affichage).
France Inter
franceinfo
France Culture
France Musique
FIP
Mouv'
ICI
RTL
RTL2
Fun Radio
Europe 1
Europe 2
RMC
BFM Radio
Sud Radio
NRJ
Nostalgie
Chérie FM
Rire et Chansons
Skyrock
RFM
Radio Classique
Radio Nova
TSF Jazz
Jazz Radio
OUI FM
Radio FG
M Radio
Latina
Radio Meuh
"""


def _load_list(filename: str, default: str) -> list[str]:
    path = os.path.join(os.path.dirname(config.DB_PATH), filename)
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(default)
    with open(path, encoding="utf-8") as f:
        return [l.strip() for l in f if l.strip() and not l.startswith("#")]


def channel_order() -> dict[str, int]:
    return {norm(n): i for i, n in enumerate(_load_list("ordre_chaines.txt", DEFAULT_ORDER))}


def radio_list() -> list[str]:
    return _load_list("radios.txt", DEFAULT_RADIOS)


# ---------------------------------------------------------------- replays

DATE_PATTERNS = [
    (re.compile(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})"), ("y", "m", "d")),
    (re.compile(r"(\d{1,2})[-./](\d{1,2})[-./](\d{4})"), ("d", "m", "y")),
    (re.compile(r"(\d{1,2})[-./](\d{1,2})[-./](\d{2})\b"), ("d", "m", "y2")),
]


def replay_date(text: str) -> str | None:
    """Retourne 'AAAA-MM-JJ' si une date est trouvée dans le titre."""
    for rx, order in DATE_PATTERNS:
        m = rx.search(text or "")
        if not m:
            continue
        parts = dict(zip(order, m.groups()))
        y = int(parts.get("y") or 2000 + int(parts["y2"]))
        mth, d = int(parts["m"]), int(parts["d"])
        if 1 <= mth <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mth:02d}-{d:02d}"
    return None

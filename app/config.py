import os


# Numéro de version, écrit automatiquement à chaque publication (GitHub Actions)
VERSION = os.environ.get("APP_VERSION", "dev")


def _env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None or value == "":
        raise RuntimeError(f"Variable d'environnement manquante : {name}")
    return value


# Fournisseur IPTV (source)
# (facultatif : se saisit aussi dans l'onglet « Fournisseur » de l'interface, qui a priorité)
PROVIDER_URL = os.environ.get("PROVIDER_URL", "").strip().rstrip("/")  # ex : http://serveur.exemple:8080
PROVIDER_USER = os.environ.get("PROVIDER_USER", "").strip()
PROVIDER_PASS = os.environ.get("PROVIDER_PASS", "").strip()


def provider_ready() -> bool:
    return bool(PROVIDER_URL and PROVIDER_USER and PROVIDER_PASS)

# Identifiants que tes applis utiliseront pour se connecter au moteur
MOTEUR_USER = _env("MOTEUR_USER")
MOTEUR_PASS = _env("MOTEUR_PASS")

# Adresse publique du moteur (tunnel Cloudflare)
PUBLIC_URL = _env("PUBLIC_URL", "https://moteur-iptv.serveur-nas.stream").rstrip("/")

# Synchro quotidienne (heure locale, 0-23)
SYNC_HOUR = int(_env("SYNC_HOUR", "3"))

# Garder les contenus dont la langue n'est pas sûre (seront vérifiés plus tard)
KEEP_UNSURE = _env("KEEP_UNSURE", "true").lower() == "true"

DB_PATH = _env("DB_PATH", "/data/moteur.db")

# Tests de nuit (ouvrent chaque vidéo chez le fournisseur) : coupés par défaut, ils peuvent faire bloquer le compte.
# À la place, la langue vient des noms et des fiches ouvertes, et les applis signalent les vidéos en panne.
TESTS_NUIT = _env("TESTS_NUIT", "false").lower() == "true"

# Test des flux
TEST_CONNECTIONS = int(_env("TEST_CONNECTIONS", "1"))   # connexions simultanées pour les tests
TEST_PAUSE = float(_env("TEST_PAUSE", "10"))            # pause (s) entre deux tests
MAX_TESTS_NIGHT = int(_env("MAX_TESTS_NIGHT", "400"))   # tests au maximum par nuit (ménage le fournisseur)
CHECK_START = int(_env("CHECK_START", "1"))             # début de la plage de test (heure)
CHECK_END = int(_env("CHECK_END", "7"))                 # fin de la plage de test (heure)
RECHECK_DAYS = int(_env("RECHECK_DAYS", "30"))          # retester un flux après N jours
WHISPER_MODEL = _env("WHISPER_MODEL", "tiny")           # tiny | base | small

# TMDB (clé API v3 ou jeton de lecture v4) — https://www.themoviedb.org/settings/api
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "").strip()

# MDBList (notes IMDb, Rotten Tomatoes, Letterboxd...) — https://mdblist.com/preferences/
MDBLIST_API_KEY = os.environ.get("MDBLIST_API_KEY", "").strip()

# Chaînes à garder quelle que soit leur langue (mots-clés, séparés par des virgules)
KEEP_KEYWORDS = [
    k.strip().lower()
    for k in _env("KEEP_KEYWORDS", "marvel,star wars,starwars,harry potter,pixar,seigneur des anneaux,lord of the rings,jurassic").split(",")
    if k.strip()
]

# Bascule automatique : vérifier qu'une version répond avant d'y envoyer l'appli
# auto = seulement si l'abonnement autorise au moins 2 connexions (sinon la vérification fait refuser la lecture)
ZAP_CHECK = _env("ZAP_CHECK", "auto").lower()

# Guide TV : nombre de jours gardés
EPG_DAYS = int(_env("EPG_DAYS", "3"))

# Alertes sur le téléphone (appli ntfy) — ex : https://ntfy.sh/moteur-iptv-xxxx
NTFY_URL = os.environ.get("NTFY_URL", "").strip()

# Mode : « principal » (NAS) ou « miroir » (VPS de secours)
MODE = _env("MODE", "principal").lower()
MASTER_URL = os.environ.get("MASTER_URL", "").strip().rstrip("/")  # adresse locale/directe du NAS
MIRROR_MINUTES = int(_env("MIRROR_MINUTES", "60"))

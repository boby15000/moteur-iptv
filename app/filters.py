"""Détection de la langue à partir des noms (catégorie + titre).

Retourne :
  "fr"     -> marqueur français trouvé
  "other"  -> VOSTFR ou marqueur d'un autre pays
  "unsure" -> aucun indice (sera vérifié plus tard : pistes audio / Whisper)
"""
import re

# Marqueurs français (FR, VF, MULTI...)
FR = re.compile(
    r"(?<![A-Z0-9])(FR|FRA|FRANCE|FRENCH|TRUEFRENCH|VF|VFF|VFQ|VFI|MULTI)(?![A-Z0-9])",
    re.I,
)

# Sous-titré = pas en français
VOST = re.compile(r"VOST|SUBFRENCH|\bSUB\b", re.I)

# Préfixe pays en début de nom : "EN: ", "UK | ", "[DE] ", "AR - "
PREFIX = re.compile(r"^\s*[\[\(|]?\s*([A-Z]{2,3})\s*[\]\)|:\-]", re.I)

FR_CODES = {"FR", "FRA", "VF", "VFF", "VFQ"}


def detect(category_name: str, title: str = "") -> str:
    for text in (category_name, title):
        if text and VOST.search(text):
            return "other"

    for text in (category_name, title):
        if not text:
            continue
        m = PREFIX.match(text)
        if m:
            return "fr" if m.group(1).upper() in FR_CODES else "other"
        if FR.search(text):
            return "fr"

    return "unsure"

"""Guide TV allégé : ne garde que les chaînes conservées et quelques jours de programmes.

Le guide du fournisseur est lu en flux (sans tout charger en mémoire),
filtré, puis compressé dans data/epg.xml.gz.
"""
import datetime as dt
import gzip
import logging
import os
import tempfile
import xml.etree.ElementTree as ET

import httpx

from . import cache, config

log = logging.getLogger("moteur.epg")


def path() -> str:
    return os.path.join(os.path.dirname(config.DB_PATH), "epg.xml.gz")


def _when(value: str) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(value.strip(), "%Y%m%d%H%M%S %z")
    except (ValueError, AttributeError):
        try:
            return dt.datetime.strptime(value.strip()[:14], "%Y%m%d%H%M%S").replace(tzinfo=dt.timezone.utc)
        except (ValueError, AttributeError):
            return None


def build() -> dict:
    if not config.provider_ready():
        return {"status": "fournisseur non configuré"}
    _, live = cache.structured("live")
    wanted = {str(it.get("epg_channel_id")) for it in live if it.get("epg_channel_id")}
    logos = {str(it["epg_channel_id"]): it.get("stream_icon") for it in live if it.get("epg_channel_id")}
    # Chaînes avec replay : on garde aussi les émissions passées (jusqu'à 14 jours), pour chercher dans le replay
    archive = {}
    for it in live:
        if it.get("epg_channel_id") and str(it.get("tv_archive") or "0") == "1":
            try:
                days = min(int(it.get("tv_archive_duration") or 1), 14)
            except (TypeError, ValueError):
                days = 1
            cid = str(it["epg_channel_id"])
            archive[cid] = max(archive.get(cid, 0), days)
    if not wanted:
        return {"status": "aucune chaîne avec guide"}

    url = f"{config.PROVIDER_URL}/xmltv.php"
    params = {"username": config.PROVIDER_USER, "password": config.PROVIDER_PASS}
    now = dt.datetime.now(dt.timezone.utc)
    start_min = now - dt.timedelta(hours=12)
    start_max = now + dt.timedelta(days=config.EPG_DAYS)
    past_min = {cid: now - dt.timedelta(days=d) for cid, d in archive.items()}

    workdir = os.path.dirname(path())
    with tempfile.NamedTemporaryFile(dir=workdir, suffix=".xml", delete=False) as src:
        with httpx.stream("GET", url, params=params, timeout=600, follow_redirects=True) as r:
            r.raise_for_status()
            for chunk in r.iter_bytes():
                src.write(chunk)
        src_path = src.name

    channels = programmes = 0
    tmp_out = path() + ".tmp"
    try:
        with open(src_path, "rb") as f:
            gz = f.read(2) == b"\x1f\x8b"
        opener = gzip.open if gz else open
        with opener(src_path, "rb") as f, gzip.open(tmp_out, "wt", encoding="utf-8") as out:
            out.write('<?xml version="1.0" encoding="UTF-8"?>\n<tv generator-info-name="moteur-iptv">\n')
            root = None
            for event, el in ET.iterparse(f, events=("start", "end")):
                if event == "start":
                    if root is None:
                        root = el
                    continue
                if el.tag == "channel":
                    cid = el.get("id", "")
                    if cid in wanted:
                        logo = logos.get(cid)
                        if logo:
                            for icon in el.findall("icon"):
                                el.remove(icon)
                            ET.SubElement(el, "icon", src=logo)
                        out.write(ET.tostring(el, encoding="unicode"))
                        channels += 1
                    root.clear()
                elif el.tag == "programme":
                    cid = el.get("channel", "")
                    if cid in wanted:
                        start, stop = _when(el.get("start", "")), _when(el.get("stop", ""))
                        if start and stop and start <= start_max and stop >= start_min:
                            out.write(ET.tostring(el, encoding="unicode"))
                            programmes += 1
                        elif start and stop and cid in past_min and stop >= past_min[cid] and stop <= now:
                            # émission passée d'une chaîne avec replay : titre et horaires seulement (guide léger)
                            light = ET.Element("programme", {k: v for k, v in el.attrib.items()})
                            for t in el.findall("title")[:1]:
                                ET.SubElement(light, "title", t.attrib).text = t.text
                            out.write(ET.tostring(light, encoding="unicode"))
                            programmes += 1
                    root.clear()
            out.write("</tv>\n")
        os.replace(tmp_out, path())
    finally:
        os.unlink(src_path)
        if os.path.exists(tmp_out):
            os.unlink(tmp_out)

    size = os.path.getsize(path()) // 1024
    log.info("Guide TV : %d chaînes, %d programmes, %d Ko", channels, programmes, size)
    return {"chaines": channels, "programmes": programmes, "taille_ko": size}


def available() -> bool:
    return os.path.exists(path())

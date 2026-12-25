"""Guide TV allégé : ne garde que les chaînes conservées et quelques jours de programmes.

Le guide du fournisseur est lu en flux (sans tout charger en mémoire),
filtré, puis compressé dans data/epg.xml.gz.
"""
import base64
import datetime as dt
import gzip
import logging
import os
import tempfile
import xml.etree.ElementTree as ET

import httpx

from . import cache, config, health, provider, sources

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
    archive, arch_ids = {}, {}
    for it in live:
        if it.get("epg_channel_id") and str(it.get("tv_archive") or "0") == "1":
            try:
                days = min(int(it.get("tv_archive_duration") or 1), 14)
            except (TypeError, ValueError):
                days = 1
            cid = str(it["epg_channel_id"])
            archive[cid] = max(archive.get(cid, 0), days)
            arch_ids.setdefault(cid, str(it.get("stream_id")))
    if not wanted:
        return {"status": "aucune chaîne avec guide"}

    now = dt.datetime.now(dt.timezone.utc)
    start_min = now - dt.timedelta(hours=12)
    start_max = now + dt.timedelta(days=config.EPG_DAYS)
    past_min = {cid: now - dt.timedelta(days=d) for cid, d in archive.items()}

    # Guide de chaque abonnement (le principal d'abord) ; une chaîne prend le guide du premier qui l'a
    workdir = os.path.dirname(path())
    files = []
    for source in provider.sources():
        try:
            with tempfile.NamedTemporaryFile(dir=workdir, suffix=".xml", delete=False) as tmp:
                files.append(tmp.name)
                with httpx.stream("GET", f"{source['url']}/xmltv.php",
                                  params={"username": source["user"], "password": source["pwd"]},
                                  timeout=600, follow_redirects=True) as r:
                    r.raise_for_status()
                    for chunk in r.iter_bytes():
                        tmp.write(chunk)
        except Exception as e:
            files.pop()
            os.unlink(tmp.name)
            if not source["n"]:
                raise
            log.warning("Guide TV de « %s » indisponible : %s", source["nom"], provider.redact(e))

    channels = programmes = 0
    past_seen: dict[str, int] = {}
    written: set[str] = set()     # chaînes déjà écrites
    done: set[str] = set()        # chaînes dont un guide précédent avait les programmes
    tmp_out = path() + ".tmp"
    try:
        with gzip.open(tmp_out, "wt", encoding="utf-8") as out:
            out.write('<?xml version="1.0" encoding="UTF-8"?>\n<tv generator-info-name="moteur-iptv">\n')
            for src_path in files:
                here: set[str] = set()
                with open(src_path, "rb") as f:
                    gz = f.read(2) == b"\x1f\x8b"
                opener = gzip.open if gz else open
                with opener(src_path, "rb") as f:
                    root = None
                    for event, el in ET.iterparse(f, events=("start", "end")):
                        if event == "start":
                            if root is None:
                                root = el
                            continue
                        if el.tag == "channel":
                            cid = el.get("id", "")
                            if cid in wanted and cid not in written:
                                logo = logos.get(cid)
                                if logo:
                                    for icon in el.findall("icon"):
                                        el.remove(icon)
                                    ET.SubElement(el, "icon", src=logo)
                                out.write(ET.tostring(el, encoding="unicode"))
                                written.add(cid)
                                channels += 1
                            root.clear()
                        elif el.tag == "programme":
                            cid = el.get("channel", "")
                            if cid in wanted and cid not in done:
                                here.add(cid)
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
                                    past_seen[cid] = past_seen.get(cid, 0) + 1
                            root.clear()
                done |= here
            programmes += _replay_tables(out, arch_ids, past_seen, past_min, now)
            out.write("</tv>\n")
        os.replace(tmp_out, path())
    finally:
        for src_path in files:
            os.unlink(src_path)
        if os.path.exists(tmp_out):
            os.unlink(tmp_out)

    size = os.path.getsize(path()) // 1024
    log.info("Guide TV : %d chaînes, %d programmes, %d Ko", channels, programmes, size)
    return {"chaines": channels, "programmes": programmes, "taille_ko": size}


def _b64(text) -> str:
    s = str(text or "")
    try:
        d = base64.b64decode(s, validate=True).decode("utf-8")
        return d if d.strip() else s
    except Exception:
        return s


def _replay_tables(out, arch_ids: dict, past_seen: dict, past_min: dict, now: dt.datetime) -> int:
    """Guide du fournisseur sans émissions passées pour une chaîne avec replay : on demande sa liste de replay
    (une demande par chaîne, une fois par nuit), pour que la recherche dans le replay la trouve."""
    added = asked = 0
    fmt = "%Y%m%d%H%M%S +0000"
    refused: set[int] = set()  # abonnements qui ont refusé : on ne leur demande plus rien cette nuit
    for cid, sid in arch_ids.items():
        if past_seen.get(cid, 0) >= 5 or asked >= 80:
            continue
        n, raw = provider.split(cache.archive_id(sid))
        if n in refused or sources.blocked(n):
            continue
        asked += 1
        try:
            r = provider.get("get_simple_data_table", timeout=60, retries=False, src=n, stream_id=raw)
        except provider.ProviderError as e:
            if e.status in health.BLOCK_CODES:
                log.warning("Replay : fournisseur qui refuse, arrêt pour lui (%s)", e)
                refused.add(n)
            continue
        for ev in (r or {}).get("epg_listings") or []:
            try:
                start, stop = int(ev["start_timestamp"]), int(ev["stop_timestamp"])
            except (KeyError, TypeError, ValueError):
                continue
            if str(ev.get("has_archive", "1")) != "1" or stop > now.timestamp() or stop < past_min[cid].timestamp():
                continue
            el = ET.Element("programme", {
                "start": dt.datetime.fromtimestamp(start, dt.timezone.utc).strftime(fmt),
                "stop": dt.datetime.fromtimestamp(stop, dt.timezone.utc).strftime(fmt), "channel": cid})
            ET.SubElement(el, "title").text = _b64(ev.get("title")) or "Programme"
            out.write(ET.tostring(el, encoding="unicode"))
            added += 1
    if asked:
        log.info("Replay : %d émissions passées ajoutées (%d chaînes demandées)", added, asked)
    return added


def available() -> bool:
    return os.path.exists(path())

"""Page de réglages web : /reglages (identifiants principaux demandés par le navigateur)."""
import asyncio
import html
import json
import logging
import os
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from . import cache, checker, config, db, epg, refdata, settings, sync, tmdb

log = logging.getLogger("moteur.reglages")
router = APIRouter()
security = HTTPBasic()

AGES = [("", "Adulte (tout)"), ("16", "16 ans"), ("12", "12 ans"), ("10", "10 ans")]


def _admin(cred: HTTPBasicCredentials = Depends(security)) -> None:
    ok = secrets.compare_digest(cred.username, config.MOTEUR_USER) and \
        secrets.compare_digest(cred.password, config.MOTEUR_PASS)
    if not ok:
        raise HTTPException(401, "Accès refusé", headers={"WWW-Authenticate": "Basic"})


def _writable() -> None:
    if config.MODE == "miroir":
        raise HTTPException(403, "Miroir en lecture seule : modifie les réglages sur le NAS.")


def _back(msg: str) -> RedirectResponse:
    from urllib.parse import quote
    return RedirectResponse(f"/reglages?msg={quote(msg)}#haut", status_code=303)


def _data_file(name: str) -> str:
    return os.path.join(os.path.dirname(config.DB_PATH), name)


def _read(name: str) -> str:
    try:
        with open(_data_file(name), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _write(name: str, text: str) -> None:
    with open(_data_file(name), "w", encoding="utf-8") as f:
        f.write(text.replace("\r\n", "\n").strip() + "\n")


async def _background(fn, *args):
    async def run():
        try:
            await asyncio.to_thread(fn, *args)
        except Exception:
            log.exception("Tâche en échec : %s", fn.__name__)
    asyncio.create_task(run())


# ---------------------------------------------------------------- page

CSS = """
body{font-family:system-ui,sans-serif;margin:0;background:#f4f5f7;color:#1d1f23}
main{max-width:760px;margin:auto;padding:12px}
h1{font-size:1.3rem}h2{font-size:1.05rem;margin:0 0 8px}
section{background:#fff;border-radius:10px;padding:14px;margin:12px 0;box-shadow:0 1px 3px #0001}
textarea{width:100%;min-height:180px;font:14px monospace;box-sizing:border-box}
input,select,button{font-size:15px;padding:6px;margin:2px 0}
button{background:#2457d6;color:#fff;border:0;border-radius:6px;padding:8px 12px}
button.alt{background:#666}
.msg{background:#e6f4ea;padding:10px;border-radius:8px}
.warn{background:#fdecea;padding:10px;border-radius:8px}
table{width:100%;border-collapse:collapse;font-size:14px}td,th{padding:4px;border-bottom:1px solid #eee;text-align:left}
.row{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
small{color:#666}
"""


def _status_html() -> str:
    last = db.get_meta("last_sync")
    stats = json.loads(db.get_meta("last_stats", "{}") or "{}")
    info = json.loads(db.get_meta("user_info", "{}") or "{}")
    exp = info.get("exp_date")
    t = checker.stats()
    rows = [
        ("Dernière synchro", time.strftime("%d/%m/%Y %H:%M", time.localtime(int(last))) if last else "jamais"),
        ("Abonnement jusqu'au", time.strftime("%d/%m/%Y", time.localtime(int(exp))) if str(exp or "").isdigit() else "?"),
        ("Chaînes gardées", stats.get("live", {}).get("gardés", "?")),
        ("Films gardés", stats.get("vod", {}).get("gardés", "?")),
        ("Séries gardées", stats.get("series", {}).get("gardés", "?")),
        ("Flux testés / restants", f"{t['testes']} / {t['restants']}"),
        ("Flux morts", t["morts"]),
        ("Fiches TMDB", tmdb.stats().get("trouves", 0) if tmdb.enabled() else "clé absente"),
        ("Radios", len(refdata.radios())),
        ("Guide TV allégé", "oui" if epg.available() else "pas encore"),
    ]
    return "<table>" + "".join(f"<tr><td>{k}</td><td><b>{html.escape(str(v))}</b></td></tr>" for k, v in rows) + "</table>"


def _profiles_html() -> str:
    rows = []
    for i, p in enumerate(settings.profiles() + [{}]):
        opts = "".join(
            f'<option value="{v}"{" selected" if str(p.get("age_max") or "") == v else ""}>{label}</option>'
            for v, label in AGES
        )
        new = not p
        rows.append(f"""
        <div class="row" style="border-bottom:1px solid #eee;padding:6px 0">
          <input name="nom" placeholder="{'Nouveau profil' if new else 'Nom'}" value="{html.escape(p.get('nom', ''))}" size="10">
          <input name="identifiant" placeholder="identifiant" value="{html.escape(p.get('identifiant', ''))}" size="10">
          <input name="mot_de_passe" placeholder="mot de passe" value="{html.escape(p.get('mot_de_passe', ''))}" size="10">
          <select name="age_max">{opts}</select>
          {'' if new else f'<label><input type="checkbox" name="supprimer" value="{i}"> supprimer</label>'}
        </div>""")
    return "".join(rows)


def _dead_html() -> str:
    with db.session() as conn:
        rows = conn.execute(
            "SELECT type, id, name, checked_at FROM streams WHERE status = 'dead' "
            "ORDER BY checked_at DESC LIMIT 50"
        ).fetchall()
    if not rows:
        return "<p><small>Aucun flux mort.</small></p>"
    out = ["<table><tr><th>Nom</th><th>Type</th><th></th></tr>"]
    for r in rows:
        out.append(
            f"<tr><td>{html.escape(r['name'])}</td><td>{r['type']}</td><td>"
            f"<form method=post action=/reglages/reactiver style=margin:0>"
            f"<input type=hidden name=type value={r['type']}><input type=hidden name=id value={html.escape(r['id'])}>"
            f"<button class=alt>Retester</button></form></td></tr>"
        )
    out.append("</table>")
    return "".join(out)


def _search_html(q: str) -> str:
    if not q:
        return ""
    with db.session() as conn:
        rows = conn.execute(
            "SELECT s.type, s.id, s.name, t.data FROM streams s "
            "LEFT JOIN tmdb t ON t.type = s.type AND t.id = s.id "
            "WHERE s.type IN ('vod', 'series') AND s.keep = 1 AND s.name LIKE ? LIMIT 20",
            (f"%{q}%",),
        ).fetchall()
    if not rows:
        return "<p><small>Aucun résultat.</small></p>"
    out = ["<table><tr><th>Nom fournisseur</th><th>Fiche actuelle</th><th>N° TMDB</th></tr>"]
    for r in rows:
        cur = json.loads(r["data"]) if r["data"] else None
        cur_txt = f"{cur['title']} ({cur['year']}) #{cur['tmdb_id']}" if cur else "aucune"
        out.append(
            f"<tr><td>{html.escape(r['name'])}<br><small>{r['type']}</small></td>"
            f"<td>{html.escape(cur_txt)}</td><td>"
            f"<form method=post action=/reglages/tmdb class=row style=margin:0>"
            f"<input type=hidden name=type value={r['type']}><input type=hidden name=id value={html.escape(r['id'])}>"
            f"<input name=tmdb_id size=7 inputmode=numeric placeholder=12345><button>OK</button></form></td></tr>"
        )
    out.append("</table><p><small>Le numéro TMDB se trouve dans l'adresse de la fiche sur themoviedb.org "
               "(ex. themoviedb.org/movie/<b>27205</b>).</small></p>")
    return "".join(out)


@router.get("/reglages", response_class=HTMLResponse, dependencies=[Depends(_admin)])
async def page(msg: str = "", q: str = ""):
    mirror = config.MODE == "miroir"
    disabled = " disabled" if mirror else ""
    banner = (
        '<p class="warn">Ceci est le <b>miroir de secours</b> (lecture seule). '
        'Les réglages se modifient sur le NAS.</p>' if mirror else ""
    )
    note = f'<p class="msg">{html.escape(msg)}</p>' if msg else ""
    words = "\n".join(config.KEEP_KEYWORDS)
    body = f"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>moteur-iptv</title>
<style>{CSS}</style></head><body><main id="haut">
<h1>moteur-iptv · réglages</h1>{banner}{note}

<section><h2>État</h2>{_status_html()}</section>

<section><h2>Actions</h2><form method=post action=/reglages/action class=row><fieldset{disabled} style="border:0;padding:0">
<button name=action value=sync>Synchroniser</button>
<button name=action value=check>Tester 20 flux</button>
<button name=action value=tmdb>TMDB (50)</button>
<button name=action value=epg>Refaire le guide TV</button>
</fieldset></form><p><small>Les actions tournent en arrière-plan : recharge la page dans quelques minutes.</small></p></section>

<section><h2>Profils</h2><p><small>Le profil principal utilise les identifiants du fichier .env.
Les profils enfants ne voient que : {", ".join(settings.DEFAULT_KIDS_GROUPS)}, et les films/séries de leur âge.</small></p>
<form method=post action=/reglages/profils><fieldset{disabled} style="border:0;padding:0">{_profiles_html()}
<button>Enregistrer</button></fieldset></form></section>

<section><h2>Ordre des chaînes (TNT)</h2><form method=post action=/reglages/ordre><fieldset{disabled} style="border:0;padding:0">
<textarea name=texte>{html.escape(_read("ordre_chaines.txt"))}</textarea><button>Enregistrer</button></fieldset></form></section>

<section><h2>Radios</h2><form method=post action=/reglages/radios><fieldset{disabled} style="border:0;padding:0">
<textarea name=texte>{html.escape(_read("radios.txt"))}</textarea><button>Enregistrer</button></fieldset></form></section>

<section><h2>Chaînes à garder (mots-clés)</h2><p><small>Gardées quelle que soit la langue, rangées dans « Sagas 24/7 ». Un mot-clé par ligne.</small></p>
<form method=post action=/reglages/mots><fieldset{disabled} style="border:0;padding:0">
<textarea name=texte style="min-height:120px">{html.escape(words)}</textarea><button>Enregistrer</button></fieldset></form></section>

<section><h2>Corriger une fiche TMDB</h2>
<form method=get action=/reglages class=row><input name=q value="{html.escape(q)}" placeholder="Titre du film ou de la série"><button>Chercher</button></form>
{_search_html(q)}</section>

<section><h2>Flux morts (50 derniers)</h2>{_dead_html()}</section>
</main></body></html>"""
    return HTMLResponse(body)


# ---------------------------------------------------------------- actions

@router.post("/reglages/action", dependencies=[Depends(_admin), Depends(_writable)])
async def action(request: Request):
    what = (await request.form()).get("action")
    jobs = {
        "sync": (sync.run, "Synchronisation lancée."),
        "check": (lambda: checker.run(20), "Test de 20 flux lancé."),
        "tmdb": (lambda: tmdb.run(50), "Recherche TMDB lancée (50 titres)."),
        "epg": (epg.build, "Guide TV en cours de reconstruction."),
    }
    if what not in jobs:
        return _back("Action inconnue.")
    fn, msg = jobs[what]
    await _background(fn)
    return _back(msg)


@router.post("/reglages/ordre", dependencies=[Depends(_admin), Depends(_writable)])
async def save_order(request: Request):
    _write("ordre_chaines.txt", (await request.form()).get("texte", ""))
    await asyncio.to_thread(cache.rebuild)
    return _back("Ordre des chaînes enregistré.")


@router.post("/reglages/radios", dependencies=[Depends(_admin), Depends(_writable)])
async def save_radios(request: Request):
    _write("radios.txt", (await request.form()).get("texte", ""))

    def refresh():
        refdata.refresh()
        cache.rebuild()
    await _background(refresh)
    return _back("Radios enregistrées : mise à jour en cours.")


@router.post("/reglages/mots", dependencies=[Depends(_admin), Depends(_writable)])
async def save_words(request: Request):
    text = (await request.form()).get("texte", "")
    settings.put("mots_cles", [w.strip() for w in text.splitlines() if w.strip()])

    def apply():
        with db.session() as conn:
            db.recompute(conn, "live")
        cache.rebuild()
    await asyncio.to_thread(apply)
    return _back("Mots-clés enregistrés.")


@router.post("/reglages/profils", dependencies=[Depends(_admin), Depends(_writable)])
async def save_profiles(request: Request):
    form = await request.form()
    names, ids = form.getlist("nom"), form.getlist("identifiant")
    pwds, ages = form.getlist("mot_de_passe"), form.getlist("age_max")
    remove = {int(i) for i in form.getlist("supprimer")}
    profiles, seen = [], {config.MOTEUR_USER}
    for i, (n, u, pw, age) in enumerate(zip(names, ids, pwds, ages)):
        u = u.strip()
        if i in remove or not u or not pw.strip() or u in seen:
            continue
        seen.add(u)
        profiles.append({
            "nom": n.strip() or u, "identifiant": u, "mot_de_passe": pw.strip(),
            "age_max": int(age) if age.isdigit() else None,
        })
    settings.put("profils", profiles)
    await asyncio.to_thread(cache.rebuild)
    return _back(f"{len(profiles)} profil(s) enregistré(s).")


@router.post("/reglages/reactiver", dependencies=[Depends(_admin), Depends(_writable)])
async def revive(request: Request):
    form = await request.form()

    def apply():
        with db.session() as conn:
            conn.execute(
                "UPDATE streams SET status = NULL, fail_count = 0, checked_at = NULL "
                "WHERE type = ? AND id = ?", (form.get("type"), form.get("id")),
            )
            db.recompute(conn, form.get("type"))
        cache.rebuild()
    await asyncio.to_thread(apply)
    return _back("Flux remis en service : il sera retesté cette nuit.")


@router.post("/reglages/tmdb", dependencies=[Depends(_admin), Depends(_writable)])
async def fix_tmdb(request: Request):
    form = await request.form()
    tid = (form.get("tmdb_id") or "").strip()
    if not tid.isdigit():
        return _back("Numéro TMDB invalide.")
    if not tmdb.enabled():
        return _back("Clé TMDB absente dans le .env.")
    data = await asyncio.to_thread(tmdb.fix, form.get("type"), form.get("id"), int(tid))
    return _back(f"Fiche corrigée : {data['title']} ({data['year']})." if data else "Numéro TMDB introuvable.")

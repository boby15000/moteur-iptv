"""Page de réglages web : /reglages (identifiants principaux demandés par le navigateur)."""
import asyncio
import html
import json
import logging
import os
import hashlib
import hmac
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import cache, checker, config, db, epg, refdata, settings, sync, tmdb
from .ui import CSS, ICONS, JS

log = logging.getLogger("moteur.reglages")
router = APIRouter()

COOKIE = "moteur_session"
SESSION_DAYS = 30

AGES = [("", "Adulte — tout le catalogue"), ("16", "Moins de 16 ans"), ("12", "Moins de 12 ans"), ("10", "Moins de 10 ans")]


# ---------------------------------------------------------------- session (cookie signé)

def _secret() -> bytes:
    path = os.path.join(os.path.dirname(config.DB_PATH), ".secret")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        # le mot de passe entre dans la clé : le changer déconnecte tout le monde
        return (f.read().strip() + config.MOTEUR_PASS).encode()


def _sign(expires: int) -> str:
    msg = f"{config.MOTEUR_USER}|{expires}".encode()
    return f"{expires}.{hmac.new(_secret(), msg, hashlib.sha256).hexdigest()}"


def _valid(token: str | None) -> bool:
    try:
        expires, _ = (token or "").split(".", 1)
        return int(expires) > time.time() and hmac.compare_digest(token, _sign(int(expires)))
    except ValueError:
        return False


def _admin(request: Request) -> None:
    if not _valid(request.cookies.get(COOKIE)):
        raise HTTPException(303, headers={"Location": "/connexion"})


def _writable() -> None:
    if config.MODE == "miroir":
        raise HTTPException(403, "Miroir en lecture seule : modifie les réglages sur le NAS.")


def _back(msg: str, tab: str = "accueil") -> RedirectResponse:
    from urllib.parse import quote
    return RedirectResponse(f"/reglages?msg={quote(msg)}#{tab}", status_code=303)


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

E = html.escape


def _lines(name: str) -> list[str]:
    return [l.strip() for l in _read(name).splitlines() if l.strip() and not l.startswith("#")]


def _fmt_date(ts) -> str:
    return time.strftime("%d/%m/%Y à %H:%M", time.localtime(int(ts))) if str(ts or "").isdigit() else "jamais"


def _health() -> tuple[str, str, str]:
    """(classe, titre, détail) du bandeau d'état."""
    last = db.get_meta("last_sync")
    info = json.loads(db.get_meta("user_info", "{}") or "{}")
    exp = info.get("exp_date")
    days = (int(exp) - time.time()) / 86400 if str(exp or "").isdigit() else None
    if not config.provider_ready():
        return "bad", "Fournisseur non configuré", "Saisis tes codes Xtream dans l'onglet « Fournisseur »."
    if not last:
        return "warn", "Première synchronisation en cours", "Le catalogue sera prêt dans quelques minutes."
    if time.time() - int(last) > 36 * 3600:
        return "bad", "Synchronisation en retard", f"Dernière réussite le {_fmt_date(last)}. Le fournisseur est peut-être injoignable."
    if days is not None and days < 7:
        return "warn", "Abonnement bientôt expiré", f"Il expire dans {max(0, int(days))} jour(s)."
    exp_txt = f" · abonnement jusqu'au {time.strftime('%d/%m/%Y', time.localtime(int(exp)))}" if days is not None else ""
    return "", "Tout fonctionne", f"Dernière synchro le {_fmt_date(last)}{exp_txt}"


def _stat(icon: str, label: str, value, sub: str = "") -> str:
    return (f'<div class="stat"><div class="k">{ICONS[icon]}{label}</div>'
            f'<div class="v">{E(str(value))}</div><div class="s">{E(sub)}</div></div>')


def _tab_home(disabled: str) -> str:
    cls, title, detail = _health()
    stats = json.loads(db.get_meta("last_stats", "{}") or "{}")
    t = checker.stats()
    total = t["testes"] + t["restants"]
    pct = int(100 * t["testes"] / total) if total else 0
    tm = tmdb.stats() if tmdb.enabled() else None
    g = lambda k: stats.get(k, {}).get("gardés", "—")
    tot = lambda k: stats.get(k, {}).get("total")

    def sub(k):
        return f"sur {tot(k)} chez le fournisseur" if tot(k) else ""

    actions = [
        ("sync", "sync", "Synchroniser", "Récupère le catalogue du fournisseur maintenant."),
        ("check", "check", "Tester 20 flux", "Vérifie tout de suite 20 chaînes ou films."),
        ("tmdb", "star", "Compléter les fiches", "Cherche 50 films/séries sur TMDB."),
        ("epg", "guide", "Refaire le guide TV", "Reconstruit le programme TV allégé."),
    ]
    buttons = "".join(
        f'<button class="action" name="action" value="{v}"{disabled}><div class="ic">{ICONS[i]}</div>'
        f'<div><b>{E(t1)}</b><span>{E(t2)}</span></div></button>'
        for v, i, t1, t2 in actions
    )
    return f"""
<h1>Tableau de bord</h1><p class="sub">L'état de ton catalogue en un coup d'œil.</p>
<div class="card health"><div class="dot {cls}"></div><div><div class="t">{E(title)}</div><div class="m">{E(detail)}</div></div></div>
<div class="grid">
  {_stat("tv", "Chaînes", g("live"), sub("live"))}
  {_stat("film", "Films", g("vod"), sub("vod"))}
  {_stat("film", "Séries", g("series"), sub("series"))}
  {_stat("radio", "Radios", len(refdata.radios()), "françaises, avec logos")}
</div>
<div class="card"><h2>Vérification des flux</h2>
  <p class="hint">Chaque nuit, entre {config.CHECK_START} h et {config.CHECK_END} h, le moteur teste les flux un par un.</p>
  <div class="bar"><i style="width:{pct}%"></i></div>
  <div class="row" style="color:var(--muted);font-size:13.5px"><span>{t["testes"]} testés · {t["restants"]} restants</span>
  <span style="text-align:right">{t["morts"]} en panne retirés</span></div></div>
<div class="grid">
  {_stat("star", "Fiches TMDB", tm["trouves"] if tm else "—", f'{tm["introuvables"]} introuvables' if tm else "clé TMDB absente")}
  {_stat("guide", "Guide TV", "Prêt" if epg.available() else "—", f"{config.EPG_DAYS} jours de programmes")}
  {_stat("users", "Profils", len(settings.profiles()) + 1, "dont le profil principal")}
</div>
<div class="card"><h2>Actions rapides</h2><p class="hint">Elles tournent en arrière-plan : reviens dans quelques minutes pour voir le résultat.</p>
<form method="post" action="/reglages/action" data-busy><div class="actions">{buttons}</div></form></div>
<a href="/deconnexion" class="btn ghost mobile-only">{ICONS["logout"]}Se déconnecter</a>
<p class="hint mobile-only" style="margin-top:14px">moteur-iptv · version {E(config.VERSION)}</p>"""


def _sortable(action: str, items: list[str], placeholder: str, disabled: str) -> str:
    lis = "".join(_li(x) for x in items)
    return f"""<form method="post" action="{action}"><div data-sortable>
<div class="add"><input type="text" placeholder="{E(placeholder)}"{disabled}><button type="button" class="btn ghost"{disabled}>{ICONS["plus"]}Ajouter</button></div>
<ul class="sortable">{lis}</ul><textarea name="texte" hidden></textarea>
<div class="savebar"><button class="btn"{disabled}>{ICONS["check"]}Enregistrer</button></div></div></form>"""


def _li(name: str) -> str:
    return (f'<li><span class="n"></span><span class="grip">{ICONS["grip"]}</span><span class="name">{E(name)}</span>'
            f'<button type="button" class="mv up" title="Monter">{ICONS["up"]}</button>'
            f'<button type="button" class="mv down" title="Descendre">{ICONS["down"]}</button>'
            f'<button type="button" class="mv del" title="Retirer">{ICONS["x"]}</button></li>')


def _tab_channels(disabled: str) -> str:
    chips = "".join(
        f'<span class="chip"><span>{E(w)}</span><button type="button" title="Retirer">{ICONS["x"]}</button></span>'
        for w in config.KEEP_KEYWORDS
    )
    return f"""
<h1>Chaînes</h1><p class="sub">Ordre d'affichage et chaînes à garder.</p>
<div class="card"><h2>Ordre des chaînes TNT</h2>
<p class="hint">Glisse les chaînes, ou utilise les flèches. Celles de cette liste forment le groupe « TNT », dans cet ordre.</p>
{_sortable("/reglages/ordre", _lines("ordre_chaines.txt"), "Nom d'une chaîne, ex. Paris Première", disabled)}</div>
<div class="card"><h2>Chaînes thématiques à garder</h2>
<p class="hint">Toute chaîne dont le nom contient un de ces mots est gardée, même en VO, et rangée dans « Sagas 24/7 ».</p>
<form method="post" action="/reglages/mots"><div data-chips><div class="chips">{chips}</div>
<div class="add"><input type="text" placeholder="Ex. disney, james bond…"{disabled}><button type="button" class="btn ghost"{disabled}>{ICONS["plus"]}Ajouter</button></div>
<textarea name="texte" hidden></textarea>
<div class="savebar"><button class="btn"{disabled}>{ICONS["check"]}Enregistrer</button></div></div></form></div>"""


def _tab_radios(disabled: str) -> str:
    found = {r["name"] for r in refdata.radios()}
    wanted = _lines("radios.txt")
    missing = [w for w in wanted if w not in found]
    miss = (f'<p class="hint" style="color:var(--warn)">Introuvables pour l\'instant : {E(", ".join(missing))}</p>'
            if missing and found else "")
    return f"""
<h1>Radios</h1><p class="sub">Les radios françaises proposées dans le groupe « Radios ».</p>
<div class="card"><h2>Radios à garder</h2>
<p class="hint">Le flux et le logo de chaque radio sont trouvés automatiquement. Écris le nom tel qu'on le connaît (ex. « Nostalgie »).</p>{miss}
{_sortable("/reglages/radios", wanted, "Nom d'une radio, ex. Radio Nova", disabled)}</div>"""


def _profile_card(p: dict) -> str:
    opts = "".join(
        f'<option value="{v}"{" selected" if str(p.get("age_max") or "") == v else ""}>{E(label)}</option>'
        for v, label in AGES
    )
    return f"""<div class="profile"><div class="head"><div class="avatar"></div>
<div><b>{E(p.get("nom", "") or "Nouveau profil")}</b></div><span class="badge"></span></div>
<div class="fields">
<div><label class="f">Prénom</label><input type="text" name="nom" value="{E(p.get("nom", ""))}" placeholder="Ex. Maëva"></div>
<div class="row"><div><label class="f">Identifiant</label><input type="text" name="identifiant" value="{E(p.get("identifiant", ""))}" autocapitalize="off"></div>
<div><label class="f">Mot de passe</label><div class="pw"><input type="password" name="mot_de_passe" value="{E(p.get("mot_de_passe", ""))}"><button type="button" title="Afficher">{ICONS["eye"]}</button></div></div></div>
<div><label class="f">Ce qu'il peut voir</label><select name="age_max">{opts}</select></div>
<button type="button" class="btn small danger remove">{ICONS["x"]}Supprimer</button></div></div>"""


def _tab_profiles(disabled: str) -> str:
    cards = "".join(_profile_card(p) for p in settings.profiles())
    kids = ", ".join(settings.DEFAULT_KIDS_GROUPS)
    return f"""
<h1>Profils</h1><p class="sub">Un accès par personne. Les profils enfants ne voient que ce qui est de leur âge.</p>
<form method="post" action="/reglages/profils"><div class="profiles">
<div class="profile main"><div class="head"><div class="avatar">{E(config.MOTEUR_USER[:1].upper())}</div>
<div><b>{E(config.MOTEUR_USER)}</b><div class="hint" style="margin:0">Profil principal</div></div><span class="badge">Tout</span></div>
<p class="hint" style="margin:0">Accès complet et à cette page. Identifiants définis dans le fichier .env.</p></div>
{cards}
<div class="profile new">{ICONS["plus"]}<span>Ajouter un profil</span></div></div>
<p class="hint">Un profil enfant voit seulement les chaînes {E(kids)}, et les films/séries classés pour son âge (ou en animation / familial si l'âge est inconnu).</p>
<div class="savebar"><button class="btn"{disabled}>{ICONS["check"]}Enregistrer les profils</button></div></form>
<template id="tpl-profile">{_profile_card({})}</template>"""


def _tab_fiches(q: str, disabled: str) -> str:
    results = ""
    if q:
        with db.session() as conn:
            rows = conn.execute(
                "SELECT s.type, s.id, s.name, t.data FROM streams s "
                "LEFT JOIN tmdb t ON t.type = s.type AND t.id = s.id "
                "WHERE s.type IN ('vod', 'series') AND s.keep = 1 AND s.name LIKE ? LIMIT 30",
                (f"%{q}%",),
            ).fetchall()
        cards = []
        for r in rows:
            cur = json.loads(r["data"]) if r["data"] else None
            poster = f'<img src="{E(cur["poster"])}" alt="" loading="lazy">' if cur and cur.get("poster") else '<div class="noposter">Pas d\'affiche</div>'
            cur_txt = f'{cur["title"]} ({cur["year"]})' if cur else "Aucune fiche associée"
            kind = "Film" if r["type"] == "vod" else "Série"
            from urllib.parse import quote
            search = f'https://www.themoviedb.org/search?query={quote(cur["title"] if cur else r["name"])}'
            cards.append(f"""<div class="fiche">{poster}<div class="info">
<span class="tag">{kind}</span><div class="cur">{E(cur_txt)}</div>
<div class="prov">Nom chez le fournisseur : {E(r["name"])}</div>
<form method="post" action="/reglages/tmdb" style="margin-top:10px">
<input type="hidden" name="type" value="{r["type"]}"><input type="hidden" name="id" value="{E(r["id"])}">
<input type="number" name="tmdb_id" placeholder="N° TMDB" inputmode="numeric"{disabled}>
<button class="btn small"{disabled}>Corriger</button>
<a class="btn small ghost" href="{E(search)}" target="_blank" rel="noopener">{ICONS["search"]}Chercher sur TMDB</a></form></div></div>""")
        results = '<div class="results">' + "".join(cards) + "</div>" if cards else '<div class="empty">Aucun film ou série trouvé.</div>'
    return f"""
<h1>Fiches films & séries</h1><p class="sub">Corrige un film ou une série associé à la mauvaise fiche.</p>
<div class="card"><form method="get" action="/reglages#fiches" class="add" style="margin:0">
<input type="search" name="q" value="{E(q)}" placeholder="Titre d'un film ou d'une série"><button class="btn">{ICONS["search"]}Chercher</button></form>
<p class="hint" style="margin:12px 0 0">Ouvre « Chercher sur TMDB », trouve la bonne fiche : son numéro est dans l'adresse (ex. themoviedb.org/movie/<b>27205</b>).</p></div>
{results}"""


def _tab_dead(disabled: str) -> str:
    with db.session() as conn:
        rows = conn.execute(
            "SELECT type, id, name, checked_at FROM streams WHERE status = 'dead' "
            "ORDER BY checked_at DESC LIMIT 100"
        ).fetchall()
    labels = {"live": "Chaîne", "vod": "Film", "series": "Série"}
    items = "".join(
        f"""<div class="item"><span class="tag">{labels.get(r["type"], r["type"])}</span><span class="name" title="{E(r["name"])}">{E(r["name"])}</span>
<form method="post" action="/reglages/reactiver" style="margin:0"><input type="hidden" name="type" value="{r["type"]}"><input type="hidden" name="id" value="{E(r["id"])}">
<button class="btn small ghost"{disabled}>Retester</button></form></div>"""
        for r in rows
    )
    body = f'<div class="list">{items}</div>' if items else '<div class="empty">Aucun flux en panne. 👍</div>'
    return f"""
<h1>Flux en panne</h1><p class="sub">Retirés après deux échecs à 12 h d'intervalle. « Retester » les remet en service jusqu'au prochain test.</p>
<div class="card">{body}</div>"""


def _tab_provider(disabled: str) -> str:
    info = json.loads(db.get_meta("user_info", "{}") or "{}") if config.provider_ready() else {}
    exp = info.get("exp_date")
    known = ""
    if info:
        rows = [
            ("Statut", info.get("status", "?")),
            ("Expire le", time.strftime("%d/%m/%Y", time.localtime(int(exp))) if str(exp or "").isdigit() else "illimité"),
            ("Connexions simultanées", info.get("max_connections", "?")),
        ]
        known = '<div class="grid" style="margin:16px 0 0">' + "".join(
            f'<div class="stat"><div class="k">{E(k)}</div><div class="v" style="font-size:20px">{E(str(v))}</div></div>'
            for k, v in rows) + "</div>"
    return f"""
<h1>Comptes et clés</h1><p class="sub">Tes codes Xtream et les clés des services utilisés. Ils restent sur ton NAS (et sur le miroir de secours).</p>
<div class="card"><h2>Coller le lien de ton fournisseur</h2>
<p class="hint">Le plus simple : colle le lien M3U ou Xtream reçu (ex. http://abc.tv:8080/get.php?username=…&amp;password=…). Les champs se remplissent tout seuls.</p>
<input type="text" id="lien" placeholder="Colle ton lien ici"{disabled}></div>
<form method="post" action="/reglages/fournisseur" id="fform"><div class="card"><h2>Codes</h2>
<div style="display:grid;gap:12px;margin-top:10px">
<div><label class="f">Adresse du serveur</label><input type="text" name="url" value="{E(config.PROVIDER_URL)}" placeholder="http://abc.tv:8080" autocapitalize="off"{disabled}></div>
<div class="row"><div><label class="f">Identifiant</label><input type="text" name="identifiant" value="{E(config.PROVIDER_USER)}" autocapitalize="off"{disabled}></div>
<div><label class="f">Mot de passe</label><div class="pw"><input type="password" name="mot_de_passe" value="{E(config.PROVIDER_PASS)}"{disabled}><button type="button" title="Afficher">{ICONS["eye"]}</button></div></div></div>
</div>
<div id="ftest" class="hint" style="margin:14px 0 0"></div>{known}
<div class="savebar" style="margin-top:16px"><button type="button" class="btn ghost" id="btest"{disabled}>{ICONS["check"]}Tester la connexion</button>
<button class="btn"{disabled}>{ICONS["sync"]}Enregistrer et synchroniser</button></div></div></form>
{_keys_card(disabled)}
<script>
(function(){{
  const f=document.getElementById('fform'),out=document.getElementById('ftest');
  document.getElementById('lien').addEventListener('input',e=>{{
    try{{const u=new URL(e.target.value.trim());
      f.url.value=u.origin;
      if(u.searchParams.get('username'))f.identifiant.value=u.searchParams.get('username');
      if(u.searchParams.get('password'))f.mot_de_passe.value=u.searchParams.get('password');
      out.textContent='Champs remplis à partir du lien. Clique sur « Tester la connexion ».';out.style.color='';
    }}catch(_){{}}
  }});
  document.getElementById('btest').onclick=async()=>{{
    out.style.color='';out.textContent='Test en cours…';
    try{{const r=await fetch('/reglages/fournisseur/test',{{method:'POST',body:new FormData(f)}});const d=await r.json();
      out.style.color=d.ok?'var(--ok)':'var(--bad)';out.textContent=d.message;
    }}catch(_){{out.style.color='var(--bad)';out.textContent='Le test a échoué.'}}
  }};
}})();
</script>"""


SERVICES = [
    ("tmdb", "TMDB", "Affiches, synopsis, âges, acteurs, sagas.",
     "https://www.themoviedb.org/settings/api", "Clé API (v3) ou jeton de lecture"),
    ("mdblist", "MDBList", "Notes IMDb, Rotten Tomatoes, Letterboxd… (gratuit : 1 000 demandes par jour).",
     "https://mdblist.com/preferences/", "Clé API"),
    ("ntfy", "Alertes ntfy", "Notifications sur ton téléphone (appli ntfy). Choisis un nom difficile à deviner.",
     "https://ntfy.sh", "https://ntfy.sh/moteur-iptv-xxxx"),
]


def _key_value(service: str) -> str:
    return {"tmdb": config.TMDB_API_KEY, "mdblist": config.MDBLIST_API_KEY, "ntfy": config.NTFY_URL}[service]


def _keys_card(disabled: str) -> str:
    rows = []
    for sid, name, desc, link, ph in SERVICES:
        kind = "text" if sid == "ntfy" else "password"
        state = '<span class="badge">Enregistrée</span>' if _key_value(sid) else '<span class="badge kid">Absente</span>'
        rows.append(f"""<div style="border-top:1px solid var(--line);padding-top:14px;margin-top:14px">
<div class="row" style="flex-wrap:nowrap"><b style="flex:0 0 auto">{E(name)}</b><span style="flex:1"></span>{state}</div>
<p class="hint" style="margin:4px 0 8px">{E(desc)} <a href="{link}" target="_blank" rel="noopener">Obtenir</a></p>
<div class="pw"><input type="{kind}" name="{sid}" value="{E(_key_value(sid))}" placeholder="{E(ph)}" autocapitalize="off"{disabled}>
{'' if kind == 'text' else f'<button type="button" title="Afficher">{ICONS["eye"]}</button>'}</div>
<div class="row" style="margin-top:8px;flex-wrap:nowrap"><button type="button" class="btn small ghost ktest" data-service="{sid}"{disabled}>Tester</button>
<span class="hint kout" style="margin:0;flex:3"></span></div></div>""")
    return f"""<form method="post" action="/reglages/cles" id="kform"><div class="card"><h2>Clés des services</h2>
<p class="hint">Facultatives. Une clé saisie ici remplace celle du fichier .env.</p>{"".join(rows)}
<div class="savebar" style="margin-top:16px"><button class="btn"{disabled}>{ICONS["check"]}Enregistrer les clés</button></div></div></form>
<script>
document.querySelectorAll('#kform .ktest').forEach(b=>b.onclick=async()=>{{
  const out=b.parentElement.querySelector('.kout'),f=document.getElementById('kform');
  const fd=new FormData();fd.append('service',b.dataset.service);fd.append('valeur',f[b.dataset.service].value);
  out.style.color='';out.textContent='Test en cours…';
  try{{const d=await (await fetch('/reglages/cles/test',{{method:'POST',body:fd}})).json();
    out.style.color=d.ok?'var(--ok)':'var(--bad)';out.textContent=d.message;}}
  catch(_){{out.style.color='var(--bad)';out.textContent='Le test a échoué.'}}
}});
document.querySelectorAll('#kform .pw button').forEach(b=>b.onclick=()=>{{const i=b.previousElementSibling;i.type=i.type==='password'?'text':'password'}});
</script>"""


def _dead_count() -> int:
    with db.session() as conn:
        return conn.execute("SELECT COUNT(*) FROM streams WHERE status = 'dead'").fetchone()[0]


@router.get("/reglages", response_class=HTMLResponse, dependencies=[Depends(_admin)])
async def page(msg: str = "", q: str = ""):
    disabled = " disabled" if config.MODE == "miroir" else ""
    banner = ('<div class="banner">Tu es sur le <b>miroir de secours</b> (VPS) : lecture seule. '
              'Les réglages se modifient sur le NAS.</div>' if disabled else "")
    toast = f'<div class="toast">{E(msg)}</div>' if msg else ""
    dead = _dead_count()
    tabs = [
        ("accueil", "home", "Accueil", ""),
        ("fournisseur", "server", "Comptes", "" if config.provider_ready() else '<span class="count">!</span>'),
        ("chaines", "tv", "Chaînes", ""),
        ("radios", "radio", "Radios", ""),
        ("profils", "users", "Profils", ""),
        ("fiches", "film", "Fiches", ""),
        ("pannes", "alert", "Pannes", f'<span class="count">{dead}</span>' if dead else ""),
    ]
    nav = "".join(f'<a href="#{k}" data-tab="{k}">{ICONS[i]}<span>{label}</span>{extra}</a>' for k, i, label, extra in tabs)
    nav += f'<a href="/deconnexion" class="logout">{ICONS["logout"]}<span>Quitter</span></a>'
    sections = {
        "accueil": _tab_home(disabled),
        "fournisseur": _tab_provider(disabled),
        "chaines": _tab_channels(disabled),
        "radios": _tab_radios(disabled),
        "profils": _tab_profiles(disabled),
        "fiches": _tab_fiches(q, disabled),
        "pannes": _tab_dead(disabled),
    }
    body = "".join(f'<section class="tab" id="{k}">{v}</section>' for k, v in sections.items())
    return HTMLResponse(f"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#0f1115">
<title>moteur-iptv</title><style>{CSS}</style></head><body>
<div class="app"><nav class="side"><div class="brand"><div class="logo">{ICONS["logo"]}</div>moteur-iptv</div>{nav}
<div class="ver">Version {E(config.VERSION)}{" · miroir" if config.MODE == "miroir" else ""}</div></nav>
<main>{banner}{body}</main></div>{toast}
<template id="tpl-item">{_li("")}</template><template id="ic-x">{ICONS["x"]}</template>
<script>{JS}</script></body></html>""")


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
    return _back("Ordre des chaînes enregistré.", "chaines")


@router.post("/reglages/radios", dependencies=[Depends(_admin), Depends(_writable)])
async def save_radios(request: Request):
    _write("radios.txt", (await request.form()).get("texte", ""))

    def refresh():
        refdata.refresh()
        cache.rebuild()
    await _background(refresh)
    return _back("Radios enregistrées : logos et flux en cours de mise à jour.", "radios")


@router.post("/reglages/mots", dependencies=[Depends(_admin), Depends(_writable)])
async def save_words(request: Request):
    text = (await request.form()).get("texte", "")
    settings.put("mots_cles", [w.strip() for w in text.splitlines() if w.strip()])

    def apply():
        with db.session() as conn:
            db.recompute(conn, "live")
        cache.rebuild()
    await asyncio.to_thread(apply)
    return _back("Mots-clés enregistrés.", "chaines")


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
    return _back(f"{len(profiles)} profil(s) enregistré(s).", "profils")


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
    return _back("Flux remis en service : il sera retesté cette nuit.", "pannes")


@router.post("/reglages/tmdb", dependencies=[Depends(_admin), Depends(_writable)])
async def fix_tmdb(request: Request):
    form = await request.form()
    tid = (form.get("tmdb_id") or "").strip()
    if not tid.isdigit():
        return _back("Numéro TMDB invalide.", "fiches")
    if not tmdb.enabled():
        return _back("Clé TMDB absente dans le .env.", "fiches")
    data = await asyncio.to_thread(tmdb.fix, form.get("type"), form.get("id"), int(tid))
    return _back(f"Fiche corrigée : {data['title']} ({data['year']})." if data else "Numéro TMDB introuvable.", "fiches")


# ---------------------------------------------------------------- connexion

def _login_page(error: str = "") -> HTMLResponse:
    err = f'<div class="err">{E(error)}</div>' if error else ""
    return HTMLResponse(f"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#0f1115">
<title>Connexion · moteur-iptv</title><style>{CSS}
.login{{min-height:100vh;display:grid;place-items:center;padding:20px}}
.login .card{{width:100%;max-width:380px;padding:28px}}
.login .brand{{display:flex!important;justify-content:center;padding:0 0 6px;font-size:20px}}
.login .brand .logo{{width:42px;height:42px}}
.login .sub{{text-align:center}}
.login .fields{{display:grid;gap:14px;margin-top:8px}}
.login .btn{{width:100%;justify-content:center;padding:12px}}
.err{{background:rgba(255,107,107,.12);border:1px solid rgba(255,107,107,.35);color:#ffb3b3;
  border-radius:10px;padding:10px 12px;font-size:14px}}
</style></head><body><div class="login"><div class="card">
<div class="brand"><div class="logo">{ICONS["logo"]}</div>moteur-iptv</div>
<p class="sub">Connecte-toi pour gérer ton catalogue.</p>
<form method="post" action="/connexion" class="fields">{err}
<div><label class="f" for="u">Identifiant</label><input type="text" id="u" name="identifiant" autocomplete="username" autocapitalize="off" required autofocus></div>
<div><label class="f" for="p">Mot de passe</label><div class="pw"><input type="password" id="p" name="mot_de_passe" autocomplete="current-password" required>
<button type="button" title="Afficher" onclick="const i=document.getElementById('p');i.type=i.type==='password'?'text':'password'">{ICONS["eye"]}</button></div></div>
<button class="btn">Se connecter</button></form>
<p class="hint" style="text-align:center;margin:16px 0 0">Version {E(config.VERSION)}</p></div></div></body></html>""")


@router.get("/connexion", response_class=HTMLResponse)
async def login_form(request: Request):
    if _valid(request.cookies.get(COOKIE)):
        return RedirectResponse("/reglages", status_code=303)
    return _login_page()


@router.post("/connexion")
async def login(request: Request):
    form = await request.form()
    user, pwd = str(form.get("identifiant", "")).strip(), str(form.get("mot_de_passe", ""))
    ok = secrets.compare_digest(user.encode(), config.MOTEUR_USER.encode()) and \
        secrets.compare_digest(pwd.encode(), config.MOTEUR_PASS.encode())
    if not ok:
        await asyncio.sleep(1.5)  # ralentit les essais au hasard
        return _login_page("Identifiant ou mot de passe incorrect.")
    expires = int(time.time()) + SESSION_DAYS * 86400
    resp = RedirectResponse("/reglages", status_code=303)
    https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    resp.set_cookie(COOKIE, _sign(expires), max_age=SESSION_DAYS * 86400,
                    httponly=True, samesite="lax", secure=https)
    return resp


@router.get("/deconnexion")
async def logout():
    resp = RedirectResponse("/connexion", status_code=303)
    resp.delete_cookie(COOKIE)
    return resp


# ---------------------------------------------------------------- fournisseur

async def _check_provider(url: str, user: str, pwd: str) -> tuple[bool, str, dict]:
    import httpx
    if not (url and user and pwd):
        return False, "Remplis l'adresse, l'identifiant et le mot de passe.", {}
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as c:
            r = await c.get(f"{url.rstrip('/')}/player_api.php", params={"username": user, "password": pwd})
            data = r.json()
    except Exception:
        return False, "Serveur injoignable : vérifie l'adresse (avec http:// et le port).", {}
    info = data.get("user_info") if isinstance(data, dict) else None
    if not info or str(info.get("auth", "1")) == "0":
        return False, "Identifiant ou mot de passe refusé par le fournisseur.", {}
    exp = info.get("exp_date")
    when = time.strftime("%d/%m/%Y", time.localtime(int(exp))) if str(exp or "").isdigit() else "sans date de fin"
    return True, (f"Connexion réussie · abonnement {info.get('status', '?')} jusqu'au {when} · "
                  f"{info.get('max_connections', '?')} connexion(s) simultanée(s)."), info


@router.post("/reglages/fournisseur/test", dependencies=[Depends(_admin)])
async def test_provider(request: Request):
    form = await request.form()
    ok, msg, _ = await _check_provider(str(form.get("url", "")).strip(), str(form.get("identifiant", "")).strip(),
                                       str(form.get("mot_de_passe", "")).strip())
    return {"ok": ok, "message": msg}


@router.post("/reglages/fournisseur", dependencies=[Depends(_admin), Depends(_writable)])
async def save_provider(request: Request):
    form = await request.form()
    url = str(form.get("url", "")).strip().rstrip("/")
    user, pwd = str(form.get("identifiant", "")).strip(), str(form.get("mot_de_passe", "")).strip()
    ok, msg, _ = await _check_provider(url, user, pwd)
    if not ok:
        return _back(f"Non enregistré : {msg}", "fournisseur")
    settings.put("fournisseur", {"url": url, "identifiant": user, "mot_de_passe": pwd})

    def full():
        sync.run()
        epg.build()
        tmdb.run()
    await _background(full)
    return _back("Codes enregistrés. Synchronisation en cours : le catalogue arrive dans quelques minutes.", "accueil")


# ---------------------------------------------------------------- clés des services

async def _check_key(service: str, value: str) -> tuple[bool, str]:
    import httpx
    from urllib.parse import urlparse
    value = value.strip()
    if not value:
        return False, "Champ vide."
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as c:
            if service == "tmdb":
                bearer = len(value) > 40
                r = await c.get("https://api.themoviedb.org/3/configuration",
                                headers={"Authorization": f"Bearer {value}"} if bearer else {},
                                params={} if bearer else {"api_key": value})
                if r.status_code == 200:
                    return True, "Clé TMDB valide."
                return False, "Clé TMDB refusée." if r.status_code in (401, 403) else f"Réponse inattendue de TMDB ({r.status_code})."
            if service == "mdblist":
                r = await c.get("https://api.mdblist.com/user", params={"apikey": value})
                if r.status_code == 200:
                    d = r.json()
                    used, limit = d.get("api_requests_count"), d.get("api_requests")
                    extra = f" ({used} / {limit} demandes aujourd'hui)" if used is not None and limit else ""
                    return True, f"Clé MDBList valide{extra}."
                return False, "Clé MDBList refusée." if r.status_code in (401, 403) else f"Réponse inattendue de MDBList ({r.status_code})."
            if service == "ntfy":
                u = urlparse(value)
                topic = u.path.strip("/")
                if u.scheme not in ("http", "https") or not topic:
                    return False, "Adresse invalide : ex. https://ntfy.sh/moteur-iptv-xxxx"
                r = await c.post(f"{u.scheme}://{u.netloc}", json={
                    "topic": topic, "title": "moteur-iptv", "message": "Test : les alertes arrivent bien sur ce téléphone.",
                    "tags": ["tv"]})
                return (True, "Notification de test envoyée : vérifie ton téléphone.") if r.status_code < 300 \
                    else (False, f"ntfy a refusé ({r.status_code}).")
    except Exception:
        return False, "Service injoignable pour le moment."
    return False, "Service inconnu."


@router.post("/reglages/cles/test", dependencies=[Depends(_admin)])
async def test_key(request: Request):
    form = await request.form()
    ok, msg = await _check_key(str(form.get("service", "")), str(form.get("valeur", "")))
    return {"ok": ok, "message": msg}


@router.post("/reglages/cles", dependencies=[Depends(_admin), Depends(_writable)])
async def save_keys(request: Request):
    form = await request.form()
    before = config.TMDB_API_KEY
    keys = {sid: str(form.get(sid, "")).strip() for sid, *_ in SERVICES}
    settings.put("cles", keys)
    if keys["tmdb"] and keys["tmdb"] != before:
        await _background(tmdb.run)  # nouvelle clé TMDB : on complète les fiches tout de suite
        return _back("Clés enregistrées. Les fiches TMDB sont en cours de complétion.", "fournisseur")
    return _back("Clés enregistrées.", "fournisseur")

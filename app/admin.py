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
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse

from . import cache, catalog, checker, config, db, epg, extras, health, mdblist, platforms, profiles, provider, refdata, rules, settings, sources, stremio, sync, tmdb
from .ui import CSS, ICONS, JS

log = logging.getLogger("moteur.reglages")
router = APIRouter()

COOKIE = "moteur_session"
SESSION_DAYS = 30

AGES = [("", "Adulte — tout le catalogue"), ("18", "Moins de 18 ans"), ("16", "Moins de 16 ans"), ("12", "Moins de 12 ans"), ("10", "Moins de 10 ans")]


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


def _brand(cls: str = "brand") -> str:
    """Titre de l'interface : logo, nom et version en dessous."""
    mirror = " · miroir" if config.MODE == "miroir" else ""
    return (f'<div class="{cls}"><div class="logo">{ICONS["logo"]}</div>'
            f'<div class="bt"><div class="bn">Moteur <span>IPTV</span></div>'
            f'<div class="bv">Version {E(config.VERSION)}{mirror}</div></div></div>')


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
        return "bad", "Fournisseur non configuré", "Saisis tes codes Xtream dans la page « Paramètres »."
    level, h_title, h_detail = health.status()
    if level == "total":
        return "bad", h_title, h_detail
    if level == "partiel":
        return "warn", h_title, h_detail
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


def _changelog_html() -> str:
    log_ = extras.changelog(30)
    if not log_:
        return ""
    days = "".join(
        f'<div class="clog"><b>{E(time.strftime("%d/%m/%Y", time.strptime(d, "%Y-%m-%d")))}</b><ul>'
        + "".join(f"<li>{E(m)}</li>" for m in msgs) + "</ul></div>"
        for d, msgs in log_
    )
    return (f'<div class="card"><details><summary><h2 style="display:inline">Nouveautés des versions</h2></summary>'
            f'<div style="margin-top:12px">{days}</div></details></div>')


def _compare_card() -> str:
    rows = sources.compare()
    if not rows:
        return ""
    best = max(rows, key=lambda o: (not o["expire"], o["films"] + o["series"] + o["chaines"] + o["exclusifs"]))
    lines = [("Chaînes", "chaines"), ("Films", "films"), ("Séries", "series"), ("Chaînes avec replay", "replay"),
             ("En 4K / FHD", "hd"), ("Rien que chez lui", "exclusifs"), ("Vidéos en panne", "pannes"),
             ("Connexions simultanées", "connexions"), ("Fin de l'abonnement", "fin")]
    head = "".join(f'<th style="text-align:right;padding:6px 8px">{E(o["nom"])}'
                   + (" ⭐" if o is best else "") + "</th>" for o in rows)
    body = "".join(
        f'<tr><td style="padding:6px 0;color:var(--muted)">{E(label)}</td>'
        + "".join(f'<td style="text-align:right;padding:6px 8px">{E(str(o[key]))}</td>' for o in rows) + "</tr>"
        for label, key in lines)
    state = "".join(f'<tr><td style="padding:6px 0;color:var(--muted)">État</td>'
                    + "".join('<td style="text-align:right;padding:6px 8px">'
                              + ("⛔ expiré" if o["expire"] else "⚠️ bloqué" if o["bloque"] else "✅ actif") + "</td>"
                              for o in rows) + "</tr>" for _ in [0])
    return f"""<div class="card"><h2>Comparatif des abonnements</h2>
  <p class="hint">Contenu gardé en français. ⭐ = celui qui t'apporte le plus. « Rien que chez lui » : ce que tu perdrais sans lui.</p>
  <div style="overflow-x:auto"><table style="width:100%;border-collapse:collapse;font-size:14px">
  <tr><th></th>{head}</tr>{body}{state}</table></div></div>"""


def _flux_card(t: dict, pct: int, paused: str) -> str:
    if config.TESTS_NUIT:
        return f"""<div class="card"><h2>Vérification des flux</h2>
  <p class="hint">Chaque nuit, entre {config.CHECK_START} h et {config.CHECK_END} h, le moteur teste au plus {config.MAX_TESTS_NIGHT} flux.</p>{paused}
  <div class="bar"><i style="width:{pct}%"></i></div>
  <div class="row" style="color:var(--muted);font-size:13.5px"><span>{t["testes"]} testés · {t["restants"]} restants</span>
  <span style="text-align:right">{t["morts"]} en panne retirés</span></div></div>"""
    return f"""<div class="card"><h2>Vidéos en panne</h2>
  <p class="hint">Pour ménager ton fournisseur, le moteur n'ouvre aucune vidéo de lui-même.
  Quand une vidéo ne se lance pas dans tes applis, elles le signalent : après 2 échecs, elle est retirée
  (et remise si elle remarche). La langue vient des noms et des fiches ouvertes.</p>
  <div class="row" style="color:var(--muted);font-size:13.5px"><span>{t["morts"]} vidéo(s) retirée(s)</span>
  <span style="text-align:right">voir Paramètres › Pannes</span></div></div>"""


def _tab_home(disabled: str) -> str:
    cls, title, detail = _health()
    stats = json.loads(db.get_meta("last_stats", "{}") or "{}")
    t = checker.stats()
    total = t["testes"] + t["restants"]
    pct = int(100 * t["testes"] / total) if total else 0
    tm = tmdb.stats() if tmdb.enabled() else None
    md = mdblist.stats() if mdblist.enabled() else None
    active, max_cons = health.connections()
    g = lambda k: stats.get(k, {}).get("gardés", "—")
    tot = lambda k: stats.get(k, {}).get("total")

    def sub(k):
        return f"sur {tot(k)} chez le fournisseur" if tot(k) else ""

    old = extras.new_version_seen()
    upd = (f'<div class="banner ok">Mise à jour installée : <b>version {E(config.VERSION)}</b>'
           f'{f" (avant : {E(old)})" if old else ""}. Le détail est dans « Nouveautés des versions », en bas de page.</div>'
           if old is not None and config.VERSION != "dev" else "")
    paused = '<p class="hint" style="color:var(--warn)">En pause pendant 30 min : le fournisseur a refusé une connexion.</p>' \
        if health.tests_paused() else ""

    actions = [
        ("sync", "sync", "Synchroniser", "Récupère le catalogue du fournisseur maintenant."),
        ("check", "check", "Tester 20 flux", "Vérifie tout de suite 20 chaînes ou films."),
        ("tmdb", "star", "Compléter les fiches", "Cherche 50 films/séries sur TMDB."),
        ("notes", "star", "Récupérer les notes", "Notes IMDb, Rotten Tomatoes… (MDBList)."),
        ("epg", "guide", "Refaire le guide TV", "Reconstruit le programme TV allégé."),
        ("rapport", "bell", "Envoyer le rapport", "Reçois tout de suite le résumé de la semaine."),
    ]
    buttons = "".join(
        f'<button class="action" name="action" value="{v}"{disabled}><div class="ic">{ICONS[i]}</div>'
        f'<div><b>{E(t1)}</b><span>{E(t2)}</span></div></button>'
        for v, i, t1, t2 in actions
    )
    return f"""
<h1>Tableau de bord</h1><p class="sub">L'état de ton catalogue en un coup d'œil.</p>{upd}
<div class="card health"><div class="dot {cls}"></div><div><div class="t">{E(title)}</div><div class="m">{E(detail)}</div></div></div>
<div class="grid">
  {_stat("tv", "Chaînes", g("live"), sub("live"))}
  {_stat("film", "Films", g("vod"), sub("vod"))}
  {_stat("film", "Séries", g("series"), sub("series"))}
  {_stat("radio", "Radios", len(refdata.radios()), "françaises, avec logos")}
</div>
{_flux_card(t, pct, paused)}
{_compare_card()}
<div class="grid">
  {_stat("server", "Connexions", f"{active}/{max_cons}" if max_cons else "—", "utilisées en ce moment")}
  {_stat("star", "Fiches TMDB", tm["trouves"] if tm else "—", f'{tm["introuvables"]} introuvables' if tm else "clé TMDB absente")}
  {_stat("star", "Notes", md["notes"] if md else "—", f'{md["aujourdhui"]}/{md["quota"]} demandes aujourd\'hui' if md else "clé MDBList absente")}
  {_stat("guide", "Guide TV", "Prêt" if epg.available() else "—", f"{config.EPG_DAYS} jours de programmes")}
</div>
<div class="card"><h2>Actions rapides</h2><p class="hint">Elles tournent en arrière-plan : reviens dans quelques minutes pour voir le résultat.</p>
<form method="post" action="/reglages/action" data-busy><div class="actions">{buttons}</div></form></div>
{_changelog_html()}
<a href="/deconnexion" class="btn ghost mobile-only">{ICONS["logout"]}Se déconnecter</a>"""


def _subtabs(tabs: list[tuple]) -> str:
    """Onglets sur ordinateur, titres à dérouler sur téléphone. tabs = [(clé, icône, titre, compteur, contenu)]"""
    bar = "".join(f'<button type="button" role="tab" data-sub="{k}">{E(label)}{count}</button>' for k, _, label, count, _ in tabs)
    panels = "".join(
        f'<button type="button" class="acc" data-acc="{k}" aria-controls="sub-{k}">{ICONS[icon]}<span>{E(label)}</span>{count}{ICONS["down"]}</button>'
        f'<div class="subpanel" id="sub-{k}" role="tabpanel">{html_}</div>' for k, icon, label, count, html_ in tabs)
    return f'<div class="subtabs" role="tablist">{bar}</div>{panels}'


def _move(disabled: str) -> str:
    return (f'<button type="button" class="ico up" title="Monter" aria-label="Monter"{disabled}>{ICONS["up"]}</button>'
            f'<button type="button" class="ico down" title="Descendre" aria-label="Descendre"{disabled}>{ICONS["down"]}</button>')


def _switch_row(name: str, value: str, label: str, on: bool, disabled: str, sub: str = "") -> str:
    """Ligne « interrupteur + flèches » (rubriques, plateformes)."""
    d = f'<div class="d">{E(sub)}</div>' if sub else ""
    return (f'<li class="entry"><label class="tog" title="Visible dans tes applis"><input type="checkbox" name="{name}_visible" value="{value}"'
            f'{" checked" if on else ""}{disabled} aria-label="Afficher {E(label)}"><i></i></label>'
            f'<div class="what"><div class="t"><b>{E(label)}</b></div>{d}</div>{_move(disabled)}'
            f'<input type="hidden" name="{name}_ordre" value="{value}"></li>')


def _savebar(label: str, disabled: str) -> str:
    return f'<div class="savebar float"><button class="btn"{disabled}>{ICONS["check"]}{label}</button></div>'


def _blocks_html(kind: str, disabled: str) -> str:
    hidden = set(settings.get("rubriques", {}).get(kind, {}).get("masques", []))
    names = dict(catalog.block_names(kind))
    return '<ul class="entries order">' + "".join(
        _switch_row(kind, k, names[k], k not in hidden, disabled) for k in catalog.block_order(kind)) + "</ul>"


def _platforms_panel(disabled: str) -> str:
    counts: dict[str, list[int]] = {}
    for i, kind in enumerate(("vod", "series")):
        cats, items = cache.structured(kind)
        n: dict[str, int] = {}
        for it in items:
            n[str(it.get("category_id"))] = n.get(str(it.get("category_id")), 0) + 1
        for c in cats:
            if c["category_name"].startswith("Plateforme · "):
                counts.setdefault(c["category_name"][13:], [0, 0])[i] = n.get(str(c["category_id"]), 0)
    off = platforms.hidden()

    def sub(k: str) -> str:
        if k in off:
            return "Masquée"
        f, s = counts.get(platforms.NAMES[k], (0, 0))
        return f"{f} film{'s' if f > 1 else ''} · {s} série{'s' if s > 1 else ''}" if f or s else "Rien dans ton catalogue"
    rows = "".join(_switch_row("plat", k, platforms.NAMES[k], k not in off, disabled, sub(k)) for k in platforms.order())
    if not tmdb.enabled():
        state = "Ajoute ta clé TMDB dans Paramètres › Mes Services : sans elle, seules les catégories de ton fournisseur sont utilisées."
    elif platforms.running():
        state = "Mise à jour en cours : elle peut prendre une dizaine de minutes."
    else:
        state = f"Mis à jour le {_fmt_date(platforms.last_update())}, puis chaque semaine." if platforms.last_update() else "Pas encore récupérées."
    return f"""<div class="panelhead"><p class="hint">Titres de ton catalogue disponibles en France sur chaque plateforme, du plus au moins populaire. {E(state)}</p>
<form method="post" action="/reglages/action" data-busy><button class="btn ghost" name="action" value="plateformes"{disabled}>{ICONS["sync"]}Actualiser</button></form></div>
<form method="post" action="/reglages/plateformes" data-dirty><ul class="entries order">{rows}</ul>{_savebar("Enregistrer", disabled)}</form>"""


def _names_panel(kind: str, action: str, items: list[str], hint: str, add: str, disabled: str, order: bool = True) -> str:
    """Liste de noms (chaînes TNT, mots-clés, radios) : ajouter, modifier, supprimer, et ordonner."""
    radios = {r["name"]: r for r in refdata.radios()}
    rows = ""
    for line in items:
        name, _, logo = (x.strip() for x in line.partition("|"))
        state, img = "", ""
        if kind == "radios":
            img = logo or (radios.get(name) or {}).get("logo") or ""
            if radios and name not in radios:
                state = '<span class="badge kid">Introuvable</span>'
        elif kind == "tnt":
            img = (refdata.channel(name) or {}).get("logo") or ""
        pic = (f'<div class="pic">{f"""<img src="{E(img)}" alt="" loading="lazy" onerror="this.remove()">""" if img else ""}</div>'
               if kind != "mots" else "")
        rows += (f'<li class="entry" data-line="{E(line)}">{pic}<div class="what"><div class="t"><b>{E(name)}</b>{state}</div></div>'
                 f'{_move(disabled) if order else ""}'
                 f'<button type="button" class="ico" data-edit title="Modifier" aria-label="Modifier {E(name)}"{disabled}>{ICONS["pencil"]}</button>'
                 f'<button type="button" class="ico del" data-del title="Supprimer" aria-label="Supprimer {E(name)}"{disabled}>{ICONS["trash"]}</button></li>')
    save = _savebar("Enregistrer l'ordre", disabled) if order else ""
    empty = '<div class="empty">La liste est vide.</div>' if not rows else ""
    return f"""<form method="post" action="{action}" data-names="{kind}" data-dirty>
<div class="panelhead"><p class="hint">{hint}</p><button type="button" class="btn" data-add{disabled}>{ICONS["plus"]}{E(add)}</button></div>
<ul class="entries order">{rows}</ul>{empty}<textarea name="texte" hidden></textarea>{save}</form>"""


def _tab_rangement(disabled: str) -> str:
    films = f"""<div class="panelhead"><p class="hint">Rubriques affichées dans tes applis, dans cet ordre. L'interrupteur masque une rubrique.</p></div>
<form method="post" action="/reglages/rubriques" data-dirty><div class="two">
<div><h2>Films</h2>{_blocks_html("vod", disabled)}</div><div><h2>Séries</h2>{_blocks_html("series", disabled)}</div></div>
{_savebar("Enregistrer", disabled)}</form>"""
    tabs = [
        ("rubriques", "film", "Films et séries", "", films),
        ("plateformes", "star", "Plateformes", "", _platforms_panel(disabled)),
        ("tnt", "tv", "Chaînes TNT", "", _names_panel(
            "tnt", "/reglages/ordre", _lines("ordre_chaines.txt"),
            "Ces chaînes forment le groupe « TNT », dans cet ordre.", "Ajouter une chaîne", disabled)),
        ("mots", "tag", "Thématiques", "", _names_panel(
            "mots", "/reglages/mots", config.KEEP_KEYWORDS,
            "Une chaîne dont le nom contient un de ces mots est gardée, même en VO, et rangée dans « Sagas 24/7 ».",
            "Ajouter un mot", disabled, order=False)),
        ("radios", "radio", "Radios", "", _names_panel(
            "radios", "/reglages/radios", _lines("radios.txt"),
            "Le flux et le logo de chaque radio sont trouvés automatiquement.", "Ajouter une radio", disabled)),
    ]
    return f"""<h1>Rangement</h1><p class="sub">L'ordre et le contenu de ce que voient tes applis.</p>
{_subtabs(tabs)}
<dialog id="namedlg" class="dlg"><form method="dialog"><h2></h2><div class="fields">
<div><label class="f" for="n-nom">Nom</label><input type="text" id="n-nom" required autocomplete="off"></div>
<div class="logo"><label class="f" for="n-logo">Adresse du logo (facultatif)</label><input type="text" id="n-logo" placeholder="https://…/logo.png" autocapitalize="off" autocomplete="off"></div></div>
<div class="dlgbar"><button type="button" class="btn ghost" data-close>Annuler</button><button class="btn">Enregistrer</button></div></form></dialog>"""


def _profile_card(p: dict) -> str:
    opts = "".join(
        f'<option value="{v}"{" selected" if str(p.get("age_max") or "") == v else ""}>{E(label)}</option>'
        for v, label in AGES
    )
    return f"""<div class="profile"><div class="head"><div class="avatar"></div>
<div><b>{E(p.get("nom", "") or "Nouveau profil")}</b></div><span class="badge"></span></div>
<div class="fields"><input type="hidden" name="pid" value="{E(p.get("id", ""))}">
<div class="row"><div style="flex:3"><label class="f">Prénom</label><input type="text" name="nom" value="{E(p.get("nom", ""))}" placeholder="Ex. Maëva"></div>
<div style="flex:1"><label class="f">Avatar</label><input type="text" name="avatar" value="{E(p.get("avatar", ""))}" placeholder="🙂" maxlength="8"></div></div>
<p class="hint" style="margin:0">Identifiant et mot de passe : seulement pour une autre appli IPTV (laisse vide, ils se créent tout seuls).</p>
<div class="row"><div><label class="f">Identifiant</label><input type="text" name="identifiant" value="{E(p.get("identifiant", ""))}" autocapitalize="off"></div>
<div><label class="f">Mot de passe</label><div class="pw"><input type="password" name="mot_de_passe" value="{E(p.get("mot_de_passe", ""))}"><button type="button" title="Afficher">{ICONS["eye"]}</button></div></div></div>
<div><label class="f">Ce qu'il peut voir</label><select name="age_max">{opts}</select></div>
<button type="button" class="btn small danger remove">{ICONS["x"]}Supprimer</button></div></div>"""


def _tab_profiles(disabled: str) -> str:
    cards = "".join(_profile_card(p) for p in profiles.all_profiles())
    main = settings.get("profil_principal") or {}
    main_nom, main_av = main.get("nom") or config.MOTEUR_USER, main.get("avatar") or ""
    kids = ", ".join(settings.DEFAULT_KIDS_GROUPS)
    return f"""
<h1>Profils</h1><p class="sub">Un accès par personne. Les profils enfants ne voient que ce qui est de leur âge.</p>
<form method="post" action="/reglages/profils"><div class="profiles">
<div class="profile main"><div class="head"><div class="avatar">{E(main_av or main_nom[:1].upper())}</div>
<div><b>{E(main_nom)}</b><div class="hint" style="margin:0">Profil principal</div></div><span class="badge">Tout</span></div>
<div class="row"><div style="flex:3"><label class="f">Prénom</label><input type="text" name="principal_nom" value="{E(main_nom)}"></div>
<div style="flex:1"><label class="f">Avatar</label><input type="text" name="principal_avatar" value="{E(main_av)}" placeholder="🧔" maxlength="8"></div></div>
<p class="hint" style="margin:0">Accès complet et à cette page. Identifiants définis dans le fichier .env.</p></div>
{cards}
<div class="profile new">{ICONS["plus"]}<span>Ajouter un profil</span></div></div>
<p class="hint">Un profil enfant voit seulement les chaînes {E(kids)}, et les films/séries classés pour son âge (ou en animation / familial si l'âge est inconnu).</p>
<p class="hint">Les profils sont partagés avec IPTVNFO : ce que tu changes ici apparaît dans l'appli, et l'inverse.</p>
<div class="savebar"><button class="btn"{disabled}>{ICONS["check"]}Enregistrer les profils</button></div></form>
<template id="tpl-profile">{_profile_card({})}</template>"""


def _nuvio_panel() -> str:
    """Adresses de l'addon, une par profil (relues à chaque ouverture de l'onglet)."""
    rows = [(settings.get("profil_principal", {}).get("nom") or config.MOTEUR_USER, "Principal", config.MOTEUR_USER, config.MOTEUR_PASS)]
    rows += [(p.get("nom") or p["identifiant"], f"-{p['age_max']} ans" if p.get("age_max") not in (None, "") else "Adulte",
              p["identifiant"], p["mot_de_passe"]) for p in profiles.all_profiles()]
    lines = ""
    for name, kind, user, pwd in rows:
        url = stremio.url_for(user, pwd)
        shown = stremio.url_for(user, "MASQUE").replace("MASQUE", "••••••")
        lines += (f'<div class="entry"><div class="what"><div class="t"><b>{E(name)}</b>'
                  f'<span class="badge{" kid" if kind.startswith("-") else ""}">{E(kind)}</span></div><div class="d">{E(shown)}</div></div>'
                  f'<button type="button" class="btn small ghost" data-copy="{E(url)}">Copier</button></div>')
    return f"""<div class="panelhead"><p class="hint">Dans Nuvio ou Stremio : Addons → ajouter un addon → colle l'adresse du profil.
Tu obtiens les chaînes du direct, sans les films ni les séries ; un profil enfant ne voit que ses chaînes.
La liste suit tes profils. Après un changement de mot de passe, remplace l'adresse dans Nuvio.
Garde ces adresses pour toi : elles contiennent le mot de passe du profil.</p></div>
<div class="entries">{lines}</div>"""


@router.get("/reglages/nuvio", response_class=HTMLResponse, dependencies=[Depends(_admin)])
async def nuvio_panel():
    return HTMLResponse(_nuvio_panel(), headers={"Cache-Control": "no-store"})


KIND_LABEL = {"live": "Chaîne", "vod": "Film", "series": "Série"}


def _state(r, forces: dict) -> tuple[str, str]:
    """(classe, texte) de l'état d'un élément du catalogue."""
    key = f"{r['type']}:{r['id']}"
    if key in forces.get("masquer", []):
        return "kid", "Masqué (ton choix)"
    if r["status"] == "dead":
        return "bad", "En panne"
    if r["keep"]:
        return "", "Gardé (ton choix)" if key in forces.get("garder", []) else "Gardé"
    lang = r["probe_lang"] or r["lang"]
    return "kid", "Retiré : autre langue ou VOSTFR" if lang == "other" else "Retiré : langue incertaine"


def _search_html(q: str, disabled: str) -> str:
    if not q:
        return ""
    from urllib.parse import quote
    with db.session() as conn:
        rows = conn.execute(
            "SELECT s.type, s.id, s.name, s.lang, s.probe_lang, s.status, s.keep, s.raw, c.name AS cat, t.data "
            "FROM streams s LEFT JOIN categories c ON c.type = s.type AND c.id = s.category_id "
            "LEFT JOIN tmdb t ON t.type = s.type AND t.id = s.id "
            "WHERE s.name LIKE ? OR json_extract(t.data, '$.title') LIKE ? "
            "ORDER BY s.keep DESC, s.type, s.name LIMIT 40",
            (f"%{q}%", f"%{q}%"),
        ).fetchall()
    if not rows:
        return '<div class="empty">Rien trouvé dans le catalogue du fournisseur.</div>'
    forces = settings.get("forces", {})
    cards = []
    for r in rows:
        cur = json.loads(r["data"]) if r["data"] else None
        raw = json.loads(r["raw"])
        img = (cur or {}).get("poster") or raw.get("stream_icon") or raw.get("cover") or ""
        poster = f'<img src="{E(img)}" alt="" loading="lazy">' if img else '<div class="noposter">—</div>'
        cls, state = _state(r, forces)
        key = f"{r['type']}:{r['id']}"
        hid = f'<input type="hidden" name="type" value="{r["type"]}"><input type="hidden" name="id" value="{E(r["id"])}">'
        acts = []
        if key in forces.get("masquer", []) or key in forces.get("garder", []):
            acts.append(f'<button class="btn small ghost" name="choix" value="annuler"{disabled}>Annuler mon choix</button>')
        elif r["keep"]:
            acts.append(f'<button class="btn small danger" name="choix" value="masquer"{disabled}>Masquer</button>')
        elif r["status"] != "dead":
            acts.append(f'<button class="btn small ghost" name="choix" value="garder"{disabled}>Garder quand même</button>')
        if r["status"] == "dead":
            acts.append(f'<button class="btn small ghost" formaction="/reglages/reactiver"{disabled}>Retester</button>')
        fiche = ""
        if r["type"] in ("vod", "series"):
            cur_txt = f'Fiche : {cur["title"]} ({cur["year"]})' if cur else "Aucune fiche associée"
            link = f'https://www.themoviedb.org/search?query={quote(cur["title"] if cur else r["name"])}'
            fiche = f"""<div class="prov" style="margin-top:6px">{E(cur_txt)}</div>
<form method="post" action="/reglages/tmdb" style="margin-top:8px">{hid}
<input type="number" name="tmdb_id" placeholder="N° TMDB" inputmode="numeric"{disabled}>
<button class="btn small"{disabled}>Corriger la fiche</button>
<a class="btn small ghost" href="{E(link)}" target="_blank" rel="noopener">{ICONS["search"]}TMDB</a></form>"""
        cards.append(f"""<div class="fiche">{poster}<div class="info">
<div class="row" style="flex-wrap:wrap;gap:6px"><span class="tag" style="flex:0 0 auto">{KIND_LABEL[r["type"]]}</span>
<span class="badge {cls}" style="flex:0 0 auto">{E(state)}</span></div>
<div class="cur">{E(r["name"])}</div><div class="prov">Catégorie du fournisseur : {E(r["cat"] or "—")}</div>
<form method="post" action="/reglages/forcer" style="margin-top:8px">{hid}{"".join(acts)}</form>{fiche}</div></div>""")
    more = '<p class="hint">Seuls les 40 premiers résultats sont affichés : précise ta recherche.</p>' if len(rows) == 40 else ""
    return '<div class="results">' + "".join(cards) + "</div>" + more


def _wishes_html(disabled: str) -> str:
    items = []
    for i, w in enumerate(extras.wishes()):
        kind = "Série" if w["type"] == "series" else "Film"
        label = f'{w["titre"]}{f" ({w["annee"]})" if w.get("annee") else ""}'
        state = (f'<span class="badge">Disponible : {E(w["trouve"]["nom"])}</span>' if w.get("trouve")
                 else '<span class="badge kid">En attente</span>')
        items.append(f"""<div class="item"><span class="tag">{kind}</span><span class="name">{E(label)}</span>{state}
<form method="post" action="/reglages/souhaits" style="margin:0"><input type="hidden" name="supprimer" value="{i}">
<button class="mv del" title="Retirer"{disabled}>{ICONS["x"]}</button></form></div>""")
    lst = '<div class="list" style="margin-top:14px">' + "".join(items) + "</div>" if items else ""
    return f"""<div class="card"><h2>Liste de souhaits</h2>
<p class="hint">Un film ou une série absent du catalogue ? Ajoute-le : tu reçois une alerte ntfy dès qu'il arrive.</p>
<form method="post" action="/reglages/souhaits" class="row">
<div style="flex:1 1 100%"><input type="text" name="titre" placeholder="Titre exact, ex. Dune : Deuxième partie" required{disabled}></div>
<div style="flex:1;min-width:90px"><input type="text" name="annee" placeholder="Année" inputmode="numeric" maxlength="4"{disabled}></div>
<div style="flex:1;min-width:110px"><select name="type"{disabled}><option value="vod">Film</option><option value="series">Série</option></select></div>
<div style="flex:0 0 auto"><button class="btn"{disabled}>{ICONS["plus"]}Ajouter</button></div></form>{lst}</div>"""


def _tab_recherche(q: str, disabled: str) -> str:
    return f"""
<h1>Recherche</h1><p class="sub">Retrouve une chaîne, un film ou une série, vois son état et décide toi-même.</p>
<div class="card"><form method="get" action="/reglages#recherche" class="add" style="margin:0">
<input type="search" name="q" value="{E(q)}" placeholder="Nom d'une chaîne, d'un film ou d'une série"><button class="btn">{ICONS["search"]}Chercher</button></form>
<p class="hint" style="margin:12px 0 0">Tout le catalogue du fournisseur est cherché, même ce qui a été retiré.
« Garder quand même » et « Masquer » s'appliquent tout de suite à tes applis.</p></div>
{_search_html(q, disabled)}
{_wishes_html(disabled)}"""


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
<p class="sub">Vidéos et chaînes retirées après deux échecs à 12 h d'intervalle. « Retester » les remet en service jusqu'au prochain test.</p>
<div class="card">{body}</div>"""


def _tab_params(disabled: str, dead: int) -> str:
    count = f'<span class="count">{dead}</span>' if dead else ""
    return f"""<h1>Paramètres</h1><p class="sub">Tes codes et tes clés restent sur ton NAS (et sur le miroir de secours).</p>
""" + _subtabs([
        ("abonnements", "server", "Mes Abonnements", "", _subs_panel(disabled)),
        ("services", "star", "Mes Services", "", _services_panel(disabled)),
        ("nuvio", "tv", "Addon Nuvio", "", _nuvio_panel()),
        ("sauvegardes", "check", "Sauvegardes", "", _backups_card(disabled)),
        ("pannes", "alert", "Pannes", count, _tab_dead(disabled)),
    ])


def _subs() -> list[dict]:
    """Abonnements affichés : le principal (n° 0) puis les autres."""
    out = []
    if config.provider_ready():
        out.append({"n": 0, "nom": settings.get("nom_principal") or "Principal",
                    "url": config.PROVIDER_URL, "identifiant": config.PROVIDER_USER})
    for a in settings.get("abonnements", []) or []:
        out.append({"n": int(a["n"]), "nom": a.get("nom") or "", "url": a["url"], "identifiant": a["identifiant"]})
    return out


def _subs_panel(disabled: str) -> str:
    from urllib.parse import urlparse
    subs, rows = _subs(), ""
    for a in subs:
        n = a["n"]
        info = sources.user_info(n)
        fin = f"jusqu'au {sources._date(info.get('exp_date'))}" if str(info.get("exp_date") or "0") != "0" else \
            "sans date de fin" if info else "pas encore vérifié"
        cls, etat = ("bad", "Expiré") if sources.expired(n) else ("kid", "Bloqué") if sources.blocked(n) else \
            ("", "Actif") if info else ("kid", "À vérifier")
        main = '<span class="tag">Principal</span>' if not n and a["nom"] != "Principal" else ""
        warn = f"Supprimer l'abonnement « {a['nom']} » ? Ses chaînes, films et séries seront retirés du moteur."
        if not n:
            warn += (f" « {subs[1]['nom']} » deviendra l'abonnement principal." if len(subs) > 1
                     else " C'est ton seul abonnement : tes applis n'auront plus rien à afficher.")
        cons = f' · {E(str(info["max_connections"]))} connexion(s)' if info.get("max_connections") else ""
        rows += f"""<div class="entry"><div class="what"><div class="t"><b>{E(a["nom"])}</b>{main}<span class="badge {cls}">{etat}</span></div>
<div class="d">{E(urlparse(a["url"]).netloc or a["url"])}</div><div class="d">{E(fin)}{cons}</div></div>
<button type="button" class="ico" title="Modifier" aria-label="Modifier {E(a["nom"])}" data-edit-sub data-n="{n}" data-nom="{E(a["nom"])}" data-url="{E(a["url"])}" data-identifiant="{E(a["identifiant"])}"{disabled}>{ICONS["pencil"]}</button>
<form method="post" action="/reglages/abonnements/retirer" data-confirm="{E(warn)}"><input type="hidden" name="n" value="{n}">
<button class="ico del" title="Supprimer" aria-label="Supprimer {E(a["nom"])}"{disabled}>{ICONS["trash"]}</button></form></div>"""
    rows = rows or '<div class="empty">Aucun abonnement. Ajoute le premier avec le bouton ci-dessus.</div>'
    return f"""<div class="panelhead"><p class="hint">Plusieurs abonnements sont fusionnés sans doublons, et chacun sert de secours à l'autre.</p>
<button type="button" class="btn" id="subadd"{disabled}>{ICONS["plus"]}Ajouter un abonnement</button></div>
<div class="entries">{rows}</div>
<dialog id="subdlg" class="dlg"><form method="post" action="/reglages/abonnements/ajouter" data-busy>
<h2></h2><input type="hidden" name="n" value="">
<div class="fields">
<div class="paste"><label class="f" for="s-lien">Coller le lien du fournisseur (remplit les champs)</label><input type="text" id="s-lien" placeholder="http://abc.tv:8080/get.php?username=…" autocapitalize="off" autocomplete="off"></div>
<div><label class="f" for="s-nom">Nom</label><input type="text" id="s-nom" name="nom" maxlength="40" placeholder="ex. Abonnement 2"></div>
<div><label class="f" for="s-url">Adresse du serveur</label><input type="text" id="s-url" name="url" placeholder="http://abc.tv:8080" autocapitalize="off" required></div>
<div><label class="f" for="s-id">Identifiant</label><input type="text" id="s-id" name="identifiant" autocapitalize="off" autocomplete="off" required></div>
<div><label class="f" for="s-mdp">Mot de passe</label><div class="pw"><input type="password" id="s-mdp" name="mot_de_passe" autocomplete="new-password"><button type="button" title="Afficher">{ICONS["eye"]}</button></div></div>
</div><p class="hint out" role="status"></p>
<div class="dlgbar"><button type="button" class="btn ghost" data-close>Annuler</button><button type="button" class="btn ghost" data-test>Tester</button>
<button class="btn">Enregistrer</button></div></form></dialog>"""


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


def _services_panel(disabled: str) -> str:
    rows = ""
    for sid, name, desc, link, ph in SERVICES:
        on = bool(_key_value(sid))
        state = '<span class="badge">Configuré</span>' if on else '<span class="badge kid">Non configuré</span>'
        trash = f"""<form method="post" action="/reglages/cles/supprimer" data-confirm="{E(f"Supprimer la clé {name} ?")}"><input type="hidden" name="service" value="{sid}">
<button class="ico del" title="Supprimer" aria-label="Supprimer {E(name)}"{disabled}>{ICONS["trash"]}</button></form>""" if on else ""
        rows += f"""<div class="entry"><div class="what"><div class="t"><b>{E(name)}</b>{state}</div><div class="d">{E(desc)}</div></div>
<button type="button" class="ico" title="Modifier" aria-label="Modifier {E(name)}" data-edit-key data-service="{sid}" data-nom="{E(name)}" data-lien="{link}" data-ph="{E(ph)}" data-on="{int(on)}"{disabled}>{ICONS["pencil"]}</button>{trash}</div>"""
    return f"""<div class="panelhead"><p class="hint">Services facultatifs utilisés par le moteur.</p></div>
<div class="entries">{rows}</div>
<dialog id="keydlg" class="dlg"><form method="post" action="/reglages/cles" data-busy>
<h2></h2><input type="hidden" name="service" value="">
<div class="fields"><div><label class="f" for="k-val"></label><div class="pw"><input type="password" id="k-val" name="valeur" autocapitalize="off" autocomplete="off"><button type="button" title="Afficher">{ICONS["eye"]}</button></div></div></div>
<p class="hint"><a href="" target="_blank" rel="noopener">Obtenir la clé ou l'adresse</a></p><p class="hint out" role="status"></p>
<div class="dlgbar"><button type="button" class="btn ghost" data-close>Annuler</button><button type="button" class="btn ghost" data-test>Tester</button>
<button class="btn">Enregistrer</button></div></form></dialog>"""


def _backups_card(disabled: str) -> str:
    rows = "".join(
        f'<div class="item"><span class="name">{E(time.strftime("%d/%m/%Y à %H:%M", time.localtime(b["date"])))}</span>'
        f'<span class="tag">{b["taille"] // 1024} Ko</span>'
        f'<a class="btn small ghost" href="/reglages/sauvegarde/{E(b["nom"])}">Télécharger</a></div>'
        for b in extras.backups()[:7]
    ) or '<div class="empty">Aucune sauvegarde pour l\'instant.</div>'
    return f"""<div class="card"><h2>Sauvegardes</h2>
<p class="hint">Chaque jour, le moteur sauvegarde tes réglages, profils, souhaits, fiches TMDB et notes (14 jours gardés).
Télécharge-en une de temps en temps pour la garder ailleurs.</p>
<div class="list">{rows}</div>
<div class="savebar" style="margin-top:14px"><form method="post" action="/reglages/sauvegarde" style="margin:0">
<button class="btn ghost"{disabled}>{ICONS["check"]}Sauvegarder maintenant</button></form></div>
<form method="post" action="/reglages/restaurer" enctype="multipart/form-data" style="margin-top:16px"
 onsubmit="return confirm('Remplacer tes réglages actuels par cette sauvegarde ? (L\\'état actuel est sauvegardé avant.)')">
<label class="f">Restaurer une sauvegarde (.zip)</label>
<div class="add" style="margin:0"><input type="file" name="fichier" accept=".zip" required{disabled}>
<button class="btn danger"{disabled}>Restaurer</button></div></form></div>"""


def _dead_count() -> int:
    with db.session() as conn:
        return conn.execute("SELECT COUNT(*) FROM streams WHERE status = 'dead'").fetchone()[0]


@router.get("/reglages/diagnostic", response_class=PlainTextResponse, dependencies=[Depends(_admin)])
async def play_diagnostic(chaine: str = "TF1"):
    """Teste depuis le NAS la lecture d'une chaîne comme le font les lecteurs (Nuvio, IPTVNFO) :
    vérification du lien (HEAD), puis début de lecture (GET), avec plusieurs « User-Agent »."""
    import httpx
    from . import stremio
    _, items = cache.structured("live", "")
    q = rules.norm(chaine)
    it = next((x for x in items if rules.norm(x.get("name", "")) == q), None) or \
        next((x for x in items if q in rules.norm(x.get("name", ""))), None)
    if not it:
        return f"Chaîne « {chaine} » introuvable."
    versions = it.get("qualites") or [{"stream_id": it["stream_id"], "qualite": it.get("qualite") or "Standard"}]
    agents = {"Nuvio (ExoPlayer)": "ExoPlayerLib/2.19.1", "VLC": "VLC/3.0.20 LibVLC/3.0.20", "Navigateur": "Mozilla/5.0"}
    out = [f"Chaîne : {it['name']}", ""]

    def run():
        for v in versions[-1:] + versions[:1]:  # la plus légère (SD) et celle par défaut
            for fmt in ("m3u8", "ts"):
                url = provider.stream_url("live", f"{v['stream_id']}.{fmt}")
                out.append(f"— {v['qualite']} en {fmt.upper()}")
                for name, ua in agents.items():
                    line = f"   {name:18}"
                    try:
                        with httpx.Client(timeout=15, follow_redirects=True, headers={"User-Agent": ua}) as c:
                            h = c.head(url)
                            line += f" HEAD {h.status_code}"
                            with c.stream("GET", url) as g:
                                hops = " → ".join(str(r.status_code) for r in g.history) or "direct"
                                first = next(g.iter_bytes(), b"")[:16] if g.status_code == 200 else b""
                                kind = "playlist HLS" if first.startswith(b"#EXTM3U") else "vidéo" if first else ""
                                line += f" | GET {g.status_code} ({hops}, arrivée en {g.url.scheme}) {kind}"
                    except Exception as e:
                        line += f" | erreur : {provider.redact(str(e))[:80]}"
                    out.append(line)
                    time.sleep(2)  # ménage le fournisseur
            out.append("")
    await asyncio.to_thread(run)
    out.append("HEAD = vérification du lien, GET = lecture. 200 = OK ; 405 = méthode refusée ; 403/401 = refusé.")
    return provider.redact("\n".join(out))


@router.get("/reglages", response_class=HTMLResponse, dependencies=[Depends(_admin)])
async def page(msg: str = "", q: str = ""):
    disabled = " disabled" if config.MODE == "miroir" else ""
    banner = ('<div class="banner">Tu es sur le <b>miroir de secours</b> (VPS) : lecture seule. '
              'Les réglages se modifient sur le NAS.</div>' if disabled else "")
    toast = f'<div class="toast">{E(msg)}</div>' if msg else ""
    dead = _dead_count()
    tabs = [
        ("accueil", "home", "Accueil", ""),
        ("rangement", "tv", "Rangement", ""),
        ("profils", "users", "Profils", ""),
        ("recherche", "search", "Recherche", ""),
        ("parametres", "gear", "Paramètres", '<span class="count">!</span>' if not config.provider_ready()
         else f'<span class="count">{dead}</span>' if dead else ""),
    ]
    nav = "".join(f'<a href="#{k}" data-tab="{k}">{ICONS[i]}<span>{label}</span>{extra}</a>' for k, i, label, extra in tabs)
    nav += f'<a href="/deconnexion" class="logout">{ICONS["logout"]}<span>Quitter</span></a>'
    sections = {
        "accueil": _tab_home(disabled),
        "rangement": _tab_rangement(disabled),
        "profils": _tab_profiles(disabled),
        "recherche": _tab_recherche(q, disabled),
        "parametres": _tab_params(disabled, dead),
    }
    body = "".join(f'<section class="tab" id="tab-{k}">{v}</section>' for k, v in sections.items())
    return HTMLResponse(f"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#0f1115">
<title>Moteur IPTV</title><style>{CSS}</style></head><body>
<div class="app"><nav class="side">{_brand()}{nav}</nav>
<main>{_brand("brand mhead")}{banner}{body}</main></div>{toast}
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
        "notes": (lambda: mdblist.run(200), "Récupération des notes lancée (200 titres)."),
        "plateformes": (lambda: platforms.run(force=True), "Mise à jour des plateformes lancée : une dizaine de minutes."),
        "rapport": (lambda: extras.weekly_report(force=True), "Rapport envoyé sur ton téléphone (ntfy)."),
    }
    if what not in jobs:
        return _back("Action inconnue.")
    fn, msg = jobs[what]
    await _background(fn)
    return _back(msg, "rangement/plateformes" if what == "plateformes" else "accueil")


@router.post("/reglages/ordre", dependencies=[Depends(_admin), Depends(_writable)])
async def save_order(request: Request):
    _write("ordre_chaines.txt", (await request.form()).get("texte", ""))
    await asyncio.to_thread(cache.rebuild)
    return _back("Chaînes TNT enregistrées.", "rangement/tnt")


@router.post("/reglages/radios", dependencies=[Depends(_admin), Depends(_writable)])
async def save_radios(request: Request):
    _write("radios.txt", (await request.form()).get("texte", ""))

    def refresh():
        refdata.refresh()
        cache.rebuild()
    await _background(refresh)
    return _back("Radios enregistrées : logos et flux en cours de mise à jour.", "rangement/radios")


@router.post("/reglages/mots", dependencies=[Depends(_admin), Depends(_writable)])
async def save_words(request: Request):
    text = (await request.form()).get("texte", "")
    settings.put("mots_cles", [w.strip() for w in text.splitlines() if w.strip()])

    def apply():
        with db.session() as conn:
            db.recompute(conn, "live")
        cache.rebuild()
    await asyncio.to_thread(apply)
    return _back("Thématiques enregistrées.", "rangement/mots")


@router.post("/reglages/profils", dependencies=[Depends(_admin), Depends(_writable)])
async def save_profiles(request: Request):
    form = await request.form()
    now = int(time.time() * 1000)
    old = {p["id"]: p for p in profiles.all_profiles()}
    pids, names, avatars = form.getlist("pid"), form.getlist("nom"), form.getlist("avatar")
    ids, pwds, ages = form.getlist("identifiant"), form.getlist("mot_de_passe"), form.getlist("age_max")
    out, seen = [], {config.MOTEUR_USER}
    for pid, n, av, u, pw, age in zip(pids, names, avatars, ids, pwds, ages):
        n, u, pw = n.strip(), u.strip(), pw.strip()
        if not (n or u):
            continue
        if not u or not pw or u in seen:  # identifiants créés tout seuls
            u2, pw2 = profiles.credentials(n, seen)
            u, pw = (u if u and u not in seen else u2), (pw or pw2)
        seen.add(u)
        p = {"id": pid or secrets.token_hex(6), "nom": n or u, "avatar": av.strip()[:8], "identifiant": u,
             "mot_de_passe": pw, "age_max": int(age) if age.isdigit() else None}
        before = old.get(p["id"], {})
        same = all(before.get(k) == p[k] for k in ("nom", "avatar", "age_max")) and before
        p["maj"] = before.get("maj", now) if same else now
        out.append(p)
    tomb = dict(settings.get("profils_supprimes", {}) or {})
    for pid in set(old) - {p["id"] for p in out}:  # supprimés : l'appli les supprimera aussi
        tomb[pid] = now
    settings.put("profils", out)
    settings.put("profils_supprimes", tomb)
    main = dict(settings.get("profil_principal") or {})
    mn, ma = str(form.get("principal_nom", "")).strip()[:30], str(form.get("principal_avatar", "")).strip()[:8]
    if (mn, ma) != (main.get("nom", config.MOTEUR_USER), main.get("avatar", "")):
        settings.put("profil_principal", {"nom": mn or config.MOTEUR_USER, "avatar": ma, "maj": now})
    await asyncio.to_thread(cache.rebuild)
    return _back(f"{len(out)} profil(s) enregistré(s).", "profils")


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
    return _back("Flux remis en service : il sera retesté cette nuit.", "parametres/pannes")


@router.post("/reglages/tmdb", dependencies=[Depends(_admin), Depends(_writable)])
async def fix_tmdb(request: Request):
    form = await request.form()
    tid = (form.get("tmdb_id") or "").strip()
    if not tid.isdigit():
        return _back("Numéro TMDB invalide.", "recherche")
    if not tmdb.enabled():
        return _back("Clé TMDB absente : ajoute-la dans Paramètres › Mes Services.", "recherche")
    data = await asyncio.to_thread(tmdb.fix, form.get("type"), form.get("id"), int(tid))
    return _back(f"Fiche corrigée : {data['title']} ({data['year']})." if data else "Numéro TMDB introuvable.", "recherche")


# ---------------------------------------------------------------- connexion

def _login_page(error: str = "") -> HTMLResponse:
    err = f'<div class="err">{E(error)}</div>' if error else ""
    return HTMLResponse(f"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#0f1115">
<title>Connexion · Moteur IPTV</title><style>{CSS}
.login{{min-height:100vh;display:grid;place-items:center;padding:20px}}
.login .card{{width:100%;max-width:380px;padding:28px}}
.login .brand{{display:flex!important;justify-content:center;padding:0 0 14px}}

.login .sub{{text-align:center}}
.login .fields{{display:grid;gap:14px;margin-top:8px}}
.login .btn{{width:100%;justify-content:center;padding:12px}}
.err{{background:rgba(255,107,107,.12);border:1px solid rgba(255,107,107,.35);color:#ffb3b3;
  border-radius:10px;padding:10px 12px;font-size:14px}}
</style></head><body><div class="login"><div class="card">
{_brand("brand big")}
<p class="sub">Connecte-toi pour gérer ton catalogue.</p>
<form method="post" action="/connexion" class="fields">{err}
<div><label class="f" for="u">Identifiant</label><input type="text" id="u" name="identifiant" autocomplete="username" autocapitalize="off" required autofocus></div>
<div><label class="f" for="p">Mot de passe</label><div class="pw"><input type="password" id="p" name="mot_de_passe" autocomplete="current-password" required>
<button type="button" title="Afficher" onclick="const i=document.getElementById('p');i.type=i.type==='password'?'text':'password'">{ICONS["eye"]}</button></div></div>
<button class="btn">Se connecter</button></form></div></div></body></html>""")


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


def _codes(form) -> tuple[str, str, str]:
    """Adresse, identifiant et mot de passe du formulaire (un lien complet collé est accepté)."""
    from urllib.parse import parse_qs, urlparse
    url = str(form.get("url", "")).strip()
    user, pwd = str(form.get("identifiant", "")).strip(), str(form.get("mot_de_passe", "")).strip()
    if "username=" in url:
        u = urlparse(url)
        q = parse_qs(u.query)
        user = (q.get("username") or [user])[0]
        pwd = (q.get("password") or [pwd])[0]
        url = f"{u.scheme}://{u.netloc}"
    return url.rstrip("/"), user, pwd


def _saved_codes(n: str) -> tuple[str, str, str] | None:
    """Codes enregistrés de l'abonnement n (0 = principal), ou None s'il n'existe pas."""
    if n == "0":
        return (config.PROVIDER_URL, config.PROVIDER_USER, config.PROVIDER_PASS) if config.provider_ready() else None
    a = next((a for a in settings.get("abonnements", []) or [] if str(a["n"]) == n), None)
    return (a["url"], a["identifiant"], a["mot_de_passe"]) if a else None


def _full_sync() -> None:
    while sync.running():  # une synchro est déjà en cours avec les anciens codes : on passe juste après
        time.sleep(5)
    sync.run()
    epg.build()
    tmdb.run()


def _set_main(url: str, user: str, pwd: str) -> None:
    """Change l'abonnement principal ; l'état de blocage de l'ancien ne le concerne plus."""
    settings.put("fournisseur", {"url": url, "identifiant": user, "mot_de_passe": pwd})
    health.clear_blocked()
    with db.session() as conn:
        conn.execute("DELETE FROM meta WHERE key IN ('fournisseur_etat', 'user_info')")


@router.post("/reglages/fournisseur/test", dependencies=[Depends(_admin)])
async def test_provider(request: Request):
    form = await request.form()
    url, user, pwd = _codes(form)
    old = _saved_codes(str(form.get("n", "")))
    ok, msg, _ = await _check_provider(url, user, pwd or (old[2] if old else ""))
    return {"ok": ok, "message": msg}


# ---------------------------------------------------------------- autres abonnements

@router.post("/reglages/plateformes", dependencies=[Depends(_admin), Depends(_writable)])
async def save_platforms(request: Request):
    form = await request.form()
    order = [k for k in form.getlist("plat_ordre") if k in platforms.NAMES]
    visible = set(form.getlist("plat_visible"))
    settings.put("plateformes", {"ordre": order, "masquees": [k for k in order if k not in visible]})
    await asyncio.to_thread(cache.rebuild)
    return _back("Plateformes enregistrées.", "rangement/plateformes")


SUBS_TAB = "parametres/abonnements"


@router.post("/reglages/abonnements/ajouter", dependencies=[Depends(_admin), Depends(_writable)])
async def add_subscription(request: Request):
    form = await request.form()
    url, user, pwd = _codes(form)
    name = str(form.get("nom", "")).strip()[:40]
    ok, msg, _ = await _check_provider(url, user, pwd)
    if not ok:
        return _back(f"Non ajouté : {msg}", SUBS_TAB)
    if any(a["url"] == url and a["identifiant"] == user for a in _subs()):
        return _back("Cet abonnement est déjà enregistré.", SUBS_TAB)
    if not config.provider_ready():  # le premier devient le principal
        _set_main(url, user, pwd)
        settings.put("nom_principal", name or "Principal")
    else:
        subs = list(settings.get("abonnements", []) or [])
        n = max([int(a["n"]) for a in subs] + [0]) + 1
        subs.append({"n": n, "nom": name or f"Abonnement {n + 1}", "url": url, "identifiant": user, "mot_de_passe": pwd})
        settings.put("abonnements", subs)
    await _background(_full_sync)
    return _back("Abonnement ajouté. Son contenu arrive dans quelques minutes.", SUBS_TAB)


@router.post("/reglages/abonnements/modifier", dependencies=[Depends(_admin), Depends(_writable)])
async def edit_subscription(request: Request):
    form = await request.form()
    n = str(form.get("n", ""))
    old = _saved_codes(n)
    if not old:
        return _back("Abonnement introuvable.", SUBS_TAB)
    url, user, pwd = _codes(form)
    new = (url, user, pwd or old[2])  # mot de passe laissé vide = inchangé
    changed = new != old
    if changed:
        ok, msg, _ = await _check_provider(*new)
        if not ok:
            return _back(f"Non enregistré : {msg}", SUBS_TAB)
        if any(str(a["n"]) != n and (a["url"], a["identifiant"]) == new[:2] for a in _subs()):
            return _back("Cet abonnement est déjà enregistré.", SUBS_TAB)
    name = str(form.get("nom", "")).strip()[:40]
    if n == "0":
        settings.put("nom_principal", name or "Principal")
        if changed:
            _set_main(*new)
    else:
        subs = [dict(a) for a in settings.get("abonnements", []) or []]
        for a in subs:
            if str(a["n"]) == n:
                a.update({"nom": name or a.get("nom") or f"Abonnement {int(n) + 1}",
                          "url": new[0], "identifiant": new[1], "mot_de_passe": new[2]})
        settings.put("abonnements", subs)
        if changed:
            with db.session() as conn:
                conn.execute("DELETE FROM meta WHERE key IN (?, ?)", (f"user_info_{n}", f"src_etat_{n}"))
    if not changed:
        await _background(cache.rebuild)  # le nom apparaît dans le choix des qualités
        return _back("Nom enregistré.", SUBS_TAB)
    await _background(_full_sync)
    return _back("Abonnement modifié. Synchronisation en cours : quelques minutes.", SUBS_TAB)


@router.post("/reglages/abonnements/retirer", dependencies=[Depends(_admin), Depends(_writable)])
async def remove_subscription(request: Request):
    n = str((await request.form()).get("n", ""))
    if not _saved_codes(n):
        return _back("Abonnement introuvable.", SUBS_TAB)
    if sync.running():
        return _back("Une synchronisation est en cours : réessaie dans quelques minutes.", SUBS_TAB)
    subs = list(settings.get("abonnements", []) or [])
    first = subs[0] if n == "0" and subs else None
    if n != "0":
        settings.put("abonnements", [a for a in subs if str(a["n"]) != n])
    elif first:  # le suivant devient le principal ; ses numéros actuels restent valables jusqu'à la fin de la synchro
        info = db.get_meta(f"user_info_{first['n']}")
        settings.put("abonnements", subs[1:])
        _set_main(first["url"], first["identifiant"], first["mot_de_passe"])
        settings.put("nom_principal", first.get("nom") or "Principal")
        if info:
            with db.session() as conn:
                db.set_meta(conn, "user_info", info)
    else:
        _set_main("", "", "")
        settings.put("nom_principal", "")
    with db.session() as conn:
        conn.execute("DELETE FROM streams WHERE src = ?", (int(n),))
        conn.execute("DELETE FROM categories WHERE src = ?", (int(n),))
        if n != "0":
            conn.execute("DELETE FROM meta WHERE key IN (?, ?)", (f"user_info_{n}", f"src_etat_{n}"))
    await asyncio.to_thread(cache.rebuild)
    if first:
        await _background(_full_sync)
        return _back(f"Abonnement supprimé. « {first.get('nom')} » est maintenant le principal.", SUBS_TAB)
    return _back("Abonnement supprimé.", SUBS_TAB)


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
    service = str(form.get("service", ""))
    value = str(form.get("valeur", "")).strip()
    if not value and service in {sid for sid, *_ in SERVICES}:
        value = _key_value(service)  # champ laissé vide : on teste la clé enregistrée
    ok, msg = await _check_key(service, value)
    return {"ok": ok, "message": msg}


@router.post("/reglages/cles", dependencies=[Depends(_admin), Depends(_writable)])
async def save_key(request: Request):
    form = await request.form()
    service, value = str(form.get("service", "")), str(form.get("valeur", "")).strip()
    if service not in {sid for sid, *_ in SERVICES}:
        return _back("Service inconnu.", "parametres/services")
    if not value or value == _key_value(service):
        return _back("Rien à changer.", "parametres/services")
    settings.put("cles", {**(settings.get("cles") or {}), service: value})
    if service == "tmdb":
        def fill():
            tmdb.run()
            platforms.run()
        await _background(fill)  # nouvelle clé TMDB : on complète les fiches tout de suite
        return _back("Clé enregistrée. Les fiches TMDB sont en cours de complétion.", "parametres/services")
    return _back("Service enregistré.", "parametres/services")


@router.post("/reglages/cles/supprimer", dependencies=[Depends(_admin), Depends(_writable)])
async def delete_key(request: Request):
    service = str((await request.form()).get("service", ""))
    if service not in {sid for sid, *_ in SERVICES}:
        return _back("Service inconnu.", "parametres/services")
    settings.put("cles", {**(settings.get("cles") or {}), service: None})  # None : retirée, même si le .env en a une
    return _back("Clé supprimée.", "parametres/services")


# ---------------------------------------------------------------- rubriques, choix manuels, souhaits

@router.post("/reglages/rubriques", dependencies=[Depends(_admin), Depends(_writable)])
async def save_blocks(request: Request):
    form = await request.form()
    pref = {}
    for kind in ("vod", "series"):
        order = form.getlist(f"{kind}_ordre")
        visible = set(form.getlist(f"{kind}_visible"))
        pref[kind] = {"ordre": order, "masques": [k for k in order if k not in visible]}
    settings.put("rubriques", pref)
    await asyncio.to_thread(cache.rebuild)
    return _back("Rubriques enregistrées.", "rangement/rubriques")


@router.post("/reglages/forcer", dependencies=[Depends(_admin), Depends(_writable)])
async def force_item(request: Request):
    form = await request.form()
    kind, sid, choice = str(form.get("type")), str(form.get("id")), str(form.get("choix"))
    if kind not in ("live", "vod", "series"):
        return _back("Élément inconnu.", "recherche")
    key = f"{kind}:{sid}"
    forces = settings.get("forces", {})
    forces = {"garder": [k for k in forces.get("garder", []) if k != key],
              "masquer": [k for k in forces.get("masquer", []) if k != key]}
    if choice in ("garder", "masquer"):
        forces[choice].append(key)
    settings.put("forces", forces)

    def apply():
        with db.session() as conn:
            db.recompute(conn, kind)
        cache.rebuild()
    await asyncio.to_thread(apply)
    msg = {"garder": "Gardé dans tes applis.", "masquer": "Masqué de tes applis."}.get(choice, "Choix annulé.")
    return _back(msg, "recherche")


@router.post("/reglages/souhaits", dependencies=[Depends(_admin), Depends(_writable)])
async def wishes(request: Request):
    form = await request.form()
    if form.get("supprimer") is not None:
        extras.remove_wish(int(form.get("supprimer")))
        return _back("Souhait retiré.", "recherche")
    title = str(form.get("titre", "")).strip()
    if not title:
        return _back("Indique un titre.", "recherche")
    extras.add_wish(title, str(form.get("annee", "")), str(form.get("type", "vod")))
    found = await asyncio.to_thread(extras.check_wishes)
    return _back("Bonne nouvelle : il est déjà dans le catalogue !" if found else
                 "Souhait ajouté : tu seras prévenu dès qu'il arrive.", "recherche")


# ---------------------------------------------------------------- sauvegardes

@router.post("/reglages/sauvegarde", dependencies=[Depends(_admin), Depends(_writable)])
async def backup_now():
    name = await asyncio.to_thread(extras.make_backup)
    return _back(f"Sauvegarde créée : {name}", "parametres/sauvegardes")


@router.get("/reglages/sauvegarde/{name}", dependencies=[Depends(_admin)])
async def backup_download(name: str):
    from fastapi.responses import FileResponse
    if name not in {b["nom"] for b in extras.backups()}:
        raise HTTPException(404, "Sauvegarde introuvable")
    return FileResponse(os.path.join(extras.backup_dir(), name), media_type="application/zip", filename=name)


@router.post("/reglages/restaurer", dependencies=[Depends(_admin), Depends(_writable)])
async def backup_restore(request: Request):
    form = await request.form()
    up = form.get("fichier")
    if not up or not hasattr(up, "read"):
        return _back("Choisis un fichier de sauvegarde.", "parametres/sauvegardes")
    data = await up.read()
    try:
        version = await asyncio.to_thread(extras.restore, data)
    except ValueError as e:
        return _back(str(e), "parametres/sauvegardes")

    def after():
        refdata.refresh()
        cache.rebuild()
    await _background(after)
    return _back(f"Sauvegarde restaurée (faite avec la version {version}).", "parametres/sauvegardes")

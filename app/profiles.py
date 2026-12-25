"""Profils partagés entre le moteur et IPTVNFO (dans les deux sens).

Chaque profil a un numéro (id) et une date de modification (maj) : quand les deux côtés ont changé,
la modification la plus récente gagne. Un profil supprimé laisse une trace datée, pour que l'autre côté
le supprime aussi au lieu de le recréer.
"""
import re
import secrets
import threading
import time

from . import config, settings

_lock = threading.Lock()


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "", settings_safe(name).lower())
    return s[:16] or "profil"


def settings_safe(text: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", text or "") if unicodedata.category(c) != "Mn")


def _with_ids(profils: list[dict]) -> tuple[list[dict], bool]:
    changed = False
    for p in profils:
        if not p.get("id"):
            p["id"] = secrets.token_hex(6)
            changed = True
        p.setdefault("maj", 0)
    return profils, changed


def all_profiles() -> list[dict]:
    """Profils secondaires, chacun avec son numéro (ajouté aux anciens profils au besoin)."""
    with _lock:
        profils, changed = _with_ids([dict(p) for p in settings.get("profils", [])])
        if changed:
            settings.put("profils", profils)
        return profils


def credentials(nom: str, taken: set) -> tuple[str, str]:
    """Identifiant et mot de passe d'un profil créé depuis l'appli (pour les autres applis IPTV)."""
    base = _slug(nom)
    user, i = base, 2
    while user in taken or user == config.MOTEUR_USER:
        user, i = f"{base}{i}", i + 1
    return user, secrets.token_urlsafe(6)


def state() -> dict:
    main = settings.get("profil_principal") or {}
    return {
        "principal": {"id": "principal", "nom": main.get("nom") or config.MOTEUR_USER,
                      "avatar": main.get("avatar") or "", "maj": main.get("maj", 0)},
        "profils": [{"id": p["id"], "nom": p.get("nom", ""), "avatar": p.get("avatar", ""),
                     "enfant": p.get("age_max") not in (None, ""), "age": p.get("age_max"),
                     "identifiant": p.get("identifiant", ""), "maj": p.get("maj", 0)} for p in all_profiles()],
        "supprimes": settings.get("profils_supprimes", {}) or {},
    }


def _age(v):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return None
    return min((a for a in (10, 12, 16, 18) if a >= v), default=18)


def merge(incoming: dict) -> dict:
    """Fusionne la liste envoyée par l'appli avec celle du moteur ; renvoie la liste commune."""
    changed = False
    profils = all_profiles()
    tomb = dict(settings.get("profils_supprimes", {}) or {})
    by_id = {p["id"]: p for p in profils}

    for pid, ts in (incoming.get("supprimes") or {}).items():
        try:
            ts = int(ts)
        except (TypeError, ValueError):
            continue
        if ts > int(tomb.get(pid, 0)):
            tomb[pid] = ts
            changed = True
        p = by_id.get(pid)
        if p and int(p.get("maj", 0)) <= ts:  # modifié ici après la suppression ailleurs : on le garde
            profils.remove(p)
            del by_id[pid]
            changed = True

    taken = {p.get("identifiant") for p in profils}
    sent = {str(q.get("id")) for q in incoming.get("profils") or []}
    norm = lambda n: settings_safe(str(n or "")).strip().lower()
    for q in incoming.get("profils") or []:
        pid, maj = str(q.get("id") or ""), int(q.get("maj") or 0)
        if not pid or pid == "principal" or (pid in tomb and int(tomb[pid]) >= maj):
            continue
        # Même prénom déjà ici sous un autre numéro (profil créé des deux côtés avant le partage) :
        # on ne le recrée pas, l'appli reprend le numéro du moteur
        if pid not in by_id and any(norm(p.get("nom")) == norm(q.get("nom")) and p["id"] not in sent for p in profils):
            continue
        age = _age(q.get("age")) if q.get("enfant") else None
        p = by_id.get(pid)
        if not p:
            user, pwd = credentials(q.get("nom", ""), taken)
            taken.add(user)
            p = {"id": pid, "identifiant": user, "mot_de_passe": pwd}
            profils.append(p)
            by_id[pid] = p
        elif maj <= int(p.get("maj", 0)):
            continue
        p.update({"nom": str(q.get("nom") or "Profil")[:30], "avatar": str(q.get("avatar") or "")[:8],
                  "age_max": age, "maj": maj})
        changed = True

    main_in = incoming.get("principal") or {}
    main = dict(settings.get("profil_principal") or {})
    if int(main_in.get("maj") or 0) > int(main.get("maj", 0)):
        main.update({"nom": str(main_in.get("nom") or "")[:30], "avatar": str(main_in.get("avatar") or "")[:8],
                     "maj": int(main_in["maj"])})
        settings.put("profil_principal", main)

    if changed:
        settings.put("profils", profils)
        settings.put("profils_supprimes", {k: v for k, v in tomb.items() if v > time.time() * 1000 - 90 * 86400e3})
        from . import cache
        cache.request_rebuild()
    return state()

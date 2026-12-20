# moteur-iptv

Catalogue IPTV nettoyé (français, flux testés, fiches TMDB) servi en API Xtream.
Les vidéos sont redirigées vers le fournisseur : rien ne transite par le NAS.

## Mises à jour automatiques

Chaque modification poussée sur la branche main construit une nouvelle image
(GitHub Actions -> ghcr.io/boby15000/moteur-iptv:latest). Sur le NAS et le VPS,
Watchtower la récupère dans les 5 minutes et redémarre le moteur.
Les données (dossier data/) et le .env ne sont jamais touchés.

## 1. Installation sur le NAS

Seuls deux fichiers sont nécessaires : docker-compose.yml et .env.

1. Créer /volume1/Docker/moteur-iptv
2. Y mettre docker-compose.yml et .env (rempli à partir de .env.example)
3. docker compose up -d

Page de réglages (réseau local) : http://192.168.1.171:8097/reglages

## 2. Accès extérieur + secours (Cloudflare)

Deux adresses :
- moteur-iptv.serveur-nas.stream : celle des applis, servie par le NAS ET le VPS
- moteur-nas.serveur-nas.stream : NAS uniquement (copie du miroir, réglages à distance)

Étapes (Cloudflare Zero Trust > Networks > Tunnels) :
1. Tunnel « Nas » existant : ajouter la route moteur-nas.serveur-nas.stream -> http://192.168.1.171:8097
2. Créer un nouveau tunnel « moteur » (type Cloudflared), copier son jeton dans TUNNEL_TOKEN du .env
3. Dans ce tunnel, route publique moteur-iptv.serveur-nas.stream -> http://moteur-iptv:8000
4. Le docker-compose lance le connecteur du tunnel sur le NAS

## 3. Miroir de secours sur le VPS

1. Sur le VPS : docker-compose.vps.yml + le même .env (mêmes identifiants, même TUNNEL_TOKEN)
2. docker compose -f docker-compose.vps.yml up -d

Le VPS copie le catalogue du NAS toutes les heures. Cloudflare répartit les applis
entre les deux ; si le NAS tombe, le VPS répond seul.

## Dans les applis (TiviMate, IPTVNFO...)

- Serveur : https://moteur-iptv.serveur-nas.stream
- Identifiants : MOTEUR_USER / MOTEUR_PASS, ou ceux d'un profil créé sur /reglages

## Fonctions

- Filtre français, test des flux la nuit, vérification de la langue (Whisper)
- Une entrée par chaîne / par film, bascule automatique vers une version qui répond
- Chaînes rangées (TNT, Info, Sport...), logos, radios connues, Sagas 24/7
- Films/séries : fiches TMDB, Nouveautés, Tendances, Sagas, Genres, Replays par chaîne
- Guide TV allégé (chaînes gardées, EPG_DAYS jours)
- Profils enfants filtrés par âge
- Alertes ntfy : fournisseur en panne ou bloqué, abonnement qui expire, flux morts, NAS injoignable
- Détection des blocages du fournisseur (total / partiel : limite de connexions, codes 507, 458…)
- Notes IMDb / Rotten Tomatoes (MDBList) et rubrique « Les mieux notés »
- Rubriques des films/séries ordonnables et masquables (onglet Rangement)
- Recherche dans tout le catalogue : état, « Garder quand même », « Masquer », correction de fiche
- Liste de souhaits : alerte dès qu'un titre arrive
- Rapport hebdomadaire le lundi (ntfy)
- Sauvegarde quotidienne des réglages, fiches et notes (14 jours), téléchargement et restauration
- Numéro de version et historique des modifications dans l'interface

## Admin (JSON)

/admin/status, /admin/sync, /admin/check?limit=20, /admin/tmdb?limit=50, /admin/epg
(avec ?username=...&password=... du profil principal)

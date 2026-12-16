# Weball en Python

Nouvelle version de Weball (weball.weballone.com), l'annuaire de l'écosystème WAO.
FastAPI + templates Jinja2 rendus côté serveur, base PostgreSQL `weball`, comme Digita et INES.
Le site PHP à la racine du dépôt reste en place jusqu'à la bascule.

## Structure

- `weball/catalogue.py` : les 5 groupes × 5 types (Classeur, Collection, Registre, Sélection, Guide)
  et le type de fiche INES de chaque groupe (PROFIL, RESSOURCE, INDICATION, PRODUIT, ACTION).
- `weball/db.py` : deux tables génériques. `element` porte toutes les fiches, quel que soit le type,
  avec les champs propres au type dans `donnees` (JSON). `terme` porte la taxonomie de chaque type
  (genre > catégorie, ex. Artiste > Peintre).
- `weball/main.py` : les pages. `/` accueil, `/<groupe>`, `/<groupe>/<type>` (filtres `?genre=` et
  `?categorie=`), `/<groupe>/<type>/<slug>` fiche, `/recherche?q=`. Les anciennes URL PHP
  (`/personnalite`, `/personnalite_detail?id=6`) redirigent en 301 vers les nouvelles.
- `weball/fiches.py` : le plan de chaque fiche, repris des fiches détaillées du PHP. Personnalité :
  naissance et âge, décès, statut, biographie, œuvres, citations, anecdotes, influence, galerie, vidéos,
  documentaires, livres, produits, chronologie, événements, lieux, fondations, distinctions, sources.
  Autorité : dirigeant, création, effectifs, CA, coordonnées et contact presse, historique, missions et
  valeurs, réalisations, chiffres clés, comité de direction, carte OpenStreetMap, informations légales,
  réseaux sociaux. Un champ que le plan ne connaît pas s'affiche quand même (« En bref » ou fin de fiche).
- `tools/import_mysql_dump.py` : importe un export mysqldump de l'ancienne base `weballone`
  sans serveur MySQL. Les tables de comptes (`users`, `user_services`) sont ignorées et les
  coordonnées des personnes (e-mail, téléphone) ne sont jamais publiées.
- `weball/membres.py` : connexion des membres avec leur compte WAO (« Se connecter avec INES », comme
  DIGITA et MultiProShop) et session signée. Weball ne garde aucun compte. Un membre connecté propose
  une fiche (`/proposer`) ou une correction (lien « Proposer une correction » sur chaque fiche) et suit
  ses envois sur `/mes-propositions`. Les modérateurs (identifiants INES dans `WEBALL_MODERATEURS`)
  acceptent ou refusent sur `/moderation` ; accepter publie la fiche ou applique la correction. Le nom
  et l'e-mail du membre restent dans la table `proposition` et ne s'affichent qu'aux modérateurs.

- Publication directe depuis INES : `POST /api/fiches/import` (jeton `WEBALL_API_TOKEN`, le même dans le
  `.env.production` d'INES). Un Item recherché par son nom et validé dans INES /admin/items crée la fiche,
  ou complète celle qui existe (même élément Wikidata, ou même nom et type) sans écraser ses textes. Les
  relations Wikidata (auteur de, archives conservées à…) s'affichent dans l'encadré « Liée à » : liens vers
  les fiches Weball qui existent, et relations inverses sur l'autre fiche (« Conserve les archives de… »).
  Une fiche créée par INES suit INES (republier la met à jour) ; une fiche venue d'ailleurs garde ses textes.
- `tools/identifier_wikidata.py` : enregistre le QID Wikidata (`donnees.wikidata_id`) des fiches qui ont un
  article Wikipédia, pour les relier entre elles et avec INES (`docker exec weball-web python -m tools.identifier_wikidata`).

## Lancer en local

```bash
cd python
pip install -r requirements-dev.txt
createdb weball
python -m tools.import_mysql_dump ../database/weball_contenu.sql   # export sans comptes
uvicorn weball.main:app --reload
```

Photos : `python -m tools.reparer_images` remplace les vignettes Wikimedia introuvables (mauvais
dossier ou largeur non standard) par la bonne, ou par l'image de l'article Wikipédia. À relancer après
chaque import.

Personnalités : `python -m tools.completer_wikidata` (ajouter `--essai` pour voir sans enregistrer)
corrige les dates de naissance et de décès, les lieux et le statut d'après Wikidata. L'ancienne base
marquait tout le monde « vivant » et inventait des dates au 1er janvier. À relancer après chaque import.

Arbre des catégories : sous chacun des 25 types, jusqu'à 3 niveaux de catégories (matrice ACTIVE).
L'arbre se modifie seulement dans INES ; Weball le lit au démarrage sur `/api/active-matrix/tree`
(`weball/arbre.py`). Sans réponse d'INES, il utilise `weball/arbre_repli.json`, tiré des branches
de la matrice OCTAVE jumelle. Pages : `/<groupe>/<type>/categorie/<slug>`. Une fiche peut être
rangée dans plusieurs types : son URL reste celle de son type principal. `python -m tools.classer_fiches`
range les fiches existantes (autorités selon leur statut juridique, personnalités selon leur ancien
genre ; à relancer après chaque import). Décisions et correspondance ACTIVE ↔ OCTAVE : doc
« Weball : classer tout ce qui existe dans les 5 Classes » et, côté INES, PREMICE §9.1 bis.

Synchro INES : avec `WEBALL_INES_API_URL=http://ines-backend:8080`, Weball lit au démarrage les nœuds
`weball-<slug>` de l'arborescence INES (noms et descriptions des groupes et types).
Sans INES joignable, il garde `weball/catalogue.py`.

Autre base : `WEBALL_DATABASE_URL=postgresql+psycopg://user@hote/weball` (ou `sqlite:///weball.db`).

Tests : `pytest -q`

## Mise en ligne sur le VPS INES (comme Digita)

1. Sur le VPS : `git clone` du dépôt dans `/opt/weball`, puis `cp python/deploy/.env.example python/deploy/.env`
   et choisir le mot de passe de la base.
2. Base et données : `bash python/deploy/import.sh /chemin/weball_contenu.sql` (crée la base `weball`
   dans `ines-postgres` si besoin, puis importe l'export sans comptes), puis
   `docker exec weball-web python -m tools.reparer_images` et
   `docker exec weball-web python -m tools.completer_wikidata` et
   `docker exec weball-web python -m tools.classer_fiches` une fois le conteneur lancé.
3. Conteneur : `docker compose -p weball -f python/deploy/docker-compose.yml --env-file python/deploy/.env up -d --build`.
4. DNS, certificat et vhost : suivre l'en-tête de `python/deploy/nginx-weball.conf`.
5. Connexion des membres : déclarer Weball comme site client d'INES, le secret allant directement dans le `.env`
   sans s'afficher :
   `docker exec ines-backend python scripts/oidc_client.py weball "Weball" https://weball.weballone.com/auth/ines/callback --logout https://weball.weballone.com/`
   puis ajouter au `.env` `INES_OIDC_CLIENT_ID=weball`, `INES_OIDC_CLIENT_SECRET=…`, `WEBALL_SECRET=` (au moins
   32 caractères aléatoires, pour signer les sessions) et `WEBALL_MODERATEURS=` (identifiants INES séparés par
   des virgules). Sans ces variables, il n'y a pas de connexion et `/connexion` répond 503.
6. Vérifier `https://weball.weballone.com/` puis `/sitemap.xml`, et déclarer le sitemap dans Google Search Console.

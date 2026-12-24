"""Application Weball : l'annuaire de l'écosystème WAO (FastAPI + Jinja2 rendu côté serveur)."""
from dataclasses import replace
from hashlib import sha1
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
import hmac
import json
import os
import re

import httpx
from fastapi.responses import PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from datetime import UTC, datetime
from urllib.parse import parse_qs, quote

from slugify import slugify
from sqlalchemy import String, delete, func, insert, or_, select
from sqlalchemy.orm import Session, selectinload

from . import arbre, ines, membres, veille
from .arbre import Categorie
from .catalogue import OUTILS, TYPES_RENOMMES
from .fiches import date_fr, image_url, libelle, liens_reseaux, vue_fiche
from .db import Base, Element, Proposition, element_categorie, element_type, make_session_factory

ICI = Path(__file__).parent
# Noms, descriptions et couleurs lus dans l'arborescence INES au démarrage (catalogue local sinon).
def _nom_lisible(nom: str) -> str:
    """INES écrit les groupes en capitales (« CLASSEUR ») : on les affiche en minuscules accentuées."""
    return nom.capitalize() if nom.isupper() else nom


GROUPES = tuple(replace(g, nom=_nom_lisible(g.nom)) for g in ines.charger_groupes())
GROUPES_PAR_SLUG = {g.slug: g for g in GROUPES}
TYPES_PAR_SLUG = {t.slug: (g, t) for g in GROUPES for t in g.types}
# Catégories (niveaux 3 à 5) de la matrice ACTIVE, lues dans INES au démarrage (repli local sinon).
ARBRE = arbre.charger_arbre()


def groupe_et_type(groupe_slug: str, type_slug: str):
    found = TYPES_PAR_SLUG.get(type_slug)
    return found if found and found[0].slug == groupe_slug else None


PAR_PAGE = 24
SITE_URL = os.environ.get("WEBALL_SITE_URL", "https://weball.weballone.com").rstrip("/")

app = FastAPI(title="Weball", docs_url=None, redoc_url=None)


@app.on_event("startup")
async def _demarrer_veille() -> None:
    """Veille des fiches (réenrichissement périodique par INES) : seulement là où INES est joignable."""
    if veille.ACTIVE and API_TOKEN:
        import asyncio
        app.state.veille = asyncio.create_task(veille.boucle())
app.mount("/static", StaticFiles(directory=ICI / "static"), name="static")
# Photos et logos hérités du site PHP (chemins /photos/x.jpg et /logos/x.png en base).
PUBLIC = ICI.parents[1] / "public"
for dossier in ("photos", "logos"):
    if (PUBLIC / dossier).is_dir():
        app.mount(f"/{dossier}", StaticFiles(directory=PUBLIC / dossier), name=dossier)
templates = Jinja2Templates(directory=ICI / "templates")
templates.env.globals.update(GROUPES=GROUPES, OUTILS=OUTILS)
# Les fichiers statiques sont mis en cache 30 jours : l'empreinte du contenu dans l'URL force
# le navigateur à reprendre la nouvelle feuille de style après chaque mise en ligne.
_EMPREINTES = {f.name: sha1(f.read_bytes()).hexdigest()[:10] for f in (ICI / "static").iterdir() if f.is_file()}
templates.env.globals["statique"] = lambda nom: f"/static/{nom}?v={_EMPREINTES.get(nom, '0')}"
templates.env.tests["logo"] = lambda u: bool(u) and (u.lower().split("?")[0].endswith(".svg") or "logo" in u.lower())

engine, SessionLocal = make_session_factory()
Base.metadata.create_all(engine)  # crée seulement les tables manquantes (liens catégories et types)


def get_db():
    with SessionLocal() as s:
        yield s


def _comptes(db: Session) -> dict[str, int]:
    """Fiches par type, types secondaires compris."""
    comptes = dict(db.execute(select(Element.type_slug, func.count()).group_by(Element.type_slug)).all())
    for t, n in db.execute(select(element_type.c.type_slug, func.count()).group_by(element_type.c.type_slug)):
        comptes[t] = comptes.get(t, 0) + n
    return comptes


def dans_type(type_slug: str):
    """Fiches du type, en type principal ou secondaire (une fiche peut avoir plusieurs types)."""
    return or_(Element.type_slug == type_slug,
               Element.id.in_(select(element_type.c.element_id).where(element_type.c.type_slug == type_slug)))


def comptes_categories(db: Session, type_slug: str) -> dict[str, int]:
    """Fiches par catégorie de l'arbre, sous-catégories comprises."""
    liens: dict[str, set] = {}
    for el_id, cat in db.execute(select(element_categorie.c.element_id, element_categorie.c.categorie_slug)
                                 .where(element_categorie.c.type_slug == type_slug)):
        liens.setdefault(cat, set()).add(el_id)
    comptes = {}

    def compter(c):
        ids = set(liens.get(c.slug, ()))
        for e in c.enfants:
            ids |= compter(e)
        comptes[c.slug] = len(ids)
        return ids
    for c in ARBRE.get(type_slug, ()):
        compter(c)
    return comptes


def url_fiche(el: Element) -> str:
    groupe, _ = TYPES_PAR_SLUG[el.type_slug]
    return f"/{groupe.slug}/{el.type_slug}/{el.slug}"


def canonique(request: Request) -> str:
    """URL canonique : domaine public, sans paramètres sauf les filtres et la page."""
    garder = {k: v for k, v in request.query_params.items() if k in ("genre", "categorie", "page") and v}
    if garder.get("page") == "1":
        garder.pop("page")
    qs = "&".join(f"{k}={v}" for k, v in sorted(garder.items()))
    return f"{SITE_URL}{request.url.path}" + (f"?{qs}" if qs else "")


templates.env.globals.update(url_fiche=url_fiche, canonique=canonique, SITE_URL=SITE_URL)
templates.env.globals["libelle"] = libelle
def _est_image(x) -> bool:
    """Adresse d'image, y compris « …/Special:FilePath/Photo.jpg?width=800 » de Wikimedia Commons."""
    if not (isinstance(x, str) and x.startswith("http")):
        return False
    chemin = x.split("?", 1)[0].split("#", 1)[0].lower()
    return chemin.rsplit(".", 1)[-1] in ("jpg", "jpeg", "png", "webp", "gif", "svg", "tif", "tiff")


templates.env.tests["images"] = lambda v: all(_est_image(x) for x in v)
templates.env.filters["date_fr"] = date_fr
templates.env.filters["img"] = image_url
templates.env.filters["grande"] = lambda u: re.sub(r"([?&]width=)\d+", r"\g<1>1280", u) if isinstance(u, str) else u
templates.env.filters["domaine"] = lambda u: u.split("//", 1)[-1].split("/", 1)[0].removeprefix("www.")
templates.env.add_extension("jinja2.ext.do")
templates.env.filters["tojson_ld"] = lambda d: json.dumps(d, ensure_ascii=False).replace("</", "<\\/")


@app.get("/")
def accueil(request: Request, db: Session = Depends(get_db)):
    recents = db.scalars(select(Element).where(Element.type_slug.in_(TYPES_PAR_SLUG))
                         .order_by(Element.cree_le.desc(), Element.id.desc()).limit(8)).all()
    return templates.TemplateResponse(request, "accueil.html",
                                      {"comptes": _comptes(db), "recents": recents})


@app.get("/recherche")
def recherche(request: Request, q: str = "", db: Session = Depends(get_db)):
    resultats = []
    q = q.strip()[:100]
    if q:
        motif = f"%{q}%"
        resultats = db.scalars(select(Element).where(
            Element.type_slug.in_(TYPES_PAR_SLUG),
            or_(Element.titre.ilike(motif), Element.sous_titre.ilike(motif), Element.description.ilike(motif)),
        ).order_by(Element.titre).limit(60)).all()
    return templates.TemplateResponse(request, "recherche.html", {"q": q, "resultats": resultats})


# --- Membres : connexion WAO, propositions de fiches, modération -----------------------------
# Un membre connecté avec son compte WAO (INES) propose une fiche ou une correction ; un
# modérateur (WEBALL_MODERATEURS) l'accepte, ce qui publie la fiche, ou la refuse.
HTTPS = SITE_URL.startswith("https")
MAX_EN_ATTENTE = 10  # propositions en attente par membre


def session_de(request: Request) -> dict:
    if "weball_session" not in request.scope:
        request.scope["weball_session"] = membres.lire_session(request.cookies.get(membres.COOKIE))
    return request.scope["weball_session"]


def membre_de(request: Request) -> dict | None:
    return session_de(request).get("membre")


def _page(request, gabarit, contexte, status=200):
    session = session_de(request)
    contexte = {"membre": membre_de(request), "csrf": membres.jeton_csrf(session),
                "moderateur": membres.est_moderateur(membre_de(request)), **contexte}
    r = templates.TemplateResponse(request, gabarit, contexte, status_code=status)
    membres.ecrire_session(r, session, HTTPS)
    return r


def _redirige(request, url):
    r = RedirectResponse(url, status_code=303)
    membres.ecrire_session(r, session_de(request), HTTPS)
    return r


async def _formulaire(request: Request) -> dict[str, str]:
    corps = (await request.body()).decode("utf-8", "replace")
    return {k: v[0].strip() for k, v in parse_qs(corps, keep_blank_values=True).items()}


def _url_ok(u: str) -> bool:
    return not u or (re.fullmatch(r"https?://[^\s<>\"']+", u) is not None and len(u) <= 500)


templates.env.globals["membre_de"] = membre_de


@app.get("/connexion")
def connexion(request: Request, suite: str = "/espace", creer: int = 0):
    if not membres.sso_actif():
        return _page(request, "membres.html", {"vue": "indisponible"}, 503)
    if membre_de(request):
        return _redirige(request, suite if suite.startswith("/") and not suite.startswith("//") else "/espace")
    url = membres.url_autorisation(session_de(request), f"{SITE_URL}/auth/ines/callback", suite, creer=bool(creer))
    return _redirige(request, url)


@app.get("/inscription")
def inscription(request: Request):
    return _redirige(request, "/connexion?creer=1&suite=/espace")


INES_URL = os.environ.get("WEBALL_INES_PUBLIC_URL", "https://ines.weballone.com").rstrip("/")
templates.env.globals.update(INES_URL=INES_URL, est_moderateur=lambda r: membres.est_moderateur(membre_de(r)),
                             csrf_de=lambda r: session_de(r).get("csrf", ""))


def _moderateur_csrf(request: Request, jeton: str) -> None:
    """Actions des modérateurs sur une fiche : modérateur connecté et jeton anti-CSRF de sa session."""
    if not membres.est_moderateur(membre_de(request)):
        raise HTTPException(403)
    if not membres.csrf_valide(session_de(request), jeton):
        raise HTTPException(400, "Jeton de sécurité invalide : recharge la page")


@app.get("/espace")
def espace(request: Request, db: Session = Depends(get_db)):
    """Tableau de bord du membre : ses propositions et les raccourcis pour contribuer."""
    membre = membre_de(request)
    if not membre:
        return _redirige(request, "/connexion?suite=/espace")
    props = db.scalars(select(Proposition).where(Proposition.auteur_sub == membre["sub"])
                       .order_by(Proposition.cree_le.desc())).all()
    stats = {s: sum(p.statut == s for p in props) for s in ("en_attente", "acceptee", "refusee")}
    return _page(request, "espace.html", {"props": props[:8], "stats": stats, "total": len(props),
                                          "elements": _elements_de(db, props[:8])})


@app.get("/admin")
def admin(request: Request, db: Session = Depends(get_db)):
    """Tableau de bord admin : contenu, propositions, fiches à classer, liens vers INES."""
    if not membres.est_moderateur(membre_de(request)):
        if not membre_de(request):
            return _redirige(request, "/connexion?suite=/admin")
        raise HTTPException(403)
    comptes = _comptes(db)
    par_groupe = [(g, sum(comptes.get(t.slug, 0) for t in g.types)) for g in GROUPES]
    total = db.scalar(select(func.count()).select_from(Element).where(Element.type_slug.in_(TYPES_PAR_SLUG)))
    ranges = select(element_categorie.c.element_id)
    sans_cat_q = select(Element).where(Element.type_slug.in_([t for t in TYPES_PAR_SLUG if ARBRE.get(t)]),
                                       Element.id.not_in(ranges))
    sans_cat = db.scalar(select(func.count()).select_from(sans_cat_q.subquery()))
    a_classer = db.scalars(sans_cat_q.order_by(Element.modifie_le.desc()).limit(12)).all()
    props = db.scalars(select(Proposition).order_by(Proposition.cree_le.desc()).limit(8)).all()
    pstats = dict(db.execute(select(Proposition.statut, func.count()).group_by(Proposition.statut)).all())
    contributeurs = db.scalar(select(func.count(func.distinct(Proposition.auteur_sub))))
    return _page(request, "admin.html", {
        "par_groupe": par_groupe, "total": total, "sans_cat": sans_cat, "a_classer": a_classer,
        "props": props, "pstats": pstats, "contributeurs": contributeurs, "comptes": comptes,
        "elements": _elements_de(db, props), "arbre_source": "INES" if arbre.SOURCE == "ines" else "copie locale",
        "veille": veille.tableau(db.scalars(select(Element).where(Element.type_slug.in_(TYPES_PAR_SLUG))))})


# --- Publication directe depuis INES (Items validés) ------------------------------------------
# Décision d'Anthony (15/12/2026) : un Item validé dans INES est publié directement, sans repasser
# par la modération Weball. INES appelle cette adresse avec le jeton partagé WEBALL_API_TOKEN.
API_TOKEN = os.environ.get("WEBALL_API_TOKEN", "")


FAITS_PAR_TYPE = ("date_publication", "auteur", "genre", "langue_originale", "nombre_pages", "realisateur", "duree",
                  "nom_scientifique", "statut_conservation", "superficie", "chef_executif", "pays_origine",
                  "inventeur", "decerne_par", "sport", "debut", "fin", "lieu", "serie", "taille", "nombre_magasins",
                  # bases spécialisées (INES, étape 2) : métiers (ESCO) et espèces (GBIF)
                  "competences", "formation_requise", "code_isco", "classe_taxonomique", "famille_taxonomique")
# Faits de l'enquête web (INES) → clés de la fiche Weball, pour relier chaque fait à ses sources
CLES_WEBALL = {"date_creation": "date_creation_org", "siege": "ville"}


def titre_de_fiche(titre: str | None, type_slug: str | None) -> str:
    """Libellé Wikidata → titre de fiche : majuscule initiale (« médecin » → « Médecin ») et, pour un métier,
    la forme courte (« avocat ou avocate » → « Avocat »)."""
    t = " ".join((titre or "").split())
    if type_slug == "carriere" and " ou " in t:
        t = t.split(" ou ")[0]
    return t[:1].upper() + t[1:] if not t[1:2].isupper() else t  # « iPhone », « eBay » gardent leur forme


def _champs_ines(type_slug: str, f: dict) -> dict:
    """Données normalisées d'INES (app/services/entites.py) → champs `donnees` de la fiche Weball."""
    faits = f.get("faits") or {}
    d = {"wikidata_id": f.get("qid"), "site_web": f.get("site_web"), "wikipedia_url": f.get("wikipedia_url"),
         "reseaux_sociaux": f.get("reseaux") or None, "sources": f.get("sources") or None,
         "relations": f.get("relations") or None}
    if type_slug == "personnalite":
        d.update({k: faits.get(k) for k in ("date_naissance", "date_deces", "lieu_naissance", "lieu_deces", "nationalite")})
        d["statut"] = "Décédé(e)" if faits.get("date_deces") else None
    else:
        dirigeants = [r["nom"] for r in f.get("relations") or [] if r.get("propriete") in ("P169", "P488")]
        fondateurs = [r["nom"] for r in f.get("relations") or [] if r.get("propriete") == "P112"]
        d.update({"date_creation_org": faits.get("date_creation"), "effectifs": faits.get("effectifs"),
                  "secteur": faits.get("secteur"), "ville": faits.get("siege"), "pays": faits.get("pays"),
                  "dirigeant": dirigeants[0] if dirigeants else faits.get("dirigeant"),
                  "fondateurs": ", ".join(fondateurs) if fondateurs else faits.get("fondateurs")})
    # Montants les plus récents (fortune, chiffre d'affaires…) et quelques faits de plus
    for k in ("fortune", "chiffre_affaires", "resultat_net", "capitalisation", "actif_total", "population",
              "nom_officiel", "surnom",
              # OSINT des organisations et des sites (INES, étape 3)
              "lei", "maison_mere", "derniere_annonce_legale", "editeur", "note_moyenne", "technologies",
              "hebergeur", "date_enregistrement_domaine"):
        d[k] = faits.get(k)
    # Faits propres aux autres types : œuvre, espèce, lieu, prix, sport… (« En bref » de la fiche)
    if type_slug not in ("personnalite", "autorite"):
        for k in FAITS_PAR_TYPE:
            d[k] = faits.get(k)
    # Veille web (Brave) : actualités, vidéos et pages de référence + bases de référence (Wikidata)
    d["actualites"] = [{"titre": a.get("titre"), "url": a.get("url"), "date": a.get("date"), "plateforme": a.get("source")}
                       for a in f.get("actualites") or [] if a.get("url")] or None
    d["videos"] = [{"titre": v.get("titre"), "url": v.get("url"), "date": v.get("date"), "image": v.get("image"),
                    "plateforme": v.get("chaine") or v.get("source"), "duree": v.get("duree")}
                   for v in f.get("videos") or [] if v.get("url")] or None
    d["liens_web"] = [{"titre": w.get("source") or w.get("titre"), "url": w.get("url")} for w in f.get("web") or []] \
        + [{"titre": r.get("nom"), "url": r.get("url")} for r in f.get("references") or []] or None
    # Presse internationale (GDELT) à la suite des actualités, sans doublon
    vus = {a["titre"] for a in d["actualites"] or []}
    inter = [{"titre": a.get("titre"), "url": a.get("url"), "date": a.get("date"), "plateforme": a.get("source"),
              "langue": a.get("langue")} for a in f.get("presse_internationale") or [] if a.get("url") and a.get("titre") not in vus]
    d["actualites"] = ((d["actualites"] or []) + inter)[:20] or None
    # Chaîne YouTube officielle : ses dernières vidéos en tête
    yt = f.get("youtube") or {}
    if yt.get("dernieres"):
        d["videos"] = ([{"titre": v["titre"], "url": v["url"], "date": v.get("date"), "image": v.get("image"),
                         "plateforme": yt.get("titre")} for v in yt["dernieres"]] + (d["videos"] or []))[:12]
    if yt.get("abonnes"):
        d["chaine_youtube"] = f"{int(yt['abonnes']):,} abonnés".replace(",", " ")
    # Enquête web d'INES : chaque fait relié à ses sources numérotées (« Sources de la fiche »)
    d["sources_enquete"] = f.get("sources_enquete") or None
    d["faits_sources"] = {CLES_WEBALL.get(k, k): v for k, v in (f.get("faits_sources") or {}).items()} or None
    # Désaccords entre Wikidata et le web (modérateurs seulement) : Wikidata reste affiché
    d["contradictions"] = [{**c, "cle": CLES_WEBALL.get(c.get("cle"), c.get("cle"))} for c in f.get("contradictions") or []
                           if isinstance(c, dict)] or None
    # Présentation détaillée (Perplexity, relue dans INES) et ses sources
    bio = f.get("biographie") or {}
    d["biographie"] = bio.get("texte") or None
    d["biographie_sources"] = bio.get("sources") or None
    # Registre officiel des entreprises (France)
    rne = f.get("entreprise_fr") or {}
    if rne:
        fin = rne.get("finances") or {}
        d["registre_officiel"] = {k: v for k, v in {
            "siren": rne.get("siren"), "denomination": rne.get("denomination"), "date_creation": rne.get("date_creation"),
            "categorie": rne.get("categorie"), "commune": rne.get("commune_siege"),
            "chiffre_affaires": _euros(fin.get("ca"), fin.get("annee")),
            "resultat_net": _euros(fin.get("resultat_net"), fin.get("annee")), "fiche": rne.get("fiche")}.items() if v}
        d["comite_direction"] = [{"nom": x["nom"], "poste": x.get("qualite")} for x in rne.get("dirigeants") or []] or None
    # Galerie (Wikimedia Commons) : portraits, logos, photos
    d["galerie_photos"] = [i for i in f.get("images") or [] if isinstance(i, str)][:16] or None  # filtrée à l'import
    # Pages clés du site officiel, publications scientifiques
    site = f.get("site_officiel") or {}
    d["site_officiel_pages"] = site.get("pages") or None
    pub = f.get("publications") or {}
    d["publications_scientifiques"] = [{"titre": p.get("titre"), "annee": p.get("annee"), "url": p.get("url"),
                                        "revue": p.get("revue"), "citations": p.get("citations")}
                                       for p in pub.get("publications") or []] or None
    if pub.get("citations"):
        d["citations_scientifiques"] = f"{pub['citations']:,}".replace(",", " ") + (f" (indice h {pub['h_index']})" if pub.get("h_index") else "")
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}


def _euros(n, annee) -> str | None:
    if not n:
        return None
    for seuil, mot in ((1e9, "milliards"), (1e6, "millions")):
        if abs(n) >= seuil:
            return f"{n / seuil:.1f}".replace(".0", "").replace(".", ",") + f" {mot} €" + (f" ({annee})" if annee else "")
    return f"{n:,.0f} €".replace(",", " ") + (f" ({annee})" if annee else "")


def chemins_du_type(type_slug: str) -> list[dict]:
    """Toutes les catégories du type, chacune avec son chemin (« Politique et gouvernance › Politique › Président ») :
    la liste où INES choisit la place la plus précise d'une fiche."""
    def parcourir(cats, avant=()):
        for c in cats:
            noms = (*avant, c.nom)
            yield {"slug": c.slug, "nom": " › ".join(noms)}
            yield from parcourir(c.enfants, noms)
    return list(parcourir(ARBRE.get(type_slug, ())))


def charge_enrichissement(db: Session, el: Element) -> dict:
    """Ce que Weball envoie à INES pour enrichir une fiche (bouton « Enrichir la fiche », tools/)."""
    c = categorie_principale(el)
    return {"titre": el.titre, "type_slug": el.type_slug, "description": el.description, "weball_id": el.id,
            "wikidata_id": (el.donnees or {}).get("wikidata_id"), "site_web": (el.donnees or {}).get("site_web"),
            "sous_titre": el.sous_titre, "categorie": c.slug if c else None,
            "categories": chemins_du_type(el.type_slug)}


# Anciens badges (genre › spécialité) → catégories de l'arbre : niveaux 4 et 5 depuis le 19/12/2026
GENRES_RENOMMES = {"artiste": "arts-visuels", "createur-contenu": "createur-reseaux"}


def slug_arbre_du_terme(kind: str, slug: str) -> str:
    slug = (slug or "").replace("_", "-")
    return GENRES_RENOMMES.get(slug, slug) if kind == "genre" else slug


def categorie_des_termes(choix, cats) -> str | None:
    """Badges choisis par INES ([{kind, slug}], ancienne forme) → la catégorie la plus précise de l'arbre."""
    if not isinstance(choix, list):
        return None
    for kind in ("categorie", "genre"):
        for c in choix:
            if isinstance(c, dict) and c.get("kind") == kind and slug_arbre_du_terme(kind, c.get("slug")) in cats:
                return slug_arbre_du_terme(kind, c.get("slug"))
    return None


def ranger(db: Session, el: Element, type_slug: str, categorie: str) -> None:
    """Range la fiche dans `categorie` : une seule place par type, la plus précise. Une catégorie parente
    est remplacée par sa sous-catégorie ; une fiche déjà rangée plus précisément dessous ne bouge pas."""
    arbre_type = ARBRE.get(type_slug, ())
    actuelles = [c for (c,) in db.execute(select(element_categorie.c.categorie_slug).where(
        element_categorie.c.element_id == el.id, element_categorie.c.type_slug == type_slug))]
    if any(categorie in [x.slug for x in (arbre.chemin(arbre_type, c) or [])] for c in actuelles):
        return
    db.execute(delete(element_categorie).where(element_categorie.c.element_id == el.id,
                                               element_categorie.c.type_slug == type_slug))
    db.execute(insert(element_categorie).values(element_id=el.id, type_slug=type_slug, categorie_slug=categorie))


def categorie_principale(el: Element):
    """Catégorie la plus précise de la fiche dans son type principal (nœud de l'arbre), ou None."""
    meilleure = None
    for lien in el.classements:
        if lien.type_slug == el.type_slug:
            ch = arbre.chemin(ARBRE.get(el.type_slug, ()), lien.categorie_slug)
            if ch and (meilleure is None or len(ch) > len(meilleure)):
                meilleure = ch
    return meilleure[-1] if meilleure else None


templates.env.globals["categorie_principale"] = categorie_principale


@app.post("/fiche/{element_id}/galerie")
async def moderer_galerie(element_id: int, request: Request, db: Session = Depends(get_db)):
    """Modérateurs : retirer une photo de la galerie (pour de bon) ou la choisir comme photo principale."""
    form = await _formulaire(request)
    _moderateur_csrf(request, str(form.get("csrf") or ""))
    el = db.get(Element, element_id)
    if not el or el.type_slug not in TYPES_PAR_SLUG:
        raise HTTPException(404)
    url, action = str(form.get("url") or ""), form.get("action")
    d = dict(el.donnees or {})
    galerie = list(d.get("galerie_photos") or [])
    if url not in galerie or action not in ("retirer", "principale"):
        raise HTTPException(422, "Photo inconnue")
    if action == "retirer":
        galerie.remove(url)
        d["galerie_photos"] = galerie or None
        d["photos_retirees"] = sorted({*(d.get("photos_retirees") or []), url})
    else:
        el.image = url
        d["image_choisie"] = True
    el.donnees = d
    db.commit()
    etat = "retiree" if action == "retirer" else "principale"
    return RedirectResponse(f"{url_fiche(el)}?galerie={etat}#galerie", status_code=303)


async def demander_enrichissement(db: Session, el: Element) -> str | None:
    """Demande à INES d'enrichir la fiche (il la republie ici). None si c'est fait, sinon la raison de l'échec."""
    base = os.environ.get("WEBALL_INES_API_URL", "http://ines-backend:8000").rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=400) as client:
            r = await client.post(f"{base}/api/weball/enrichir", headers={"Authorization": f"Bearer {API_TOKEN}"},
                                  json=charge_enrichissement(db, el))
    except httpx.HTTPError:
        return "INES ne répond pas pour le moment"
    if r.status_code == 200:
        return None
    detail = r.json().get("detail") if r.headers.get("content-type", "").startswith("application/json") else None
    return str(detail or "INES n'a pas pu enrichir la fiche")


@app.post("/fiche/{element_id}/enrichir")
async def enrichir_fiche(element_id: int, request: Request, db: Session = Depends(get_db)):
    """Bouton « Enrichir la fiche » (modérateurs) : INES identifie la fiche dans Wikidata, rassemble tout ce
    qu'il trouve (Wikidata, Brave, registre, site officiel, Perplexity…) et la republie ici."""
    _moderateur_csrf(request, (await _formulaire(request)).get("csrf", ""))
    el = db.get(Element, element_id)
    if not el or el.type_slug not in TYPES_PAR_SLUG:
        raise HTTPException(404)
    retour = url_fiche(el)
    avant = dict(el.donnees or {})
    etat = await demander_enrichissement(db, el)
    if etat is None:  # comme la veille : ce qui a changé est noté dans l'historique de la fiche
        db.expire_all()
        el = db.get(Element, element_id)
        d = dict(el.donnees or {})
        veille.noter(d, avant, veille.maintenant())
        el.donnees = d
        db.commit()
    etat = etat or "1"
    from urllib.parse import quote
    return RedirectResponse(f"{retour}?enrichie={quote(str(etat))}", status_code=303)


@app.post("/api/fiches/import")
async def import_ines(request: Request, db: Session = Depends(get_db)):
    """Crée la fiche, ou complète celle qui existe déjà (même élément Wikidata, ou même nom et type).
    Une fiche existante garde ses textes et ses champs remplis : INES ne fait qu'ajouter ce qui manque."""
    jeton = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not API_TOKEN or not jeton or not hmac.compare_digest(jeton, API_TOKEN):
        raise HTTPException(401)
    f = await request.json()
    type_slug, titre = f.get("type_slug"), titre_de_fiche(f.get("title"), f.get("type_slug"))
    if type_slug not in TYPES_PAR_SLUG or not titre:
        raise HTTPException(422, "Type Weball ou nom manquant")
    categorie = f.get("categorie") or None
    cats = {c for c, _ in next((cs for g, ts in _choix_types() for t, cs in ts if t.slug == type_slug), [])}
    if categorie and categorie not in cats:
        raise HTTPException(422, "Catégorie inconnue pour ce type")
    qid = f.get("qid")
    el = None
    if isinstance(f.get("weball_element_id"), int):  # fiche visée par le bouton « Enrichir la fiche »
        el = db.get(Element, f["weball_element_id"])
        el = el if el and el.type_slug == type_slug else None
    if qid and el is None:
        for e in db.scalars(select(Element).where(func.cast(Element.donnees, String).contains(f'"{qid}"'))):
            if (e.donnees or {}).get("wikidata_id") == qid:
                el = e
                break
    el = el or db.scalar(select(Element).where(Element.type_slug == type_slug, Element.slug == slugify(titre)[:180]))
    cree = el is None
    if cree:
        base = slugify(titre)[:180] or "fiche"
        slug, n = base, 2
        while db.scalar(select(Element.id).where(Element.type_slug == type_slug, Element.slug == slug)):
            slug, n = f"{base}-{n}", n + 1
        el = Element(type_slug=type_slug, slug=slug, titre=titre, donnees={}, source_table="ines")
        db.add(el)
    # Une fiche créée par INES suit INES (republier la met à jour) ; une fiche venue d'ailleurs
    # (ancienne base, membres) garde ses textes et ses champs remplis.
    suit_ines = cree or el.source_table == "ines"
    sous_titre = (f.get("faits") or {}).get("occupation") if type_slug == "personnalite" else None
    sous_titre = sous_titre or f.get("description") or None
    el.sous_titre = sous_titre if suit_ines else (el.sous_titre or sous_titre)
    # Texte trop court (moins de 200 caractères, ex. Barack Obama) : le résumé Wikipédia le remplace
    court = len((el.description or "").strip()) < 200
    el.description = (f.get("resume") or el.description) if (suit_ines or court) \
        else (el.description or f.get("resume") or None)
    image = f.get("image") or f.get("logo")
    if image and (suit_ines or not el.image) and not (el.donnees or {}).get("image_choisie"):
        el.image = image  # une photo principale choisie par un modérateur n'est jamais remplacée
    donnees = dict(el.donnees or {})
    for k, v in _champs_ines(type_slug, f).items():
        if suit_ines or k in ("wikidata_id", "sources", "relations", "actualites", "videos", "liens_web",
                              "chaine_youtube", "registre_officiel", "galerie_photos", "biographie",
                              "biographie_sources", "fortune", "chiffre_affaires", "capitalisation",
                              "sources_enquete", "faits_sources", "contradictions") \
                or vide_champ(donnees.get(k)):
            donnees[k] = v
    if "faits_sources" in f and not f.get("contradictions"):  # nouvelle enquête sans désaccord
        donnees.pop("contradictions", None)
    if donnees.get("galerie_photos"):  # photos retirées par un modérateur : elles ne reviennent pas
        retirees = set(donnees.get("photos_retirees") or [])
        donnees["galerie_photos"] = [u for u in donnees["galerie_photos"] if u not in retirees] or None
    el.donnees = donnees
    categorie = categorie or categorie_des_termes(f.get("termes_choisis"), cats)
    db.flush()
    if categorie:
        ranger(db, el, el.type_slug, categorie)
    # Types secondaires proposés par INES (BNP Paribas : Autorité, et aussi Banque) : ajoutés, jamais retirés
    deja = set(db.scalars(select(element_type.c.type_slug).where(element_type.c.element_id == el.id)))
    for t in f.get("types") or []:
        if t in TYPES_PAR_SLUG and t != el.type_slug and t not in deja:
            db.execute(insert(element_type).values(element_id=el.id, type_slug=t))
            deja.add(t)
    db.commit()
    return {"cree": cree, "id": el.id, "url": SITE_URL + url_fiche(el)}


def vide_champ(v) -> bool:
    return v is None or v == "" or v == [] or v == {}


@app.get("/api/fiches.json")
def api_fiches(db: Session = Depends(get_db)):
    """Liste publique des fiches (données publiques seulement), lue par INES (/arborescence/fiches)."""
    noms = {(t.slug, c): nom.strip("\u2003") for _, ts in _choix_types() for t, cs in ts for c, nom in cs}
    cats: dict[int, list] = {}
    for el_id, t, c in db.execute(select(element_categorie)):
        cats.setdefault(el_id, []).append({"type": t, "slug": c, "nom": noms.get((t, c), c)})
    fiches = []
    for el in db.scalars(select(Element).where(Element.type_slug.in_(TYPES_PAR_SLUG)).order_by(Element.titre)):
        g, t = TYPES_PAR_SLUG[el.type_slug]
        fiches.append({"id": el.id, "titre": el.titre, "sous_titre": el.sous_titre, "url": SITE_URL + url_fiche(el),
                       "image": _image_absolue(el.image), "groupe": {"slug": g.slug, "nom": g.nom},
                       "type": {"slug": t.slug, "nom": t.nom}, "fiche_ines": g.fiche_ines,
                       "categories": cats.get(el.id, []), "modifie_le": el.modifie_le.isoformat(),
                       "wikidata_id": (el.donnees or {}).get("wikidata_id")})
    return {"total": len(fiches), "fiches": fiches}


@app.get("/auth/ines/callback")
def retour_ines(request: Request):
    session = session_de(request)
    try:
        membre, suite = membres.identite(session, request.query_params)
    except membres.SSOError as e:
        return _page(request, "membres.html", {"vue": "erreur", "erreur": str(e)}, 400)
    session["membre"] = membre
    session.pop("csrf", None)  # nouveau jeton après connexion
    return _redirige(request, suite)


@app.get("/deconnexion")
def deconnexion(request: Request):
    request.scope["weball_session"] = {}
    return _redirige(request, "/")


def _choix_types():
    """[(groupe, [(type, [(slug catégorie, nom avec retrait)])])] pour les listes du formulaire."""
    def aplatir(cats, prof=0):
        for c in cats:
            yield c.slug, " " * prof + c.nom
            yield from aplatir(c.enfants, prof + 1)
    return [(g, [(t, list(aplatir(ARBRE.get(t.slug, ())))) for t in g.types]) for g in GROUPES]


@app.get("/proposer")
def proposer(request: Request, type: str = "", fiche: str = "", db: Session = Depends(get_db)):
    if not membre_de(request):
        return _redirige(request, "/connexion?suite=" + quote(str(request.url.path) + ("?" + request.url.query if request.url.query else ""), safe=""))
    el = db.get(Element, int(fiche)) if fiche.isdigit() else None
    valeurs = {"type": el.type_slug if el else type, "fiche": str(el.id) if el else ""}
    if el:
        valeurs.update(titre=el.titre, sous_titre=el.sous_titre or "", description=el.description or "",
                       image=el.image if (el.image or "").startswith("http") else "",
                       site_web=(el.donnees or {}).get("site_web", ""), wikipedia_url=(el.donnees or {}).get("wikipedia_url", ""))
    return _page(request, "proposer.html", {"choix": _choix_types(), "v": valeurs, "el": el, "erreurs": []})


@app.post("/proposer")
async def proposer_envoi(request: Request, db: Session = Depends(get_db)):
    membre, session = membre_de(request), session_de(request)
    if not membre:
        return _redirige(request, "/connexion?suite=/proposer")
    v = await _formulaire(request)
    if not membres.csrf_valide(session, v.get("csrf", "")):
        raise HTTPException(400, "Formulaire expiré, merci de recharger la page.")
    el = db.get(Element, int(v["fiche"])) if v.get("fiche", "").isdigit() else None
    type_slug = el.type_slug if el else v.get("type", "")
    erreurs = []
    if type_slug not in TYPES_PAR_SLUG:
        erreurs.append("Choisissez le type de la fiche.")
    cats = {c for c, _ in next((cs for g, ts in _choix_types() for t, cs in ts if t.slug == type_slug), [])}
    if v.get("categorie") and v["categorie"] not in cats:
        erreurs.append("Cette catégorie n'existe pas pour ce type.")
    if not 2 <= len(v.get("titre", "")) <= 300:
        erreurs.append("Le nom doit faire entre 2 et 300 caractères.")
    if not 30 <= len(v.get("description", "")) <= 8000:
        erreurs.append("La présentation doit faire entre 30 et 8 000 caractères.")
    if len(v.get("sous_titre", "")) > 300:
        erreurs.append("Le sous-titre doit faire au plus 300 caractères.")
    for champ, nom in (("image", "de l'image"), ("site_web", "du site"), ("wikipedia_url", "Wikipédia")):
        if not _url_ok(v.get(champ, "")):
            erreurs.append(f"L'adresse {nom} doit commencer par http:// ou https://.")
    en_attente = db.scalar(select(func.count()).select_from(Proposition).where(
        Proposition.auteur_sub == membre["sub"], Proposition.statut == "en_attente"))
    if en_attente >= MAX_EN_ATTENTE:
        erreurs.append(f"Vous avez déjà {MAX_EN_ATTENTE} propositions en attente : merci d'attendre leur validation.")
    if erreurs:
        return _page(request, "proposer.html", {"choix": _choix_types(), "v": v, "el": el, "erreurs": erreurs}, 422)
    db.add(Proposition(type_slug=type_slug, categorie_slug=v.get("categorie") or None, element_id=el.id if el else None,
                       titre=v["titre"], sous_titre=v.get("sous_titre") or None, description=v["description"],
                       image=v.get("image") or None, site_web=v.get("site_web") or None,
                       wikipedia_url=v.get("wikipedia_url") or None, auteur_sub=membre["sub"],
                       auteur_email=membre["email"], auteur_nom=membre.get("nom")))
    db.commit()
    return _redirige(request, "/mes-propositions?merci=1")


@app.get("/mes-propositions")
def mes_propositions(request: Request, merci: int = 0, db: Session = Depends(get_db)):
    membre = membre_de(request)
    if not membre:
        return _redirige(request, "/connexion?suite=/mes-propositions")
    props = db.scalars(select(Proposition).where(Proposition.auteur_sub == membre["sub"])
                       .order_by(Proposition.cree_le.desc())).all()
    return _page(request, "membres.html", {"vue": "mes", "props": props, "merci": merci,
                                           "elements": _elements_de(db, props)})


def _elements_de(db, props) -> dict:
    ids = {p.element_id for p in props if p.element_id}
    return {e.id: e for e in db.scalars(select(Element).where(Element.id.in_(ids)))} if ids else {}


@app.get("/moderation")
def moderation(request: Request, statut: str = "en_attente", db: Session = Depends(get_db)):
    if not membres.est_moderateur(membre_de(request)):
        if not membre_de(request):
            return _redirige(request, "/connexion?suite=/moderation")
        raise HTTPException(403)
    statut = statut if statut in ("en_attente", "acceptee", "refusee") else "en_attente"
    props = db.scalars(select(Proposition).where(Proposition.statut == statut)
                       .order_by(Proposition.cree_le.desc()).limit(200)).all()
    noms_cat = {(t.slug, c): nom.strip("\u2003") for _, ts in _choix_types() for t, cs in ts for c, nom in cs}
    return _page(request, "moderation.html", {"props": props, "statut": statut, "types": TYPES_PAR_SLUG,
                                              "noms_cat": noms_cat, "elements": _elements_de(db, props)})


def publier(db: Session, p: Proposition) -> Element:
    """Applique une proposition acceptée : crée la fiche, ou corrige la fiche existante."""
    el = db.get(Element, p.element_id) if p.element_id else None
    if el is None:
        base = slugify(p.titre)[:180] or "fiche"
        slug, n = base, 2
        while db.scalar(select(Element.id).where(Element.type_slug == p.type_slug, Element.slug == slug)):
            slug, n = f"{base}-{n}", n + 1
        el = Element(type_slug=p.type_slug, slug=slug, titre=p.titre, donnees={}, source_table="proposition",
                     source_id=p.id)
        db.add(el)
    else:
        el.titre = p.titre
    el.sous_titre, el.description = p.sous_titre or el.sous_titre, p.description
    if p.image:
        el.image = p.image
    donnees = dict(el.donnees or {})
    donnees.update({k: getattr(p, k) for k in ("site_web", "wikipedia_url") if getattr(p, k)})
    el.donnees = donnees
    db.flush()
    if p.categorie_slug and not db.execute(select(element_categorie).where(
            element_categorie.c.element_id == el.id, element_categorie.c.type_slug == el.type_slug,
            element_categorie.c.categorie_slug == p.categorie_slug)).first():
        db.execute(insert(element_categorie).values(element_id=el.id, type_slug=el.type_slug,
                                                    categorie_slug=p.categorie_slug))
    p.element_id = el.id
    return el


@app.post("/moderation/{prop_id}")
async def moderer(request: Request, prop_id: int, db: Session = Depends(get_db)):
    if not membres.est_moderateur(membre_de(request)):
        raise HTTPException(403)
    v = await _formulaire(request)
    if not membres.csrf_valide(session_de(request), v.get("csrf", "")):
        raise HTTPException(400, "Formulaire expiré, merci de recharger la page.")
    p = db.get(Proposition, prop_id)
    if not p or p.statut != "en_attente" or v.get("action") not in ("accepter", "refuser"):
        raise HTTPException(404)
    if v["action"] == "accepter":
        publier(db, p)
    p.statut = "acceptee" if v["action"] == "accepter" else "refusee"
    p.note_moderation = v.get("note") or None
    p.traite_le = datetime.now(UTC).replace(tzinfo=None)
    db.commit()
    return _redirige(request, "/moderation")


@app.get("/robots.txt", response_class=PlainTextResponse)
def robots():
    return f"User-agent: *\nDisallow: /recherche\nDisallow: /proposer\nDisallow: /mes-propositions\nDisallow: /moderation\nDisallow: /connexion\nSitemap: {SITE_URL}/sitemap.xml\n"


@app.get("/sitemap.xml")
def sitemap(db: Session = Depends(get_db)):
    urls = [f"{SITE_URL}/"]
    for g in GROUPES:
        urls.append(f"{SITE_URL}/{g.slug}")
        urls += [f"{SITE_URL}/{g.slug}/{t.slug}" for t in g.types]
    for g in GROUPES:
        for t in g.types:
            comptes = comptes_categories(db, t.slug)
            urls += [f"{SITE_URL}/{g.slug}/{t.slug}/categorie/{c}" for c, n in comptes.items() if n]
    lignes = db.execute(select(Element.type_slug, Element.slug, Element.modifie_le)
                        .where(Element.type_slug.in_(TYPES_PAR_SLUG))).all()
    corps = "".join(f"<url><loc>{u}</loc></url>" for u in urls)
    corps += "".join(f"<url><loc>{SITE_URL}/{TYPES_PAR_SLUG[t][0].slug}/{t}/{sl}</loc>"
                     f"<lastmod>{m:%Y-%m-%d}</lastmod></url>" for t, sl, m in lignes)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{corps}</urlset>'
    return Response(xml, media_type="application/xml")


# --- Anciennes URL du site PHP (redirections permanentes) ---------------------------------

@app.get("/{type_slug}_detail")
def ancienne_fiche(type_slug: str, id: int = 0, db: Session = Depends(get_db)):
    if type_slug not in TYPES_PAR_SLUG:
        raise HTTPException(404)
    el = db.scalar(select(Element).where(Element.type_slug == type_slug, Element.source_id == id))
    if not el:
        raise HTTPException(404)
    return RedirectResponse(url_fiche(el), status_code=301)


@app.get("/{slug}")
def groupe_ou_ancien_type(request: Request, slug: str, db: Session = Depends(get_db)):
    if slug in TYPES_PAR_SLUG:  # ancienne URL /personnalite
        return RedirectResponse(f"/{TYPES_PAR_SLUG[slug][0].slug}/{slug}", status_code=301)
    groupe = GROUPES_PAR_SLUG.get(slug)
    if not groupe:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "groupe.html", {"groupe": groupe, "comptes": _comptes(db)})


@app.get("/{groupe_slug}/{type_slug}")
def liste(request: Request, groupe_slug: str, type_slug: str, genre: str = "", categorie: str = "",
          page: int = 1, tri: str = "nom", q: str = "", db: Session = Depends(get_db)):
    return _liste(request, groupe_slug, type_slug, genre, categorie, page, tri, q, db)


@app.get("/{groupe_slug}/{type_slug}/categorie/{rubrique}")
def liste_categorie(request: Request, groupe_slug: str, type_slug: str, rubrique: str, genre: str = "",
                    categorie: str = "", page: int = 1, tri: str = "nom", q: str = "", db: Session = Depends(get_db)):
    return _liste(request, groupe_slug, type_slug, genre, categorie, page, tri, q, db, rubrique=rubrique)


def sections_affiner(categories, chemin, par_categorie) -> list[dict]:
    """Barre « Affiner » : le niveau suivant de l'arbre (catégories du type, ou sous-catégories de la catégorie
    ouverte), chacun avec ses propres sous-catégories. Seules les branches qui ont des fiches apparaissent."""
    noeuds = chemin[-1].enfants if chemin else categories
    return [{"categorie": c, "enfants": [e for e in c.enfants if par_categorie.get(e.slug)]}
            for c in noeuds if par_categorie.get(c.slug)]


def _type_renomme(request: Request, type_slug: str):
    """Ancienne adresse d'un type renommé (/selection/boutique/…) → la nouvelle, en 301."""
    nouveau = TYPES_RENOMMES.get(type_slug)
    if not nouveau:
        return None
    morceaux = request.url.path.split("/")
    morceaux[2] = nouveau
    return RedirectResponse("/".join(morceaux) + (f"?{request.url.query}" if request.url.query else ""), status_code=301)


def _liste(request, groupe_slug, type_slug, genre, categorie, page, tri, q, db, rubrique=""):
    if (redirection := _type_renomme(request, type_slug)):
        return redirection
    found = groupe_et_type(groupe_slug, type_slug)
    if not found:
        raise HTTPException(404)
    groupe, type_el = found
    categories = ARBRE.get(type_slug, ())
    chemin = None
    if rubrique:
        chemin = arbre.chemin(categories, rubrique)
        if not chemin:
            raise HTTPException(404)
    if genre or categorie:  # anciens filtres par badge : la catégorie de l'arbre qui les remplace
        cible = slug_arbre_du_terme("categorie" if categorie else "genre", categorie or genre)
        if not arbre.chemin(categories, cible):
            raise HTTPException(404)
        return RedirectResponse(f"/{groupe.slug}/{type_el.slug}/categorie/{cible}", status_code=301)
    requete = select(Element).where(dans_type(type_slug))
    if chemin:
        requete = requete.where(Element.id.in_(
            select(element_categorie.c.element_id).where(element_categorie.c.type_slug == type_slug,
                                                         element_categorie.c.categorie_slug.in_(arbre.descendants(chemin[-1])))))
    actif = None
    q = q.strip()[:100]
    if q:
        motif = f"%{q}%"
        requete = requete.where(or_(Element.titre.ilike(motif), Element.sous_titre.ilike(motif),
                                    Element.description.ilike(motif)))
    total = db.scalar(select(func.count()).select_from(requete.subquery()))
    page = max(1, page)
    tri = tri if tri in TRIS else "nom"
    elements = db.scalars(requete.order_by(*TRIS[tri])
                          .offset((page - 1) * PAR_PAGE).limit(PAR_PAGE)).all()
    par_categorie = comptes_categories(db, type_slug)
    return templates.TemplateResponse(request, "liste.html", {
        "groupe": groupe, "type": type_el, "actif": actif, "elements": elements,
        "total": total, "page": page, "pages": max(1, -(-total // PAR_PAGE)), "tri": tri, "q": q,
        "total_type": _comptes(db).get(type_slug, 0),
        "jsonld": jsonld_liste(request, groupe, type_el, actif, elements, total, chemin),
        "categories": categories, "chemin": chemin, "par_categorie": par_categorie,
        "sections": sections_affiner(categories, chemin, par_categorie),
    })


def jsonld_liste(request: Request, groupe, type_el, actif, elements, total, rubriques=None) -> list[dict]:
    """Page de collection : liste des fiches affichées et fil d'Ariane."""
    url = canonique(request)
    nom = f"{actif.nom} : {type_el.nom_pluriel}" if actif else type_el.nom_pluriel
    base = f"/{groupe.slug}/{type_el.slug}"
    chemin = [("Weball", "/"), (groupe.nom, f"/{groupe.slug}"), (type_el.nom_pluriel, base)]
    if rubriques:
        nom = f"{rubriques[-1].nom} : {type_el.nom_pluriel}"
        chemin += [(c.nom, f"{base}/categorie/{c.slug}") for c in rubriques]
    page = {"@context": "https://schema.org", "@type": "CollectionPage", "@id": url, "url": url, "name": nom,
            "description": type_el.description, "inLanguage": "fr",
            "mainEntity": {"@type": "ItemList", "numberOfItems": total, "itemListElement": [
                {"@type": "ListItem", "position": i, "url": f"{SITE_URL}{url_fiche(el)}", "name": el.titre}
                for i, el in enumerate(elements, start=1)]}}
    ariane = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i, "name": n, "item": f"{SITE_URL}{c}"} for i, (n, c) in enumerate(chemin, start=1)]}
    return [page, ariane]


TRIS = {"nom": (Element.titre,), "recent": (Element.cree_le.desc(), Element.id.desc())}


@app.get("/{groupe_slug}/{type_slug}/{slug}")
def fiche(request: Request, groupe_slug: str, type_slug: str, slug: str, db: Session = Depends(get_db)):
    if (redirection := _type_renomme(request, type_slug)):
        return redirection
    found = groupe_et_type(groupe_slug, type_slug)
    if not found:
        raise HTTPException(404)
    el = db.scalar(select(Element).where(Element.type_slug == type_slug, Element.slug == slug))
    if not el:
        # Fiche rangée aussi dans ce type : une seule URL, celle de son type principal.
        el = db.scalar(select(Element).where(Element.slug == slug, dans_type(type_slug)))
        if el and el.type_slug in TYPES_PAR_SLUG:
            return RedirectResponse(url_fiche(el), status_code=301)
        raise HTTPException(404)
    groupe, type_el = found
    return templates.TemplateResponse(request, "fiche.html", {
        "groupe": groupe, "type": type_el, "el": el, "vue": vue_fiche(type_slug, el.donnees, el.sous_titre, el.titre),
        "voisins": voisins(db, el), "jsonld": jsonld_fiche(el, groupe, type_el), "seo": seo_fiche(el, type_el),
        "rangements": rangements(db, el), "liens": liens_croises(db, el)})


# Relation vue depuis l'autre fiche (propriété Wikidata → libellé inverse)
INVERSES = {"P50": "Auteur de", "P800": "Œuvre de", "P123": "Édite", "P127": "Possède", "P1830": "Appartient à",
            "P355": "Maison mère de", "P749": "Filiale", "P485": "Conserve les archives de", "P112": "A fondé",
            "P169": "Dirige", "P488": "Préside", "P1037": "Dirige", "P108": "Emploie", "P463": "Membres",
            "P69": "Anciens élèves", "P39": "Dirigeants et responsables", "P102": "Membres", "P26": "Conjoint de",
            "P40": "Parent de", "P166": "Décernée à", "P131": "Lieu de"}


def _wikidata_id():
    return Element.donnees["wikidata_id"].as_string()


def liens_croises(db: Session, el: Element) -> list[tuple[str, list[tuple[str, str | None]]]]:
    """« Liée à » : relations Wikidata de la fiche (vers une fiche Weball quand elle existe), puis
    relations inverses (les fiches qui citent celle-ci, ex. « Conserve les archives de Victor Hugo »)."""
    d = el.donnees or {}
    rels = [r for r in d.get("relations") or [] if isinstance(r, dict) and r.get("nom")]
    qids = {r.get("qid") for r in rels if r.get("qid")}
    cibles = {e.donnees.get("wikidata_id"): e for e in db.scalars(select(Element).where(_wikidata_id().in_(qids)))
              if e.type_slug in TYPES_PAR_SLUG and e.id != el.id} if qids else {}
    groupes: dict[str, list] = {}
    for r in rels:
        rel = r.get("relation") or ""
        cible = cibles.get(r.get("qid"))
        groupes.setdefault(rel[:1].upper() + rel[1:], []).append((cible.titre if cible else r["nom"],
                                                                   url_fiche(cible) if cible else None))
    qid = d.get("wikidata_id")
    if qid:
        for e in db.scalars(select(Element).where(func.cast(Element.donnees, String).contains(f'"{qid}"'),
                                                  Element.id != el.id)):
            if e.type_slug not in TYPES_PAR_SLUG:
                continue
            for r in (e.donnees or {}).get("relations") or []:
                if isinstance(r, dict) and r.get("qid") == qid:
                    lib = INVERSES.get(r.get("propriete"), "Cité par")
                    if (e.titre, url_fiche(e)) not in groupes.setdefault(lib, []):
                        groupes[lib].append((e.titre, url_fiche(e)))
    # Fiches Weball en tête de chaque groupe
    return [(k, sorted(v, key=lambda x: x[1] is None)) for k, v in groupes.items()]


def rangements(db: Session, el: Element) -> list[tuple]:
    """Où la fiche est rangée : [(groupe, type, [chemin de catégories]), ...], type principal en tête."""
    types = [el.type_slug] + list(db.scalars(select(element_type.c.type_slug)
                                             .where(element_type.c.element_id == el.id)))
    cats = db.execute(select(element_categorie.c.type_slug, element_categorie.c.categorie_slug)
                      .where(element_categorie.c.element_id == el.id)).all()
    sortie = []
    for t in dict.fromkeys(types):
        if t not in TYPES_PAR_SLUG:
            continue
        g, ty = TYPES_PAR_SLUG[t]
        chemins = [c for c in (arbre.chemin(ARBRE.get(t, ()), cs) for tt, cs in cats if tt == t) if c]
        sortie.append((g, ty, chemins))
    return sortie


def _coupe(texte: str, n: int) -> str:
    texte = " ".join((texte or "").split())
    return texte if len(texte) <= n else texte[:n - 1].rsplit(" ", 1)[0].rstrip(",;:.") + "…"


def seo_fiche(el: Element, type_el) -> dict:
    """Titre (≈ 60 caractères) et description (≈ 155) écrits pour les résultats de recherche."""
    d = el.donnees or {}
    principale = categorie_principale(el)
    qualite = el.sous_titre or (principale.nom if principale else None)
    suffixe = {"personnalite": "biographie, dates, œuvres", "autorite": "coordonnées, dirigeants, chiffres clés"
               }.get(el.type_slug, type_el.nom.lower())
    titre = f"{el.titre} ({qualite}) : {suffixe}" if qualite else f"{el.titre} : {suffixe}"
    if len(titre) > 62:
        titre = f"{el.titre} : {suffixe}" if len(f"{el.titre} : {suffixe}") <= 62 else el.titre
    faits = []
    if el.type_slug == "personnalite":
        if d.get("date_naissance"):
            faits.append(f"naissance : {date_fr(d['date_naissance'])}" + (f" à {d['lieu_naissance']}" if d.get("lieu_naissance") else ""))
        if d.get("date_deces"):
            faits.append(f"décès : {date_fr(d['date_deces'])}" + (f" à {d['lieu_deces']}" if d.get("lieu_deces") else ""))
    else:
        lieu = ", ".join(str(d[k]) for k in ("ville", "pays") if d.get(k))
        if lieu:
            faits.append(lieu)
        if d.get("dirigeant"):
            faits.append(f"dirigeant : {d['dirigeant']}")
    tete = f"{el.titre}" + (f", {el.sous_titre.lower()}" if el.sous_titre else "") + (f" ({', '.join(faits)})" if faits else "") + ". "
    texte = d.get("resume") or el.description or type_el.description
    return {"titre": titre, "description": _coupe(tete + (texte or ""), 158)}


def voisins(db: Session, el: Element, n: int = 6) -> tuple:
    """Fiches de la même catégorie, la plus précise d'abord, puis en remontant l'arbre."""
    principale = categorie_principale(el)
    chemin = arbre.chemin(ARBRE.get(el.type_slug, ()), principale.slug) if principale else []
    for c in reversed(chemin or []):
        proches = db.scalars(select(Element).where(Element.id != el.id, Element.id.in_(
            select(element_categorie.c.element_id).where(element_categorie.c.type_slug == el.type_slug,
                                                         element_categorie.c.categorie_slug.in_(arbre.descendants(c)))))
                             .order_by(Element.titre).limit(n)).all()
        if proches:
            return c, proches
    return None, []


SCHEMA_TYPES = {"personnalite": "Person", "localite": "Place", "ecole": "EducationalOrganization",
                "autorite": "Organization", "entite": "Thing", "banque": "Organization", "marche": "Product",
                "media": "Organization", "enseigne": "Store", "publication": "CreativeWork",
                "formation": "Course", "plateforme": "WebSite", "reseau": "WebSite"}


def _image_absolue(image: str | None) -> str | None:
    return f"{SITE_URL}{image}" if image and image.startswith("/") else image_url(image)


def jsonld_fiche(el: Element, groupe, type_el) -> list[dict]:
    """Données structurées schema.org de la fiche et de son fil d'Ariane."""
    d = el.donnees or {}
    url = f"{SITE_URL}{url_fiche(el)}"
    chose = {"@context": "https://schema.org", "@type": SCHEMA_TYPES.get(el.type_slug, "Thing"),
             "@id": url, "url": url, "name": el.titre, "mainEntityOfPage": url,
             "dateModified": el.modifie_le.date().isoformat() if el.modifie_le else None}
    chose = {k: v for k, v in chose.items() if v}
    if el.description:
        chose["description"] = el.description[:500]
    if el.image:
        chose["image"] = _image_absolue(el.image)
    liens = [url for _, url in liens_reseaux(d, set())]
    if liens:
        chose["sameAs"] = liens
    if el.type_slug == "personnalite":
        for cle, prop in (("date_naissance", "birthDate"), ("date_deces", "deathDate")):
            if isinstance(d.get(cle), str) and re.fullmatch(r"\d{4}(-\d{2}){0,2}", d[cle]):
                chose[prop] = d[cle]  # ISO 8601 seulement (pas « 44 av. J.-C. »)
        for cle, prop in (("lieu_naissance", "birthPlace"), ("lieu_deces", "deathPlace")):
            if isinstance(d.get(cle), str) and d[cle]:
                chose[prop] = {"@type": "Place", "name": d[cle]}
        for cle, prop in (("nationalite", "nationality"), ("profession", "jobTitle"), ("distinctions", "award")):
            if isinstance(d.get(cle), str) and d[cle]:
                chose[prop] = d[cle]
    else:
        for cle, prop in (("date_creation_org", "foundingDate"), ("telephone", "telephone"), ("email", "email")):
            if isinstance(d.get(cle), str) and d[cle]:
                chose[prop] = d[cle]
        if el.image:
            chose["logo"] = _image_absolue(el.image)
        adresse = {k: d[c] for c, k in (("adresse", "streetAddress"), ("code_postal", "postalCode"),
                                         ("ville", "addressLocality"), ("region", "addressRegion"),
                                         ("pays", "addressCountry")) if isinstance(d.get(c), str) and d[c]}
        if adresse:
            chose["address"] = {"@type": "PostalAddress", **adresse}
        try:
            chose["geo"] = {"@type": "GeoCoordinates", "latitude": float(d["latitude"]), "longitude": float(d["longitude"])}
        except (KeyError, TypeError, ValueError):
            pass
    ariane = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i, "name": nom, "item": f"{SITE_URL}{chemin}"}
        for i, (nom, chemin) in enumerate([("Weball", "/"), (groupe.nom, f"/{groupe.slug}"),
                                           (type_el.nom_pluriel, f"/{groupe.slug}/{type_el.slug}"),
                                           (el.titre, url_fiche(el))], start=1)]}
    return [chose, ariane]

"""Application Weball : l'annuaire de l'écosystème WAO (FastAPI + Jinja2 rendu côté serveur)."""
from dataclasses import replace
from hashlib import sha1
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
import json
import os
import re

from fastapi.responses import PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from . import arbre, ines
from .catalogue import OUTILS
from .fiches import date_fr, image_url, libelle, liens_reseaux, vue_fiche
from .db import Base, Element, Terme, element_categorie, element_terme, element_type, make_session_factory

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
templates.env.tests["images"] = lambda v: all(
    isinstance(x, str) and x.startswith("http") and x.lower().rsplit(".", 1)[-1] in ("jpg", "jpeg", "png", "webp", "gif", "svg")
    for x in v)
templates.env.filters["date_fr"] = date_fr
templates.env.filters["img"] = image_url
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


@app.get("/robots.txt", response_class=PlainTextResponse)
def robots():
    return f"User-agent: *\nDisallow: /recherche\nSitemap: {SITE_URL}/sitemap.xml\n"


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
def liste_categorie(request: Request, groupe_slug: str, type_slug: str, rubrique: str,
                    page: int = 1, tri: str = "nom", q: str = "", db: Session = Depends(get_db)):
    return _liste(request, groupe_slug, type_slug, "", "", page, tri, q, db, rubrique=rubrique)


def _liste(request, groupe_slug, type_slug, genre, categorie, page, tri, q, db, rubrique=""):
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
    genres = db.scalars(select(Terme).where(Terme.type_slug == type_slug, Terme.kind == "genre")
                        .options(selectinload(Terme.enfants)).order_by(Terme.ordre, Terme.nom)).all()
    requete = select(Element).where(dans_type(type_slug))
    if chemin:
        requete = requete.where(Element.id.in_(
            select(element_categorie.c.element_id).where(element_categorie.c.type_slug == type_slug,
                                                         element_categorie.c.categorie_slug.in_(arbre.descendants(chemin[-1])))))
    actif = None
    if categorie or genre:
        actif = db.scalar(select(Terme).where(Terme.type_slug == type_slug,
                                              Terme.kind == ("categorie" if categorie else "genre"),
                                              Terme.slug == (categorie or genre)))
        if not actif:
            raise HTTPException(404)
        requete = requete.where(Element.termes.any(Terme.id == actif.id))
    q = q.strip()[:100]
    if q:
        motif = f"%{q}%"
        requete = requete.where(or_(Element.titre.ilike(motif), Element.sous_titre.ilike(motif),
                                    Element.description.ilike(motif)))
    total = db.scalar(select(func.count()).select_from(requete.subquery()))
    page = max(1, page)
    tri = tri if tri in TRIS else "nom"
    elements = db.scalars(requete.options(selectinload(Element.termes)).order_by(*TRIS[tri])
                          .offset((page - 1) * PAR_PAGE).limit(PAR_PAGE)).all()
    # Nombre de fiches par genre et catégorie, comme les compteurs de l'ancienne liste PHP.
    par_terme = dict(db.execute(select(element_terme.c.terme_id, func.count())
                                .join(Terme, Terme.id == element_terme.c.terme_id)
                                .where(Terme.type_slug == type_slug).group_by(element_terme.c.terme_id)).all())
    return templates.TemplateResponse(request, "liste.html", {
        "groupe": groupe, "type": type_el, "genres": genres, "actif": actif, "elements": elements,
        "total": total, "page": page, "pages": max(1, -(-total // PAR_PAGE)), "tri": tri, "q": q,
        "par_terme": par_terme, "total_type": _comptes(db).get(type_slug, 0),
        "jsonld": jsonld_liste(request, groupe, type_el, actif, elements, total, chemin),
        "categories": categories, "chemin": chemin, "par_categorie": comptes_categories(db, type_slug),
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
    found = groupe_et_type(groupe_slug, type_slug)
    if not found:
        raise HTTPException(404)
    el = db.scalar(select(Element).where(Element.type_slug == type_slug, Element.slug == slug)
                   .options(selectinload(Element.termes)))
    if not el:
        # Fiche rangée aussi dans ce type : une seule URL, celle de son type principal.
        el = db.scalar(select(Element).where(Element.slug == slug, dans_type(type_slug)))
        if el and el.type_slug in TYPES_PAR_SLUG:
            return RedirectResponse(url_fiche(el), status_code=301)
        raise HTTPException(404)
    groupe, type_el = found
    return templates.TemplateResponse(request, "fiche.html", {
        "groupe": groupe, "type": type_el, "el": el, "vue": vue_fiche(type_slug, el.donnees, el.sous_titre),
        "voisins": voisins(db, el), "jsonld": jsonld_fiche(el, groupe, type_el), "seo": seo_fiche(el, type_el),
        "rangements": rangements(db, el)})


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
    qualite = el.sous_titre or next((t.nom for t in el.termes if t.kind == "categorie"), None) \
        or next((t.nom for t in el.termes), None)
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
    """Fiches de la même catégorie (à défaut du même genre) : le « Voir toutes les … » du PHP, en mieux."""
    for kind in ("categorie", "genre"):
        for t in (t for t in el.termes if t.kind == kind):
            proches = db.scalars(select(Element).where(Element.id != el.id, Element.termes.any(Terme.id == t.id))
                                 .order_by(Element.titre).limit(n)).all()
            if proches:
                return t, proches
    return None, []


SCHEMA_TYPES = {"personnalite": "Person", "localite": "Place", "ecole": "EducationalOrganization",
                "autorite": "Organization", "entite": "Thing", "banque": "Organization", "marche": "Product",
                "media": "Organization", "boutique": "Store", "publication": "CreativeWork",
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

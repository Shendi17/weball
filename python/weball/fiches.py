"""Mise en page des fiches, reprise des fiches détaillées du site PHP d'origine.

Chaque type a son plan : en-tête (faits clés, statut, liens), sections dans l'ordre du PHP
(avec un rendu adapté : citations, chronologie, vidéos, chiffres clés...) et encadrés de côté.
Tout champ de `donnees` que le plan ne connaît pas est quand même affiché, en fin de fiche
ou dans « En bref », pour ne jamais perdre une information de l'ancienne base.
"""
import re
from dataclasses import dataclass, field
from datetime import date

MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre",
        "octobre", "novembre", "décembre")


@dataclass
class Section:
    ancre: str
    titre: str
    rendu: str  # texte, puces, citations, galerie, videos, oeuvres, chronologie, evenements, lieux,
    #              chiffres, direction, liens, tableau, auto
    valeur: object
    complement: list = field(default_factory=list)  # [(titre, texte)] sous la section (Valeurs, Distinctions)

    @property
    def items(self):
        return items(self.valeur)


@dataclass
class Encadre:
    titre: str
    lignes: list = field(default_factory=list)   # [(libellé, valeur)]
    boutons: list = field(default_factory=list)  # [(libellé, url)]


@dataclass
class VueFiche:
    faits: list            # [(libellé, valeur, note)] sous le titre
    statut: str | None
    boutons: list          # [(libellé, url)] sous le titre
    sections: list         # [Section]
    encadres: list         # [Encadre] colonne de droite
    carte: tuple | None    # (lat, lon, libellé)
    renvois: dict = field(default_factory=dict)  # {libellé du fait: [numéros des sources]} (enquête web d'INES)


LIBELLES = {
    "nombre_magasins": "Nombre de magasins", "fondateurs": "Fondateurs", "occupation": "Activité",
    "competences": "Compétences", "formation_requise": "Formation", "code_isco": "Code ISCO",
    "classe_taxonomique": "Classe", "famille_taxonomique": "Famille",
    "lei": "Identifiant LEI", "maison_mere": "Maison mère", "derniere_annonce_legale": "Dernière annonce légale",
    "editeur": "Éditeur", "note_moyenne": "Note des utilisateurs", "technologies": "Technologies du site",
    "hebergeur": "Hébergeur", "date_enregistrement_domaine": "Nom de domaine déposé le",
    "nationalite": "Nationalité", "date_naissance": "Naissance", "date_deces": "Décès",
    "lieu_naissance": "Lieu de naissance", "lieu_deces": "Lieu de décès", "cause_deces": "Cause du décès",
    "oeuvres_principales": "Œuvres principales", "site_web": "Site web", "wikipedia_url": "Wikipédia",
    "reseaux_sociaux": "Réseaux sociaux", "fondateurs": "Fondateurs", "date_creation_org": "Création", "evenements": "Événements", "videos": "Vidéos",
    "prix_recompenses": "Prix et récompenses", "heritage_culturel": "Héritage culturel",
    "musees_expositions": "Musées et expositions", "lieux_associes": "Lieux associés",
    "produits_associes": "Produits associés", "liens_externes": "Liens externes",
    "galerie_photos": "Galerie", "date_creation_org": "Création", "chiffre_affaires": "Chiffre d'affaires",
    "description_longue": "Présentation", "realisations": "Réalisations", "activites": "Activités",
    "forme_juridique": "Forme juridique", "siret": "SIRET", "tva_intracommunautaire": "TVA intracommunautaire",
    "engagement_rse": "Engagement RSE", "chiffres_cles": "Chiffres clés", "comite_direction": "Comité de direction",
    "fortune": "Fortune", "resultat_net": "Résultat net", "capitalisation": "Capitalisation boursière",
    "actif_total": "Actif total", "population": "Population", "nom_officiel": "Nom officiel", "surnom": "Surnom",
    "actualites": "Actualités", "liens_web": "Ailleurs sur le web", "chaine_youtube": "Chaîne YouTube",
    "registre_officiel": "Registre officiel (France)", "citations_scientifiques": "Citations scientifiques",
    "siren": "SIREN", "denomination": "Dénomination", "commune": "Commune du siège", "fiche": "Fiche officielle",
    "resultat_net": "Résultat net", "langue": "Langue", "revue": "Revue", "duree": "Durée",
    "annee": "Année", "periode": "Période", "categorie": "Catégorie", "realisateur": "Réalisation",
    "role": "Rôle", "issue": "Issue", "resolution": "Résolution", "adversaire": "Adversaire", "conflit": "Conflit",
    "domaine": "Domaine", "impact": "Impact", "heritage": "Héritage", "partenaire": "Partenaire",
    "projet": "Projet", "artiste": "Avec", "total": "Total", "plateforme": "Plateforme", "auteur": "Auteur",
    "date_publication": "Publication", "genre": "Genre", "langue_originale": "Langue originale",
    "nombre_pages": "Pages", "nom_scientifique": "Nom scientifique", "statut_conservation": "Statut de conservation",
    "superficie": "Superficie", "chef_executif": "Dirigé par", "pays_origine": "Pays d'origine",
    "inventeur": "Inventé par", "decerne_par": "Décerné par", "sport": "Sport", "debut": "Début", "fin": "Fin",
    "lieu": "Lieu", "serie": "Série", "taille": "Taille",
}


def libelle(cle: str) -> str:
    return LIBELLES.get(cle) or cle.replace("_", " ").capitalize()


# Clés qui portent le nom d'un élément de liste, l'année, le lien, le texte libre.
CLES_TITRE = ("titre", "nom", "title", "name", "prix", "sujet", "heritage", "artiste", "label", "evenement")
CLES_ANNEE = ("annee", "date", "periode")
CLES_URL = ("url", "lien", "link")
CLES_TEXTE = ("description", "mission", "impact", "evenement", "issue", "resolution")


def items(v) -> list[dict]:
    """Normalise une liste (chaînes ou objets aux clés variées) en éléments {titre, annee, meta, texte, url}."""
    if isinstance(v, dict):
        v = [v]
    if not isinstance(v, list):
        return [{"titre": None, "annee": None, "meta": [], "texte": str(v), "url": None}]
    out = []
    for x in v:
        if not isinstance(x, dict):
            out.append({"titre": str(x), "annee": None, "meta": [], "texte": None,
                        "url": x if _url(x) else None})
            continue
        reste = dict(x)
        titre = next((reste.pop(k) for k in CLES_TITRE if not vide(reste.get(k))), None)
        annee = next((reste.pop(k) for k in CLES_ANNEE if not vide(reste.get(k))), None)
        url = next((reste.pop(k) for k in CLES_URL if _url(reste.get(k))), None)
        texte = next((reste.pop(k) for k in CLES_TEXTE if not vide(reste.get(k))), None)
        image = reste.pop("image", None) if _url(reste.get("image")) else None
        meta = []
        for k, val in reste.items():
            if vide(val):
                continue
            if k in ("type", "ville", "pays", "lieu", "plateforme", "marque", "categorie"):
                meta.append(str(val))
            elif k == "auteur":
                meta.append(f"par {val}")
            elif k == "realisateur":
                meta.append(f"réalisé par {val}")
            else:
                meta.append(f"{libelle(k)} : {val}")
        out.append({"titre": titre, "annee": date_fr(annee) if isinstance(annee, str) else annee,
                    "meta": meta, "texte": texte, "url": url, "image": image})
    return out


# Wikimedia ne sert plus que des largeurs de vignettes standard (220px → erreur 400 depuis 2025).
LARGEURS_WIKIMEDIA = (120, 250, 330, 500, 960, 1280)
_VIGNETTE = re.compile(r"(https://upload\.wikimedia\.org/[^?#]+/thumb/[^?#]+/)(\d+)px-([^/?#]+)$")


def image_url(url):
    """Ramène une vignette Wikimedia à la largeur standard immédiatement supérieure."""
    m = _VIGNETTE.match(url or "")
    if not m:
        return url
    largeur = int(m.group(2))
    if largeur in LARGEURS_WIKIMEDIA:
        return url
    std = next((w for w in LARGEURS_WIKIMEDIA if w >= largeur), LARGEURS_WIKIMEDIA[-1])
    return f"{m.group(1)}{std}px-{m.group(3)}"


def vide(v) -> bool:
    return v in (None, "", [], {}, "0000-00-00") or (isinstance(v, str) and not v.strip())


def _date(v):
    """'1981-09-04' → date, sinon None (années anciennes comprises)."""
    if isinstance(v, str) and len(v) >= 10 and v[4] == v[7] == "-":
        try:
            return date(int(v[:4]), int(v[5:7]), int(v[8:10]))
        except ValueError:
            return None
    return None


NOMBRES = {"population", "effectifs", "nombre_pages"}  # entiers bruts de Wikidata : chiffres groupés


def nombre_fr(v):
    """2089752 → « 2 089 752 » (espace fine insécable), comme on l'écrit en français."""
    t = str(v).strip()
    return f"{int(t):,}".replace(",", "\u202f") if t.lstrip("-").isdigit() else v


def date_fr(v):
    if isinstance(v, str) and re.fullmatch(r"-0*\d{1,4}", v.strip()):  # année avant notre ère : « -300 »
        return f"{int(v.strip()[1:])} av. J.-C."
    d = _date(v) if isinstance(v, str) else None
    if d:
        return f"{'1er' if d.day == 1 else d.day} {MOIS[d.month - 1]} {d.year}"
    if isinstance(v, str) and len(v) == 7 and v[4] == "-" and v[:4].isdigit() and v[5:].isdigit() and 1 <= int(v[5:]) <= 12:
        return f"{MOIS[int(v[5:]) - 1]} {int(v[:4])}"  # date connue au mois près
    return v


def annee(v) -> int | None:
    """Année d'une date '1912-06-23', '1912' ou '44 av. J.-C.' (négative)."""
    if not isinstance(v, str) or not v.strip():
        return None
    t = v.strip()
    try:
        if t.endswith("av. J.-C."):
            return -int(t.split()[0])
        return int(t[:4]) if t[:4].isdigit() else None
    except ValueError:
        return None


def age(debut, fin=None) -> int | None:
    d, f = _date(debut), _date(fin) if fin else date.today()
    if not d or not f:
        return None
    return f.year - d.year - ((f.month, f.day) < (d.month, d.day))


# --- Réseaux et liens ------------------------------------------------------------------------

RESEAUX = (("site_web", "Site officiel"), ("wikipedia_url", "Wikipédia"), ("linkedin_url", "LinkedIn"),
           ("twitter_url", "X (Twitter)"), ("facebook_url", "Facebook"), ("instagram_url", "Instagram"),
           ("youtube_url", "YouTube"), ("blog_url", "Actualités"), ("offres_emploi_url", "Offres d'emploi"),
           ("newsletter_url", "Lettre d'information"))
NOMS_RESEAUX = {"twitter": "X (Twitter)", "x": "X (Twitter)", "instagram": "Instagram", "facebook": "Facebook",
                "linkedin": "LinkedIn", "youtube": "YouTube", "tiktok": "TikTok", "threads": "Threads"}


def _url(v):
    return v if isinstance(v, str) and v.startswith(("http://", "https://")) else None


def liens_reseaux(d: dict, pris: set) -> list:
    """Tous les liens officiels de la fiche, sans doublon : champs *_url, site web et `reseaux_sociaux`."""
    liens, vus = [], set()

    def ajoute(nom, url):
        cle = url.rstrip("/").lower().replace("://www.", "://")
        if url and cle not in vus:
            vus.add(cle)
            liens.append((nom, url))

    for cle, nom in RESEAUX:
        if _url(d.get(cle)):
            ajoute(nom, d[cle])
            pris.add(cle)
    rs = d.get("reseaux_sociaux")
    if isinstance(rs, dict):
        for k, u in rs.items():
            if _url(u):
                ajoute(NOMS_RESEAUX.get(k.lower(), k.capitalize()), u)
        pris.add("reseaux_sociaux")
    elif isinstance(rs, list):
        for x in rs:
            if isinstance(x, dict) and _url(x.get("url")):
                ajoute(x.get("nom") or x.get("reseau") or "Lien", x["url"])
        pris.add("reseaux_sociaux")
    return liens


# --- Plans par type --------------------------------------------------------------------------

STATUTS = {"vivant": "Vivant", "decede": "Décédé", "legendaire": "Légendaire", "inconnu": "Statut inconnu"}

PLAN_PERSONNALITE = (
    # (clé, ancre, titre, rendu)
    ("oeuvres_principales", "oeuvres", "Œuvres et réalisations principales", "oeuvres"),
    ("citations", "citations", "Citations célèbres", "citations"),
    ("anecdotes", "anecdotes", "Anecdotes", "texte"),
    ("influence", "influence", "Influence et héritage", "texte"),
    ("heritage_culturel", "heritage", "Héritage culturel", "tableau"),
    ("prix_recompenses", "prix", "Prix et récompenses", "chronologie"),
    ("collaborations", "collaborations", "Collaborations", "tableau"),
    ("galerie_photos", "galerie", "Galerie photos", "galerie"),
    ("videos", "videos", "Vidéos et interviews", "videos"),
    ("documentaires", "documentaires", "Documentaires et films", "oeuvres"),
    ("livres", "livres", "Livres et biographies", "oeuvres"),
    ("podcasts", "podcasts", "Podcasts", "oeuvres"),
    ("articles", "articles", "Articles", "oeuvres"),
    ("produits_associes", "produits", "Produits et marques associés", "oeuvres"),
    ("timeline", "chronologie", "Chronologie", "chronologie"),
    ("evenements", "evenements", "Événements marquants", "evenements"),
    ("controverses", "controverses", "Controverses", "tableau"),
    ("lieux_associes", "lieux", "Lieux importants", "lieux"),
    ("musees_expositions", "musees", "Musées et expositions", "lieux"),
    ("fondations", "fondations", "Fondations et organisations", "lieux"),
    ("liens_externes", "liens", "Liens externes", "liens"),
)

PLAN_AUTORITE = (
    ("historique", "historique", "Historique", "texte"),
    ("missions", "missions", "Missions", "texte"),
    ("realisations", "realisations", "Réalisations", "texte"),
    ("chiffres_cles", "chiffres", "Chiffres clés", "chiffres"),
    ("comite_direction", "direction", "Comité de direction", "direction"),
    ("conseil_administration", "conseil", "Conseil d'administration", "direction"),
    ("filiales", "filiales", "Filiales et marques", "texte"),
    ("partenaires", "partenaires", "Partenaires", "texte"),
    ("actionnaires", "actionnaires", "Actionnariat", "texte"),
    ("engagement_rse", "rse", "Engagement RSE", "texte"),
    ("certifications", "certifications", "Certifications", "texte"),
    ("actualites", "actualites", "Actualités", "chronologie"),
    ("galerie_images", "galerie", "Galerie photos", "galerie"),
    ("videos", "videos", "Vidéos", "videos"),
    ("documents", "documents", "Documents", "liens"),
    ("liens_externes", "liens", "Liens externes", "liens"),
)


def sources_lisibles(urls: list) -> list[dict]:
    """Adresses brutes (sources de Perplexity) → « [1] Donald J Trump » + site, dans l'ordre des renvois [1], [2]…"""
    from urllib.parse import unquote, urlparse
    out = []
    for i, u in enumerate(urls, 1):
        if isinstance(u, dict):
            out.append(u)
            continue
        if not isinstance(u, str) or not u.startswith("http"):
            continue
        p = urlparse(u)
        morceaux = [m for m in unquote(p.path).split("/") if m and not m.isdigit() and m not in ("index.html", "amp")]
        dernier = re.sub(r"\.(html?|php|aspx?)$", "", morceaux[-1]) if morceaux else ""
        lisible = re.sub(r"[-_+]+", " ", dernier).strip()
        if not lisible or len(lisible) < 3 or re.fullmatch(r"[\w]{20,}", lisible):
            lisible = (p.hostname or u).removeprefix("www.")
        out.append({"titre": f"[{i}] {lisible[:1].upper()}{lisible[1:]}"[:90], "url": u})
    return out


PLAN_MEDIAS = (
    ("galerie_photos", "galerie", "Galerie photos", "galerie"),
    ("biographie", "biographie-detaillee", "Présentation détaillée", "texte"),
    ("comite_direction", "direction", "Dirigeants (registre officiel)", "direction"),
    ("publications_scientifiques", "publications", "Publications scientifiques", "oeuvres"),
    ("actualites", "actualites", "Actualités", "chronologie"),
    ("videos", "videos", "Vidéos", "videos"),
    ("site_officiel_pages", "site-officiel", "Sur le site officiel", "liens"),
    ("liens_web", "sur-le-web", "Ailleurs sur le web", "liens"),
    ("biographie_sources", "sources-presentation", "Sources de la présentation détaillée", "liens"),
    ("sources_enquete", "sources", "Sources de la fiche", "liens"),
)
# Libellés sous lesquels un fait apparaît, quand ce n'est pas celui de LIBELLES (vues personnalité et autorité)
LIBELLES_FAITS = {"date_naissance": "Naissance", "date_deces": "Décès", "date_creation_org": "Création",
                  "ville": "Siège", "dirigeant": "Dirigeant", "effectifs": "Effectifs",
                  "chiffre_affaires": "Chiffre d'affaires", "secteur": "Secteur"}


def renvois(d: dict) -> dict:
    """{libellé affiché: [numéros]} pour les faits trouvés par l'enquête web, renvoyant à « Sources de la fiche »."""
    out = {}
    for cle, info in (d.get("faits_sources") or {}).items():
        if isinstance(info, dict) and info.get("sources"):
            for lib in {LIBELLES_FAITS.get(cle), libelle(cle)} - {None}:  # vue dédiée ou « En bref »
                out[lib] = [int(n) for n in info["sources"]]
    return out


def _sections(d: dict, plan, pris: set) -> list:
    out = []
    for cle, ancre, titre, rendu in plan:
        v = d.get(cle)
        if vide(v) or cle in pris:
            continue
        if rendu in ("texte",) and not isinstance(v, str):
            rendu = "auto"
        out.append(Section(ancre, titre, rendu, v))
        pris.add(cle)
    return out


def _faits(d: dict, cles, pris: set) -> list:
    out = []
    for cle, libelle in cles:
        if not vide(d.get(cle)):
            out.append((libelle, nombre_fr(d[cle]) if cle in NOMBRES else date_fr(d[cle]), None))
            pris.add(cle)
    return out


def vue_personnalite(d: dict, pris: set) -> VueFiche:
    faits = []
    pris.update({"statut", "titre", "profession"})
    naissance, deces = d.get("date_naissance"), d.get("date_deces")
    statut = STATUTS.get(d.get("statut"))
    # Sans date de décès, une personne née il y a plus de 110 ans n'est pas « vivante » :
    # l'ancienne base mettait ce statut par défaut. On n'affiche alors ni statut ni âge.
    douteux = vide(deces) and annee(naissance) is not None and date.today().year - annee(naissance) > 110
    if douteux and d.get("statut") == "vivant":
        statut = None
    if not vide(naissance):
        a = age(naissance) if vide(deces) and not douteux else None
        faits.append(("Naissance", date_fr(naissance), f"{a} ans" if a is not None else None))
    faits += _faits(d, (("lieu_naissance", "Lieu de naissance"),), pris)
    if not vide(deces):
        a = age(naissance, deces) if not vide(naissance) else None
        if a is None and annee(naissance) is not None and annee(deces) is not None:
            n = annee(deces) - annee(naissance)
            a = f"environ {n}" if 0 < n < 130 else None
        faits.append(("Décès", date_fr(deces), f"à {a} ans" if a is not None else None))
    faits += _faits(d, (("lieu_deces", "Lieu de décès"), ("cause_deces", "Cause du décès"),
                        ("nationalite", "Nationalité")), pris)
    pris.update({"date_naissance", "date_deces"})
    boutons = liens_reseaux(d, pris)
    sections = _sections(d, PLAN_PERSONNALITE, pris)
    encadres = []
    if not vide(d.get("distinctions")):
        encadres.append(Encadre("Distinctions", [(None, d["distinctions"])]))
        pris.add("distinctions")
    if not vide(d.get("sources")):
        src = d["sources"] if isinstance(d["sources"], list) else [d["sources"]]
        encadres.append(Encadre("Sources et références", [(None, s) for s in src]))
        pris.add("sources")
    return VueFiche(faits, statut, boutons, sections, encadres, None)


def vue_autorite(d: dict, pris: set) -> VueFiche:
    faits = _faits(d, (("dirigeant", "Dirigeant"), ("date_creation_org", "Création"), ("effectifs", "Effectifs"),
                       ("chiffre_affaires", "Chiffre d'affaires"), ("secteur", "Secteur"), ("domaine", "Domaine")), pris)
    # Le secteur sert déjà de sous-titre sous le nom : pas besoin de le répéter.
    faits = [f for f in faits if not (f[0] in ("Secteur", "Domaine") and f[1] == d.get("_sous_titre"))]
    lieu = ", ".join(str(d[k]) for k in ("ville", "pays") if not vide(d.get(k)))
    if lieu:
        faits.append(("Siège", lieu, None))
    boutons = liens_reseaux(d, pris)
    sections = []
    # Coordonnées : comme la carte « Coordonnées » du PHP (adresse, téléphone, horaires, presse).
    coord = []
    adresse = d.get("adresse")
    ville = " ".join(str(d[k]) for k in ("code_postal", "ville") if not vide(d.get(k)))
    if not vide(adresse) or ville:
        coord.append(("Adresse", "\n".join(x for x in (adresse, ville, d.get("region"), d.get("pays")) if not vide(x))))
    for cle, lib in (("telephone", "Téléphone"), ("fax", "Fax"), ("email", "E-mail"), ("horaires", "Horaires"),
                     ("contact_presse", "Contact presse"), ("email_presse", "E-mail presse"),
                     ("telephone_presse", "Téléphone presse")):
        if not vide(d.get(cle)):
            coord.append((lib, d[cle]))
    pris.update({"adresse", "code_postal", "ville", "region", "pays", "telephone", "fax", "email", "horaires",
                 "contact_presse", "email_presse", "telephone_presse", "latitude", "longitude"})
    if coord:
        sections.append(Section("coordonnees", "Coordonnées", "coordonnees", coord))
    sections += _sections(d, PLAN_AUTORITE, pris)
    for s in sections:
        if s.ancre == "missions" and not vide(d.get("valeurs")):
            s.complement.append(("Valeurs", d["valeurs"]))
            pris.add("valeurs")
        if s.ancre == "realisations" and not vide(d.get("distinctions")):
            s.complement.append(("Distinctions", d["distinctions"]))
            pris.add("distinctions")
    encadres = []
    legal = []
    for cle, lib in (("forme_juridique", "Forme juridique"), ("siret", "SIRET"),
                     ("tva_intracommunautaire", "TVA intracommunautaire"), ("capital_social", "Capital social"),
                     ("bourse_cotation", "Cotation"), ("code_bourse", "Code boursier")):
        if not vide(d.get(cle)):
            legal.append((lib, d[cle]))
            pris.add(cle)
    if legal:
        encadres.append(Encadre("Informations légales", legal))
    for cle, titre in (("valeurs", "Valeurs"), ("distinctions", "Distinctions")):
        if cle not in pris and not vide(d.get(cle)):
            encadres.append(Encadre(titre, [(None, d[cle])]))
            pris.add(cle)
    carte = None
    try:
        lat, lon = float(d.get("latitude")), float(d.get("longitude"))
        if lat or lon:
            carte = (lat, lon)
    except (TypeError, ValueError):
        pass
    return VueFiche(faits, None, boutons, sections, encadres, carte)


def vue_generique(d: dict, pris: set) -> VueFiche:
    boutons = liens_reseaux(d, pris)
    return VueFiche([], STATUTS.get(d.get("statut")) if d.get("statut") in STATUTS else None, boutons, [], [], None)


VUES = {"personnalite": vue_personnalite, "autorite": vue_autorite}
CHAMPS_CACHES = {"resume", "statut", "_sous_titre", "wikidata_id", "relations"}


def vue_fiche(type_slug: str, donnees: dict, sous_titre: str | None = None, titre: str | None = None) -> VueFiche:
    d = {**(donnees or {}), "_sous_titre": sous_titre}
    pris = set(CHAMPS_CACHES)
    vue = VUES.get(type_slug, vue_generique)(d, pris)
    # Veille web publiée par INES (Brave) : actualités, vidéos, pages de référence, pour tous les types
    if isinstance(d.get("biographie_sources"), list):
        d["biographie_sources"] = sources_lisibles(d["biographie_sources"])
    if isinstance(d.get("sources_enquete"), list):
        d["sources_enquete"] = [{"titre": f"[{x.get('n')}] {x.get('titre') or x.get('site') or x.get('url')}"[:110],
                                 "url": x.get("url")} for x in d["sources_enquete"] if isinstance(x, dict) and x.get("url")]
    vue.renvois = renvois(d)
    pris.add("faits_sources")
    vue.sections += _sections(d, PLAN_MEDIAS, pris)
    # Le reste : rien ne se perd. Valeurs simples dans « En bref », structures en fin de fiche.
    en_bref = []
    for k, v in d.items():
        if k in pris or vide(v):
            continue
        if isinstance(v, (str, int, float)):
            if titre and str(v).strip().casefold() == titre.strip().casefold():
                continue  # « Sport : judo » sur la fiche du judo n'apprend rien
            en_bref.append((libelle(k), nombre_fr(v) if k in NOMBRES else date_fr(v) if isinstance(v, str) else v))
        else:
            vue.sections.append(Section(k, libelle(k), "auto", v))
    if en_bref:
        vue.encadres.insert(0, Encadre("En bref", en_bref))
    return vue  # les relations (« Liée à ») sont résolues en liens par main.liens_croises

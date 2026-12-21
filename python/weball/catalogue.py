"""Structure de Weball : 5 groupes x 5 types d'éléments, plus les outils.

Chaque groupe correspond à un type de fiche INES (PROFIL, RESSOURCE, INDICATION,
PRODUIT, ACTION), validé par Anthony le 23/11/2026.

ponytail: catalogue en dur tant que la synchro avec l'arborescence INES (étape 2)
n'existe pas ; ensuite il sera lu depuis l'API INES et ce fichier servira de repli.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class TypeElement:
    slug: str
    nom: str
    nom_pluriel: str
    description: str


@dataclass(frozen=True)
class Groupe:
    slug: str
    nom: str
    fiche_ines: str
    couleur: str
    description: str
    types: tuple[TypeElement, ...]


def _t(slug, nom, pluriel, description):
    return TypeElement(slug, nom, pluriel, description)


GROUPES: tuple[Groupe, ...] = (
    # Ordre de la matrice ACTIVE d'INES : le Guide est au centre, comme ACTION dans OCTAVE.
    # Chaque type est le jumeau de la branche OCTAVE de même rang (décision d'Anthony, 15/12/2026).
    Groupe("classeur", "Classeur", "profil", "#3b5bdb",
           "Qui et quoi : les personnes, les organisations, les êtres et les lieux.", (
               _t("personnalite", "Personnalité", "Personnalités", "Personnes physiques : artistes, penseurs, inventeurs, figures historiques et contemporaines."),
               _t("autorite", "Autorité", "Autorités", "Personnes morales : entreprises, institutions, collectivités, associations et organisations internationales."),
               _t("annuaire", "Annuaire", "Annuaires", "Tous les annuaires du Web : ressources humaines, entreprises, professionnels, services."),
               _t("entite", "Entité", "Entités", "Êtres, objets, réalités et essences : êtres vivants terrestres, marins, aériens, domestiques ou sauvages."),
               _t("localite", "Localité", "Localités", "Lieux : espace, pays, territoires terrestres et marins, villes et espaces virtuels."),
           )),
    Groupe("collection", "Collection", "ressource", "#0c8599",
           "Avec quoi : machines, établissements, infrastructures, banques et réseaux.", (
               _t("instrument", "Instrument", "Instruments", "Machines et outils : logiciels, véhicules, distributeurs, matériel et équipements."),
               _t("office", "Office", "Offices", "Établissements : commerces, services publics, lieux de culture, d'hébergement ou de production."),
               _t("plateforme", "Plateforme", "Plateformes", "Infrastructures : numérique, énergie, transport, eau, industrie."),
               _t("banque", "Banque", "Banques", "Banques institutionnelles et banques de données : images, vidéos, sons, icônes, polices, modèles."),
               _t("reseau", "Réseau", "Réseaux", "Sites web, blogs, vlogs, réseaux sociaux et plateformes communautaires."),
           )),
    Groupe("guide", "Guide", "action", "#2f9e44",
           "Pour agir : projets, carrières, disciplines, concours et campagnes.", (
               _t("projet", "Projet", "Projets", "Vie personnelle : s'organiser, réserver, communiquer, publier, participer."),
               _t("carriere", "Carrière", "Carrières", "Proposer, créer, gérer, utiliser, consulter : métiers, parcours et offres d'emploi."),
               _t("discipline", "Discipline", "Disciplines", "Mission de vie : faire, être, avoir, devenir, transmettre."),
               _t("concours", "Concours", "Concours", "Vie professionnelle : annoncer, louer, ouvrir un compte, investir, acheter et vendre."),
               _t("campagne", "Campagne", "Campagnes", "S'informer : enseigner, lire, suivre, télécharger, approuver."),
           )),
    Groupe("registre", "Registre", "indication", "#7048e8",
           "Pour savoir : publications, archives, écoles, médias et formations.", (
               _t("publication", "Publication", "Publications", "Presse : actualités, journaux d'information, interviews, reportages."),
               _t("archive", "Archive", "Archives", "Documentation : e-books, documents administratifs, fonds documentaires."),
               _t("ecole", "École", "Écoles", "Ressources pédagogiques : livres, cours, manuels, encyclopédies, outils linguistiques."),
               _t("media", "Média", "Médias", "Multimédia : vidéos, images, sons, films et reportages."),
               _t("formation", "Formation", "Formations", "Formations, cursus, stages, événements et certifications."),
           )),
    Groupe("selection", "Sélection", "produit", "#e8590c",
           "Pour obtenir : séances, prestations, marchandises, enseignes et pass.", (
               _t("annonce", "Annonce", "Annonces", "Séances : billetterie, location, consultation, sessions et expériences."),
               _t("catalogue", "Catalogue", "Catalogues", "Prestations : coaching, thérapie, installation, création, expertise."),
               _t("marche", "Marché", "Marchés", "Marchandises et produits numériques : alimentation, vêtements, équipement, électronique, mobilier, e-books, logiciels."),
               _t("enseigne", "Enseigne", "Enseignes", "Enseignes et boutiques, physiques ou en ligne : grande distribution, mode, maison, culture, restauration."),
               _t("adhesion", "Adhésion", "Adhésions", "Pass : accès, abonnements, licences, adhésions et forfaits."),
           )),
)

OUTILS: tuple[TypeElement, ...] = (
    _t("cadran", "Cadran", "Cadrans", "Tableaux de bord et indicateurs."),
    _t("journal", "Journal", "Journaux", "Journal d'activité."),
    _t("ecran", "Écran", "Écrans", "Écrans et affichages."),
)

GROUPES_PAR_SLUG = {g.slug: g for g in GROUPES}
# Types renommés : leurs anciennes adresses redirigent vers les nouvelles (Boutique → Enseigne le 20/12/2026)
TYPES_RENOMMES = {"boutique": "enseigne"}
TYPES_PAR_SLUG = {t.slug: (g, t) for g in GROUPES for t in g.types}


def groupe_et_type(groupe_slug: str, type_slug: str):
    """Renvoie (groupe, type) si le type appartient bien au groupe, sinon None."""
    found = TYPES_PAR_SLUG.get(type_slug)
    return found if found and found[0].slug == groupe_slug else None


assert len(TYPES_PAR_SLUG) == 25, "Weball compte 5 groupes de 5 types"

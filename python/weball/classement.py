"""Cohérence entre les badges d'une personnalité (genre › spécialité, base Weball) et sa catégorie ACTIVE (INES).

Chaque genre appartient à une seule catégorie de Personnalité : le badge « Politique » range toujours la fiche
dans « Politique et gouvernance », « Acteur » dans « Artiste »… La catégorie se déduit donc du genre, et les
deux ne peuvent plus se contredire. Seule « Personnalité atypique », trop large, est rangée fiche par fiche
(tools/classer_fiches.py).
"""

GENRE_CATEGORIE = {
    "personnalite": {
        "artiste": "artiste", "musicien": "artiste", "acteur": "artiste", "realisateur": "artiste", "designer": "artiste",
        "ecrivain": "ecrivain-penseur", "philosophe": "ecrivain-penseur", "penseur": "ecrivain-penseur",
        "conferencier": "ecrivain-penseur", "journaliste": "ecrivain-penseur", "formateur": "ecrivain-penseur",
        "professeur": "ecrivain-penseur", "expert": "ecrivain-penseur",
        "chercheur": "scientifique-inventeur", "inventeur": "scientifique-inventeur",
        "entrepreneur": "dirigeant-entrepreneur", "chef-entreprise": "dirigeant-entrepreneur",
        "investisseur": "dirigeant-entrepreneur", "philanthrope": "dirigeant-entrepreneur",
        "politique": "politique-gouvernance", "activiste": "politique-gouvernance",
        "sportif": "sportif-aventurier", "entraineur": "sportif-aventurier",
        "historique": "figure-historique", "heros": "figure-historique", "militaire": "figure-historique",
        "mystique": "guide-spirituel", "yogi": "guide-spirituel",
        "influenceur": "createur-contenu", "createur-contenu": "createur-contenu", "celebrite": "createur-contenu",
        "animateur": "createur-contenu",
    },
}


def categorie_du_genre(type_slug: str, genre_slug: str | None, categories_connues=None) -> str | None:
    """Catégorie ACTIVE imposée par le genre, si l'arbre la connaît (sinon None : rien n'est imposé)."""
    cat = GENRE_CATEGORIE.get(type_slug, {}).get(genre_slug or "")
    return cat if cat and (categories_connues is None or cat in categories_connues) else None

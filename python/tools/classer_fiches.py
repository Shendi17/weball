"""Range les fiches existantes dans l'arbre ACTIVE et leur ajoute leurs types secondaires.

Classement fait à la main (15/12/2026) d'après le statut juridique de chaque autorité.
Les fiches dont le statut ne correspond à aucune catégorie (ministère, préfecture, HEC,
Institut Pasteur) restent sans catégorie plutôt que mal classées. Les personnalités sont
rangées d'après leur genre de l'ancienne base, dans les catégories propres aux personnalités
créées dans INES le 15/12/2026 ; les « Personnalités atypiques » sont rangées une à une.

Idempotent : relancer après chaque import.
    python -m tools.classer_fiches [--url sqlite:///weball.db]
"""
import argparse

from sqlalchemy import delete, insert, select

from weball.db import DATABASE_URL, Base, Element, element_categorie, element_type, make_session_factory

# (type principal, slug de la fiche) → [(type, catégorie ou None), ...]
CLASSEMENT = {
    ("autorite", "airbus"): [("autorite", "entreprise")],
    ("autorite", "axa"): [("autorite", "entreprise")],
    ("autorite", "lvmh"): [("autorite", "entreprise")],
    ("autorite", "total-energies"): [("autorite", "entreprise")],
    ("autorite", "paris-saint-germain"): [("autorite", "entreprise")],
    ("autorite", "bnp-paribas"): [("autorite", "entreprise"), ("banque", None)],
    ("autorite", "banque-de-france"): [("autorite", "etablissement-public"), ("banque", None)],
    ("autorite", "le-monde"): [("autorite", "entreprise"), ("publication", "journal-d-information")],
    ("autorite", "france-televisions"): [("autorite", "entreprise"), ("media", "video")],
    ("autorite", "radio-france"): [("autorite", "entreprise"), ("media", "audio")],
    ("autorite", "mairie-de-paris"): [("autorite", "collectivite")],
    ("autorite", "croix-rouge-francaise"): [("autorite", "association")],
    ("autorite", "restos-du-coeur"): [("autorite", "association")],
    ("autorite", "wwf-france"): [("autorite", "association")],
    ("autorite", "federation-francaise-de-football"): [("autorite", "association")],
    ("autorite", "unesco"): [("autorite", "organisation-internationale")],
    ("autorite", "ocde"): [("autorite", "organisation-internationale")],
    ("autorite", "universite-paris-saclay"): [("autorite", "etablissement-public")],
    ("autorite", "ecole-polytechnique"): [("autorite", "etablissement-public")],
    ("autorite", "ap-hp-assistance-publique-hopitaux-de-paris"): [("autorite", "etablissement-public")],
    ("autorite", "cnrs"): [("autorite", "etablissement-public")],
    ("autorite", "cea"): [("autorite", "etablissement-public")],
    ("autorite", "musee-du-louvre"): [("autorite", "etablissement-public"), ("office", "culture-loisirs")],
    ("autorite", "opera-national-de-paris"): [("autorite", "etablissement-public"), ("office", "culture-loisirs")],
    ("autorite", "comedie-francaise"): [("autorite", "etablissement-public"), ("office", "culture-loisirs")],
}

# Genre de l'ancienne base → catégorie de Personnalité
GENRES_PERSONNALITE = {
    "Inventeur": "scientifique-inventeur", "Chercheur": "scientifique-inventeur",
    "Musicien": "artiste", "Acteur": "artiste", "Réalisateur": "artiste", "Designer": "artiste",
    "Philosophe": "ecrivain-penseur", "Penseur": "ecrivain-penseur", "Écrivain": "ecrivain-penseur",
    "Conférencier": "ecrivain-penseur",
    "Politique": "dirigeant-entrepreneur", "Entrepreneur": "dirigeant-entrepreneur",
    "Sportif": "sportif-aventurier",
    "Personnalité Historique": "figure-historique", "Militaire": "figure-historique",
    "Héros/Légende": "figure-historique",
    "Personnalité Mystique": "guide-spirituel", "Yogi": "guide-spirituel",
    "Influenceur": "createur-contenu",
}
PERSONNALITES = {  # quand le genre ne suffit pas (« Personnalité atypique ») ou se trompe
    "steve-jobs": "dirigeant-entrepreneur", "banksy": "artiste", "harry-houdini": "artiste",
    "diogene-de-sinope": "ecrivain-penseur", "felix-baumgartner": "sportif-aventurier",
    "temple-grandin": "scientifique-inventeur",
}


def _classement_personnalites(db) -> dict:
    from weball.db import Terme
    classement = {}
    for el in db.scalars(select(Element).where(Element.type_slug == "personnalite")):
        cats = {PERSONNALITES.get(el.slug)} if el.slug in PERSONNALITES else \
               {GENRES_PERSONNALITE[t.nom] for t in el.termes if t.kind == "genre" and t.nom in GENRES_PERSONNALITE}
        if cats:
            classement[("personnalite", el.slug)] = [("personnalite", c) for c in sorted(cats)]
    return classement


def classer(db, classement=None) -> int:
    classement = classement or {**CLASSEMENT, **_classement_personnalites(db)}
    n = 0
    for (type_slug, slug), places in classement.items():
        el = db.scalar(select(Element).where(Element.type_slug == type_slug, Element.slug == slug))
        if not el:
            continue
        db.execute(delete(element_categorie).where(element_categorie.c.element_id == el.id))
        db.execute(delete(element_type).where(element_type.c.element_id == el.id))
        for t, cat in places:
            if t != el.type_slug:
                db.execute(insert(element_type).values(element_id=el.id, type_slug=t))
            if cat:
                db.execute(insert(element_categorie).values(element_id=el.id, type_slug=t, categorie_slug=cat))
        n += 1
    return n


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default=DATABASE_URL)
    args = p.parse_args()
    engine, Session = make_session_factory(args.url)
    Base.metadata.create_all(engine)
    with Session() as db:
        n = classer(db)
        db.commit()
    print(f"{n} fiches classées")


if __name__ == "__main__":
    main()

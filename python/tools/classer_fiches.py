"""Range les fiches de l'ancienne base dans l'arbre ACTIVE et leur ajoute leurs types secondaires.

Classement fait à la main (15/12/2026, revu le 19/12/2026) : chaque Autorité est rangée d'après son statut
puis sa nature (Entreprise › Grande entreprise…). Les Personnalités, elles, sont rangées par
tools/migrer_classement.py d'après leurs anciens badges, devenus les niveaux 4 et 5 de l'arbre.

Idempotent : relancer après chaque import.
    python -m tools.classer_fiches [--url sqlite:///weball.db]
"""
import argparse

from sqlalchemy import delete, insert, select

from weball.db import DATABASE_URL, Base, Element, element_categorie, element_type, make_session_factory

# (type principal, slug de la fiche) → [(type, catégorie ou None), ...]
# (type principal, slug de la fiche) → [(type, catégorie la plus précise), ...] ; le premier est le type principal.
# Les institutions sont d'abord des Autorités (une université : Autorité, et aussi École), comme dans INES.
CLASSEMENT = {
    ("autorite", "airbus"): [('autorite', 'grande-entreprise')],
    ("autorite", "axa"): [('autorite', 'grande-entreprise')],
    ("autorite", "lvmh"): [('autorite', 'grande-entreprise')],
    ("autorite", "total-energies"): [('autorite', 'grande-entreprise')],
    ("autorite", "adobe"): [('autorite', 'grande-entreprise')],
    ("autorite", "paris-saint-germain"): [('autorite', 'club-sportif-professionnel')],
    ("autorite", "bnp-paribas"): [('autorite', 'grande-entreprise'), ('banque', 'banque-institutionnelle')],
    ("autorite", "banque-de-france"): [('autorite', 'banque-publique'), ('banque', 'banque-institutionnelle')],
    ("autorite", "le-monde"): [('autorite', 'grande-entreprise'), ('publication', 'journal-d-information')],
    ("autorite", "france-televisions"): [('autorite', 'entreprise-publique')],
    ("autorite", "radio-france"): [('autorite', 'entreprise-publique')],
    ("autorite", "mairie-de-paris"): [('autorite', 'commune')],
    ("autorite", "croix-rouge-francaise"): [('autorite', 'association-caritative')],
    ("autorite", "restos-du-coeur"): [('autorite', 'association-caritative')],
    ("autorite", "wwf-france"): [('autorite', 'ong')],
    ("autorite", "federation-francaise-de-football"): [('autorite', 'federation-sportive')],
    ("autorite", "institut-pasteur"): [('autorite', 'fondation')],
    ("autorite", "unesco"): [('autorite', 'organisation-intergouvernementale')],
    ("autorite", "ocde"): [('autorite', 'organisation-intergouvernementale')],
    ("autorite", "universite-paris-saclay"): [('autorite', 'etablissement-enseignement'), ('ecole', 'universite')],
    ("autorite", "ecole-polytechnique"): [('autorite', 'etablissement-enseignement'), ('ecole', 'grande-ecole')],
    ("autorite", "hec-paris"): [('autorite', 'etablissement-enseignement'), ('ecole', 'grande-ecole')],
    ("autorite", "ap-hp-assistance-publique-hopitaux-de-paris"): [('autorite', 'etablissement-sante')],
    ("autorite", "cnrs"): [('autorite', 'organisme-recherche')],
    ("autorite", "cea"): [('autorite', 'organisme-recherche')],
    ("autorite", "musee-du-louvre"): [('autorite', 'institution-culturelle'), ('office', 'culture-loisirs')],
    ("autorite", "opera-national-de-paris"): [('autorite', 'institution-culturelle'), ('office', 'culture-loisirs')],
    ("autorite", "comedie-francaise"): [('autorite', 'institution-culturelle'), ('office', 'culture-loisirs')],
    ("autorite", "ministere-de-l-interieur"): [('autorite', 'ministere-administration')],
    ("autorite", "prefecture-de-police-de-paris"): [('autorite', 'ministere-administration')],
    # Un item par Classe, ajoutés le 19/12/2026 pour repérer les trous de l'arbre
    ("plateforme", "fiverr"): [("plateforme", "services-independants"), ("autorite", "grande-entreprise")],
    ("plateforme", "netflix"): [("plateforme", "streaming"), ("adhesion", "abonnement"), ("instrument", "logiciel"),
                                ("autorite", "grande-entreprise")],
    ("entite", "lion"): [("entite", "terrestre")],
    ("discipline", "judo"): [("discipline", "sport-de-combat")],
    ("concours", "prix-nobel"): [("concours", "prix-distinction")],
    ("publication", "le-petit-prince"): [("publication", "livre")],
    ("autorite", "sorbonne-universite"): [("autorite", "etablissement-enseignement"), ("ecole", "universite")],
    ("localite", "paris"): [("localite", "territoire-terrestre")],
    ("instrument", "linux"): [("instrument", "logiciel")],
}


def classer(db, classement=None) -> int:
    classement = classement or CLASSEMENT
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

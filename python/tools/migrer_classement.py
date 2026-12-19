"""Reclasse les fiches dans l'arbre ACTIVE à 5 niveaux (19/12/2026).

Les anciens badges des Personnalités (genre › spécialité) sont devenus les niveaux 4 et 5 de l'arbre dans INES :
chaque fiche est rangée à la place la plus précise que ses badges indiquent (Politique › Président). Les autres
fiches suivent tools/classer_fiches.py. Puis contrôle : toute place doit exister dans l'arbre.

Idempotent. Après la mise en ligne de l'arbre dans INES et le redémarrage de Weball :
    python -m tools.migrer_classement [--url ...]
"""
import argparse

from sqlalchemy import select

from tools.classer_fiches import classer
from weball import main as m
from weball.db import DATABASE_URL, Base, Element, element_categorie, make_session_factory


def migrer(db) -> dict:
    n = 0
    for el in db.scalars(select(Element).where(Element.type_slug == "personnalite")):
        cats = {c["slug"] for c in m.chemins_du_type("personnalite")}
        cible = m.categorie_des_termes([{"kind": t.kind, "slug": t.slug} for t in el.termes], cats)
        if cible:
            m.ranger(db, el, "personnalite", cible)
            n += 1
    autres = classer(db)
    db.flush()
    inconnues = [(e, t, c) for e, t, c in db.execute(select(element_categorie))
                 if not m.arbre.chemin(m.ARBRE.get(t, ()), c)]
    return {"personnalites": n, "autres": autres, "inconnues": inconnues}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default=DATABASE_URL)
    args = p.parse_args()
    engine, Session = make_session_factory(args.url)
    Base.metadata.create_all(engine)
    with Session() as db:
        r = migrer(db)
        if r["inconnues"]:
            raise SystemExit(f"Places absentes de l'arbre, rien n'est écrit : {r['inconnues']}")
        db.commit()
    print(f"{r['personnalites']} personnalités et {r['autres']} autres fiches rangées")


if __name__ == "__main__":
    main()

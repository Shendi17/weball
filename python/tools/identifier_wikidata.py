"""Retrouve l'élément Wikidata (QID) de chaque fiche qui a un article Wikipédia, et l'enregistre
dans `donnees.wikidata_id`.

Usage : python -m tools.identifier_wikidata [--url postgresql+psycopg://...] [--essai]

Ce QID est l'identifiant commun avec INES : il relie les fiches entre elles (encadré « Liée à »),
évite les doublons quand INES publie une fiche, et permettra de les enrichir. Seules les fiches dont
l'article Wikipédia est connu sont identifiées : c'est sûr (l'article désigne un seul élément).
Rien d'autre n'est modifié. Idempotent.
"""
import argparse
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy.orm.attributes import flag_modified  # noqa: E402

from tools.completer_wikidata import entite  # noqa: E402
from weball.db import DATABASE_URL, Element, make_session_factory  # noqa: E402


def titre_wikipedia(url: str | None) -> str | None:
    if not url or "fr.wikipedia.org/wiki/" not in url:
        return None
    return urllib.parse.unquote(url.split("/wiki/", 1)[1].split("#")[0]).replace("_", " ")


def identifier(s, essai: bool = False, chercher=entite) -> int:
    n = 0
    for el in s.query(Element).order_by(Element.id):
        d = el.donnees or {}
        titre = titre_wikipedia(d.get("wikipedia_url"))
        if d.get("wikidata_id") or not titre:
            continue
        e = chercher(titre)
        if e and e.get("id", "").startswith("Q"):
            print(f"{el.titre} → {e['id']}")
            el.donnees = {**d, "wikidata_id": e["id"]}
            flag_modified(el, "donnees")
            n += 1
    if not essai:
        s.commit()
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=DATABASE_URL)
    ap.add_argument("--essai", action="store_true", help="n'enregistre rien")
    a = ap.parse_args()
    _, Session = make_session_factory(a.url)
    with Session() as s:
        print(f"{identifier(s, a.essai)} fiches identifiées")


if __name__ == "__main__":
    main()

"""Complète et corrige les dates et lieux des personnalités depuis Wikidata.

Usage : python -m tools.completer_wikidata [--url postgresql+psycopg://...] [--essai]

L'ancienne base marquait « vivant » des personnes mortes depuis longtemps (Alan Turing, Marie Curie...)
et remplaçait les dates inconnues par le 1er janvier. Pour chaque personnalité, on retrouve l'élément
Wikidata par son article Wikipédia (ou son nom), puis on reprend :
naissance (P569), décès (P570), lieu de naissance (P19), lieu de décès (P20), lien Wikipédia.
Une date connue seulement à l'année est enregistrée sous la forme « 1162 ».
Toute erreur réseau arrête le script sans rien enregistrer.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy.orm.attributes import flag_modified  # noqa: E402

from weball.db import DATABASE_URL, Element, make_session_factory  # noqa: E402

UA = {"User-Agent": "WeballBot/1.0 (+https://weball.weballone.com)"}
API = "https://www.wikidata.org/w/api.php"


def _get(url: str) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
        time.sleep(0.2)
        return json.load(r)


def entite(titre_wiki: str) -> dict | None:
    q = urllib.parse.urlencode({"action": "wbgetentities", "sites": "frwiki", "titles": titre_wiki,
                                "props": "claims|sitelinks", "sitefilter": "frwiki", "normalize": 1,
                                "format": "json", "redirects": "yes"})
    ents = [e for k, e in _get(f"{API}?{q}").get("entities", {}).items() if not k.startswith("-")]
    return ents[0] if ents else None


def _mots(t: str) -> set:
    import unicodedata
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower()
    return {m for m in t.replace("-", " ").replace(".", " ").split() if m}


def chercher(titre: str, annee: str) -> dict | None:
    """Recherche Wikidata quand l'article n'est pas connu (« Lucas Squeezie », « Marshall Eminem »).
    On n'accepte qu'une personne dont tous les mots du nom figurent dans le titre de la fiche
    et dont l'année de naissance est celle de l'ancienne fiche (sinon « Roi Arthur » deviendrait
    l'animateur Arthur)."""
    if not annee:
        return None
    mots = titre.split()
    for essai in dict.fromkeys([titre, " ".join(mots[-2:]), mots[-1]]):
        q = urllib.parse.urlencode({"action": "wbsearchentities", "search": essai, "language": "fr",
                                    "type": "item", "limit": 5, "format": "json"})
        for r in _get(f"{API}?{q}").get("search", []):
            if r.get("label") and _mots(r["label"]) <= _mots(titre):
                q2 = urllib.parse.urlencode({"action": "wbgetentities", "ids": r["id"], "props": "claims|sitelinks",
                                             "sitefilter": "frwiki", "format": "json"})
                ent = _get(f"{API}?{q2}")["entities"][r["id"]]
                naissance = date_wikidata(_valeur(ent, "P569")) or ""
                if _humain(ent) and naissance[:4].lstrip("0") == annee.lstrip("0"):
                    return ent
    return None


def _humain(ent: dict) -> bool:
    return any(c["mainsnak"].get("datavalue", {}).get("value", {}).get("id") == "Q5"
               for c in ent.get("claims", {}).get("P31", []))


def libelles(ids: list[str]) -> dict:
    if not ids:
        return {}
    q = urllib.parse.urlencode({"action": "wbgetentities", "ids": "|".join(ids), "props": "labels",
                                "languages": "fr|en", "format": "json"})
    out = {}
    for k, e in _get(f"{API}?{q}").get("entities", {}).items():
        lab = e.get("labels", {})
        out[k] = (lab.get("fr") or lab.get("en") or {}).get("value")
    return out


def _valeur(ent: dict, prop: str):
    for c in ent.get("claims", {}).get(prop, []):
        if c.get("rank") == "deprecated":
            continue
        dv = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        if dv is not None:
            return dv
    return None


def date_wikidata(v) -> str | None:
    """{'time': '+1912-06-23T00:00:00Z', 'precision': 11} → '1912-06-23' ; précision année → '1912'."""
    if not isinstance(v, dict) or "time" not in v:
        return None
    t, p = v["time"], v.get("precision", 11)
    signe, corps = t[0], t[1:]
    annee, mois, jour = corps.split("T")[0].split("-")
    annee = str(int(annee))
    if signe == "-":
        return f"{annee} av. J.-C."
    if p >= 11:
        return f"{int(annee):04d}-{mois}-{jour}"
    if p == 10:
        return f"{int(annee):04d}-{mois}"
    return annee if p == 9 else None


def titre_wikipedia(el: Element) -> str:
    wiki = (el.donnees or {}).get("wikipedia_url") or ""
    if "fr.wikipedia.org/wiki/" in wiki:
        return urllib.parse.unquote(wiki.rsplit("/wiki/", 1)[1]).replace("_", " ")
    return el.titre


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default=DATABASE_URL)
    p.add_argument("--essai", action="store_true")
    a = p.parse_args()
    _, Session = make_session_factory(a.url)
    with Session() as s:
        for el in s.query(Element).filter(Element.type_slug == "personnalite").order_by(Element.titre):
            ent = entite(titre_wikipedia(el))
            if not ent or not _humain(ent):
                ent = chercher(el.titre, str((el.donnees or {}).get("date_naissance") or "")[:4])
            if not ent:
                print(f"? {el.titre} : aucune personne correspondante sur Wikidata, inchangé")
                continue
            d, avant = el.donnees, dict(el.donnees)
            naissance, deces = date_wikidata(_valeur(ent, "P569")), date_wikidata(_valeur(ent, "P570"))
            lieux = {k: (_valeur(ent, prop) or {}).get("id") for k, prop in (("lieu_naissance", "P19"), ("lieu_deces", "P20"))}
            noms = libelles([i for i in lieux.values() if i])
            if naissance:
                d["date_naissance"] = naissance
            if deces:
                d["date_deces"] = deces
                d["statut"] = "decede"
            elif naissance and d.get("statut") == "decede":
                d.pop("statut")
            for k, i in lieux.items():
                if i and noms.get(i) and not d.get(k):
                    d[k] = noms[i]
            lien = ent.get("sitelinks", {}).get("frwiki", {}).get("title")
            if lien and not d.get("wikipedia_url"):
                d["wikipedia_url"] = "https://fr.wikipedia.org/wiki/" + urllib.parse.quote(lien.replace(" ", "_"))
            changes = {k: (avant.get(k), d.get(k)) for k in set(avant) | set(d) if avant.get(k) != d.get(k)}
            if changes:
                print(f"✓ {el.titre} ({ent['id']}) : " + "; ".join(f"{k} {v[0]!r} → {v[1]!r}" for k, v in sorted(changes.items())))
                flag_modified(el, "donnees")
        if a.essai:
            s.rollback()
        else:
            s.commit()


if __name__ == "__main__":
    main()

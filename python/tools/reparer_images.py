"""Remplace les photos Wikimedia introuvables des fiches par la bonne vignette.

Usage : python -m tools.reparer_images [--url postgresql+psycopg://...] [--essai]

Beaucoup d'URL de l'ancienne base pointent vers un mauvais dossier de vignette (404), ou une
largeur que Wikimedia ne sert plus. Pour chaque image (photo, logo, galerie) :
1. la vignette standard (weball.fiches.image_url) répond : on garde ;
2. sinon on redemande le même fichier à Wikimedia Commons (Special:FilePath), qui trouve le bon dossier ;
3. sinon, pour la photo principale, on prend l'image de l'article Wikipédia de la fiche ;
4. sinon on retire l'image (la carte affiche alors l'initiale, sans requête cassée).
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
from weball.fiches import image_url  # noqa: E402

UA = {"User-Agent": "WeballBot/1.0 (+https://weball.weballone.com)"}
CHAMPS_GALERIE = ("galerie_photos", "galerie_images")


def repond(url: str) -> str | None:
    """URL finale si elle renvoie une image, None si Wikimedia répond qu'elle n'existe pas.
    Toute autre erreur (réseau, certificat) arrête le script sans rien enregistrer :
    on ne retire jamais une image faute d'avoir pu la vérifier."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
            ok = r.status == 200 and r.headers.get_content_type().startswith("image/")
            return r.url.split("?", 1)[0] if ok else None
    except urllib.error.HTTPError as e:
        if e.code in (400, 404, 410):
            return None
        raise
    finally:
        time.sleep(0.2)  # rester poli avec Wikimedia


def _nom_fichier(url: str) -> str | None:
    if "upload.wikimedia.org" not in url:
        return None
    parties = urllib.parse.urlparse(url).path.split("/")
    if "thumb" in parties:
        i = parties.index("thumb")
        return parties[i + 3] if len(parties) > i + 3 else None
    return parties[-1]


def _image_wikipedia(el: Element) -> str | None:
    wiki = (el.donnees or {}).get("wikipedia_url") or ""
    titre = urllib.parse.unquote(wiki.rsplit("/wiki/", 1)[1]) if "/wiki/" in wiki else el.titre
    api = f"https://fr.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(titre.replace(' ', '_'), safe='')}"
    try:
        with urllib.request.urlopen(urllib.request.Request(api, headers=UA), timeout=20) as r:
            vignette = (json.load(r).get("thumbnail") or {}).get("source")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    return vignette.split("?", 1)[0] if vignette else None


def reparer(url: str) -> str | None:
    if not url or not url.startswith("http"):
        return url  # photos locales (/photos/...) : servies par Weball
    if repond(image_url(url)):
        return image_url(url)
    nom = _nom_fichier(url)
    if nom:
        return repond(f"https://commons.wikimedia.org/wiki/Special:FilePath/{nom}?width=330")
    return None


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default=DATABASE_URL)
    p.add_argument("--essai", action="store_true", help="affiche sans rien enregistrer")
    a = p.parse_args()
    _, Session = make_session_factory(a.url)
    bilan = {"gardées": 0, "réparées": 0, "wikipédia": 0, "retirées": 0}
    with Session() as s:
        for el in s.query(Element).order_by(Element.id):
            if el.image and el.image.startswith("http"):
                neuve = reparer(el.image)
                if not neuve and el.type_slug == "personnalite":
                    neuve = _image_wikipedia(el)
                    bilan["wikipédia"] += bool(neuve)
                cle = "gardées" if neuve == el.image else "réparées" if neuve else "retirées"
                bilan[cle] += 1
                if neuve != el.image:
                    print(f"{el.titre}: {el.image} -> {neuve}")
                    el.image = neuve
            for champ in CHAMPS_GALERIE:
                galerie = (el.donnees or {}).get(champ)
                if isinstance(galerie, list) and galerie:
                    neuve = [u for u in (reparer(x) if isinstance(x, str) else None for x in galerie) if u]
                    if neuve != galerie:
                        print(f"{el.titre} / {champ}: {len(galerie)} -> {len(neuve)} images")
                        if neuve:
                            el.donnees[champ] = neuve
                        else:
                            el.donnees.pop(champ)
                        flag_modified(el, "donnees")
        if a.essai:
            s.rollback()
        else:
            s.commit()
    print(bilan)


if __name__ == "__main__":
    main()

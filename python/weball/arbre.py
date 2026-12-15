"""Arbre de la matrice ACTIVE : sous chacun des 25 types, jusqu'à 3 niveaux de catégories.

L'arbre se modifie seulement dans INES (décision d'Anthony, 15/12/2026) : Weball le lit au
démarrage sur `/api/active-matrix/tree`. Tant que cette API n'existe pas ou ne répond pas,
Weball utilise `arbre_repli.json`, tiré des sous-branches de la matrice OCTAVE jumelle
(chaque type ACTIVE a une seule branche OCTAVE de même rang).

Les fiches sont reliées aux catégories par leur slug (table `element_categorie`) : le slug
d'une catégorie doit rester stable dans INES.
"""
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from urllib.request import Request, urlopen

from slugify import slugify

from .ines import INES_API_URL

log = logging.getLogger("weball.arbre")
REPLI = Path(__file__).with_name("arbre_repli.json")
NIVEAU_MAX = 5  # Classe (1), Type (2), puis 3 niveaux de catégories


@dataclass(frozen=True)
class Categorie:
    slug: str
    nom: str
    niveau: int
    description: str = ""
    octave_id: str | None = None
    ines_id: str | None = None
    enfants: tuple["Categorie", ...] = field(default=())


def _categories(noeuds, niveau: int) -> tuple[Categorie, ...]:
    if niveau > NIVEAU_MAX:
        return ()
    return tuple(
        Categorie(slug=n.get("slug") or slugify(n.get("name") or n.get("nom") or ""),
                  nom=n.get("name") or n.get("nom") or "", niveau=niveau,
                  description=n.get("description") or "", octave_id=n.get("octave_id"),
                  ines_id=n.get("id") if isinstance(n.get("id"), str) else None,
                  enfants=_categories(n.get("children") or n.get("enfants") or [], niveau + 1))
        for n in sorted(noeuds, key=lambda n: n.get("order_index", 0)))


def depuis_ines(arbre) -> dict[str, tuple[Categorie, ...]]:
    """Arbre INES (Classes > types > catégories) → {slug du type: catégories}."""
    racines = arbre if isinstance(arbre, list) else arbre.get("children") or [arbre]
    return {t["slug"]: _categories(t.get("children") or [], 3)
            for classe in racines for t in classe.get("children") or [] if t.get("slug")}


def depuis_repli(chemin: Path = REPLI) -> dict[str, tuple[Categorie, ...]]:
    donnees = json.loads(chemin.read_text(encoding="utf-8"))
    return {slug: _categories(t["categories"], 3) for slug, t in donnees.items()}


SOURCE = "repli"  # « ines » quand le dernier chargement vient d'INES (affiché dans /admin)


def charger_arbre(url: str = INES_API_URL, timeout: float = 3) -> dict[str, tuple[Categorie, ...]]:
    global SOURCE
    SOURCE = "repli"
    if url:
        try:
            with urlopen(Request(f"{url.rstrip('/')}/api/active-matrix/tree",
                                 headers={"Accept": "application/json"}), timeout=timeout) as r:
                arbre = depuis_ines(json.load(r))
            if any(arbre.values()):
                SOURCE = "ines"
                return arbre
            log.warning("Matrice ACTIVE d'INES sans catégories, arbre de repli utilisé")
        except Exception as e:  # INES indisponible : le site ne tombe jamais à cause d'INES
            log.warning("Matrice ACTIVE d'INES illisible (%s), arbre de repli utilisé", e)
    return depuis_repli()


def chemin(categories: tuple[Categorie, ...], slug: str) -> list[Categorie] | None:
    """Catégories de la racine jusqu'à `slug` inclus, ou None."""
    for c in categories:
        if c.slug == slug:
            return [c]
        sous = chemin(c.enfants, slug)
        if sous:
            return [c, *sous]
    return None


def descendants(c: Categorie) -> list[str]:
    """Slugs de la catégorie et de toutes ses sous-catégories."""
    return [c.slug, *(s for e in c.enfants for s in descendants(e))]

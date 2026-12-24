"""Veille des fiches (enrichissement, étape 3) : chaque fiche est réenrichie par INES à intervalle régulier
(par défaut tous les 30 jours), et les faits qui changent sont notés dans son historique.

Une fiche à la fois, la plus ancienne d'abord, toutes les heures au plus : quelques centimes d'IA par fiche
dans INES, et aucune charge sensible sur les sites et les bases consultés.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

log = logging.getLogger("weball.veille")

JOURS = int(os.environ.get("WEBALL_VEILLE_JOURS", "30"))
INTERVALLE = int(os.environ.get("WEBALL_VEILLE_INTERVALLE", "3600"))  # secondes entre deux fiches
ACTIVE = os.environ.get("WEBALL_VEILLE", "1") not in ("0", "non", "false")
HISTORIQUE_MAX = 30

# Champs qui ne sont pas des faits : listes de liens, médias, sources, tenue de la fiche
NON_FAITS = {"sources", "relations", "actualites", "videos", "liens_web", "galerie_photos", "photos_retirees",
             "image_choisie", "sources_enquete", "faits_sources", "biographie_sources", "site_officiel_pages",
             "publications_scientifiques", "reseaux_sociaux", "comite_direction", "contradictions",
             "historique_veille", "veille_le", "wikidata_id", "wikipedia_url", "registre_officiel", "biographie"}


def maintenant() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def faits_de(donnees: dict | None) -> dict[str, Any]:
    """Les faits comparables d'une fiche : valeurs simples (texte, nombre), hors listes et tenue."""
    return {k: v for k, v in (donnees or {}).items()
            if k not in NON_FAITS and isinstance(v, (str, int, float)) and str(v).strip()}


def changements(avant: dict, apres: dict, date: str) -> list[dict]:
    """Faits ajoutés, modifiés ou retirés entre deux états de la fiche."""
    a, b = faits_de(avant), faits_de(apres)
    return [{"date": date, "cle": k, "avant": a.get(k), "apres": b.get(k)}
            for k in sorted(a.keys() | b.keys()) if str(a.get(k)) != str(b.get(k))]


def noter(donnees: dict, avant: dict, date: str) -> list[dict]:
    """Ajoute à l'historique de la fiche ce qui a changé depuis `avant`, et la date de veille."""
    nouveaux = changements(avant, donnees, date)
    donnees["historique_veille"] = (nouveaux + list(donnees.get("historique_veille") or []))[:HISTORIQUE_MAX] or None
    donnees["veille_le"] = date
    return nouveaux


def derniere_verification(el) -> str:
    """Date de la dernière veille, ou à défaut de la dernière mise à jour de la fiche (enrichie à la main)."""
    d = (el.donnees or {}).get("veille_le")
    if d:
        return d
    m = getattr(el, "modifie_le", None)
    return m.replace(tzinfo=timezone.utc).isoformat(timespec="seconds") if m else ""


def a_veiller(db, Element, types, jours: int = JOURS):
    """La fiche la plus anciennement veillée (jamais veillée d'abord), si elle a passé `jours`."""
    limite = (datetime.now(timezone.utc) - timedelta(days=jours)).isoformat(timespec="seconds")
    meilleure, date_meilleure = None, None
    for el in db.scalars(select(Element).where(Element.type_slug.in_(types))):
        d = derniere_verification(el)
        if d < limite and (meilleure is None or d < date_meilleure):
            meilleure, date_meilleure = el, d
    return meilleure


async def un_tour() -> dict | None:
    """Réenrichit la fiche la plus ancienne, si l'une est due, et note ses changements."""
    from . import main as m  # import tardif : main démarre la veille
    from .db import Element
    with m.SessionLocal() as db:
        el = a_veiller(db, Element, list(m.TYPES_PAR_SLUG))
        if el is None:
            return None
        avant, ident = dict(el.donnees or {}), el.id
        etat = await m.demander_enrichissement(db, el)
    with m.SessionLocal() as db:  # INES a republié la fiche par /api/fiches/import : on relit
        el = db.get(Element, ident)
        d = dict(el.donnees or {})
        nouveaux = noter(d, avant if etat is None else d, maintenant())
        if etat is not None:
            d["veille_erreur"] = etat
        else:
            d.pop("veille_erreur", None)
        el.donnees = d
        db.commit()
        log.info("veille %s/%s : %s, %d changement(s)", el.type_slug, el.slug, etat or "ok", len(nouveaux))
        return {"fiche": f"{el.type_slug}/{el.slug}", "etat": etat or "ok", "changements": nouveaux}


async def boucle() -> None:
    while True:
        await asyncio.sleep(INTERVALLE)
        try:
            await un_tour()
        except Exception:  # la veille ne doit jamais arrêter le site
            log.exception("veille : tour en échec")


def tableau(elements) -> dict:
    """Tableau de bord des sources et de la veille (page /admin) à partir de toutes les fiches."""
    from collections import Counter
    from urllib.parse import urlparse
    limite = (datetime.now(timezone.utc) - timedelta(days=JOURS)).isoformat(timespec="seconds")
    sites, faits, confirmes, enquetees, veillees, dues = Counter(), 0, 0, 0, 0, 0
    changements_recents, desaccords, erreurs = [], [], []
    for el in elements:
        d = el.donnees or {}
        if d.get("sources_enquete"):
            enquetees += 1
            for s in d["sources_enquete"]:
                hote = (urlparse(s.get("url") or "").hostname or "").removeprefix("www.")
                if hote:
                    sites[hote] += 1
        for fs in (d.get("faits_sources") or {}).values():
            faits += 1
            confirmes += (fs or {}).get("confiance", 0) >= 2
        if d.get("veille_le"):
            veillees += 1
        if derniere_verification(el) < limite:
            dues += 1
        changements_recents += [(c, el) for c in d.get("historique_veille") or []]
        desaccords += [(c, el) for c in d.get("contradictions") or []]
        if d.get("veille_erreur"):
            erreurs.append((d["veille_erreur"], el))
    changements_recents.sort(key=lambda x: x[0].get("date") or "", reverse=True)
    return {"enquetees": enquetees, "veillees": veillees, "dues": dues, "faits": faits, "confirmes": confirmes,
            "part_confirmes": round(100 * confirmes / faits) if faits else 0, "sites": sites.most_common(12),
            "changements": changements_recents[:12], "contradictions": desaccords[:20], "erreurs": erreurs[:10],
            "jours": JOURS, "active": ACTIVE}

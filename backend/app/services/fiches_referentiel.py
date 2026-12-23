"""Créer la fiche d'un membre du Tableau qui n'en a pas au référentiel.

Le même membre peut déjà avoir une fiche sous un autre N° d'ordre : avant toute
création, on rend les fiches qui lui ressemblent. Rien n'est décidé ici, c'est à
l'auteur de vérifier.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.expert_comptable import ExpertComptable
from app.services.notes_debit_import import cle_nom, cle_numero_ordre

#: Part des mots communs, pondérée par leur rareté, à partir de laquelle deux noms se ressemblent.
SEUIL_NOM = 0.6
#: Deux mots assez longs et presque identiques comptent comme le même (« KIONI » / « KIONYI »).
SEUIL_MOT = 0.85
MAX_RESSEMBLANCES = 6

CATEGORIES = {
    "EC Cabinet": "En Cabinet",
    "EC Indépendant": "Indépendant",
    "EC Salarié": "Salarié",
}


def _telephone(valeur: str | None) -> str:
    chiffres = re.sub(r"\D", "", valeur or "")
    return chiffres[-9:] if len(chiffres) >= 9 else ""


def _compact(valeur: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (valeur or "").lower())


def _meme_mot(a: str, b: str) -> bool:
    if a == b:
        return True
    return min(len(a), len(b)) >= 5 and SequenceMatcher(None, a, b).ratio() >= SEUIL_MOT


def ressemblances(membre: dict[str, Any], fiches: list[ExpertComptable]) -> list[dict[str, Any]]:
    """Les fiches qui pourraient être celle du membre, la plus proche d'abord.

    Un mot pèse d'autant plus qu'il est rare au référentiel : « audit » ou
    « SARL » ne rapproche pas deux sociétés, un nom de famille si. Une société et
    son gérant partagent souvent un téléphone sans être le même membre : on ne
    compare que les sociétés entre elles, et les personnes entre elles.
    """
    societe = membre.get("categorie") == "SEC"
    fiches = [f for f in fiches if (f.type_ec == "SEC") == societe]
    mots_fiches = [set(cle_nom(f.nom_denomination).split()) for f in fiches]
    frequences = Counter(mot for mots in mots_fiches for mot in mots)

    def poids(mots: set[str]) -> float:
        return sum(math.log((len(fiches) + 1) / (frequences[m] + 0.5)) for m in mots)

    mots = set(cle_nom(membre.get("nom")).split())
    contacts = (
        ("Même e-mail", (membre.get("email") or "").strip().lower(), lambda f: (f.email or "").strip().lower()),
        ("Même téléphone", _telephone(membre.get("telephone")), lambda f: _telephone(f.telephone)),
        ("Même NIF", _compact(membre.get("nif")), lambda f: _compact(f.nif)),
    )
    trouvees = []
    for fiche, autres in zip(fiches, mots_fiches):
        communs = {m for m in mots if any(_meme_mot(m, a) for a in autres)}
        communs_fiche = {a for a in autres if any(_meme_mot(m, a) for m in mots)}
        total = poids(mots) + poids(autres)
        score = (poids(communs) + poids(communs_fiche)) / total if total > 0 else 0.0
        raisons = ["Même nom" if autres and mots == autres else "Nom proche"] if score >= SEUIL_NOM else []
        raisons += [libelle for libelle, valeur, lire in contacts if valeur and valeur == lire(fiche)]
        if raisons:
            trouvees.append((score, {
                "id": str(fiche.id),
                "numero_ordre": fiche.numero_ordre,
                "nom": fiche.nom_denomination,
                "statut_professionnel": fiche.statut_professionnel,
                "active": bool(fiche.active),
                "raisons": raisons,
            }))
    trouvees.sort(key=lambda t: (-t[0], t[1]["numero_ordre"]))
    return [ligne for _, ligne in trouvees[:MAX_RESSEMBLANCES]]


async def fiche_proposee(
    db: AsyncSession, organisation_id: int, annee: int, numero_ordre: str
) -> dict[str, Any] | None:
    """La fiche pré-remplie depuis le Tableau, et les fiches ressemblantes ; None : rien à créer."""
    from app.services.notes_debit_situation import membres_tableau_sans_note

    cle = cle_numero_ordre(numero_ordre)
    membre = next(
        (
            m for m in await membres_tableau_sans_note(db, organisation_id, annee)
            if m["expert"]["id"] is None and cle_numero_ordre(m["expert"]["numero_ordre"]) == cle
        ),
        None,
    )
    if not cle or membre is None:
        return None
    source = membre["source"]
    nom = membre["expert"]["nom"]
    societe = membre["type_client"] == "sec"
    sexe = (getattr(source, "sexe", None) or "").strip().upper()[:1]
    attache = getattr(source, "cabinet", None) or ""
    categorie = "SEC" if societe else CATEGORIES.get(getattr(source, "categorie", None) or "", "")
    province = (getattr(source, "province", None) or "").strip()
    proposition = {
        "numero_ordre": membre["expert"]["numero_ordre"],
        "nom_denomination": nom,
        "categorie": categorie,
        "sexe": sexe if sexe in ("M", "F") and not societe else "",
        "province_attache": province,
        "email": (getattr(source, "email", None) or "").strip(),
        "telephone": (getattr(source, "telephone", None) or "").strip(),
        "nif": (getattr(source, "nif", None) or "").strip(),
        "cabinet_attache": attache if categorie == "En Cabinet" else "",
        "nom_employeur": attache if categorie == "Salarié" else "",
        "raison_sociale": (getattr(source, "raison_sociale", None) or nom) if societe else "",
        "associe_gerant": (getattr(source, "gerant", None) or "") if societe else "",
    }
    fiches = list((await db.execute(select(ExpertComptable))).scalars().all())
    return {"fiche": proposition, "ressemblances": ressemblances({**proposition, "nom": nom}, fiches)}

"""L'associé gérant d'une société, retrouvé parmi les membres du même conseil.

Condition facultative des sociétés (« associé gérant en règle », réglages du
Tableau). Les fichiers ne donnent que le nom du gérant, sans N° d'ordre : on le
rapproche du nom des personnes physiques, sans tenir compte de l'ordre des mots,
des accents ni de la casse. La conclusion retenue est celle de la Base,
délibération de la commission comprise.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from . import verdict as verdict_engine

EN_REGLE = "en_regle"
NON_EN_REGLE = "non_en_regle"
A_DELIBERER = "a_deliberer"
INTROUVABLE = "introuvable"

_ETATS = {
    verdict_engine.INSCRIT: EN_REGLE,
    verdict_engine.NON_INSCRIT: NON_EN_REGLE,
    verdict_engine.A_DELIBERER: A_DELIBERER,
}
_LIBELLES = {
    EN_REGLE: "associé gérant en règle",
    NON_EN_REGLE: "associé gérant non en règle",
    A_DELIBERER: "associé gérant à délibérer",
}


def _une_faute(a: str, b: str) -> bool:
    """Une lettre ajoutée, oubliée ou changée entre deux mots d'au moins 4 lettres."""
    if min(len(a), len(b)) < 4 or abs(len(a) - len(b)) > 1:
        return False
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    return a[i + 1:] == b[i + 1:] or a[i + 1:] == b[i:] or a[i:] == b[i + 1:]


def _proches(a: frozenset[str], b: frozenset[str]) -> bool:
    """Un prénom en plus (trois mots communs au moins), ou une seule faute de frappe."""
    if min(len(a), len(b)) >= 3 and (a <= b or b <= a):
        return True
    seul_a, seul_b = a - b, b - a
    return (
        len(a & b) >= 2 and len(seul_a) == len(seul_b) == 1
        and _une_faute(next(iter(seul_a)), next(iter(seul_b)))
    )


class Gerants:
    """Les personnes physiques d'un conseil, interrogées par nom de gérant."""

    def __init__(self, membres: list[dict[str, Any]]):
        self._par_nom: dict[frozenset[str], list[dict[str, Any]]] = {}
        for membre in membres:
            if mots := self._mots(membre["nom"]):
                self._par_nom.setdefault(mots, []).append(membre)

    @staticmethod
    def _mots(nom: Any) -> frozenset[str]:
        from app.services.notes_debit_import import cle_nom

        return frozenset(cle_nom(nom).split())

    def situation(self, nom: str | None) -> dict[str, Any]:
        """{etat, nom, numero_ordre, libelle, sorti} du gérant nommé par la société."""
        nom = " ".join(str(nom or "").split())
        mots = self._mots(nom)

        def introuvable(libelle: str) -> dict[str, Any]:
            return {"etat": INTROUVABLE, "nom": nom or None, "numero_ordre": None, "libelle": libelle}

        if not mots:
            return introuvable("associé gérant non renseigné")
        candidats = self._par_nom.get(mots) or [
            membre for cle, groupe in self._par_nom.items() if _proches(mots, cle) for membre in groupe
        ]
        if not candidats:
            return introuvable(f"associé gérant introuvable parmi les membres : {nom}")
        if len({c["etat"] for c in candidats}) > 1:
            # Homonymes aux situations différentes : on ne choisit pas à la place du conseil.
            return introuvable(f"associé gérant à identifier, plusieurs membres possibles : {nom}")
        trouve = candidats[0]
        libelle = trouve.get("sortie") and f"associé gérant sorti du Tableau, {trouve['sortie']}" or _LIBELLES[trouve["etat"]]
        numero = f" ({trouve['numero_ordre']})" if trouve.get("numero_ordre") else ""
        return {
            "etat": trouve["etat"], "nom": trouve["nom"], "numero_ordre": trouve.get("numero_ordre"),
            "libelle": f"{libelle} : {trouve['nom']}{numero}", "sorti": bool(trouve.get("sortie")),
        }


def condition_active(reglages: verdict_engine.TableauReglages) -> bool:
    return "gerant" in (verdict_engine.criteres_requis("Société", reglages) or [])


async def gerants_du_conseil(db: AsyncSession, organisation_id: int, exercice: str | None) -> Gerants:
    """Toutes les personnes physiques du conseil avec leur conclusion, sortis compris.

    Un gérant sorti du Tableau (radié, démissionnaire, décédé…) n'est pas en règle.
    """
    from .service import get_base_tableau

    base = await get_base_tableau(db, [organisation_id], exercice=exercice, personne="physique", situation="tous")
    membres: list[dict[str, Any]] = []
    for ligne in [*base["dossiers"], *base["membres_a_completer"]]:
        lire = ligne.get if isinstance(ligne, dict) else lambda cle, _l=ligne: getattr(_l, cle, None)
        sortie = lire("sortie")
        etat = NON_EN_REGLE if sortie else _ETATS.get(lire("conclusion") or "")
        if etat is None or lire("categorie") == "Stagiaire":
            continue
        membres.append({
            "nom": " ".join(filter(None, [lire("nom"), lire("prenom")])),
            "numero_ordre": lire("numero_ordre"), "etat": etat,
            "sortie": sortie["libelle"] if sortie else None,
        })
    return Gerants(membres)

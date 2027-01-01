"""Part « à valoir » des lignes d'une réquisition.

Une réquisition à valoir est remboursée par une autre instance. Elle peut
l'être en partie seulement : chaque ligne dit alors quelle part, saisie en
montant ou en pourcentage. Une ligne qui ne dit rien (`montant_a_valoir` vide)
est à valoir en entier, comme l'étaient toutes les lignes auparavant.

Cette part ne touche ni le budget ni la caisse : la dépense reste imputée et
payée pour son total. Elle dit seulement combien l'autre instance doit rendre.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ligne_requisition import LigneRequisition
from app.models.mouvement_budget_imputation import MouvementBudgetImputation
from app.models.requisition import Requisition

ZERO = Decimal("0")
UN = Decimal("1")
CENT = Decimal("0.01")


def _d(valeur) -> Decimal:
    return Decimal(str(valeur or 0))


def resoudre_part(item, *, a_valoir: bool) -> tuple[Decimal | None, Decimal | None]:
    """(montant, pourcentage) à enregistrer pour la ligne saisie.

    Le pourcentage, quand il est donné, décide du montant : il reste la règle si
    le montant de la ligne change ensuite.
    """
    if not a_valoir:
        return None, None
    # Arrondi comme en base : un montant converti depuis le franc arrive avec
    # toutes ses décimales, et ne doit pas faire refuser une part égale au total.
    total = _d(item.montant_total).quantize(CENT, rounding=ROUND_HALF_UP)
    pourcentage = getattr(item, "a_valoir_pourcentage", None)
    if pourcentage is not None:
        pourcentage = _d(pourcentage)
        return (total * pourcentage / 100).quantize(CENT, rounding=ROUND_HALF_UP), pourcentage
    montant = getattr(item, "montant_a_valoir", None)
    if montant is None:
        return None, None
    montant = _d(montant).quantize(CENT, rounding=ROUND_HALF_UP)
    if montant > total:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"La part à valoir ({montant}) dépasse le montant de la ligne ({total}).",
        )
    return montant, None


def _base(ligne: LigneRequisition) -> Decimal:
    """Le montant sur lequel la part a été fixée : celui d'avant la clôture du reliquat."""
    avant = ligne.montant_avant_cloture
    return _d(avant if avant is not None else ligne.montant_total)


def taux_ligne(ligne: LigneRequisition) -> Decimal:
    """Fraction à valoir de la ligne, entre 0 et 1."""
    if ligne.montant_a_valoir is None:
        return UN
    base = _base(ligne)
    return min(_d(ligne.montant_a_valoir) / base, UN) if base > ZERO else ZERO


def part_ligne(ligne: LigneRequisition) -> Decimal:
    """Montant à valoir de la ligne, ramené à son montant après clôture du reliquat."""
    return (_d(ligne.montant_total) * taux_ligne(ligne)).quantize(CENT, rounding=ROUND_HALF_UP)


def _taux(lignes: list[LigneRequisition]) -> Decimal | None:
    """Fraction à valoir d'un ensemble de lignes, pondérée par leur montant."""
    base = sum((_base(l) for l in lignes), ZERO)
    if base <= ZERO:
        return None
    return sum((_base(l) * taux_ligne(l) for l in lignes), ZERO) / base


async def _lignes_des_partielles(
    db: AsyncSession, requisition_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, list[LigneRequisition]]:
    """Toutes les lignes des réquisitions dont au moins une ligne fixe une part."""
    ids = list(set(requisition_ids))
    if not ids:
        return {}
    partielles = select(LigneRequisition.requisition_id).where(
        LigneRequisition.requisition_id.in_(ids), LigneRequisition.montant_a_valoir.is_not(None)
    )
    lignes = (
        await db.scalars(select(LigneRequisition).where(LigneRequisition.requisition_id.in_(partielles)))
    ).all()
    par_requisition: dict[uuid.UUID, list[LigneRequisition]] = defaultdict(list)
    for ligne in lignes:
        par_requisition[ligne.requisition_id].append(ligne)
    return par_requisition


async def montants_a_valoir(
    db: AsyncSession, requisitions: Iterable[Requisition]
) -> dict[uuid.UUID, Decimal]:
    """Montant à valoir de chaque réquisition à valoir, en une lecture pour le lot."""
    a_valoir = [r for r in requisitions if r.a_valoir]
    partielles = await _lignes_des_partielles(db, [r.id for r in a_valoir])
    return {
        r.id: sum((part_ligne(l) for l in partielles[r.id]), ZERO) if r.id in partielles else _d(r.montant_total)
        for r in a_valoir
    }


async def taux_des_sorties(
    db: AsyncSession, sorties: Mapping[uuid.UUID, uuid.UUID]
) -> dict[uuid.UUID, Decimal]:
    """Fraction à valoir de chaque sortie (`sortie → réquisition`).

    Seules les sorties d'une réquisition à valoir en partie figurent au
    résultat ; les autres sont à valoir en entier. La fraction suit les lignes
    que la sortie a payées, d'après ses imputations : payer la seule ligne non
    remboursée n'avance rien à personne. Sans imputation, c'est la fraction de
    la réquisition.
    """
    par_requisition = await _lignes_des_partielles(db, sorties.values())
    if not par_requisition:
        return {}
    concernees = {s: r for s, r in sorties.items() if r in par_requisition}
    imputations: dict[uuid.UUID, list] = defaultdict(list)
    for imp in (
        await db.execute(
            select(
                MouvementBudgetImputation.sortie_fonds_id,
                MouvementBudgetImputation.ligne_requisition_id,
                MouvementBudgetImputation.budget_poste_id,
                MouvementBudgetImputation.montant_mouvement,
            ).where(
                MouvementBudgetImputation.sortie_fonds_id.in_(list(concernees)),
                MouvementBudgetImputation.sens == "DEPENSE_PAYEE",
                MouvementBudgetImputation.statut == "ACTIVE",
            )
        )
    ).all():
        imputations[imp.sortie_fonds_id].append(imp)

    resultat: dict[uuid.UUID, Decimal] = {}
    for sortie_id, requisition_id in concernees.items():
        lignes = par_requisition[requisition_id]
        general = _taux(lignes)
        general = UN if general is None else general
        par_id = {l.id: l for l in lignes}
        total = part = ZERO
        for imp in imputations.get(sortie_id, ()):
            ligne = par_id.get(imp.ligne_requisition_id)
            if ligne is not None:
                taux = taux_ligne(ligne)
            else:
                taux = _taux([l for l in lignes if l.budget_poste_id == imp.budget_poste_id])
                taux = general if taux is None else taux
            total += _d(imp.montant_mouvement)
            part += _d(imp.montant_mouvement) * taux
        resultat[sortie_id] = part / total if total > ZERO else general
    return resultat


def appliquer_taux(montant, taux: Decimal) -> Decimal:
    return (_d(montant) * taux).quantize(CENT, rounding=ROUND_HALF_UP)

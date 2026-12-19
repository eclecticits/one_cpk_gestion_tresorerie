"""Réunions financées sur le reliquat d'une réquisition existante.

Une réunion (remboursement de transport) peut être imputée sur une réquisition
approuvée qui a une ligne sur le même poste budgétaire, dans la même devise,
au lieu de créer sa propre réquisition.

Circuit :

* **Proposer** — toute personne qui a accès au remboursement de transport.
  Le montant est aussitôt réservé sur le reliquat du poste : deux propositions
  ne peuvent pas dépasser ensemble ce qui reste.
* **Autoriser** — le demandeur de la réquisition (ou un admin). La proposition
  devient une tranche, c'est-à-dire un ordre de décaissement ordinaire de la
  réquisition, créé par `creer_tranche_progressive` avec tous ses contrôles.
  Une réquisition qui n'était pas en décaissement progressif y bascule.
* **Refuser** (demandeur), **retirer** (service, avant décision) ou annuler la
  tranche avant paiement rendent le montant au reliquat.

Budget : la réquisition hôte a engagé son montant à sa soumission. Une réunion
imputée **n'engage rien de plus** : elle consomme cet engagement. Le paiement
de la tranche produit l'imputation budgétaire comme toute autre tranche.

Clôture : en fin d'exercice, le reliquat d'une réquisition progressive se
clôture. Ses lignes sont ramenées au montant consommé (tranches autorisées et
payées) ; `montant_engage` étant une valeur dérivée, le poste récupère aussitôt
la différence.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.budget import BudgetPoste
from app.models.ligne_requisition import LigneRequisition
from app.models.ordre_decaissement import OrdreDecaissement
from app.models.remboursement_transport import (
    IMPUTATION_STATUTS_ACTIFS,
    ImputationReunion,
    RemboursementTransport,
)
from app.models.requisition import Requisition
from app.models.sortie_fonds import SortieFonds
from app.models.user import User
from app.services.audit_service import log_action
from app.services.budget_engagement import resynchroniser_engagement_requisition

#: Une réquisition finance une réunion tant qu'elle est approuvée et pas soldée.
STATUTS_FINANCABLES = ("APPROUVEE", "EN_DECAISSEMENT")
ZERO = Decimal("0")
CENT = Decimal("0.01")


def _maintenant() -> datetime:
    return datetime.now(timezone.utc)


def _est_admin(user: User) -> bool:
    return (user.role or "").lower() in {"admin", "super_admin"}


def _d(value) -> Decimal:
    return Decimal(str(value or 0))


# ----------------------------------------------------------------------
# Lecture du reliquat
# ----------------------------------------------------------------------


@dataclass
class ReliquatPoste:
    budget_poste_id: int | None
    enveloppe: Decimal = ZERO
    paye: Decimal = ZERO
    autorise: Decimal = ZERO
    propose: Decimal = ZERO

    @property
    def disponible(self) -> Decimal:
        return self.enveloppe - self.paye - self.autorise - self.propose


@dataclass
class ReliquatRequisition:
    requisition_id: uuid.UUID
    montant_total: Decimal
    devise: str
    postes: dict[int | None, ReliquatPoste] = field(default_factory=dict)

    @property
    def paye(self) -> Decimal:
        return sum((p.paye for p in self.postes.values()), ZERO)

    @property
    def autorise(self) -> Decimal:
        return sum((p.autorise for p in self.postes.values()), ZERO)

    @property
    def propose(self) -> Decimal:
        return sum((p.propose for p in self.postes.values()), ZERO)

    @property
    def disponible(self) -> Decimal:
        return self.montant_total - self.paye - self.autorise - self.propose

    def disponible_poste(self, budget_poste_id: int) -> Decimal:
        poste = self.postes.get(budget_poste_id)
        if poste is None:
            return ZERO
        # Le poste ne peut pas offrir plus que la réquisition entière.
        return max(ZERO, min(poste.disponible, self.disponible))


async def montant_reserve(
    db: AsyncSession,
    requisition_id: uuid.UUID,
    *,
    budget_poste_id: int | None = None,
    exclure_imputation_id: uuid.UUID | None = None,
) -> Decimal:
    """Montant des propositions en attente : réservé, pas encore une tranche."""
    query = select(func.coalesce(func.sum(ImputationReunion.montant), 0)).where(
        ImputationReunion.requisition_id == requisition_id,
        ImputationReunion.statut == "PROPOSEE",
    )
    if budget_poste_id is not None:
        query = query.where(ImputationReunion.budget_poste_id == budget_poste_id)
    if exclure_imputation_id is not None:
        query = query.where(ImputationReunion.id != exclure_imputation_id)
    return _d((await db.execute(query)).scalar_one())


async def reliquat_requisition(db: AsyncSession, req: Requisition) -> ReliquatRequisition:
    """Enveloppe, payé, autorisé, proposé et disponible, poste par poste."""
    reliquat = ReliquatRequisition(
        requisition_id=req.id,
        montant_total=_d(req.montant_total),
        devise=(req.devise or "USD").upper(),
    )
    lignes = (
        await db.execute(
            select(LigneRequisition.budget_poste_id, func.coalesce(func.sum(LigneRequisition.montant_total), 0))
            .where(LigneRequisition.requisition_id == req.id)
            .group_by(LigneRequisition.budget_poste_id)
        )
    ).all()
    for poste_id, montant in lignes:
        reliquat.postes[poste_id] = ReliquatPoste(budget_poste_id=poste_id, enveloppe=_d(montant))

    ordres = (
        await db.execute(
            select(OrdreDecaissement.statut, OrdreDecaissement.montant, OrdreDecaissement.lignes).where(
                OrdreDecaissement.requisition_id == req.id,
                OrdreDecaissement.statut.in_(("AUTORISE", "PAYE")),
            )
        )
    ).all()
    for statut, montant, lignes_ordre in ordres:
        repartition: list[tuple[int | None, Decimal]] = []
        for ligne in lignes_ordre or []:
            try:
                repartition.append((int(ligne["budget_poste_id"]), _d(ligne.get("montant"))))
            except (KeyError, TypeError, ValueError, ArithmeticError):
                continue
        if not repartition:
            # Tranche sans répartition : réquisition sans poste, ou poste unique.
            postes_connus = [p for p in reliquat.postes if p is not None]
            cle = postes_connus[0] if len(postes_connus) == 1 else None
            repartition = [(cle, _d(montant))]
        for poste_id, part in repartition:
            poste = reliquat.postes.setdefault(poste_id, ReliquatPoste(budget_poste_id=poste_id))
            if statut == "PAYE":
                poste.paye += part
            else:
                poste.autorise += part

    proposees = (
        await db.execute(
            select(ImputationReunion.budget_poste_id, func.coalesce(func.sum(ImputationReunion.montant), 0))
            .where(ImputationReunion.requisition_id == req.id, ImputationReunion.statut == "PROPOSEE")
            .group_by(ImputationReunion.budget_poste_id)
        )
    ).all()
    for poste_id, montant in proposees:
        poste = reliquat.postes.setdefault(poste_id, ReliquatPoste(budget_poste_id=poste_id))
        poste.propose += _d(montant)
    return reliquat


async def _a_des_sorties_directes(db: AsyncSession, req: Requisition) -> bool:
    """Paiement hors tranche : une réquisition payée d'un bloc ne bascule pas."""
    n = (
        await db.execute(
            select(func.count())
            .select_from(SortieFonds)
            .where(
                SortieFonds.requisition_id == req.id,
                SortieFonds.statut == "VALIDE",
            )
        )
    ).scalar_one()
    return bool(n)


async def motif_ineligibilite(
    db: AsyncSession,
    req: Requisition,
    *,
    budget_poste_id: int,
    devise: str,
) -> str | None:
    """Pourquoi cette réquisition ne peut pas financer une réunion ; None si elle le peut."""
    if req.is_deleted:
        return "La réquisition a été supprimée."
    if (req.status or "").upper() not in STATUTS_FINANCABLES:
        return "La réquisition doit être approuvée et pas encore soldée."
    if req.reliquat_cloture_le is not None:
        return "Le reliquat de cette réquisition a été clôturé."
    if (req.nature_requisition or "BUDGETAIRE").upper() != "BUDGETAIRE":
        return "Seule une réquisition budgétaire peut financer une réunion."
    if (req.devise or "USD").upper() != (devise or "USD").upper():
        return f"La réquisition est en {req.devise}, la réunion en {devise} : la devise doit être la même."
    a_le_poste = (
        await db.execute(
            select(func.count())
            .select_from(LigneRequisition)
            .where(
                LigneRequisition.requisition_id == req.id,
                LigneRequisition.budget_poste_id == budget_poste_id,
            )
        )
    ).scalar_one()
    if not a_le_poste:
        return "La réquisition n'a aucune ligne sur le poste budgétaire de la réunion."
    if not req.decaissement_progressif and await _a_des_sorties_directes(db, req):
        return "La réquisition a déjà été payée hors tranche : elle ne peut plus être fractionnée."
    return None


async def requisitions_financables(
    db: AsyncSession,
    *,
    tenant_id: int,
    budget_poste_id: int,
    devise: str,
) -> list[tuple[Requisition, ReliquatRequisition]]:
    """Réquisitions qui peuvent financer une réunion de ce poste, reliquat > 0."""
    candidates = (
        await db.execute(
            select(Requisition)
            .join(LigneRequisition, LigneRequisition.requisition_id == Requisition.id)
            .where(
                Requisition.organisation_id == tenant_id,
                Requisition.is_deleted.is_(False),
                Requisition.status.in_(STATUTS_FINANCABLES),
                Requisition.reliquat_cloture_le.is_(None),
                func.upper(Requisition.devise) == (devise or "USD").upper(),
                LigneRequisition.budget_poste_id == budget_poste_id,
            )
            .distinct()
            .order_by(Requisition.created_at.desc())
        )
    ).scalars().all()
    resultat: list[tuple[Requisition, ReliquatRequisition]] = []
    for req in candidates:
        if await motif_ineligibilite(db, req, budget_poste_id=budget_poste_id, devise=devise):
            continue
        reliquat = await reliquat_requisition(db, req)
        if reliquat.disponible_poste(budget_poste_id) > ZERO:
            resultat.append((req, reliquat))
    return resultat


# ----------------------------------------------------------------------
# Proposer, autoriser, refuser, retirer
# ----------------------------------------------------------------------


async def _verrouiller_requisition(db: AsyncSession, tenant_id: int, requisition_id: uuid.UUID) -> Requisition:
    req = (
        await db.execute(
            select(Requisition)
            .where(Requisition.id == requisition_id, Requisition.organisation_id == tenant_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if req is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Réquisition introuvable")
    return req


def _imputation_audit(imp: ImputationReunion, remboursement: RemboursementTransport | None, req: Requisition) -> dict:
    return {
        "imputation_id": str(imp.id),
        "remboursement_id": str(imp.remboursement_id),
        "numero_remboursement": remboursement.numero_remboursement if remboursement else None,
        "requisition_id": str(req.id),
        "numero_requisition": req.numero_requisition,
        "budget_poste_id": imp.budget_poste_id,
        "montant": float(imp.montant),
        "devise": imp.devise,
        "statut": imp.statut,
    }


async def proposer_imputation(
    db: AsyncSession,
    *,
    remboursement: RemboursementTransport,
    requisition_id: uuid.UUID,
    user: User,
    ip_address: str | None = None,
) -> ImputationReunion:
    """Réserve le montant de la réunion sur le reliquat ; le demandeur décidera."""
    if remboursement.requisition_id is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cette réunion a déjà sa propre réquisition.",
        )
    if remboursement.budget_poste_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Poste budgétaire de la réunion inconnu.")
    montant = _d(remboursement.montant_total)
    if montant <= ZERO:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Le montant de la réunion doit être positif.")
    deja = (
        await db.execute(
            select(ImputationReunion.id).where(
                ImputationReunion.remboursement_id == remboursement.id,
                ImputationReunion.statut.in_(IMPUTATION_STATUTS_ACTIFS),
            )
        )
    ).first()
    if deja is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cette réunion est déjà imputée sur une réquisition.")

    # Le verrou sérialise deux propositions simultanées sur le même reliquat.
    req = await _verrouiller_requisition(db, remboursement.organisation_id, requisition_id)
    devise = (remboursement.devise or "USD").upper()
    motif = await motif_ineligibilite(db, req, budget_poste_id=remboursement.budget_poste_id, devise=devise)
    if motif:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=motif)
    reliquat = await reliquat_requisition(db, req)
    disponible = reliquat.disponible_poste(remboursement.budget_poste_id)
    if montant > disponible:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Reliquat insuffisant sur la réquisition {req.numero_requisition} : "
                f"disponible {disponible} {devise}, réunion {montant} {devise}."
            ),
        )

    imp = ImputationReunion(
        organisation_id=remboursement.organisation_id,
        remboursement_id=remboursement.id,
        requisition_id=req.id,
        budget_poste_id=remboursement.budget_poste_id,
        montant=montant,
        devise=devise,
        statut="PROPOSEE",
        proposee_par=user.id,
        proposee_le=_maintenant(),
    )
    db.add(imp)
    await db.flush()
    await log_action(
        db,
        user_id=user.id,
        action="REUNION_IMPUTATION_PROPOSEE",
        target_table="imputations_reunion",
        target_id=str(imp.id),
        new_value=_imputation_audit(imp, remboursement, req),
        ip_address=ip_address,
    )
    return imp


async def charger_imputation(db: AsyncSession, tenant_id: int, imputation_id: uuid.UUID) -> ImputationReunion:
    imp = (
        await db.execute(
            select(ImputationReunion)
            .where(ImputationReunion.id == imputation_id, ImputationReunion.organisation_id == tenant_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if imp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Imputation introuvable")
    return imp


def _exiger_demandeur(req: Requisition, user: User, action: str) -> None:
    if not _est_admin(user) and (req.created_by is None or req.created_by != user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Seul le demandeur de la réquisition {req.numero_requisition} peut {action} cette imputation.",
        )


def _exiger_proposee(imp: ImputationReunion) -> None:
    if imp.statut != "PROPOSEE":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cette imputation n'est plus en attente (statut {imp.statut}).",
        )


def _date_fr(value: datetime | None) -> str:
    return value.strftime("%d/%m/%Y") if value else ""


async def autoriser_imputation(
    db: AsyncSession,
    *,
    imputation: ImputationReunion,
    user: User,
    ip_address: str | None = None,
    mode_paiement: str | None = None,
    compte_bancaire_id: int | None = None,
    caisse_id: int | None = None,
) -> OrdreDecaissement:
    """Le demandeur accepte : la réunion devient une tranche de sa réquisition."""
    from app.api.v1.endpoints.ordres_decaissement import creer_tranche_progressive
    from app.schemas.ordre_decaissement import OrdreDecaissementCreate

    _exiger_proposee(imputation)
    req = await _verrouiller_requisition(db, imputation.organisation_id, imputation.requisition_id)
    _exiger_demandeur(req, user, "autoriser")
    motif = await motif_ineligibilite(db, req, budget_poste_id=imputation.budget_poste_id, devise=imputation.devise)
    if motif:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=motif)
    remboursement = await db.get(RemboursementTransport, imputation.remboursement_id)

    if not req.decaissement_progressif:
        req.decaissement_progressif = True
        req.updated_at = _maintenant()
        imputation.bascule_progressif = True
        await log_action(
            db,
            user_id=user.id,
            action="REQUISITION_BASCULE_PROGRESSIF",
            target_table="requisitions",
            target_id=str(req.id),
            old_value={"decaissement_progressif": False},
            new_value={
                "decaissement_progressif": True,
                "cause": "imputation d'une réunion",
                "imputation_id": str(imputation.id),
            },
            ip_address=ip_address,
        )
        await db.flush()

    numero = remboursement.numero_remboursement if remboursement else ""
    nature = (remboursement.nature_reunion if remboursement else "") or ""
    date_reunion = _date_fr(remboursement.date_reunion if remboursement else None)
    motif_ordre = " — ".join(
        p for p in (f"Remboursement transport {numero}", f"réunion du {date_reunion}" if date_reunion else "", nature) if p
    )
    beneficiaire = f"Participants — {nature or numero}".strip()[:200]
    payload = OrdreDecaissementCreate(
        requisition_id=req.id,
        beneficiaire=beneficiaire if len(beneficiaire) >= 2 else "Participants",
        montant=imputation.montant,
        devise=imputation.devise,
        motif=motif_ordre,
        lignes=[
            {
                "budget_poste_id": imputation.budget_poste_id,
                "montant": float(imputation.montant),
                "libelle": f"Réunion {numero}".strip(),
            }
        ],
        mode_paiement=mode_paiement,
        compte_bancaire_id=compte_bancaire_id,
        caisse_id=caisse_id,
    )
    ordre, _ = await creer_tranche_progressive(
        db,
        payload=payload,
        user=user,
        tenant_id=imputation.organisation_id,
        ip_address=ip_address,
        beneficiaire_impose=payload.beneficiaire,
        imputation_exclue_id=imputation.id,
    )
    imputation.statut = "AUTORISEE"
    imputation.ordre_decaissement_id = ordre.id
    imputation.decidee_par = user.id
    imputation.decidee_le = _maintenant()
    await db.flush()
    await log_action(
        db,
        user_id=user.id,
        action="REUNION_IMPUTATION_AUTORISEE",
        target_table="imputations_reunion",
        target_id=str(imputation.id),
        new_value={
            **_imputation_audit(imputation, remboursement, req),
            "ordre_decaissement_id": str(ordre.id),
            "numero_ordre": ordre.numero_ordre,
            "bascule_progressif": imputation.bascule_progressif,
        },
        ip_address=ip_address,
    )
    return ordre


async def refuser_imputation(
    db: AsyncSession,
    *,
    imputation: ImputationReunion,
    user: User,
    motif: str,
    ip_address: str | None = None,
) -> ImputationReunion:
    _exiger_proposee(imputation)
    req = await _verrouiller_requisition(db, imputation.organisation_id, imputation.requisition_id)
    _exiger_demandeur(req, user, "refuser")
    return await _clore_proposition(db, imputation, req, user, "REFUSEE", motif, ip_address)


async def retirer_imputation(
    db: AsyncSession,
    *,
    imputation: ImputationReunion,
    user: User,
    motif: str | None,
    ip_address: str | None = None,
) -> ImputationReunion:
    _exiger_proposee(imputation)
    req = await _verrouiller_requisition(db, imputation.organisation_id, imputation.requisition_id)
    return await _clore_proposition(db, imputation, req, user, "RETIREE", motif, ip_address)


async def _clore_proposition(
    db: AsyncSession,
    imputation: ImputationReunion,
    req: Requisition,
    user: User,
    statut: str,
    motif: str | None,
    ip_address: str | None,
) -> ImputationReunion:
    imputation.statut = statut
    imputation.decidee_par = user.id
    imputation.decidee_le = _maintenant()
    imputation.motif = (motif or "").strip() or None
    await db.flush()
    remboursement = await db.get(RemboursementTransport, imputation.remboursement_id)
    await log_action(
        db,
        user_id=user.id,
        action=f"REUNION_IMPUTATION_{statut}",
        target_table="imputations_reunion",
        target_id=str(imputation.id),
        new_value={**_imputation_audit(imputation, remboursement, req), "motif": imputation.motif},
        ip_address=ip_address,
    )
    return imputation


async def liberer_imputation_de_l_ordre(db: AsyncSession, ordre: OrdreDecaissement, motif: str | None) -> None:
    """Appelé à l'annulation d'une tranche : la réunion redevient imputable."""
    imp = (
        await db.execute(
            select(ImputationReunion)
            .where(
                ImputationReunion.ordre_decaissement_id == ordre.id,
                ImputationReunion.statut == "AUTORISEE",
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if imp is None:
        return
    imp.statut = "ANNULEE"
    imp.motif = (motif or "").strip() or "Tranche annulée"
    await db.flush()


# ----------------------------------------------------------------------
# Clôture du reliquat
# ----------------------------------------------------------------------


def _repartir(lignes: list[LigneRequisition], consomme: Decimal) -> dict[uuid.UUID, Decimal]:
    """Ramène des lignes d'un même poste au montant consommé, dans l'ordre."""
    reste = max(ZERO, consomme)
    nouveaux: dict[uuid.UUID, Decimal] = {}
    for ligne in lignes:
        actuel = _d(ligne.montant_total)
        part = min(actuel, reste)
        nouveaux[ligne.id] = part
        reste -= part
    return nouveaux


async def cloturer_reliquat(
    db: AsyncSession,
    *,
    tenant_id: int,
    requisition_id: uuid.UUID,
    user: User,
    ip_address: str | None = None,
) -> tuple[Requisition, Decimal]:
    """Rend au poste ce que la réquisition n'a pas consommé. Retourne (réquisition, montant rendu)."""
    from app.services.requisition_service import record_status_history

    req = await _verrouiller_requisition(db, tenant_id, requisition_id)
    _exiger_demandeur(req, user, "clôturer le reliquat de")
    if req.is_deleted:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="La réquisition a été supprimée.")
    if req.reliquat_cloture_le is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Le reliquat de cette réquisition est déjà clôturé.")
    if not req.decaissement_progressif:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Seule une réquisition à décaissement progressif a un reliquat à clôturer.",
        )
    if (req.status or "").upper() not in STATUTS_FINANCABLES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La réquisition doit être approuvée et pas encore soldée.",
        )
    if await montant_reserve(db, req.id) > ZERO:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Des réunions attendent encore la décision du demandeur : autorisez-les ou refusez-les d'abord.",
        )

    reliquat = await reliquat_requisition(db, req)
    lignes = (
        await db.execute(
            select(LigneRequisition)
            .where(LigneRequisition.requisition_id == req.id)
            .order_by(LigneRequisition.id.asc())
            .with_for_update()
        )
    ).scalars().all()
    par_poste: dict[int | None, list[LigneRequisition]] = {}
    for ligne in lignes:
        par_poste.setdefault(ligne.budget_poste_id, []).append(ligne)

    avant_total = _d(req.montant_total)
    detail: list[dict] = []
    nouveau_total = ZERO
    for poste_id, groupe in par_poste.items():
        info = reliquat.postes.get(poste_id)
        consomme = (info.paye + info.autorise) if info else ZERO
        nouveaux = _repartir(groupe, consomme)
        for ligne in groupe:
            nouveau = nouveaux[ligne.id]
            ancien = _d(ligne.montant_total)
            detail.append(
                {"ligne_id": str(ligne.id), "budget_poste_id": poste_id, "avant": float(ancien), "apres": float(nouveau)}
            )
            if nouveau != ancien:
                ligne.montant_avant_cloture = ancien
                ligne.montant_total = nouveau
                quantite = int(ligne.quantite or 1) or 1
                unitaire = (nouveau / quantite).quantize(CENT, rounding=ROUND_HALF_UP)
                if unitaire * quantite != nouveau:
                    ligne.quantite = 1
                    unitaire = nouveau
                ligne.montant_unitaire = unitaire
            nouveau_total += nouveau

    rendu = avant_total - nouveau_total
    maintenant = _maintenant()
    req.montant_avant_cloture = avant_total
    req.montant_total = nouveau_total
    req.reliquat_cloture_le = maintenant
    req.reliquat_cloture_par = user.id
    req.updated_at = maintenant

    # Tout est payé et rien n'attend : la réquisition est soldée.
    ancien_statut = req.status
    if reliquat.autorise <= ZERO and reliquat.paye > ZERO and reliquat.paye >= nouveau_total:
        req.status = "PAYEE"
        req.payee_par = req.payee_par or user.id
        req.payee_le = req.payee_le or maintenant
    record_status_history(
        db=db,
        requisition=req,
        old_status=ancien_statut,
        new_status=req.status,
        user=user,
        comment=f"Reliquat clôturé : {rendu} {req.devise} rendus au budget ({avant_total} → {nouveau_total})",
    )

    await db.flush()
    await resynchroniser_engagement_requisition(db, req)
    await log_action(
        db,
        user_id=user.id,
        action="REQUISITION_RELIQUAT_CLOTURE",
        target_table="requisitions",
        target_id=str(req.id),
        old_value={"montant_total": float(avant_total), "status": ancien_statut},
        new_value={
            "montant_total": float(nouveau_total),
            "status": req.status,
            "montant_rendu": float(rendu),
            "lignes": detail,
        },
        ip_address=ip_address,
    )
    return req, rendu


async def requisitions_a_cloturer(
    db: AsyncSession, *, tenant_id: int, exercice_id: int
) -> list[Requisition]:
    """Réquisitions progressives de l'exercice dont le reliquat reste ouvert."""
    return list(
        (
            await db.execute(
                select(Requisition)
                .join(LigneRequisition, LigneRequisition.requisition_id == Requisition.id)
                .join(BudgetPoste, BudgetPoste.id == LigneRequisition.budget_poste_id)
                .where(
                    Requisition.organisation_id == tenant_id,
                    Requisition.is_deleted.is_(False),
                    Requisition.decaissement_progressif.is_(True),
                    Requisition.status.in_(STATUTS_FINANCABLES),
                    Requisition.reliquat_cloture_le.is_(None),
                    BudgetPoste.exercice_id == exercice_id,
                )
                .distinct()
                .order_by(Requisition.numero_requisition.asc())
            )
        ).scalars().all()
    )


async def postes_libelles(db: AsyncSession, poste_ids: set[int]) -> dict[int, BudgetPoste]:
    if not poste_ids:
        return {}
    postes = (await db.execute(select(BudgetPoste).where(BudgetPoste.id.in_(poste_ids)))).scalars().all()
    return {p.id: p for p in postes}


def _nom_utilisateur(u: User | None) -> str | None:
    if u is None:
        return None
    nom = f"{u.prenom or ''} {u.nom or ''}".strip()
    return nom or u.email


async def decrire_imputations(
    db: AsyncSession, imputations: list[ImputationReunion], user: User
) -> list[dict]:
    """Imputations prêtes à afficher : réunion, réquisition, poste, tranche, auteurs."""
    if not imputations:
        return []
    rem_ids = {i.remboursement_id for i in imputations}
    req_ids = {i.requisition_id for i in imputations}
    ordre_ids = {i.ordre_decaissement_id for i in imputations if i.ordre_decaissement_id}
    remboursements = {
        r.id: r
        for r in (
            await db.execute(select(RemboursementTransport).where(RemboursementTransport.id.in_(rem_ids)))
        ).scalars().all()
    }
    requisitions = {
        r.id: r for r in (await db.execute(select(Requisition).where(Requisition.id.in_(req_ids)))).scalars().all()
    }
    ordres: dict[uuid.UUID, OrdreDecaissement] = {}
    if ordre_ids:
        ordres = {
            o.id: o
            for o in (
                await db.execute(select(OrdreDecaissement).where(OrdreDecaissement.id.in_(ordre_ids)))
            ).scalars().all()
        }
    postes = await postes_libelles(db, {i.budget_poste_id for i in imputations})
    user_ids = {u for i in imputations for u in (i.proposee_par, i.decidee_par) if u}
    user_ids |= {r.created_by for r in requisitions.values() if r.created_by}
    users: dict[uuid.UUID, User] = {}
    if user_ids:
        users = {u.id: u for u in (await db.execute(select(User).where(User.id.in_(user_ids)))).scalars().all()}

    sortie: list[dict] = []
    for imp in imputations:
        rem = remboursements.get(imp.remboursement_id)
        req = requisitions.get(imp.requisition_id)
        ordre = ordres.get(imp.ordre_decaissement_id) if imp.ordre_decaissement_id else None
        poste = postes.get(imp.budget_poste_id)
        demandeur = req.created_by if req else None
        sortie.append(
            {
                "id": imp.id,
                "remboursement_id": imp.remboursement_id,
                "numero_remboursement": rem.numero_remboursement if rem else None,
                "date_reunion": rem.date_reunion if rem else None,
                "nature_reunion": rem.nature_reunion if rem else None,
                "requisition_id": imp.requisition_id,
                "numero_requisition": req.numero_requisition if req else None,
                "objet_requisition": req.objet if req else None,
                "demandeur_id": demandeur,
                "demandeur_nom": _nom_utilisateur(users.get(demandeur)) if demandeur else None,
                "budget_poste_id": imp.budget_poste_id,
                "budget_poste_code": poste.code if poste else None,
                "budget_poste_libelle": poste.libelle if poste else None,
                "montant": imp.montant,
                "devise": imp.devise,
                "statut": imp.statut,
                "ordre_decaissement_id": imp.ordre_decaissement_id,
                "numero_ordre": ordre.numero_ordre if ordre else None,
                "ordre_statut": ordre.statut if ordre else None,
                "bascule_progressif": bool(imp.bascule_progressif),
                "proposee_par_nom": _nom_utilisateur(users.get(imp.proposee_par)) if imp.proposee_par else None,
                "proposee_le": imp.proposee_le,
                "decidee_par_nom": _nom_utilisateur(users.get(imp.decidee_par)) if imp.decidee_par else None,
                "decidee_le": imp.decidee_le,
                "motif": imp.motif,
                "peut_decider": imp.statut == "PROPOSEE" and (_est_admin(user) or (demandeur is not None and demandeur == user.id)),
            }
        )
    return sortie


async def derniere_imputation_par_remboursement(
    db: AsyncSession, remboursement_ids: list[uuid.UUID]
) -> dict[uuid.UUID, ImputationReunion]:
    """L'imputation active de chaque réunion, sinon la plus récente."""
    if not remboursement_ids:
        return {}
    rows = (
        await db.execute(
            select(ImputationReunion)
            .where(ImputationReunion.remboursement_id.in_(remboursement_ids))
            .order_by(ImputationReunion.proposee_le.desc())
        )
    ).scalars().all()
    choix: dict[uuid.UUID, ImputationReunion] = {}
    for imp in rows:
        actuelle = choix.get(imp.remboursement_id)
        if actuelle is None or (
            imp.statut in IMPUTATION_STATUTS_ACTIFS and actuelle.statut not in IMPUTATION_STATUTS_ACTIFS
        ):
            choix[imp.remboursement_id] = imp
    return choix

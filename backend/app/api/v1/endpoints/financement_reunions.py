"""Côté réquisition : reliquat, dotations des unités, décisions du demandeur, clôture.

Le demandeur d'une réquisition n'a pas forcément accès au module Remboursement
transport : ses décisions passent par ce routeur, ouvert à tout utilisateur
connecté, le contrôle « demandeur ou admin » étant fait par le service.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_tenant_id, get_current_user
from app.db.session import get_db
from app.models.remboursement_transport import ImputationReunion
from app.models.requisition import Requisition
from app.models.user import User
from app.schemas.remboursement_transport import (
    ClotureExerciceOut,
    ClotureReliquatOut,
    DotationCreer,
    DotationModifier,
    DotationReunionOut,
    ImputationAutoriser,
    ImputationMotif,
    ImputationReunionOut,
    ImputationRefuser,
    ReliquatPosteOut,
    ReliquatRequisitionOut,
)
from app.services import financement_reunions as fin
from app.services.audit_service import get_request_ip
from app.services.service_access import can_view_all_services, get_user_service_ids

router = APIRouter()


def _uuid(value: str, nom: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{nom} invalide")


async def _requisition_visible(db: AsyncSession, user: User, tenant_id: int, requisition_id: uuid.UUID) -> Requisition:
    req = (
        await db.execute(
            select(Requisition).where(Requisition.id == requisition_id, Requisition.organisation_id == tenant_id)
        )
    ).scalar_one_or_none()
    if req is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Réquisition introuvable")
    if req.created_by == user.id or fin._est_admin(user) or await can_view_all_services(db, user):
        return req
    if req.service_id is not None and req.service_id in await get_user_service_ids(db, user):
        return req
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Accès interdit")


async def _reliquat_out(db: AsyncSession, req: Requisition, user: User) -> ReliquatRequisitionOut:
    reliquat = await fin.reliquat_requisition(db, req)
    postes = await fin.postes_libelles(db, {p for p in reliquat.postes if p is not None})
    imputations = (
        await db.execute(
            select(ImputationReunion)
            .where(ImputationReunion.requisition_id == req.id)
            .order_by(ImputationReunion.proposee_le.desc())
        )
    ).scalars().all()
    return ReliquatRequisitionOut(
        requisition_id=req.id,
        numero_requisition=req.numero_requisition,
        devise=reliquat.devise,
        montant_total=reliquat.montant_total,
        montant_avant_cloture=req.montant_avant_cloture,
        paye=reliquat.paye,
        autorise=reliquat.autorise,
        propose=reliquat.propose,
        reserve_dotations=reliquat.reserve_dotations,
        disponible=max(reliquat.disponible, fin.ZERO),
        decaissement_progressif=bool(req.decaissement_progressif),
        reliquat_cloture_le=req.reliquat_cloture_le,
        peut_cloturer=(
            bool(req.decaissement_progressif)
            and req.reliquat_cloture_le is None
            and (req.status or "").upper() in fin.STATUTS_FINANCABLES
            and (fin._est_admin(user) or req.created_by == user.id)
        ),
        peut_doter=(
            req.reliquat_cloture_le is None
            and not req.is_deleted
            and (req.status or "").upper() in fin.STATUTS_FINANCABLES
            and (req.nature_requisition or "BUDGETAIRE").upper() == "BUDGETAIRE"
            and (fin._est_admin(user) or req.created_by == user.id)
        ),
        postes=[
            ReliquatPosteOut(
                budget_poste_id=pid,
                budget_poste_code=postes[pid].code if pid in postes else None,
                budget_poste_libelle=postes[pid].libelle if pid in postes else None,
                enveloppe=p.enveloppe,
                paye=p.paye,
                autorise=p.autorise,
                propose=p.propose,
                reserve_dotations=p.reserve_dotations,
                disponible=max(p.disponible, fin.ZERO),
            )
            for pid, p in reliquat.postes.items()
        ],
        imputations=[ImputationReunionOut(**d) for d in await fin.decrire_imputations(db, list(imputations), user)],
        dotations=[DotationReunionOut(**d) for d in await fin.decrire_dotations(db, req.id)],
    )


@router.get("/requisitions/{requisition_id}/reliquat", response_model=ReliquatRequisitionOut)
async def lire_reliquat(
    requisition_id: str,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> ReliquatRequisitionOut:
    req = await _requisition_visible(db, user, tenant_id, _uuid(requisition_id, "requisition_id"))
    return await _reliquat_out(db, req, user)


async def _dotation_out(db: AsyncSession, requisition_id: uuid.UUID, dotation_id: uuid.UUID) -> DotationReunionOut:
    (d,) = [d for d in await fin.decrire_dotations(db, requisition_id) if d["id"] == dotation_id]
    return DotationReunionOut(**d)


@router.post(
    "/requisitions/{requisition_id}/dotations",
    response_model=DotationReunionOut,
    status_code=status.HTTP_201_CREATED,
)
async def creer_dotation(
    requisition_id: str,
    payload: DotationCreer,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> DotationReunionOut:
    """Le demandeur réserve un plafond aux réunions d'une unité, sur un poste."""
    dotation = await fin.creer_dotation(
        db,
        tenant_id=tenant_id,
        requisition_id=_uuid(requisition_id, "requisition_id"),
        service_id=payload.service_id,
        budget_poste_id=payload.budget_poste_id,
        montant=payload.montant,
        user=user,
        ip_address=get_request_ip(request),
    )
    await db.commit()
    return await _dotation_out(db, dotation.requisition_id, dotation.id)


@router.patch("/dotations/{dotation_id}", response_model=DotationReunionOut)
async def modifier_dotation(
    dotation_id: str,
    payload: DotationModifier,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> DotationReunionOut:
    dotation = await fin.modifier_dotation(
        db,
        tenant_id=tenant_id,
        dotation_id=_uuid(dotation_id, "dotation_id"),
        montant=payload.montant,
        user=user,
        ip_address=get_request_ip(request),
    )
    await db.commit()
    return await _dotation_out(db, dotation.requisition_id, dotation.id)


@router.post("/dotations/{dotation_id}/retirer", response_model=DotationReunionOut)
async def retirer_dotation(
    dotation_id: str,
    payload: ImputationMotif,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> DotationReunionOut:
    dotation = await fin.retirer_dotation(
        db,
        tenant_id=tenant_id,
        dotation_id=_uuid(dotation_id, "dotation_id"),
        motif=payload.motif,
        user=user,
        ip_address=get_request_ip(request),
    )
    await db.commit()
    return await _dotation_out(db, dotation.requisition_id, dotation.id)


@router.get("/imputations", response_model=list[ImputationReunionOut])
async def lister_imputations(
    a_decider: bool = Query(default=False, description="Seulement celles que j'ai à autoriser ou refuser"),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> list[ImputationReunionOut]:
    """Réunions proposées sur les réquisitions dont je suis le demandeur."""
    query = (
        select(ImputationReunion)
        .join(Requisition, Requisition.id == ImputationReunion.requisition_id)
        .where(ImputationReunion.organisation_id == tenant_id)
        .order_by(ImputationReunion.proposee_le.desc())
        .limit(200)
    )
    if a_decider:
        query = query.where(ImputationReunion.statut == "PROPOSEE")
    if not fin._est_admin(user) or a_decider:
        query = query.where(Requisition.created_by == user.id)
    imputations = (await db.execute(query)).scalars().all()
    return [ImputationReunionOut(**d) for d in await fin.decrire_imputations(db, list(imputations), user)]


async def _une(db: AsyncSession, user: User, imp: ImputationReunion) -> ImputationReunionOut:
    (d,) = await fin.decrire_imputations(db, [imp], user)
    return ImputationReunionOut(**d)


@router.post("/imputations/{imputation_id}/autoriser", response_model=ImputationReunionOut)
async def autoriser(
    imputation_id: str,
    payload: ImputationAutoriser,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> ImputationReunionOut:
    imp = await fin.charger_imputation(db, tenant_id, _uuid(imputation_id, "imputation_id"))
    await fin.autoriser_imputation(
        db,
        imputation=imp,
        user=user,
        ip_address=get_request_ip(request),
        mode_paiement=payload.mode_paiement,
        compte_bancaire_id=payload.compte_bancaire_id,
        caisse_id=payload.caisse_id,
    )
    await db.commit()
    await db.refresh(imp)
    return await _une(db, user, imp)


@router.post("/imputations/{imputation_id}/refuser", response_model=ImputationReunionOut)
async def refuser(
    imputation_id: str,
    payload: ImputationRefuser,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> ImputationReunionOut:
    imp = await fin.charger_imputation(db, tenant_id, _uuid(imputation_id, "imputation_id"))
    await fin.refuser_imputation(db, imputation=imp, user=user, motif=payload.motif, ip_address=get_request_ip(request))
    await db.commit()
    await db.refresh(imp)
    return await _une(db, user, imp)


def _cloture_out(req: Requisition, rendu) -> ClotureReliquatOut:
    return ClotureReliquatOut(
        requisition_id=req.id,
        numero_requisition=req.numero_requisition,
        montant_avant=req.montant_avant_cloture or 0,
        montant_apres=req.montant_total or 0,
        montant_rendu=rendu,
        status=req.status,
    )


@router.post("/requisitions/{requisition_id}/cloturer-reliquat", response_model=ClotureReliquatOut)
async def cloturer(
    requisition_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> ClotureReliquatOut:
    req, rendu = await fin.cloturer_reliquat(
        db,
        tenant_id=tenant_id,
        requisition_id=_uuid(requisition_id, "requisition_id"),
        user=user,
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await db.refresh(req)
    return _cloture_out(req, rendu)


@router.get("/exercices/{exercice_id}/reliquats", response_model=list[ReliquatRequisitionOut])
async def reliquats_exercice(
    exercice_id: int,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> list[ReliquatRequisitionOut]:
    """Réquisitions progressives de l'exercice dont le reliquat reste ouvert (aperçu)."""
    if not fin._est_admin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Réservé aux administrateurs")
    reqs = await fin.requisitions_a_cloturer(db, tenant_id=tenant_id, exercice_id=exercice_id)
    return [await _reliquat_out(db, req, user) for req in reqs]


@router.post("/exercices/{exercice_id}/cloturer-reliquats", response_model=ClotureExerciceOut)
async def cloturer_exercice(
    exercice_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> ClotureExerciceOut:
    """Fin d'exercice : clôture tous les reliquats ouverts. Une réquisition qui
    a encore des réunions en attente est laissée de côté, avec son motif."""
    if not fin._est_admin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Réservé aux administrateurs")
    reqs = await fin.requisitions_a_cloturer(db, tenant_id=tenant_id, exercice_id=exercice_id)
    cloturees: list[ClotureReliquatOut] = []
    ignorees: list[dict] = []
    for req in reqs:
        try:
            async with db.begin_nested():
                req_clos, rendu = await fin.cloturer_reliquat(
                    db,
                    tenant_id=tenant_id,
                    requisition_id=req.id,
                    user=user,
                    ip_address=get_request_ip(request),
                )
            cloturees.append(_cloture_out(req_clos, rendu))
        except HTTPException as exc:
            ignorees.append(
                {"requisition_id": str(req.id), "numero_requisition": req.numero_requisition, "motif": exc.detail}
            )
    await db.commit()
    return ClotureExerciceOut(cloturees=cloturees, ignorees=ignorees)

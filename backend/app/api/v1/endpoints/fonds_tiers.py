from __future__ import annotations

import uuid
from decimal import Decimal

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_tenant_id, get_current_user, has_any_permission, has_permission
from app.db.session import get_db
from app.models.encaissement import Encaissement
from app.models.fonds_tiers_operation import FondsTiersOperation
from app.models.user import User
from app.schemas.fonds_tiers import FondsTiersOut
from app.schemas.payment import RequalifierFondsTiersPayload
from app.services.audit_service import get_request_ip, log_action
from app.services.caisses import charger_caisse
from app.services.encaissement_flux import (
    condition_caisse_note,
    condition_canal_note,
    condition_compte_note,
    normaliser_canal,
)
from app.services.fonds_tiers import fonds_tiers_amounts, fonds_tiers_reservations, resolve_fonds_tiers_display_name
from app.services.regularisations_budgetaires import requalifier_fonds_tiers_en_recette
from app.services.report_cache import invalidate_report_summary_cache


router = APIRouter()


async def _to_out(
    db: AsyncSession,
    tenant_id: int,
    operation: FondsTiersOperation,
    reservation: tuple[Decimal, list[str]] | None = None,
) -> FondsTiersOut:
    montant_recu, devise, montant_rembourse, solde = await fonds_tiers_amounts(
        db,
        organisation_id=tenant_id,
        operation=operation,
    )
    reserve, requisitions_en_cours = reservation or (Decimal("0.00"), [])
    tiers_display_name, tiers_type = await resolve_fonds_tiers_display_name(db, operation)
    return FondsTiersOut(
        id=operation.id,
        organisation_id=operation.organisation_id,
        encaissement_id=operation.encaissement_id,
        statut=operation.statut,
        tiers_concerne=operation.tiers_concerne,
        tiers_organisation_id=operation.tiers_organisation_id,
        tiers_nom_libre=operation.tiers_nom_libre,
        tiers_display_name=tiers_display_name,
        tiers_type=tiers_type,  # type: ignore[arg-type]
        payeur_origine=operation.payeur_origine,
        beneficiaire_reel=operation.beneficiaire_reel,
        motif=operation.motif,
        reference=operation.reference,
        piece_justificative=operation.piece_justificative,
        montant_recu=Decimal(str(montant_recu)),
        devise=devise,  # type: ignore[arg-type]
        montant_rembourse=Decimal(str(montant_rembourse)),
        solde_restant=Decimal(str(solde)),
        montant_reserve=reserve,
        disponible=max(Decimal("0.00"), Decimal(str(solde)) - reserve),
        requisitions_en_cours=requisitions_en_cours,
        created_by=operation.created_by,
        created_at=operation.created_at,
        updated_at=operation.updated_at,
    )


@router.get(
    "",
    response_model=list[FondsTiersOut],
    dependencies=[Depends(has_any_permission(["encaissements", "sorties_fonds"]))],
)
async def list_fonds_tiers(
    statut: str | None = Query(default=None),
    caisse_id: int | None = Query(default=None, description="Espace Caisse : les fonds reçus par cette caisse"),
    compte_bancaire_id: int | None = Query(default=None, description="Espace Banque : les fonds reçus sur ce compte"),
    canal: str | None = Query(default=None, description="Vue d'ensemble d'un espace : CAISSE ou BANQUE"),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> list[FondsTiersOut]:
    stmt = select(FondsTiersOperation).where(FondsTiersOperation.organisation_id == tenant_id)
    try:
        canal_filtre = normaliser_canal(canal)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # Un fonds de tiers est entré par un encaissement : il relève de la caisse
    # ou du compte qui l'a reçu, selon la même règle que la liste des encaissements.
    # « Toutes les caisses » / « Tous les comptes » : le canal seul, même règle.
    if isinstance(caisse_id, int) or isinstance(compte_bancaire_id, int) or canal_filtre:
        stmt = stmt.join(Encaissement, Encaissement.id == FondsTiersOperation.encaissement_id)
        if canal_filtre:
            stmt = stmt.where(condition_canal_note(canal_filtre))
        if isinstance(caisse_id, int):
            caisse = await charger_caisse(db, tenant_id, caisse_id, active=False)
            stmt = stmt.where(condition_caisse_note(caisse))
        if isinstance(compte_bancaire_id, int):
            stmt = stmt.where(condition_compte_note(compte_bancaire_id))
    if statut:
        stmt = stmt.where(FondsTiersOperation.statut == statut.strip().upper())
    stmt = stmt.order_by(FondsTiersOperation.created_at.desc()).limit(500)
    res = await db.execute(stmt)
    operations = res.scalars().all()
    reservations = await fonds_tiers_reservations(
        db, organisation_id=tenant_id, operation_ids=[op.id for op in operations]
    )
    return [await _to_out(db, tenant_id, operation, reservations.get(operation.id)) for operation in operations]


@router.get(
    "/{operation_id}",
    response_model=FondsTiersOut,
    dependencies=[Depends(has_any_permission(["encaissements", "sorties_fonds"]))],
)
async def get_fonds_tiers(
    operation_id: str,
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> FondsTiersOut:
    try:
        operation_uuid = uuid.UUID(operation_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="operation_id invalide")
    res = await db.execute(
        select(FondsTiersOperation).where(
            FondsTiersOperation.id == operation_uuid,
            FondsTiersOperation.organisation_id == tenant_id,
        )
    )
    operation = res.scalar_one_or_none()
    if operation is None:
        raise HTTPException(status_code=404, detail="Fonds de tiers introuvable")
    reservations = await fonds_tiers_reservations(db, organisation_id=tenant_id, operation_ids=[operation.id])
    return await _to_out(db, tenant_id, operation, reservations.get(operation.id))


@router.post("/{operation_id}/requalifier", dependencies=[Depends(has_permission("treso.budget.update"))])
async def requalifier_fonds_tiers(
    operation_id: str,
    payload: RequalifierFondsTiersPayload,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Le fonds appartient en fait à l'organisation : il devient recette
    budgétaire sans quitter la caisse."""
    try:
        operation_uuid = uuid.UUID(operation_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="operation_id invalide")
    regularisation = await requalifier_fonds_tiers_en_recette(
        db,
        organisation_id=tenant_id,
        operation_id=operation_uuid,
        lignes=[(ligne.budget_poste_id, ligne.montant) for ligne in payload.lignes],
        justification=payload.justification,
        reference=payload.reference,
        idempotency_key=payload.idempotency_key,
        user_id=user.id,
        client_nom=payload.client_nom,
    )
    await log_action(
        db,
        user_id=user.id,
        action="FONDS_TIERS_REQUALIFIE",
        target_table="regularisations_budgetaires",
        target_id=str(regularisation.id),
        new_value={
            "fonds_tiers_operation_id": operation_id,
            "encaissement_id": str(regularisation.encaissement_id),
            "montant": str(regularisation.montant_mouvement),
            "reference": regularisation.reference,
        },
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await invalidate_report_summary_cache(tenant_id)
    return {"id": str(regularisation.id), "status": "ok"}

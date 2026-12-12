from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_tenant_id, get_current_user, has_permission
from app.db.session import get_db
from app.models.encaissement import Encaissement
from app.models.payment_history import PaymentHistory
from app.models.user import User
from app.schemas.payment import PaymentHistoryCancelPayload, PaymentHistoryCreate, PaymentHistoryResponse
from app.services.client_receipt_email import schedule_client_payment_email
from app.services.audit_service import get_request_ip
from app.services.encaissement_payments import (
    cancel_encaissement_payment,
    facteur_devise,
    record_encaissement_payment,
)
from app.api.v1.endpoints.encaissements import _notify_paiement_whatsapp
from app.services.encaissement_ventilation import parts_des_versements
from app.services.notifications import PAYMENT_COMPLEMENT
from app.services.report_cache import invalidate_report_summary_cache

router = APIRouter(dependencies=[Depends(has_permission("encaissements"))])


def _payment_to_response(payment: PaymentHistory, parts: dict[uuid.UUID, Decimal] | None = None) -> dict:
    """Convertit un modèle PaymentHistory en dict pour la réponse."""
    return {
        "ventilation": [
            {"article_id": str(article_id), "montant": montant} for article_id, montant in (parts or {}).items()
        ],
        "id": str(payment.id),
        "encaissement_id": str(payment.encaissement_id),
        "montant": payment.montant,
        "devise": payment.devise,
        "canal": payment.canal,
        "compte_bancaire_id": payment.compte_bancaire_id,
        "budget_poste_id": payment.budget_poste_id,
        "taux_change_applique": payment.taux_change_applique,
        "date_paiement": payment.date_paiement,
        "statut": payment.statut,
        "statut_comptabilisation": payment.statut_comptabilisation,
        "message_comptabilisation": payment.message_comptabilisation,
        "mode_paiement": payment.mode_paiement,
        "reference": payment.reference,
        "notes": payment.notes,
        "created_by": str(payment.created_by) if payment.created_by else None,
        "created_at": payment.created_at,
        "annule_le": payment.annule_le,
        "annule_par_id": str(payment.annule_par_id) if payment.annule_par_id else None,
        "motif_annulation": payment.motif_annulation,
        "annulation_ip": payment.annulation_ip,
    }


@router.get("", response_model=list[PaymentHistoryResponse])
async def list_payments(
    encaissement_id: str = Query(..., description="ID de l'encaissement"),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Liste l'historique des paiements pour un encaissement."""
    try:
        enc_uid = uuid.UUID(encaissement_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid encaissement_id UUID")

    encaissement_exists = await db.execute(
        select(Encaissement.id).where(
            Encaissement.id == enc_uid,
            Encaissement.organisation_id == tenant_id,
        )
    )
    if encaissement_exists.scalar_one_or_none() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Encaissement non trouvé")

    result = await db.execute(
        select(PaymentHistory)
        .where(
            PaymentHistory.encaissement_id == enc_uid,
            PaymentHistory.organisation_id == tenant_id,
        )
        .order_by(PaymentHistory.created_at.desc())
    )
    payments = result.scalars().all()
    parts = await parts_des_versements(db, [p.id for p in payments])

    return [_payment_to_response(p, parts.get(p.id)) for p in payments]


@router.post("", response_model=PaymentHistoryResponse, status_code=status.HTTP_201_CREATED)
async def create_payment(
    payload: PaymentHistoryCreate,
    request: Request,
    background_tasks: BackgroundTasks,
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Ajoute un nouveau paiement à un encaissement."""
    payment = await record_encaissement_payment(
        db,
        organisation_id=tenant_id,
        encaissement_id=payload.encaissement_id,
        montant=payload.montant,
        montant_devise=payload.montant_devise,
        mode_paiement=payload.mode_paiement,
        reference=payload.reference,
        notes=payload.notes,
        user_id=user.id,
        canal=payload.canal,
        compte_bancaire_id=payload.compte_bancaire_id,
        caisse_id=payload.caisse_id,
        ip_address=get_request_ip(request),
        ventilation=(
            {ligne.article_id: ligne.montant for ligne in payload.ventilation} if payload.ventilation else None
        ),
    )

    await db.commit()
    # Le tableau de bord et les rapports gardent leurs totaux en cache : un
    # versement les change, ils doivent être recalculés.
    await invalidate_report_summary_cache(tenant_id)
    await db.refresh(payment)
    parts = (await parts_des_versements(db, [payment.id])).get(payment.id)
    encaissement = await db.get(Encaissement, payload.encaissement_id)

    # Note de débit par email au client : montant payé cumulé et reste à payer.
    if encaissement is not None and not getattr(payment, "_idempotent_replay", False):
        await schedule_client_payment_email(
            db,
            background_tasks,
            encaissement,
            encaissement.organisation_id,
            montant_recu=payment.montant,
            mode_paiement_recu=payment.mode_paiement,
            date_recu=payment.date_paiement,
        )

        # Même accusé de réception par WhatsApp. `entity_id` porte l'identifiant
        # du PAIEMENT, pas celui de l'encaissement : la dé-duplication du
        # service porte sur (organisation, événement, entité, canal,
        # destinataire), et rattacher les compléments à l'encaissement ferait
        # taire en silence tous les versements suivants du même client.
        await _notify_paiement_whatsapp(
            db,
            background_tasks,
            encaissement=encaissement,
            tenant_id=encaissement.organisation_id,
            event_type=PAYMENT_COMPLEMENT,
            # Le message chiffre le total et le reste de la note, en dollars :
            # le reçu s'y lit dans la même unité.
            montant_recu=(Decimal(str(payment.montant)) / facteur_devise(encaissement)).quantize(Decimal("0.01")),
            mode_paiement_recu=payment.mode_paiement,
            canal_recu=payment.canal,
            entity_type="payment_history",
            entity_id=str(payment.id),
        )

    return _payment_to_response(payment, parts)


@router.post(
    "/{payment_id}/cancel",
    response_model=PaymentHistoryResponse,
    # Annuler un versement rend l'argent : même droit qu'annuler un encaissement.
    dependencies=[Depends(has_permission("cancel_encaissement"))],
)
async def cancel_payment(
    payment_id: str,
    payload: PaymentHistoryCancelPayload,
    request: Request,
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    try:
        uid = uuid.UUID(payment_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    payment = await cancel_encaissement_payment(
        db,
        organisation_id=tenant_id,
        payment_id=uid,
        motif_annulation=payload.motif_annulation.strip(),
        user_id=user.id,
        ip_address=get_request_ip(request),
    )
    await db.commit()
    # Le tableau de bord et les rapports gardent leurs totaux en cache : un
    # versement les change, ils doivent être recalculés.
    await invalidate_report_summary_cache(tenant_id)
    await db.refresh(payment)
    return _payment_to_response(payment)


@router.get("/{payment_id}", response_model=PaymentHistoryResponse)
async def get_payment(
    payment_id: str,
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Récupère un paiement par son ID."""
    try:
        uid = uuid.UUID(payment_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    result = await db.execute(
        select(PaymentHistory).where(
            PaymentHistory.id == uid,
            PaymentHistory.organisation_id == tenant_id,
        )
    )
    payment = result.scalar_one_or_none()

    if not payment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Paiement non trouvé")

    return _payment_to_response(payment)

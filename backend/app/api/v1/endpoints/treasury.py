from __future__ import annotations

from fastapi import APIRouter, Depends, File, UploadFile
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_tenant_id, get_current_user, require_ai_enabled, require_roles
from app.db.session import get_db
from app.models.caisse_centrale import CaisseCentrale
from app.models.compte_bancaire import CompteBancaire
from app.models.retour_caisse import RetourCaisse
from app.models.sortie_fonds import SortieFonds
from app.models.transfert_interne import TransfertInterne
from app.models.user import User
from app.schemas.banque import CompteBancaireOut
from app.schemas.treasury import (
    TreasuryCaisseItemOut,
    TreasuryCaisseOut,
    TreasuryConfirmClassificationRequest,
    TreasuryConfirmClassificationResponse,
    TreasuryOverviewOut,
)
from app.services.ai_batch_service import AIBatchProcessor
from app.services.caisses import filtre_caisse, lister_caisses, soldes_agreges
from app.services.encaissement_flux import flux_encaissements
from app.services.ai_memory_service import AIMemoryService
from app.services.report_cache import invalidate_report_summary_cache
# ExcelParser est importé dans la vue : il tire pandas (57 Mo de RSS et ~1,3 s
# d'import), payés par chaque worker au démarrage alors qu'un seul endpoint s'en
# sert. Import différé = mémoire rendue aux workers supplémentaires.

router = APIRouter()


async def _vue_tresorerie(db: AsyncSession, tenant_id: int) -> TreasuryOverviewOut:
    """Soldes de trésorerie : somme des caisses, chaque caisse, chaque compte."""
    caisses = await lister_caisses(db, tenant_id)
    solde_usd, solde_cdf, derniere_maj = await soldes_agreges(db, tenant_id)
    comptes_res = await db.execute(
        select(CompteBancaire)
        .options(selectinload(CompteBancaire.banque))
        .where(CompteBancaire.organisation_id == tenant_id)
        .where(CompteBancaire.account_type == "BANK")
        .order_by(CompteBancaire.id.asc())
    )
    return TreasuryOverviewOut(
        # `caisse` reste l'agrégat lu par le tableau de bord : toutes les caisses.
        caisse=TreasuryCaisseOut(solde_usd=solde_usd, solde_cdf=solde_cdf, derniere_maj=derniere_maj),
        caisses=[TreasuryCaisseItemOut.model_validate(c) for c in caisses],
        comptes=[CompteBancaireOut.model_validate(c) for c in comptes_res.scalars().all()],
    )


@router.get("/soldes", response_model=TreasuryOverviewOut)
async def get_treasury_balances(
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TreasuryOverviewOut:
    return await _vue_tresorerie(db, tenant_id)


async def _solde_recalcule(db: AsyncSession, tenant_id: int, caisse: CaisseCentrale, devise: str) -> Decimal:
    """Solde de `caisse` dans `devise`, refait depuis ses seuls mouvements."""

    async def _somme(query) -> Decimal:
        return Decimal((await db.execute(query)).scalar_one() or 0)

    sortie_valide = (SortieFonds.statut.is_(None)) | (SortieFonds.statut == "VALIDE")
    solde = Decimal("0")
    if caisse.is_default:
        # Les soldes initiaux des anciens comptes CASH (« Caisse USD », « Caisse
        # CDF ») datent de la caisse unique : ils reviennent à la caisse par défaut.
        solde += await _somme(
            select(func.coalesce(func.sum(CompteBancaire.solde_initial), 0)).where(
                CompteBancaire.organisation_id == tenant_id,
                CompteBancaire.account_type == "CASH",
                CompteBancaire.devise == devise,
                CompteBancaire.is_active.is_(True),
            )
        )
    # Entrées de caisse : comptées versement par versement, car une note peut
    # être encaissée en deux fois vers deux destinations différentes.
    flux = flux_encaissements(tenant_id)
    solde += await _somme(
        select(func.coalesce(func.sum(flux.c.montant), 0)).where(
            flux.c.canal == "CAISSE", flux.c.devise == devise, filtre_caisse(flux.c.caisse_id, caisse)
        )
    )
    solde -= await _somme(
        select(func.coalesce(func.sum(SortieFonds.montant_paye), 0)).where(
            SortieFonds.organisation_id == tenant_id,
            sortie_valide,
            SortieFonds.canal == "CAISSE",
            SortieFonds.devise == devise,
            filtre_caisse(SortieFonds.caisse_id, caisse),
        )
    )
    # Approvisionnements (banque -> caisse) : canal BANQUE, mais ils CRÉDITENT
    # la caisse désignée.
    solde += await _somme(
        select(func.coalesce(func.sum(SortieFonds.montant_paye), 0)).where(
            SortieFonds.organisation_id == tenant_id,
            sortie_valide,
            SortieFonds.type_sortie == "approvisionnement_caisse",
            SortieFonds.devise == devise,
            filtre_caisse(SortieFonds.caisse_id, caisse),
        )
    )
    # Transferts internes, caisse → caisse compris : chaque jambe compte pour
    # la caisse qu'elle désigne.
    for type_col, id_col, signe in (
        (TransfertInterne.destination_type, TransfertInterne.destination_id, 1),
        (TransfertInterne.source_type, TransfertInterne.source_id, -1),
    ):
        solde += signe * await _somme(
            select(func.coalesce(func.sum(TransfertInterne.montant), 0)).where(
                TransfertInterne.organisation_id == tenant_id,
                type_col == "CAISSE",
                filtre_caisse(id_col, caisse),
                TransfertInterne.devise == devise,
            )
        )
    # Retours en caisse (reliquats d'avances rendus) : `create_retour_caisse`
    # CRÉDITE la caisse au fil de l'eau ; sans ce terme le recalcul les effacerait.
    solde += await _somme(
        select(func.coalesce(func.sum(RetourCaisse.montant), 0)).where(
            RetourCaisse.organisation_id == tenant_id,
            RetourCaisse.statut == "VALIDE",
            RetourCaisse.canal == "CAISSE",
            RetourCaisse.devise == devise,
            filtre_caisse(RetourCaisse.caisse_id, caisse),
        )
    )
    return solde


async def _recalculate_treasury_balances(tenant_id: int, db: AsyncSession) -> list[CaisseCentrale]:
    """Refait le solde de chaque caisse depuis ses mouvements. Rend les caisses."""
    caisses = await lister_caisses(db, tenant_id, actives_seulement=False)
    for caisse in caisses:
        caisse.solde_usd = await _solde_recalcule(db, tenant_id, caisse, "USD")
        caisse.solde_cdf = await _solde_recalcule(db, tenant_id, caisse, "CDF")
    return caisses


@router.post(
    "/soldes/recalculate",
    response_model=TreasuryOverviewOut,
    dependencies=[Depends(require_roles(["admin", "tresorerie", "comptabilite"]))],
)
async def recalculate_treasury_balances(
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TreasuryOverviewOut:
    await _recalculate_treasury_balances(tenant_id, db)
    await db.commit()
    await invalidate_report_summary_cache(tenant_id)
    return await _vue_tresorerie(db, tenant_id)


@router.post(
    "/import-excel",
    dependencies=[Depends(require_roles(["admin", "tresorerie", "comptabilite"])), Depends(require_ai_enabled)],
)
async def import_and_classify(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    from app.services.excel_parser import ExcelParser

    content = await file.read()
    raw_transactions = await ExcelParser.parse_bank_statement(content, filename=file.filename)
    enriched_data = await AIBatchProcessor.process_batch(raw_transactions[:50], db=db, org_id=user.organisation_id)
    return {"count": len(enriched_data), "data": enriched_data}


@router.post(
    "/confirm-classification",
    response_model=TreasuryConfirmClassificationResponse,
    dependencies=[Depends(require_roles(["admin", "tresorerie", "comptabilite"])), Depends(require_ai_enabled)],
)
async def confirm_classification(
    payload: TreasuryConfirmClassificationRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TreasuryConfirmClassificationResponse:
    await AIMemoryService.upsert_classification(
        label=payload.label.strip(),
        account=payload.account.strip(),
        org_id=user.organisation_id,
        db=db,
        confidence=payload.confidence_score,
    )
    return TreasuryConfirmClassificationResponse(status="Appris avec succès")

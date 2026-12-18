"""API minimale du module Comptabilité (chemin viable Lot 1).

Expose les services déjà écrits (numérotation, validation, contre-passation,
plans de démarrage, provisioning) : pas de logique métier nouvelle ici, juste
le branchement HTTP + permissions.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_tenant_id, get_current_user, has_any_permission, has_permission
from app.db.session import get_db
from app.models.organisation import Organisation
from app.models.encaissement import Encaissement
from app.models.sortie_fonds import SortieFonds
from app.models.user import User
from app.modules.comptabilite.models import (
    ComptaCompte,
    ComptaEcriture,
    ComptaJournal,
    ComptaLigneEcriture,
    ComptaReferentiel,
    ComptaSociete,
)
from app.modules.comptabilite.schemas.ecritures import (
    CompteOut,
    ContrepasserIn,
    EcritureCreateIn,
    EcritureListOut,
    EcritureOut,
    ExerciceOut,
    JournalOut,
    LigneEcritureOut,
    OperationComptabilisationManuelleOut,
    OperationsComptabilisationManuelleListOut,
    SetupComptabiliteIn,
    SetupComptabiliteOut,
    EchecValidationOut,
    ValidationLotIn,
    ValidationLotOut,
)
from app.modules.comptabilite.services.ecriture_service import (
    contrepasser_ecriture,
    valider_ecriture,
)
from app.modules.comptabilite.services.change_service import (
    TauxIntrouvable,
    convertir_lignes,
    resoudre_taux,
)
from app.modules.comptabilite.services.setup_service import setup_comptabilite
from app.modules.comptabilite.services.integration_mode import STATUT_A_COMPTABILISER_MANUELLEMENT
from app.modules.comptabilite.services.validation_lot import valider_lot

router = APIRouter()

ANY_COMPTA_PERMISSION = [
    "compta.saisie", "compta.validation", "compta.cloture", "compta.parametrage", "compta.lecture", "compta.export",
]


def _ecriture_to_out(ecriture: ComptaEcriture, comptes_by_id: dict[int, ComptaCompte] | None = None) -> EcritureOut:
    comptes_by_id = comptes_by_id or {}
    lignes_out = [
        LigneEcritureOut(
            id=l.id,
            compte_id=l.compte_id,
            compte_numero=comptes_by_id.get(l.compte_id).numero if comptes_by_id.get(l.compte_id) else None,
            compte_libelle=comptes_by_id.get(l.compte_id).libelle if comptes_by_id.get(l.compte_id) else None,
            compte_auxiliaire_id=l.compte_auxiliaire_id,
            libelle=l.libelle,
            debit=l.debit,
            credit=l.credit,
            devise=l.devise,
        )
        for l in sorted(ecriture.lignes or [], key=lambda x: x.ordre)
    ]
    return EcritureOut(
        id=ecriture.id,
        numero=ecriture.numero,
        journal_id=ecriture.journal_id,
        exercice_id=ecriture.exercice_id,
        date_ecriture=ecriture.date_ecriture,
        date_piece=ecriture.date_piece,
        reference_piece=ecriture.reference_piece,
        libelle=ecriture.libelle,
        statut=ecriture.statut,
        devise=ecriture.devise,
        module_origine=ecriture.module_origine,
        est_automatique=ecriture.est_automatique,
        valide_par=ecriture.valide_par,
        valide_le=ecriture.valide_le,
        contrepasse_ecriture_id=ecriture.contrepasse_ecriture_id,
        motif_annulation=ecriture.motif_annulation,
        created_at=ecriture.created_at,
        lignes=lignes_out,
    )


# ── Provisioning ──────────────────────────────────────────────────────────────


@router.post("/setup", response_model=SetupComptabiliteOut, dependencies=[Depends(has_permission("compta.parametrage"))])
async def setup(
    payload: SetupComptabiliteIn,
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> SetupComptabiliteOut:
    org_res = await db.execute(select(Organisation.nom).where(Organisation.id == tenant_id))
    org_nom = org_res.scalar_one_or_none() or "Organisation"

    result = await setup_comptabilite(
        db,
        organisation_id=tenant_id,
        organisation_nom=org_nom,
        type_referentiel=payload.type_referentiel,
        exercice_date_debut=payload.exercice_date_debut,
        exercice_date_fin=payload.exercice_date_fin,
    )
    await db.commit()
    return SetupComptabiliteOut(**result)


@router.get("/statut", dependencies=[Depends(has_any_permission(ANY_COMPTA_PERMISSION))])
async def statut(
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await db.execute(
        select(ComptaSociete).where(
            ComptaSociete.organisation_id == tenant_id, ComptaSociete.is_default.is_(True)
        )
    )
    societe = res.scalar_one_or_none()
    return {"provisionne": societe is not None, "societe_id": societe.id if societe else None}


# ── Référentiel (lecture) ────────────────────────────────────────────────────


@router.get("/comptes", response_model=list[CompteOut], dependencies=[Depends(has_any_permission(ANY_COMPTA_PERMISSION))])
async def list_comptes(
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> list[CompteOut]:
    res = await db.execute(
        select(ComptaCompte)
        .join(ComptaReferentiel, ComptaReferentiel.id == ComptaCompte.referentiel_id)
        .where(ComptaCompte.organisation_id == tenant_id, ComptaReferentiel.is_default.is_(True))
        .order_by(ComptaCompte.numero)
    )
    return list(res.scalars().all())


@router.get("/journaux", response_model=list[JournalOut], dependencies=[Depends(has_any_permission(ANY_COMPTA_PERMISSION))])
async def list_journaux(
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> list[JournalOut]:
    res = await db.execute(
        select(ComptaJournal)
        .where(ComptaJournal.organisation_id == tenant_id, ComptaJournal.actif.is_(True))
        .order_by(ComptaJournal.code)
    )
    return list(res.scalars().all())


@router.get("/exercices", dependencies=[Depends(has_any_permission(ANY_COMPTA_PERMISSION))])
async def list_exercices(
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> list[ExerciceOut]:
    from app.modules.comptabilite.models import ComptaExercice

    res = await db.execute(
        select(ComptaExercice)
        .where(ComptaExercice.organisation_id == tenant_id)
        .order_by(ComptaExercice.code.desc())
    )
    return list(res.scalars().all())


# ── Écritures ────────────────────────────────────────────────────────────────


@router.get("/ecritures", response_model=EcritureListOut, dependencies=[Depends(has_any_permission(ANY_COMPTA_PERMISSION))])
async def list_ecritures(
    statut: str | None = None,
    journal_id: int | None = None,
    exercice_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> EcritureListOut:
    stmt = select(ComptaEcriture).where(ComptaEcriture.organisation_id == tenant_id)
    count_stmt = select(func.count()).select_from(ComptaEcriture).where(ComptaEcriture.organisation_id == tenant_id)
    if statut:
        stmt = stmt.where(ComptaEcriture.statut == statut)
        count_stmt = count_stmt.where(ComptaEcriture.statut == statut)
    if journal_id:
        stmt = stmt.where(ComptaEcriture.journal_id == journal_id)
        count_stmt = count_stmt.where(ComptaEcriture.journal_id == journal_id)
    if exercice_id:
        stmt = stmt.where(ComptaEcriture.exercice_id == exercice_id)
        count_stmt = count_stmt.where(ComptaEcriture.exercice_id == exercice_id)

    stmt = stmt.options(selectinload(ComptaEcriture.lignes)).order_by(
        ComptaEcriture.date_ecriture.desc(), ComptaEcriture.created_at.desc()
    ).limit(limit).offset(offset)

    total = (await db.execute(count_stmt)).scalar_one()
    res = await db.execute(stmt)
    ecritures = list(res.scalars().unique().all())

    compte_ids = {l.compte_id for e in ecritures for l in (e.lignes or [])}
    comptes_by_id: dict[int, ComptaCompte] = {}
    if compte_ids:
        cpt_res = await db.execute(select(ComptaCompte).where(ComptaCompte.id.in_(compte_ids)))
        comptes_by_id = {c.id: c for c in cpt_res.scalars().all()}

    return EcritureListOut(
        items=[_ecriture_to_out(e, comptes_by_id) for e in ecritures],
        total=total,
    )


@router.get(
    "/operations-a-comptabiliser",
    response_model=OperationsComptabilisationManuelleListOut,
    dependencies=[Depends(has_any_permission(ANY_COMPTA_PERMISSION))],
)
async def list_operations_a_comptabiliser(
    limit: int = 50,
    offset: int = 0,
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> OperationsComptabilisationManuelleListOut:
    enc_stmt = (
        select(Encaissement)
        .where(
            Encaissement.organisation_id == tenant_id,
            Encaissement.statut_comptabilisation == STATUT_A_COMPTABILISER_MANUELLEMENT,
            Encaissement.is_deleted.is_(False),
        )
        .order_by(Encaissement.date_encaissement.desc(), Encaissement.created_at.desc())
    )
    sortie_stmt = (
        select(SortieFonds)
        .where(
            SortieFonds.organisation_id == tenant_id,
            SortieFonds.statut_comptabilisation == STATUT_A_COMPTABILISER_MANUELLEMENT,
            # Une sortie ne se supprime pas : elle s'annule. Annulée, elle n'a plus
            # rien à comptabiliser (même règle que la clôture et le budget).
            or_(SortieFonds.statut.is_(None), SortieFonds.statut == "VALIDE"),
        )
        .order_by(SortieFonds.date_paiement.desc(), SortieFonds.created_at.desc())
    )
    encaissements = list((await db.execute(enc_stmt)).scalars().all())
    sorties = list((await db.execute(sortie_stmt)).scalars().all())

    items: list[OperationComptabilisationManuelleOut] = [
        OperationComptabilisationManuelleOut(
            type_operation="encaissement",
            id=enc.id,
            reference=enc.numero_recu or enc.numero_proforma or enc.reference,
            date_operation=enc.date_encaissement,
            libelle=enc.libelle,
            montant=enc.montant_paye,
            devise=enc.devise_perception,
            budget_poste_id=enc.budget_poste_id,
            budget_poste_code=enc.budget_poste_code,
            budget_poste_libelle=enc.budget_poste_libelle,
            statut_comptabilisation=enc.statut_comptabilisation,
            message_comptabilisation=enc.message_comptabilisation,
        )
        for enc in encaissements
    ]
    items.extend(
        OperationComptabilisationManuelleOut(
            type_operation="sortie_fonds",
            id=sortie.id,
            reference=sortie.reference_numero or sortie.reference,
            date_operation=sortie.date_paiement or sortie.created_at,
            libelle=sortie.motif,
            montant=sortie.montant_paye,
            devise=sortie.devise,
            budget_poste_id=sortie.budget_poste_id,
            budget_poste_code=sortie.budget_poste_code,
            budget_poste_libelle=sortie.budget_poste_libelle,
            statut_comptabilisation=sortie.statut_comptabilisation,
            message_comptabilisation=sortie.message_comptabilisation,
        )
        for sortie in sorties
    )
    items.sort(key=lambda item: item.date_operation or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

    return OperationsComptabilisationManuelleListOut(
        items=items[offset : offset + limit],
        total=len(items),
    )


@router.get("/ecritures/{ecriture_id}", response_model=EcritureOut, dependencies=[Depends(has_any_permission(ANY_COMPTA_PERMISSION))])
async def get_ecriture(
    ecriture_id: UUID,
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> EcritureOut:
    res = await db.execute(
        select(ComptaEcriture)
        .options(selectinload(ComptaEcriture.lignes))
        .where(ComptaEcriture.id == ecriture_id, ComptaEcriture.organisation_id == tenant_id)
    )
    ecriture = res.scalar_one_or_none()
    if ecriture is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Écriture introuvable")

    compte_ids = {l.compte_id for l in (ecriture.lignes or [])}
    comptes_by_id: dict[int, ComptaCompte] = {}
    if compte_ids:
        cpt_res = await db.execute(select(ComptaCompte).where(ComptaCompte.id.in_(compte_ids)))
        comptes_by_id = {c.id: c for c in cpt_res.scalars().all()}

    return _ecriture_to_out(ecriture, comptes_by_id)


@router.post("/ecritures", response_model=EcritureOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(has_permission("compta.saisie"))])
async def create_ecriture(
    payload: EcritureCreateIn,
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> EcritureOut:
    journal_res = await db.execute(
        select(ComptaJournal).where(ComptaJournal.id == payload.journal_id, ComptaJournal.organisation_id == tenant_id)
    )
    journal = journal_res.scalar_one_or_none()
    if journal is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Journal introuvable")

    from app.modules.comptabilite.models import ComptaExercice

    exercice_res = await db.execute(
        select(ComptaExercice).where(
            ComptaExercice.id == payload.exercice_id, ComptaExercice.organisation_id == tenant_id
        )
    )
    exercice = exercice_res.scalar_one_or_none()
    if exercice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exercice introuvable")
    if journal.societe_id != exercice.societe_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Journal et exercice appartiennent à des sociétés différentes.")

    # Conversion vers la devise de tenue : sans elle, une saisie en CDF sur un
    # exercice tenu en USD serait portée telle quelle au Grand Livre.
    try:
        taux = await resoudre_taux(
            db,
            organisation_id=tenant_id,
            devise_source=payload.devise,
            devise_cible=exercice.devise_tenue,
            date_operation=payload.date_ecriture,
        )
    except TauxIntrouvable as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    ecriture = ComptaEcriture(
        organisation_id=tenant_id,
        societe_id=journal.societe_id,
        exercice_id=exercice.id,
        journal_id=journal.id,
        numero=None,
        date_ecriture=payload.date_ecriture,
        date_piece=payload.date_piece,
        reference_piece=payload.reference_piece,
        libelle=payload.libelle,
        statut="BROUILLON",
        devise=payload.devise,
        taux_change=taux,
        created_by=user.id,
    )
    db.add(ecriture)
    await db.flush()

    montants_tenue = convertir_lignes(
        [(l.debit, l.credit) for l in payload.lignes], taux
    )
    for ordre, (ligne_in, (debit_tenue, credit_tenue)) in enumerate(
        zip(payload.lignes, montants_tenue), start=1
    ):
        db.add(
            ComptaLigneEcriture(
                organisation_id=tenant_id,
                societe_id=journal.societe_id,
                ecriture_id=ecriture.id,
                compte_id=ligne_in.compte_id,
                compte_auxiliaire_id=ligne_in.compte_auxiliaire_id,
                ordre=ordre,
                libelle=ligne_in.libelle,
                debit=ligne_in.debit,
                credit=ligne_in.credit,
                devise=payload.devise,
                debit_tenue=debit_tenue,
                credit_tenue=credit_tenue,
                taux_change=taux,
            )
        )
    await db.flush()
    await db.commit()
    await db.refresh(ecriture, attribute_names=["lignes"])

    compte_ids = {l.compte_id for l in ecriture.lignes}
    cpt_res = await db.execute(select(ComptaCompte).where(ComptaCompte.id.in_(compte_ids)))
    comptes_by_id = {c.id: c for c in cpt_res.scalars().all()}

    return _ecriture_to_out(ecriture, comptes_by_id)


@router.post("/ecritures/{ecriture_id}/valider", response_model=EcritureOut, dependencies=[Depends(has_permission("compta.validation"))])
async def valider(
    ecriture_id: UUID,
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> EcritureOut:
    ecriture = await valider_ecriture(db, ecriture_id=ecriture_id, organisation_id=tenant_id, user_id=user.id)
    await db.commit()
    await db.refresh(ecriture, attribute_names=["lignes"])

    compte_ids = {l.compte_id for l in ecriture.lignes}
    cpt_res = await db.execute(select(ComptaCompte).where(ComptaCompte.id.in_(compte_ids)))
    comptes_by_id = {c.id: c for c in cpt_res.scalars().all()}
    return _ecriture_to_out(ecriture, comptes_by_id)


@router.post("/ecritures/{ecriture_id}/contrepasser", response_model=EcritureOut, dependencies=[Depends(has_permission("compta.validation"))])
async def contrepasser(
    ecriture_id: UUID,
    payload: ContrepasserIn,
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> EcritureOut:
    inverse = await contrepasser_ecriture(
        db, ecriture_id=ecriture_id, organisation_id=tenant_id, user_id=user.id, motif=payload.motif,
    )
    await db.commit()
    await db.refresh(inverse, attribute_names=["lignes"])

    compte_ids = {l.compte_id for l in inverse.lignes}
    cpt_res = await db.execute(select(ComptaCompte).where(ComptaCompte.id.in_(compte_ids)))
    comptes_by_id = {c.id: c for c in cpt_res.scalars().all()}
    return _ecriture_to_out(inverse, comptes_by_id)


@router.post(
    "/ecritures/valider-lot",
    response_model=ValidationLotOut,
    dependencies=[Depends(has_permission("compta.validation"))],
)
async def valider_en_lot(
    payload: ValidationLotIn,
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ValidationLotOut:
    """Valide en une passe les écritures au brouillon correspondant aux critères.

    `simulation` vaut True par défaut : le premier appel montre ce qui
    passerait et ce qui bloquerait, sans rien figer. C'est volontaire — une
    validation est irréversible (l'écriture devient immuable) et porte ici sur
    des centaines de pièces à la fois.
    """
    rapport = await valider_lot(
        db,
        organisation_id=tenant_id,
        ecriture_ids=payload.ecriture_ids,
        exercice_id=payload.exercice_id,
        journal_id=payload.journal_id,
        date_debut=payload.date_debut,
        date_fin=payload.date_fin,
        module_origine=payload.module_origine,
        automatiques_uniquement=payload.automatiques_uniquement,
        limite=payload.limite,
        simulation=payload.simulation,
        user_id=user.id,
    )
    if not payload.simulation:
        await db.commit()

    return ValidationLotOut(
        simulation=rapport.simulation,
        total_examinees=rapport.total_examinees,
        validees=rapport.validees,
        echecs=[
            EchecValidationOut(
                ecriture_id=e.ecriture_id, libelle=e.libelle,
                date_ecriture=e.date_ecriture, motif=e.motif,
            )
            for e in rapport.echecs
        ],
        reste_a_traiter=rapport.reste_a_traiter,
    )

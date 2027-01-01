"""À valoir en partie : une ligne dit quelle part l'autre instance rembourse.

La part se donne en montant ou en pourcentage. Elle ne change ni le budget ni
le total de la pièce ; le journal, lui, ne compte que la part comme avance.
"""

import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1.endpoints.lignes_requisition import list_lignes_requisition, update_ligne_requisition
from app.api.v1.endpoints.reports import journal_tresorerie
from app.api.v1.endpoints.requisitions import _get_requisition_with_users
from app.models.mouvement_budget_imputation import MouvementBudgetImputation
from app.models.retour_caisse import RetourCaisse
from app.models.sortie_fonds import SortieFonds
from app.schemas.requisition import LigneRequisitionInline, LigneRequisitionUpdate, RequisitionCreate, RequisitionUpdate
from app.services.part_a_valoir import montants_a_valoir, part_ligne
from app.services.requisition_service import create_requisition_logic, update_requisition_logic
from tests.test_reglement_mixte_flux import _setup

LE = datetime(2026, 9, 15, 10, tzinfo=timezone.utc)


def _ligne(poste, montant, **part):
    return LigneRequisitionInline(
        budget_poste_id=poste.id, rubrique=poste.code, description=f"Dépense {poste.code}",
        quantite=1, montant_unitaire=Decimal(montant), montant_total=Decimal(montant), **part,
    )


async def _creer(db, *parts, a_valoir=True):
    """Une réquisition de deux lignes (300 et 200), chacune avec sa part."""
    org, user, service, postes, _ = await _setup(db)
    req = await create_requisition_logic(
        db=db, user=user, tenant_id=org.id,
        payload=RequisitionCreate(
            objet="Mission commune", mode_paiement="cash", type_requisition="classique",
            montant_total=Decimal("500"), service_id=service.id, created_by=user.id,
            a_valoir=a_valoir, instance_beneficiaire="Conseil National" if a_valoir else None,
            lignes=[_ligne(p, m, **part) for p, m, part in zip(postes, ("300", "200"), parts)],
        ),
    )
    lignes = {
        l.budget_poste_id: l
        for l in await list_lignes_requisition(requisition_id=str(req.id), db=db, user=user, tenant_id=org.id)
    }
    return org, user, req, [lignes[p.id] for p in postes]


async def _payer(db, org, req, montant, imputations):
    sortie = SortieFonds(
        organisation_id=org.id, requisition_id=req.id, type_sortie="requisition",
        reference_numero=f"SF-{uuid.uuid4().hex[:6]}", montant_paye=Decimal(montant), date_paiement=LE,
        mode_paiement="cash", devise="USD", canal="CAISSE", statut="VALIDE", motif="Paiement",
        beneficiaire="Fournisseur", justificatif_statut="ATTENDU",
    )
    db.add(sortie)
    await db.flush()
    for ligne, part in imputations:
        db.add(MouvementBudgetImputation(
            organisation_id=org.id, sortie_fonds_id=sortie.id, budget_poste_id=ligne.budget_poste_id,
            ligne_requisition_id=ligne.id, sens="DEPENSE_PAYEE", montant_mouvement=Decimal(part),
            devise_mouvement="USD", montant_budget=Decimal(part),
        ))
    await db.commit()
    return sortie


async def _journal(db, org, user):
    return (await journal_tresorerie(
        canal="CAISSE", devise="USD", date_debut="2026-09-01", date_fin="2026-09-30",
        user=user, db=db, tenant_id=org.id,
    )).lignes


@pytest.mark.asyncio
async def test_montant_et_pourcentage_donnent_la_part_sans_toucher_le_total(db_session):
    _org, _user, req, (a, b) = await _creer(
        db_session, {"montant_a_valoir": Decimal("120")}, {"a_valoir_pourcentage": Decimal("25")}
    )
    assert (a.montant_a_valoir, a.a_valoir_pourcentage) == (Decimal("120"), None)
    assert (b.montant_a_valoir, b.a_valoir_pourcentage) == (Decimal("50"), Decimal("25"))
    assert req.montant_total == Decimal("500")
    assert (await montants_a_valoir(db_session, [req]))[req.id] == Decimal("170")
    assert (await _get_requisition_with_users(db_session, req, _org.id))["montant_a_valoir"] == Decimal("170")


@pytest.mark.asyncio
async def test_sans_part_la_demande_entiere_est_a_valoir(db_session):
    _org, _user, req, (a, _b) = await _creer(db_session, {}, {})
    assert a.montant_a_valoir is None
    assert (await montants_a_valoir(db_session, [req]))[req.id] == Decimal("500")


@pytest.mark.asyncio
async def test_une_part_hors_d_une_piece_a_valoir_est_ignoree(db_session):
    _org, _user, req, (a, _b) = await _creer(db_session, {"montant_a_valoir": Decimal("10")}, {}, a_valoir=False)
    assert a.montant_a_valoir is None
    assert await montants_a_valoir(db_session, [req]) == {}


@pytest.mark.asyncio
async def test_bornes(db_session):
    with pytest.raises(HTTPException) as refus:
        await _creer(db_session, {"montant_a_valoir": Decimal("300.01")}, {})
    assert "dépasse" in refus.value.detail
    org, user, service, postes, _ = await _setup(db_session)
    with pytest.raises(ValidationError):
        _ligne(postes[0], "10", a_valoir_pourcentage=Decimal("101"))
    with pytest.raises(ValidationError, match="Aucune part"):
        RequisitionCreate(
            objet="Mission", mode_paiement="cash", type_requisition="classique", montant_total=Decimal("10"),
            a_valoir=True, instance_beneficiaire="CN",
            lignes=[_ligne(postes[0], "10", a_valoir_pourcentage=Decimal("0"))],
        )


@pytest.mark.asyncio
async def test_corriger_une_ligne_recalcule_le_pourcentage_et_garde_le_montant(db_session):
    org, user, _req, (a, b) = await _creer(
        db_session, {"montant_a_valoir": Decimal("120")}, {"a_valoir_pourcentage": Decimal("25")}
    )

    async def corriger(ligne, montant, **part):
        return await update_ligne_requisition(
            str(ligne.id),
            LigneRequisitionUpdate(
                budget_poste_id=ligne.budget_poste_id, rubrique=ligne.rubrique, description=ligne.description,
                montant_unitaire=Decimal(montant), montant_total=Decimal(montant), **part,
            ),
            db=db_session, user=user, tenant_id=org.id,
        )

    # La correction ne parle pas de la part : elle reste en place.
    assert (await corriger(b, "400")).montant_a_valoir == Decimal("100")
    assert (await corriger(a, "310")).montant_a_valoir == Decimal("120")
    with pytest.raises(HTTPException):
        await corriger(a, "100")
    # Vidée explicitement : la ligne entière.
    assert (await corriger(a, "310", montant_a_valoir=None)).montant_a_valoir is None


@pytest.mark.asyncio
async def test_retirer_a_valoir_efface_les_parts(db_session):
    org, user, req, (a, _b) = await _creer(db_session, {"montant_a_valoir": Decimal("120")}, {})
    await update_requisition_logic(
        db=db_session, requisition_id=req.id, payload=RequisitionUpdate(a_valoir=False), user=user, tenant_id=org.id
    )
    lignes = await list_lignes_requisition(requisition_id=str(req.id), db=db_session, user=user, tenant_id=org.id)
    assert all(l.montant_a_valoir is None for l in lignes)


@pytest.mark.asyncio
async def test_mettre_une_seule_ligne_a_valoir_apres_coup(db_session):
    org, user, req, (loyer, _b) = await _creer(db_session, {}, {}, a_valoir=False)
    await update_requisition_logic(
        db=db_session, requisition_id=req.id, user=user, tenant_id=org.id,
        payload=RequisitionUpdate(a_valoir=True, a_valoir_par_ligne=True, instance_beneficiaire="CN"),
    )
    assert (await montants_a_valoir(db_session, [req]))[req.id] == 0
    await update_ligne_requisition(
        str(loyer.id),
        LigneRequisitionUpdate(
            budget_poste_id=loyer.budget_poste_id, rubrique=loyer.rubrique, description=loyer.description,
            montant_unitaire=Decimal("300"), montant_total=Decimal("300"), a_valoir_pourcentage=Decimal("40"),
        ),
        db=db_session, user=user, tenant_id=org.id,
    )
    assert (await montants_a_valoir(db_session, [req]))[req.id] == Decimal("120")


@pytest.mark.asyncio
async def test_le_journal_ne_compte_que_la_part_des_lignes_payees(db_session):
    org, user, req, (a, b) = await _creer(
        db_session, {"a_valoir_pourcentage": Decimal("60")}, {"a_valoir_pourcentage": Decimal("0")}
    )
    sur_a = await _payer(db_session, org, req, "100", [(a, "100")])
    sur_b = await _payer(db_session, org, req, "200", [(b, "200")])
    sur_deux = await _payer(db_session, org, req, "200", [(a, "100"), (b, "100")])
    inconnue = await _payer(db_session, org, req, "50", [])
    db_session.add(RetourCaisse(
        organisation_id=org.id, sortie_fonds_id=sur_a.id, type_retour="reliquat_avance",
        reference_numero="RT-1", motif="Reliquat", montant=Decimal("10"), devise="USD", canal="CAISSE",
        mode="cash", date_retour=LE, statut="VALIDE",
    ))
    await db_session.commit()

    lignes = await _journal(db_session, org, user)
    par_id = {str(l.transaction_id): l for l in lignes if l.type_operation == "SORTIE"}
    # 60 des 100 remis, moins 60 % des 10 rendus.
    assert par_id[str(sur_a.id)].sortie == Decimal("100")
    assert par_id[str(sur_a.id)].a_valoir_reste == Decimal("54")
    assert "Part à valoir : 60,00 USD sur 100,00 USD remis" in par_id[str(sur_a.id)].a_valoir_alerte
    # La ligne non remboursée n'est une avance pour personne.
    assert par_id[str(sur_b.id)].a_valoir is False
    assert par_id[str(sur_deux.id)].a_valoir_reste == Decimal("60")
    # Sans imputation : la fraction de la réquisition (180 sur 500).
    assert par_id[str(inconnue.id)].a_valoir_reste == Decimal("18")
    retour = next(l for l in lignes if l.type_operation == "RETOUR")
    assert retour.retour_a_valoir is True
    assert retour.a_valoir_reste == Decimal("54")


def test_la_cloture_du_reliquat_ramene_la_part_au_montant_consomme():
    from app.models.ligne_requisition import LigneRequisition

    ligne = LigneRequisition(
        montant_total=Decimal("150"), montant_avant_cloture=Decimal("300"), montant_a_valoir=Decimal("120")
    )
    assert part_ligne(ligne) == Decimal("60")

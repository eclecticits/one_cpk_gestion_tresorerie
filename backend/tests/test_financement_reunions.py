"""Réunions financées sur le reliquat d'une réquisition existante.

Garanties fixées ici :

- une proposition réserve son montant : deux réunions ne dépassent pas
  ensemble le reliquat du poste, et une tranche saisie à la main non plus ;
- seul le demandeur (ou un admin) autorise ou refuse ; l'autorisation crée une
  tranche et fait basculer la réquisition en décaissement progressif ;
- même poste, même devise, réquisition approuvée : sinon, refus motivé ;
- l'imputation n'engage rien de plus sur le poste ;
- une tranche annulée, un refus ou un retrait rendent la réunion imputable ;
- la clôture ramène la réquisition au consommé et rend le reste au poste ;
- une dotation d'unité autorise d'office, au nom du demandeur, les réunions
  qui tiennent dans son restant ; au-delà, la réunion est proposée ; son
  restant est réservé aux réunions de l'unité.
"""

import importlib.util
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api.v1.endpoints.ordres_decaissement import annuler_ordre_decaissement, create_ordre_decaissement
from app.models.budget import BudgetExercice, BudgetPoste, StatutBudget
from app.models.caisse_centrale import CaisseCentrale
from app.models.ligne_requisition import LigneRequisition
from app.models.ordre_decaissement import OrdreDecaissement
from app.models.organisation import Organisation
from app.models.remboursement_transport import RemboursementTransport
from app.models.service import Service
from app.models.service_rubrique import ServiceRubrique
from app.models.user import User
from app.schemas.ordre_decaissement import OrdreDecaissementCancel, OrdreDecaissementCreate
from app.schemas.requisition import LigneRequisitionInline, RequisitionCreate
from app.services import financement_reunions as fin
from app.services.budget_engagement import resynchroniser_engagement_requisition
from app.services.requisition_service import create_requisition_logic


async def _setup(db):
    org = Organisation(nom="Réunions Test", slug=f"reu-{uuid.uuid4().hex[:8]}", is_active=True)
    db.add(org)
    await db.flush()
    exercice = BudgetExercice(organisation_id=org.id, annee=2026, statut=StatutBudget.BROUILLON)
    db.add(exercice)
    await db.flush()
    postes = []
    for suffix in ("TRANSPORT", "AUTRE"):
        poste = BudgetPoste(
            organisation_id=org.id,
            exercice_id=exercice.id,
            code=f"{suffix[:3]}-{uuid.uuid4().hex[:4]}",
            libelle=f"Poste {suffix}",
            type="DEPENSE",
            active=True,
            montant_prevu=Decimal("100000"),
            montant_engage=0,
            montant_paye=0,
            is_deleted=False,
        )
        db.add(poste)
        postes.append(poste)
    service = Service(organisation_id=org.id, code=f"S{uuid.uuid4().hex[:4]}", libelle="Commission", is_active=True)
    db.add(service)
    db.add(CaisseCentrale(organisation_id=org.id, est_ouverte=True, solde_usd=Decimal("5000"), solde_cdf=0))
    await db.flush()
    for poste in postes:
        db.add(ServiceRubrique(service_id=service.id, budget_poste_id=poste.id, active=True))
    demandeur = User(id=uuid.uuid4(), email=f"dem-{uuid.uuid4().hex[:6]}@example.com", role="admin", organisation_id=org.id)
    secretaire = User(id=uuid.uuid4(), email=f"sec-{uuid.uuid4().hex[:6]}@example.com", role="user", organisation_id=org.id)
    db.add_all([demandeur, secretaire])
    await db.commit()
    return org, demandeur, secretaire, service, postes, exercice


async def _requisition_approuvee(db, org, user, service, poste, montant="1000", devise="USD"):
    montant = Decimal(montant)
    req = await create_requisition_logic(
        db=db,
        payload=RequisitionCreate(
            objet="Enveloppe des réunions du trimestre",
            mode_paiement="cash",
            type_requisition="classique",
            montant_total=montant,
            devise=devise,
            service_id=service.id,
            created_by=user.id,
            beneficiaire="Commission",
            lignes=[
                LigneRequisitionInline(
                    budget_poste_id=poste.id,
                    rubrique=poste.code,
                    description="Transport",
                    quantite=1,
                    montant_unitaire=montant,
                    montant_total=montant,
                    devise=devise,
                )
            ],
        ),
        user=user,
        tenant_id=org.id,
    )
    req.examen_status = "EXAMINE"
    req.status = "APPROUVEE"
    await db.flush()
    await resynchroniser_engagement_requisition(db, req)
    await db.commit()
    return req


async def _reunion(db, org, service, poste, montant="300", devise="USD"):
    r = RemboursementTransport(
        organisation_id=org.id,
        numero_remboursement=f"REM-{uuid.uuid4().hex[:6]}",
        instance="Conseil",
        type_reunion="commission",
        nature_reunion="Commission formation",
        lieu="Siège",
        date_reunion=datetime(2026, 12, 10, tzinfo=timezone.utc),
        montant_total=Decimal(montant),
        mode_financement="IMPUTATION",
        service_id=service.id,
        budget_poste_id=poste.id,
        devise=devise,
    )
    db.add(r)
    await db.flush()
    return r


async def _engage(db, poste) -> Decimal:
    await db.refresh(poste)
    return Decimal(poste.montant_engage or 0)


@pytest.mark.asyncio
async def test_proposition_reserve_le_reliquat(db_session):
    org, demandeur, secretaire, service, postes, _ = await _setup(db_session)
    req = await _requisition_approuvee(db_session, org, demandeur, service, postes[0])

    r1 = await _reunion(db_session, org, service, postes[0], "600")
    await fin.proposer_imputation(db_session, remboursement=r1, requisition_id=req.id, user=secretaire)
    reliquat = await fin.reliquat_requisition(db_session, req)
    assert reliquat.propose == Decimal("600")
    assert reliquat.disponible_poste(postes[0].id) == Decimal("400")

    r2 = await _reunion(db_session, org, service, postes[0], "500")
    with pytest.raises(HTTPException) as exc:
        await fin.proposer_imputation(db_session, remboursement=r2, requisition_id=req.id, user=secretaire)
    assert exc.value.status_code == 400
    assert "Reliquat insuffisant" in exc.value.detail

    # Une tranche saisie à la main ne peut pas consommer la réservation non plus.
    with pytest.raises(HTTPException) as exc:
        req.decaissement_progressif = True
        await create_ordre_decaissement(
            payload=OrdreDecaissementCreate(
                requisition_id=req.id, beneficiaire="Fournisseur", montant=Decimal("500"), devise="USD"
            ),
            request=None,
            user=demandeur,
            tenant_id=org.id,
            db=db_session,
        )
    assert exc.value.status_code == 400
    assert "réservé pour des réunions" in exc.value.detail


@pytest.mark.asyncio
async def test_autorisation_cree_une_tranche_sans_engager_plus(db_session):
    org, demandeur, secretaire, service, postes, _ = await _setup(db_session)
    req = await _requisition_approuvee(db_session, org, demandeur, service, postes[0])
    engage_avant = await _engage(db_session, postes[0])
    assert engage_avant == Decimal("1000")
    assert not req.decaissement_progressif

    r = await _reunion(db_session, org, service, postes[0], "300")
    imp = await fin.proposer_imputation(db_session, remboursement=r, requisition_id=req.id, user=secretaire)

    with pytest.raises(HTTPException) as exc:
        await fin.autoriser_imputation(db_session, imputation=imp, user=secretaire)
    assert exc.value.status_code == 403

    ordre = await fin.autoriser_imputation(db_session, imputation=imp, user=demandeur)
    await db_session.commit()

    assert imp.statut == "AUTORISEE"
    assert imp.bascule_progressif is True
    assert imp.ordre_decaissement_id == ordre.id
    await db_session.refresh(req)
    assert req.decaissement_progressif is True
    assert ordre.statut == "AUTORISE"
    assert Decimal(ordre.montant) == Decimal("300")
    assert ordre.lignes[0]["budget_poste_id"] == postes[0].id
    assert ordre.beneficiaire.startswith("Participants")
    assert r.numero_remboursement in (ordre.motif or "")
    # L'engagement du poste ne bouge pas : la réunion consomme celui de la réquisition.
    assert await _engage(db_session, postes[0]) == engage_avant
    reliquat = await fin.reliquat_requisition(db_session, req)
    assert reliquat.autorise == Decimal("300")
    assert reliquat.disponible == Decimal("700")


@pytest.mark.asyncio
async def test_poste_devise_et_statut_doivent_concorder(db_session):
    org, demandeur, secretaire, service, postes, _ = await _setup(db_session)
    req = await _requisition_approuvee(db_session, org, demandeur, service, postes[0])

    autre_poste = await _reunion(db_session, org, service, postes[1], "100")
    with pytest.raises(HTTPException) as exc:
        await fin.proposer_imputation(db_session, remboursement=autre_poste, requisition_id=req.id, user=secretaire)
    assert "poste budgétaire" in exc.value.detail

    autre_devise = await _reunion(db_session, org, service, postes[0], "100", devise="CDF")
    with pytest.raises(HTTPException) as exc:
        await fin.proposer_imputation(db_session, remboursement=autre_devise, requisition_id=req.id, user=secretaire)
    assert "devise" in exc.value.detail

    req.status = "EN_ATTENTE"
    await db_session.flush()
    r = await _reunion(db_session, org, service, postes[0], "100")
    with pytest.raises(HTTPException) as exc:
        await fin.proposer_imputation(db_session, remboursement=r, requisition_id=req.id, user=secretaire)
    assert "approuvée" in exc.value.detail

    req.status = "APPROUVEE"
    await db_session.flush()
    eligibles = await fin.requisitions_financables(
        db_session, tenant_id=org.id, budget_poste_id=postes[0].id, devise="USD"
    )
    assert [e.id for e, _, _ in eligibles] == [req.id]
    assert not await fin.requisitions_financables(
        db_session, tenant_id=org.id, budget_poste_id=postes[1].id, devise="USD"
    )


@pytest.mark.asyncio
async def test_annulation_refus_et_retrait_rendent_la_reunion_imputable(db_session):
    org, demandeur, secretaire, service, postes, _ = await _setup(db_session)
    req = await _requisition_approuvee(db_session, org, demandeur, service, postes[0])
    r = await _reunion(db_session, org, service, postes[0], "300")

    imp = await fin.proposer_imputation(db_session, remboursement=r, requisition_id=req.id, user=secretaire)
    with pytest.raises(HTTPException) as exc:
        await fin.proposer_imputation(db_session, remboursement=r, requisition_id=req.id, user=secretaire)
    assert exc.value.status_code == 409

    await fin.refuser_imputation(db_session, imputation=imp, user=demandeur, motif="Hors objet")
    assert imp.statut == "REFUSEE"

    imp2 = await fin.proposer_imputation(db_session, remboursement=r, requisition_id=req.id, user=secretaire)
    await fin.retirer_imputation(db_session, imputation=imp2, user=secretaire, motif=None)
    assert imp2.statut == "RETIREE"

    imp3 = await fin.proposer_imputation(db_session, remboursement=r, requisition_id=req.id, user=secretaire)
    ordre = await fin.autoriser_imputation(db_session, imputation=imp3, user=demandeur)
    await db_session.commit()

    await annuler_ordre_decaissement(
        ordre_id=str(ordre.id),
        payload=OrdreDecaissementCancel(motif_annulation="Réunion reportée"),
        request=None,
        user=demandeur,
        tenant_id=org.id,
        db=db_session,
    )
    await db_session.refresh(imp3)
    assert imp3.statut == "ANNULEE"
    reliquat = await fin.reliquat_requisition(db_session, req)
    assert reliquat.disponible == Decimal("1000")

    imp4 = await fin.proposer_imputation(db_session, remboursement=r, requisition_id=req.id, user=secretaire)
    assert imp4.statut == "PROPOSEE"


@pytest.mark.asyncio
async def test_cloture_rend_le_reliquat_au_poste(db_session):
    org, demandeur, secretaire, service, postes, exercice = await _setup(db_session)
    req = await _requisition_approuvee(db_session, org, demandeur, service, postes[0])
    r1 = await _reunion(db_session, org, service, postes[0], "300")
    imp = await fin.proposer_imputation(db_session, remboursement=r1, requisition_id=req.id, user=secretaire)
    await fin.autoriser_imputation(db_session, imputation=imp, user=demandeur)

    # Une réunion encore en attente bloque la clôture.
    r2 = await _reunion(db_session, org, service, postes[0], "100")
    attente = await fin.proposer_imputation(db_session, remboursement=r2, requisition_id=req.id, user=secretaire)
    await db_session.commit()
    with pytest.raises(HTTPException) as exc:
        await fin.cloturer_reliquat(db_session, tenant_id=org.id, requisition_id=req.id, user=demandeur)
    assert exc.value.status_code == 409
    await fin.retirer_imputation(db_session, imputation=attente, user=secretaire, motif="Plus tard")
    await db_session.commit()

    a_clore = await fin.requisitions_a_cloturer(db_session, tenant_id=org.id, exercice_id=exercice.id)
    assert [x.id for x in a_clore] == [req.id]

    req, rendu = await fin.cloturer_reliquat(db_session, tenant_id=org.id, requisition_id=req.id, user=demandeur)
    await db_session.commit()
    assert rendu == Decimal("700")
    assert Decimal(req.montant_total) == Decimal("300")
    assert Decimal(req.montant_avant_cloture) == Decimal("1000")
    assert req.reliquat_cloture_le is not None
    ligne = (
        await db_session.execute(select(LigneRequisition).where(LigneRequisition.requisition_id == req.id))
    ).scalar_one()
    assert Decimal(ligne.montant_total) == Decimal("300")
    assert Decimal(ligne.montant_avant_cloture) == Decimal("1000")
    assert await _engage(db_session, postes[0]) == Decimal("300")

    # Plus de tranche ni de réunion sur une réquisition clôturée.
    r3 = await _reunion(db_session, org, service, postes[0], "10")
    with pytest.raises(HTTPException) as exc:
        await fin.proposer_imputation(db_session, remboursement=r3, requisition_id=req.id, user=secretaire)
    assert "clôturé" in exc.value.detail
    with pytest.raises(HTTPException) as exc:
        await create_ordre_decaissement(
            payload=OrdreDecaissementCreate(
                requisition_id=req.id, beneficiaire="Fournisseur", montant=Decimal("1"), devise="USD"
            ),
            request=None,
            user=demandeur,
            tenant_id=org.id,
            db=db_session,
        )
    assert "clôturé" in exc.value.detail
    assert not await fin.requisitions_a_cloturer(db_session, tenant_id=org.id, exercice_id=exercice.id)
    ordres = (
        await db_session.execute(select(OrdreDecaissement).where(OrdreDecaissement.requisition_id == req.id))
    ).scalars().all()
    assert len(ordres) == 1


async def _autre_unite(db, org, postes):
    unite = Service(organisation_id=org.id, code=f"U{uuid.uuid4().hex[:4]}", libelle="Autre unité", is_active=True)
    db.add(unite)
    await db.flush()
    for poste in postes:
        db.add(ServiceRubrique(service_id=unite.id, budget_poste_id=poste.id, active=True))
    await db.flush()
    return unite


@pytest.mark.asyncio
async def test_dotation_autorise_d_office_puis_propose_au_dela(db_session):
    org, demandeur, secretaire, service, postes, _ = await _setup(db_session)
    req = await _requisition_approuvee(db_session, org, demandeur, service, postes[0])
    assert not req.decaissement_progressif
    dotation = await fin.creer_dotation(
        db_session,
        tenant_id=org.id,
        requisition_id=req.id,
        service_id=service.id,
        budget_poste_id=postes[0].id,
        montant=Decimal("500"),
        user=demandeur,
    )
    reliquat = await fin.reliquat_requisition(db_session, req)
    assert reliquat.reserve_dotations == Decimal("500")
    assert reliquat.disponible_poste(postes[0].id) == Decimal("500")

    # Dans le restant : tranche aussitôt, au nom du demandeur, sans décision.
    r1 = await _reunion(db_session, org, service, postes[0], "300")
    imp1 = await fin.proposer_imputation(db_session, remboursement=r1, requisition_id=req.id, user=secretaire)
    assert imp1.statut == "AUTORISEE"
    assert imp1.dotation_id == dotation.id
    assert imp1.decidee_par == demandeur.id
    ordre = await db_session.get(OrdreDecaissement, imp1.ordre_decaissement_id)
    assert ordre.statut == "AUTORISE"
    assert ordre.autorise_par == demandeur.id
    assert Decimal(ordre.montant) == Decimal("300")
    await db_session.refresh(req)
    assert req.decaissement_progressif
    (decrite,) = await fin.decrire_imputations(db_session, [imp1], secretaire)
    assert decrite["par_dotation"] is True

    reliquat = await fin.reliquat_requisition(db_session, req)
    assert reliquat.autorise == Decimal("300")
    assert reliquat.reserve_dotations == Decimal("200")
    assert reliquat.disponible_poste(postes[0].id) == Decimal("500")

    # Au-delà du restant (200) : proposée au demandeur, sur le disponible libre.
    r2 = await _reunion(db_session, org, service, postes[0], "250")
    imp2 = await fin.proposer_imputation(db_session, remboursement=r2, requisition_id=req.id, user=secretaire)
    assert imp2.statut == "PROPOSEE"
    assert imp2.dotation_id is None

    # Le restant de la dotation est réservé : une autre unité ne peut pas le prendre.
    autre = await _autre_unite(db_session, org, postes)
    r3 = await _reunion(db_session, org, autre, postes[0], "300")
    with pytest.raises(HTTPException) as exc:
        await fin.proposer_imputation(db_session, remboursement=r3, requisition_id=req.id, user=secretaire)
    assert "Reliquat insuffisant" in exc.value.detail
    # Ni une tranche saisie à la main.
    with pytest.raises(HTTPException) as exc:
        await create_ordre_decaissement(
            payload=OrdreDecaissementCreate(
                requisition_id=req.id, beneficiaire="Fournisseur", montant=Decimal("300"), devise="USD"
            ),
            request=None,
            user=demandeur,
            tenant_id=org.id,
            db=db_session,
        )
    assert "dotations" in exc.value.detail


@pytest.mark.asyncio
async def test_dotation_bornes_et_droits(db_session):
    org, demandeur, secretaire, service, postes, _ = await _setup(db_session)
    req = await _requisition_approuvee(db_session, org, demandeur, service, postes[0])
    kwargs = dict(tenant_id=org.id, requisition_id=req.id, service_id=service.id, budget_poste_id=postes[0].id)

    with pytest.raises(HTTPException) as exc:
        await fin.creer_dotation(db_session, **kwargs, montant=Decimal("100"), user=secretaire)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        await fin.creer_dotation(db_session, **kwargs, montant=Decimal("1500"), user=demandeur)
    assert "Disponible insuffisant" in exc.value.detail
    with pytest.raises(HTTPException) as exc:
        await fin.creer_dotation(
            db_session, **{**kwargs, "budget_poste_id": postes[1].id}, montant=Decimal("100"), user=demandeur
        )
    assert "aucune ligne" in exc.value.detail

    dotation = await fin.creer_dotation(db_session, **kwargs, montant=Decimal("400"), user=demandeur)
    with pytest.raises(HTTPException) as exc:
        await fin.creer_dotation(db_session, **kwargs, montant=Decimal("100"), user=demandeur)
    assert exc.value.status_code == 409

    r = await _reunion(db_session, org, service, postes[0], "150")
    imp = await fin.proposer_imputation(db_session, remboursement=r, requisition_id=req.id, user=secretaire)
    assert imp.statut == "AUTORISEE"

    # Jamais sous le consommé ; une hausse est bornée par le disponible libre (600).
    with pytest.raises(HTTPException) as exc:
        await fin.modifier_dotation(db_session, tenant_id=org.id, dotation_id=dotation.id, montant=Decimal("100"), user=demandeur)
    assert "consommé" in exc.value.detail
    with pytest.raises(HTTPException) as exc:
        await fin.modifier_dotation(db_session, tenant_id=org.id, dotation_id=dotation.id, montant=Decimal("1100"), user=demandeur)
    assert "Disponible insuffisant" in exc.value.detail
    await fin.modifier_dotation(db_session, tenant_id=org.id, dotation_id=dotation.id, montant=Decimal("1000"), user=demandeur)
    reliquat = await fin.reliquat_requisition(db_session, req)
    assert reliquat.disponible_poste(postes[0].id) == Decimal("0")

    # Le retrait libère le restant ; le consommé reste attaché à la dotation.
    await fin.retirer_dotation(db_session, tenant_id=org.id, dotation_id=dotation.id, motif="Fin du trimestre", user=demandeur)
    reliquat = await fin.reliquat_requisition(db_session, req)
    assert reliquat.reserve_dotations == Decimal("0")
    assert reliquat.disponible_poste(postes[0].id) == Decimal("850")
    (decrite,) = await fin.decrire_dotations(db_session, req.id)
    assert decrite["statut"] == "RETIREE"
    assert decrite["consomme"] == Decimal("150")
    assert decrite["restant"] == Decimal("0")


@pytest.mark.asyncio
async def test_dotation_non_appliquee_si_le_demandeur_a_perdu_ses_droits(db_session):
    org, demandeur, secretaire, service, postes, _ = await _setup(db_session)
    req = await _requisition_approuvee(db_session, org, demandeur, service, postes[0])
    await fin.creer_dotation(
        db_session,
        tenant_id=org.id,
        requisition_id=req.id,
        service_id=service.id,
        budget_poste_id=postes[0].id,
        montant=Decimal("300"),
        user=demandeur,
    )
    # L'auteur de la dotation n'est plus ni admin ni demandeur de la réquisition.
    demandeur.role = "user"
    req.created_by = secretaire.id
    await db_session.commit()

    r = await _reunion(db_session, org, service, postes[0], "200")
    imp = await fin.proposer_imputation(db_session, remboursement=r, requisition_id=req.id, user=secretaire)
    assert imp.statut == "PROPOSEE"
    assert imp.dotation_id is None
    assert imp.ordre_decaissement_id is None
    await db_session.refresh(req)
    assert not req.decaissement_progressif


@pytest.mark.asyncio
async def test_dotation_listee_meme_sans_disponible_libre_et_fermee_a_la_cloture(db_session):
    org, demandeur, secretaire, service, postes, _ = await _setup(db_session)
    req = await _requisition_approuvee(db_session, org, demandeur, service, postes[0])
    await fin.creer_dotation(
        db_session,
        tenant_id=org.id,
        requisition_id=req.id,
        service_id=service.id,
        budget_poste_id=postes[0].id,
        montant=Decimal("1000"),
        user=demandeur,
    )
    assert not await fin.requisitions_financables(
        db_session, tenant_id=org.id, budget_poste_id=postes[0].id, devise="USD"
    )
    ((trouvee, _, dotation),) = await fin.requisitions_financables(
        db_session, tenant_id=org.id, budget_poste_id=postes[0].id, devise="USD", service_id=service.id
    )
    assert trouvee.id == req.id
    assert dotation.restant == Decimal("1000")

    r = await _reunion(db_session, org, service, postes[0], "300")
    await fin.proposer_imputation(db_session, remboursement=r, requisition_id=req.id, user=secretaire)
    await db_session.commit()
    req, rendu = await fin.cloturer_reliquat(db_session, tenant_id=org.id, requisition_id=req.id, user=demandeur)
    await db_session.commit()
    assert rendu == Decimal("700")
    (decrite,) = await fin.decrire_dotations(db_session, req.id)
    assert decrite["statut"] == "CLOTUREE"
    assert decrite["consomme"] == Decimal("300")


# --- Clôture sous les verrous de la vraie base ---------------------------------
# Le schéma de test vient de `create_all`, qui n'installe aucun déclencheur : sans
# cette fixture, une clôture refusée par la base passait les tests.

VERROUS = (
    ("lignes_requisition", "BEFORE INSERT OR DELETE OR UPDATE", "prevent_ligne_requisition_change_after_final"),
    ("requisitions", "BEFORE UPDATE", "prevent_requisition_sensitive_update_after_final"),
)


@pytest_asyncio.fixture(loop_scope="session")
async def verrous(async_engine):
    # À demander AVANT `db_session` : retirée après elle, sinon ses verrous bloquent.
    chemin = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "20261227_cloture_reliquat.py"
    spec = importlib.util.spec_from_file_location("cloture_reliquat_verrous", chemin)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    async with async_engine.begin() as conn:
        await conn.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
        await conn.exec_driver_sql(migration.fonction_lignes())
        await conn.exec_driver_sql(migration.fonction_requisitions())
        for table, quand, fonction in VERROUS:
            await conn.exec_driver_sql(
                f"CREATE TRIGGER test_verrou_{table} {quand} ON {table} FOR EACH ROW EXECUTE FUNCTION {fonction}()"
            )
    try:
        yield
    finally:
        async with async_engine.begin() as conn:
            await conn.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
            for table, _, fonction in VERROUS:
                await conn.exec_driver_sql(f"DROP TRIGGER IF EXISTS test_verrou_{table} ON {table}")
                await conn.exec_driver_sql(f"DROP FUNCTION IF EXISTS {fonction}()")


@pytest.mark.asyncio
@pytest.mark.parametrize("paye", [False, True])
async def test_cloture_passe_les_verrous(verrous, db_session, paye):
    org, demandeur, secretaire, service, postes, _ = await _setup(db_session)
    req = await _requisition_approuvee(db_session, org, demandeur, service, postes[0])
    r = await _reunion(db_session, org, service, postes[0], "300")
    imp = await fin.proposer_imputation(db_session, remboursement=r, requisition_id=req.id, user=secretaire)
    ordre = await fin.autoriser_imputation(db_session, imputation=imp, user=demandeur)
    if paye:
        ordre.statut = "PAYE"
    await db_session.commit()

    req, rendu = await fin.cloturer_reliquat(db_session, tenant_id=org.id, requisition_id=req.id, user=demandeur)
    await db_session.commit()
    await db_session.refresh(req)
    assert rendu == Decimal("700")
    assert req.montant_total == Decimal("300")
    assert req.montant_avant_cloture == Decimal("1000")
    assert (req.status == "PAYEE") is paye
    assert await _engage(db_session, postes[0]) == Decimal("300")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "drapeau, requete",
    [
        ("off", "UPDATE lignes_requisition SET montant_total = 300, montant_avant_cloture = 1000 WHERE requisition_id = :id"),
        ("on", "UPDATE lignes_requisition SET montant_total = 2000, montant_avant_cloture = 1000 WHERE requisition_id = :id"),
        ("on", "UPDATE lignes_requisition SET montant_total = 300 WHERE requisition_id = :id"),
        ("on", "UPDATE lignes_requisition SET montant_total = 300, montant_avant_cloture = 1000, description = 'x' WHERE requisition_id = :id"),
        ("on", "DELETE FROM lignes_requisition WHERE requisition_id = :id"),
        ("off", "UPDATE requisitions SET montant_total = 300, montant_avant_cloture = 1000, reliquat_cloture_le = now() WHERE id = :id"),
        ("on", "UPDATE requisitions SET montant_total = 2000, montant_avant_cloture = 1000, reliquat_cloture_le = now() WHERE id = :id"),
        ("on", "UPDATE requisitions SET montant_total = 300 WHERE id = :id"),
        ("on", "UPDATE requisitions SET montant_total = 300, montant_avant_cloture = 1000, reliquat_cloture_le = now(), objet = 'x' WHERE id = :id"),
    ],
)
async def test_verrous_refusent_tout_le_reste(verrous, db_session, drapeau, requete):
    org, demandeur, _, service, postes, _ = await _setup(db_session)
    req = await _requisition_approuvee(db_session, org, demandeur, service, postes[0])
    req.decaissement_progressif = True
    await db_session.commit()
    await db_session.execute(text(f"SET LOCAL onec.cloture_reliquat = '{drapeau}'"))
    with pytest.raises(DBAPIError, match="interdite"):
        await db_session.execute(text(requete), {"id": req.id})


@pytest.mark.asyncio
async def test_erreur_500_garde_les_en_tetes_cors():
    """Sans eux, le navigateur masque l'erreur derrière une panne de réseau."""
    from starlette.middleware.cors import CORSMiddleware

    from app.core.alerts import ErrorTrackingMiddleware
    from app.main import app

    # `user_middleware` va de l'extérieur vers l'intérieur.
    ordre = [m.cls for m in app.user_middleware]
    assert ordre.index(CORSMiddleware) < ordre.index(ErrorTrackingMiddleware)

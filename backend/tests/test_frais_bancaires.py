"""Frais bancaires : la banque s'est servie, on constate.

Le constat naît réglé : le compte est débité, le poste consommé, et personne
n'est prévenu ni relancé. Ce qui le borne n'est pas un plafond — personne n'a
choisi la dépense — mais la pièce (l'avis de débit, exigé), le refus du
doublon, et la séparation caisse / banque.
"""

from __future__ import annotations

import io
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import BackgroundTasks, HTTPException, UploadFile
from sqlalchemy import select
from starlette.datastructures import Headers

from app.api.v1.endpoints.frais_bancaires import constater_frais_bancaires
from app.api.v1.endpoints.ordres_decaissement import list_ordres_decaissement
from app.api.v1.endpoints.sorties_fonds import create_sortie_fonds, update_sortie_statut
from app.models.banque import Banque
from app.models.budget import BudgetPoste
from app.models.compte_bancaire import CompteBancaire
from app.models.ordre_decaissement import OrdreDecaissement
from app.models.organisation_settings import OrganisationSettings
from app.models.sortie_fonds import SortieFonds
from app.schemas.sortie_fonds import SortieFondsCreate, SortieFondsStatusUpdate
from app.services import justificatifs
from tests.test_sorties_banque_cloisonnees import _utilisateur, registre  # noqa: F401  (fixture)
from tests.test_treasury_flows import _FakeRequest, _admin, _depense_poste, _org, _service

HIER = date.today() - timedelta(days=1)


def _avis(nom: str = "avis.pdf") -> UploadFile:
    return UploadFile(
        file=io.BytesIO(b"%PDF-1.4 avis de debit"),
        filename=nom,
        headers=Headers({"content-type": "application/pdf"}),
    )


@pytest.fixture(autouse=True)
def _sans_effets_de_bord(monkeypatch):
    """Ni disque, ni numérotation partagée, ni comptabilité, ni message."""

    async def faux_enregistrement(pieces, safe_ref, *, tenant_uuid, sous_dossier=""):
        return [f"/uploads/tenants/{tenant_uuid}/sorties-fonds/{safe_ref}-{p.filename}" for p in pieces]

    async def faux_numero(db, prefixe, *args, **kwargs):
        return f"{prefixe}-{uuid.uuid4().hex[:8]}"

    async def comptabilite_inactive(*args, **kwargs):
        return "disabled"

    envoyes: list = []

    async def fausse_notification(db, background_tasks, *, sortie, tenant_id):
        envoyes.append(sortie)

    monkeypatch.setattr("app.api.v1.endpoints.sorties_fonds._save_sortie_annexes", faux_enregistrement)
    monkeypatch.setattr("app.api.v1.endpoints.sorties_fonds.generate_document_number", faux_numero)
    monkeypatch.setattr("app.api.v1.endpoints.frais_bancaires.generate_document_number", faux_numero)
    monkeypatch.setattr(
        "app.api.v1.endpoints.sorties_fonds.get_accounting_integration_mode", comptabilite_inactive
    )
    return envoyes


async def _contexte(db, *, solde=Decimal("1000"), devise="USD"):
    org = await _org(db)
    user = await _admin(db, org)
    poste = await _depense_poste(db, org)
    service = await _service(db, org)
    banque = Banque(organisation_id=org.id, nom="Rawbank")
    db.add(banque)
    await db.flush()
    compte = CompteBancaire(
        organisation_id=org.id, banque_id=banque.id, intitule="Compte courant",
        numero_compte=f"BK-{uuid.uuid4().hex[:8]}", devise=devise,
        solde_initial=solde, solde_actuel=solde, is_active=True, account_type="BANK",
    )
    db.add(compte)
    await db.commit()
    return org, user, poste, service, compte


async def _constater(db, org, user, poste, service, compte, **champs):
    valeurs = dict(
        compte_bancaire_id=compte.id,
        nature="TENUE_COMPTE",
        date_valeur=HIER,
        reference="rl  2026/11",
        montant="12.50",
        budget_poste_id=poste.id,
        service_id=service.id,
        motif=None,
        project_activity_id=None,
        fichiers=[_avis()],
    )
    valeurs.update(champs)
    return await constater_frais_bancaires(
        request=_FakeRequest(),
        background_tasks=BackgroundTasks(),
        user=user,
        tenant_id=org.id,
        tenant_uuid=str(uuid.uuid4()),
        db=db,
        **valeurs,
    )


@pytest.mark.asyncio
async def test_le_constat_debite_le_compte_et_le_poste_sans_prevenir_personne(db_session, _sans_effets_de_bord):
    db = db_session
    org, user, poste, service, compte = await _contexte(db)

    out = await _constater(db, org, user, poste, service, compte)

    assert out["type_sortie"] == "FRAIS_BANCAIRES"
    assert out["statut"] == "PAYE"
    # La banque est le bénéficiaire, sa devise celle du compte.
    assert out["beneficiaire"] == "Rawbank"
    assert out["devise"] == "USD"
    # Référence normalisée : c'est elle que le doublon compare.
    assert out["frais_reference"] == "RL 2026/11"
    assert out["au_dela_du_seuil"] is False

    sortie = await db.scalar(select(SortieFonds).where(SortieFonds.id == uuid.UUID(out["sortie_fonds_id"])))
    assert sortie.type_sortie == "frais_bancaires"
    assert sortie.canal == "BANQUE"
    assert sortie.compte_bancaire_id == compte.id
    assert sortie.montant_paye == Decimal("12.50")
    assert sortie.budget_poste_id == poste.id
    assert sortie.bank_statement_ref == "RL 2026/11"
    assert sortie.annexes and sortie.annexes[0].endswith("avis.pdf")
    # Personne à relancer : l'avis est déjà joint.
    assert sortie.justificatif_statut == justificatifs.STATUT_NON_REQUIS

    await db.refresh(compte)
    await db.refresh(poste)
    assert compte.solde_actuel == Decimal("987.50")
    assert poste.montant_paye == Decimal("12.50")
    assert _sans_effets_de_bord == []


@pytest.mark.asyncio
async def test_le_plafond_des_sorties_directes_ne_s_applique_pas(db_session):
    """Cent dollars bornent une dépense qu'on choisit ; des agios, personne ne
    les choisit. Le seuil d'alerte signale, il n'interdit pas."""
    db = db_session
    org, user, poste, service, compte = await _contexte(db)

    out = await _constater(db, org, user, poste, service, compte, nature="AGIOS", montant="350")

    assert out["statut"] == "PAYE"
    assert out["montant"] == Decimal("350.00")
    assert out["au_dela_du_seuil"] is True
    assert out["seuil_alerte_usd"] == Decimal("200")


@pytest.mark.asyncio
async def test_le_seuil_est_reglable(db_session):
    db = db_session
    org, user, poste, service, compte = await _contexte(db)
    db.add(OrganisationSettings(organisation_id=org.id, frais_bancaires_seuil_alerte_usd=Decimal("10")))
    await db.commit()

    out = await _constater(db, org, user, poste, service, compte)

    assert out["au_dela_du_seuil"] is True


@pytest.mark.asyncio
async def test_le_meme_debit_ne_se_constate_qu_une_fois(db_session):
    db = db_session
    org, user, poste, service, compte = await _contexte(db)
    await _constater(db, org, user, poste, service, compte)

    with pytest.raises(HTTPException) as refus:
        # Même ligne du relevé, écrite autrement.
        await _constater(db, org, user, poste, service, compte, reference="RL 2026/11")
    assert refus.value.status_code == 409

    # Une autre commission du même relevé reste possible : autre nature.
    autre = await _constater(db, org, user, poste, service, compte, nature="TAXES")
    assert autre["statut"] == "PAYE"


@pytest.mark.asyncio
async def test_sans_avis_de_debit_rien_n_est_enregistre(db_session):
    db = db_session
    org, user, poste, service, compte = await _contexte(db)

    with pytest.raises(HTTPException) as refus:
        await _constater(db, org, user, poste, service, compte, fichiers=[])
    assert refus.value.status_code == 400
    assert "avis de débit" in refus.value.detail

    await db.rollback()
    assert await db.scalar(select(OrdreDecaissement).where(OrdreDecaissement.organisation_id == org.id)) is None


@pytest.mark.asyncio
async def test_pas_de_debit_dans_le_futur(db_session):
    db = db_session
    org, user, poste, service, compte = await _contexte(db)

    with pytest.raises(HTTPException) as refus:
        await _constater(db, org, user, poste, service, compte, date_valeur=date.today() + timedelta(days=3))
    assert "futur" in refus.value.detail


@pytest.mark.asyncio
async def test_un_compte_caisse_est_refuse(db_session):
    db = db_session
    org, user, poste, service, compte = await _contexte(db)
    compte.account_type = "CASH"
    await db.commit()

    with pytest.raises(HTTPException) as refus:
        await _constater(db, org, user, poste, service, compte)
    assert refus.value.status_code == 400


@pytest.mark.asyncio
async def test_le_caissier_ne_constate_pas_et_ne_voit_pas(db_session, registre):  # noqa: F811
    db = db_session
    org, admin, poste, service, compte = await _contexte(db)
    await _constater(db, org, admin, poste, service, compte)
    caissier = await _utilisateur(
        db, org, code="caissier",
        permissions=("can_direct_disbursement", "sorties_fonds", "can_execute_payment"),
        registre=registre,
    )
    await db.commit()

    with pytest.raises(HTTPException) as refus:
        await _constater(db, org, caissier, poste, service, compte, nature="TAXES")
    assert refus.value.status_code == 403

    liste = await list_ordres_decaissement(
        requisition_id=None, sans_requisition=True, statut=None, date_debut=None, date_fin=None,
        limit=100, offset=0, user=caissier, tenant_id=org.id, db=db,
    )
    assert liste["items"] == []
    assert liste["total"] == 0

    vue_banque = await list_ordres_decaissement(
        requisition_id=None, sans_requisition=True, statut=None, date_debut=None, date_fin=None,
        limit=100, offset=0, user=admin, tenant_id=org.id, db=db,
    )
    assert vue_banque["total"] == 1


@pytest.mark.asyncio
async def test_annuler_le_reglement_annule_le_constat_et_libere_la_saisie(db_session):
    db = db_session
    org, user, poste, service, compte = await _contexte(db)
    out = await _constater(db, org, user, poste, service, compte)

    await update_sortie_statut(
        sortie_id=out["sortie_fonds_id"],
        payload=SortieFondsStatusUpdate(statut="ANNULEE", motif_annulation="Montant mal lu sur le relevé"),
        request=_FakeRequest(), user=user, tenant_id=org.id, db=db,
    )

    ordre = await db.scalar(select(OrdreDecaissement).where(OrdreDecaissement.id == uuid.UUID(out["id"])))
    await db.refresh(ordre)
    # Pas de retour « en attente de caisse » : il n'y a pas de caisse ici.
    assert ordre.statut == "ANNULE"
    assert ordre.motif_annulation == "Montant mal lu sur le relevé"
    await db.refresh(compte)
    assert compte.solde_actuel == Decimal("1000.00")

    # La saisie corrigée passe : le constat annulé ne compte plus au doublon.
    corrige = await _constater(db, org, user, poste, service, compte)
    assert corrige["statut"] == "PAYE"


@pytest.mark.asyncio
async def test_un_constat_ne_se_paie_pas_comme_une_sortie_directe(db_session):
    """La porte d'entrée ne choisit pas la nature de la pièce."""
    db = db_session
    org, user, poste, service, compte = await _contexte(db)
    ordre = OrdreDecaissement(
        organisation_id=org.id, numero_ordre=f"OD-{uuid.uuid4().hex[:6]}", type_sortie="FRAIS_BANCAIRES",
        beneficiaire="Rawbank", beneficiaire_normalise="rawbank", montant=Decimal("5"), devise="USD",
        frais_nature="TAXES", frais_reference="X1", frais_date_valeur=HIER, service_id=service.id,
        lignes=[{"budget_poste_id": poste.id, "montant_total": 5}], mode_paiement="virement",
        canal="BANQUE", compte_bancaire_id=compte.id, statut="AUTORISE", autorise_par=user.id,
    )
    db.add(ordre)
    await db.commit()

    with pytest.raises(HTTPException) as refus:
        await create_sortie_fonds(
            payload=SortieFondsCreate(
                type_sortie="sortie_directe", ordre_decaissement_id=ordre.id, montant_paye=Decimal("5"),
                mode_paiement="virement", devise="USD", canal="BANQUE", compte_bancaire_id=compte.id,
            ),
            request=_FakeRequest(), background_tasks=BackgroundTasks(), idempotency_key=None,
            user=user, tenant_id=org.id, db=db,
        )
    assert "frais_bancaires" in refus.value.detail

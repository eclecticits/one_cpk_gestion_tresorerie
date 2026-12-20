"""Cloisonnement des espaces de trésorerie, côté serveur.

Une opération saisie depuis un espace (une caisse, un compte bancaire) ne
touche que la poche de cet espace. Le défaut corrigé : depuis l'espace Banque,
une réquisition réglée en espèces faisait sortir l'argent de la caisse — le
serveur l'acceptait, puisque la sortie était cohérente avec la réquisition.

Garanties fixées ici :

- une sortie dont le canal, le compte ou la caisse n'est pas celui de l'espace
  déclaré est refusée, et rien n'est débité ;
- sans espace déclaré, rien ne change (ancienne page, scripts) ;
- sans tranche, le compte bancaire imposé par la réquisition approuvée est
  verrouillé comme son canal ;
- le changement de canal depuis le détail de la réquisition reste possible :
  la réquisition se paie ensuite depuis l'espace de son nouveau canal.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import BackgroundTasks, HTTPException

from app.api.v1.endpoints.sorties_fonds import create_sortie_fonds
from app.schemas.sortie_fonds import SortieFondsCreate
from app.services.changement_canal_requisition import changer_canal_requisition
from app.services.espace_tresorerie import exiger_meme_espace
from tests.test_caisses_multiples import _seconde_caisse
from tests.test_treasury_flows import (
    _FakeRequest,
    _admin,
    _banque,
    _caisse,
    _depense_poste,
    _org,
    _requisition_source,
    _service,
)


# ---------------------------------------------------------------------------
# Règle seule
# ---------------------------------------------------------------------------


def test_sans_espace_declare_rien_n_est_refuse():
    exiger_meme_espace(espace_canal=None, canal="CAISSE", caisse_id=3)


def test_canal_different_de_l_espace_refuse():
    with pytest.raises(HTTPException) as exc:
        exiger_meme_espace(espace_canal="BANQUE", espace_compte_bancaire_id=11, canal="CAISSE")
    assert exc.value.status_code == 400
    assert "sort de la caisse" in exc.value.detail
    assert "espace Caisse" in exc.value.detail

    with pytest.raises(HTTPException) as exc:
        exiger_meme_espace(espace_canal="CAISSE", canal="BANQUE", compte_bancaire_id=11, sens="entree")
    assert "entre dans la banque" in exc.value.detail


def test_autre_compte_ou_autre_caisse_refuse():
    with pytest.raises(HTTPException) as exc:
        exiger_meme_espace(espace_canal="BANQUE", espace_compte_bancaire_id=11, canal="BANQUE", compte_bancaire_id=7)
    assert "autre compte bancaire" in exc.value.detail
    with pytest.raises(HTTPException) as exc:
        exiger_meme_espace(espace_canal="CAISSE", espace_caisse_id=1, canal="CAISSE", caisse_id=2)
    assert "autre caisse" in exc.value.detail
    # Même poche : accepté. Caisse pas encore résolue : le canal seul est jugé.
    exiger_meme_espace(espace_canal="BANQUE", espace_compte_bancaire_id=11, canal="BANQUE", compte_bancaire_id=11)
    exiger_meme_espace(espace_canal="CAISSE", espace_caisse_id=1, canal="CAISSE", caisse_id=None)


# ---------------------------------------------------------------------------
# Création d'une sortie
# ---------------------------------------------------------------------------


@pytest.fixture
def numeros(monkeypatch):
    async def numero(*_a, **_k):
        return f"PAY-{uuid.uuid4().hex[:8]}"

    monkeypatch.setattr("app.api.v1.endpoints.sorties_fonds.generate_document_number", numero)


async def _creer(db, org, user, **valeurs):
    return await create_sortie_fonds(
        payload=SortieFondsCreate(**valeurs),
        request=_FakeRequest(),
        background_tasks=BackgroundTasks(),
        user=user,
        tenant_id=org.id,
        db=db,
    )


@pytest.mark.asyncio
async def test_requisition_en_especes_refusee_depuis_l_espace_banque(db_session, numeros):
    db = db_session
    org = await _org(db)
    poste = await _depense_poste(db, org)
    service = await _service(db, org)
    caisse = await _caisse(db, org, usd=Decimal("500"))
    compte = await _banque(db, org, solde=Decimal("1000"))
    await db.commit()
    user = await _admin(db, org)
    requisition = await _requisition_source(db, org, poste=poste, service=service, montant=Decimal("120"))
    commun = dict(
        type_sortie="autre",
        requisition_id=requisition.id,
        montant_paye=Decimal("120"),
        mode_paiement="cash",
        devise="USD",
        canal="CAISSE",
        motif="Achat",
        beneficiaire="Fournisseur",
        service_id=service.id,
        budget_poste_id=poste.id,
    )

    with pytest.raises(HTTPException) as exc:
        await _creer(db, org, user, **commun, espace_canal="BANQUE", espace_compte_bancaire_id=compte.id)
    assert exc.value.status_code == 400
    assert "espace Caisse" in exc.value.detail
    # Refusée avant toute écriture : la caisse n'a pas bougé.
    await db.refresh(caisse)
    assert caisse.solde_usd == Decimal("500")

    # Depuis l'espace de la caisse, la même sortie passe.
    await _creer(db, org, user, **commun, espace_canal="CAISSE", espace_caisse_id=caisse.id)
    await db.refresh(caisse)
    assert caisse.solde_usd == Decimal("380")


@pytest.mark.asyncio
async def test_sortie_depuis_l_espace_d_une_autre_caisse_refusee(db_session, numeros):
    db = db_session
    org = await _org(db)
    poste = await _depense_poste(db, org)
    service = await _service(db, org)
    principale = await _caisse(db, org, usd=Decimal("500"))
    guichet = await _seconde_caisse(db, org, usd=Decimal("500"))
    await db.commit()
    user = await _admin(db, org)
    requisition = await _requisition_source(db, org, poste=poste, service=service, montant=Decimal("50"))

    # Sans caisse précisée, la sortie irait à la caisse par défaut : pas celle de l'espace.
    with pytest.raises(HTTPException) as exc:
        await _creer(
            db, org, user,
            type_sortie="autre", requisition_id=requisition.id, montant_paye=Decimal("50"),
            mode_paiement="cash", devise="USD", canal="CAISSE", motif="Achat", beneficiaire="Fournisseur",
            service_id=service.id, budget_poste_id=poste.id,
            espace_canal="CAISSE", espace_caisse_id=guichet.id,
        )
    assert "autre caisse" in exc.value.detail
    await db.rollback()
    await db.refresh(principale)
    assert principale.solde_usd == Decimal("500")


@pytest.mark.asyncio
async def test_compte_impose_par_la_requisition_verrouille(db_session, numeros):
    db = db_session
    org = await _org(db)
    poste = await _depense_poste(db, org)
    service = await _service(db, org)
    await _caisse(db, org, usd=Decimal("0"))
    impose = await _banque(db, org, solde=Decimal("1000"))
    autre = await _banque(db, org, solde=Decimal("1000"))
    await db.commit()
    user = await _admin(db, org)
    requisition = await _requisition_source(
        db, org, poste=poste, service=service, montant=Decimal("200"), mode_paiement="virement"
    )
    requisition.compte_bancaire_id = impose.id
    await db.commit()
    commun = dict(
        type_sortie="autre",
        requisition_id=requisition.id,
        montant_paye=Decimal("200"),
        mode_paiement="virement",
        devise="USD",
        canal="BANQUE",
        motif="Fournisseur",
        beneficiaire="Fournisseur",
        service_id=service.id,
        budget_poste_id=poste.id,
    )

    with pytest.raises(HTTPException) as exc:
        await _creer(db, org, user, **commun, compte_bancaire_id=autre.id)
    assert "Compte bancaire différent de celui de la réquisition" in exc.value.detail

    await _creer(db, org, user, **commun, compte_bancaire_id=impose.id, espace_canal="BANQUE", espace_compte_bancaire_id=impose.id)
    await db.refresh(impose)
    await db.refresh(autre)
    assert (impose.solde_actuel, autre.solde_actuel) == (Decimal("800"), Decimal("1000"))


@pytest.mark.asyncio
async def test_apres_changement_de_canal_la_requisition_se_paie_depuis_le_nouvel_espace(db_session, numeros):
    db = db_session
    org = await _org(db)
    poste = await _depense_poste(db, org)
    service = await _service(db, org)
    caisse = await _caisse(db, org, usd=Decimal("500"))
    compte = await _banque(db, org, solde=Decimal("1000"))
    await db.commit()
    user = await _admin(db, org)
    requisition = await _requisition_source(db, org, poste=poste, service=service, montant=Decimal("150"))

    # Réglée en espèces à l'approbation, puis passée par virement sur ce compte.
    await changer_canal_requisition(
        db, requisition=requisition, mode_paiement="virement", compte_bancaire_id=compte.id, tenant_id=org.id
    )
    await db.commit()
    commun = dict(
        type_sortie="autre",
        requisition_id=requisition.id,
        montant_paye=Decimal("150"),
        devise="USD",
        motif="Achat",
        beneficiaire="Fournisseur",
        service_id=service.id,
        budget_poste_id=poste.id,
    )

    # Depuis la caisse : refusée, la réquisition ne s'y paie plus.
    with pytest.raises(HTTPException):
        await _creer(db, org, user, **commun, mode_paiement="cash", canal="CAISSE", espace_canal="CAISSE", espace_caisse_id=caisse.id)

    await _creer(
        db, org, user, **commun, mode_paiement="virement", canal="BANQUE", compte_bancaire_id=compte.id,
        espace_canal="BANQUE", espace_compte_bancaire_id=compte.id,
    )
    await db.refresh(compte)
    await db.refresh(caisse)
    assert (compte.solde_actuel, caisse.solde_usd) == (Decimal("850"), Decimal("500"))

"""Espaces Caisse et Banque : fonds de tiers et recettes à identifier de la caisse ou du compte choisi."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi import BackgroundTasks

from app.api.v1.endpoints.encaissements import create_encaissement
from app.api.v1.endpoints.fonds_tiers import list_fonds_tiers
# Les écritures comptables sont générées dans le flux : leurs modèles doivent être chargés.
from app.modules.comptabilite import models as _compta_models  # noqa: F401
from app.schemas.payment import EncaissementCreate, FondsTiersCreate
from app.services.recettes_a_identifier import creer_recette_a_identifier, lister_recettes_a_identifier
from tests.test_mouvements_hors_budget import _admin, _banque, _caisse, _encaisser_fonds_tiers, _org


async def _numero(**_kwargs):
    return f"REC-ESP-{uuid.uuid4().hex[:8]}"


async def _fonds_en_caisse(db, org, user, caisse, montant, tiers):
    enc = await create_encaissement(
        payload=EncaissementCreate(
            type_client="autre", client_nom=None, client_id=None,
            libelle="Fonds reçus pour compte de tiers", montant=montant, montant_total=montant,
            montant_paye=montant, nature_mouvement="FONDS_DE_TIERS", mode_paiement="cash",
            canal="CAISSE", caisse_id=caisse.id, fonds_tiers=FondsTiersCreate(tiers_nom_libre=tiers),
        ),
        background_tasks=BackgroundTasks(), user=user, tenant_id=org.id, db=db,
    )
    return enc


@pytest.mark.asyncio
async def test_les_fonds_de_tiers_d_un_espace_sont_ceux_de_sa_caisse_ou_de_son_compte(db_session, monkeypatch):
    db = db_session
    monkeypatch.setattr("app.api.v1.endpoints.encaissements._generate_numero_recu", _numero)
    org = await _org(db, "esp-ft")
    user = await _admin(db, org)
    caisse = await _caisse(db, org)
    caisse.is_default = True
    equity = await _banque(db, org)
    rawbank = await _banque(db, org)
    await db.commit()

    await _encaisser_fonds_tiers(db, org, user, equity, Decimal("100"), FondsTiersCreate(tiers_nom_libre="CP Équateur"))
    await _encaisser_fonds_tiers(db, org, user, rawbank, Decimal("200"), FondsTiersCreate(tiers_nom_libre="CP Kasaï"))
    await _fonds_en_caisse(db, org, user, caisse, Decimal("50"), "CP Kongo")

    tous = await list_fonds_tiers(statut=None, caisse_id=None, compte_bancaire_id=None, tenant_id=org.id, db=db)
    assert len(tous) == 3
    sur_equity = await list_fonds_tiers(statut=None, caisse_id=None, compte_bancaire_id=equity.id, tenant_id=org.id, db=db)
    assert [o.tiers_display_name for o in sur_equity] == ["CP Équateur"]
    en_caisse = await list_fonds_tiers(statut=None, caisse_id=caisse.id, compte_bancaire_id=None, tenant_id=org.id, db=db)
    assert [o.tiers_display_name for o in en_caisse] == ["CP Kongo"]
    # Vue d'ensemble d'un espace : tous les comptes, ou toutes les caisses, jamais l'autre canal.
    tous_comptes = await list_fonds_tiers(
        statut=None, caisse_id=None, compte_bancaire_id=None, canal="BANQUE", tenant_id=org.id, db=db,
    )
    assert sorted(o.tiers_display_name for o in tous_comptes) == ["CP Kasaï", "CP Équateur"]
    toutes_caisses = await list_fonds_tiers(
        statut=None, caisse_id=None, compte_bancaire_id=None, canal="CAISSE", tenant_id=org.id, db=db,
    )
    assert [o.tiers_display_name for o in toutes_caisses] == ["CP Kongo"]


@pytest.mark.asyncio
async def test_les_recettes_a_identifier_de_l_espace_banque_sont_celles_de_son_compte(db_session):
    db = db_session
    org = await _org(db, "esp-rai")
    user = await _admin(db, org)
    equity = await _banque(db, org)
    rawbank = await _banque(db, org)
    await db.commit()
    for compte, libelle in ((equity, "VIR EQUITY 1"), (rawbank, "VIR RAWBANK 1")):
        await creer_recette_a_identifier(
            db, organisation_id=org.id, compte_bancaire_id=compte.id, montant=Decimal("75"),
            date_valeur=datetime.now(timezone.utc), libelle=libelle, reference=None,
            mode_paiement="virement", user_id=user.id, ip_address=None,
        )
    await db.commit()

    toutes = await lister_recettes_a_identifier(db, organisation_id=org.id)
    assert len(toutes["items"]) == 2
    du_compte = await lister_recettes_a_identifier(db, organisation_id=org.id, compte_bancaire_id=equity.id)
    assert len(du_compte["items"]) == 1
    # Les totaux suivent le filtre : l'espace ne compte que son compte.
    assert [(t["devise"], Decimal(t["total"])) for t in du_compte["totaux"]] == [("USD", Decimal("75"))]

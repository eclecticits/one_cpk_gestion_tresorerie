"""Annuler le reste dû d'une note après réclamation, et annuler un seul versement."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import select

from app.models.encaissement import Encaissement, EncaissementArticle
from app.schemas.payment import EncaissementArticleCreate, EncaissementCreate
from app.services.notes_debit_remise import annuler_reste_du

from tests.test_encaissement_repartition import _contexte


async def _note(db, monkeypatch):
    from app.api.v1.endpoints.encaissements import create_encaissement

    async def faux_recu(**_kwargs):
        return f"REC-{uuid.uuid4().hex[:8]}"

    monkeypatch.setattr("app.api.v1.endpoints.encaissements._generate_numero_recu", faux_recu)
    org, user, service, (cotisations, frais) = await _contexte(db)
    enc = await create_encaissement(
        payload=EncaissementCreate(
            type_client="personne_physique", client_sexe="M", client_nom="Cabinet ABC",
            libelle="Cotisation et pénalité", montant=Decimal("400"), montant_total=Decimal("400"),
            montant_paye=Decimal("0"), mode_paiement="cash", canal="CAISSE", service_id=service.id,
            budget_poste_id=cotisations.id,
            articles=[
                EncaissementArticleCreate(libelle="Cotisation annuelle", quantite=1, prix_unitaire=Decimal("300"),
                                          montant=Decimal("300"), budget_poste_id=cotisations.id),
                EncaissementArticleCreate(libelle="Pénalité de retard", quantite=1, prix_unitaire=Decimal("100"),
                                          montant=Decimal("100"), budget_poste_id=frais.id),
            ],
        ),
        background_tasks=BackgroundTasks(), user=user, tenant_id=org.id, db=db,
    )
    await db.commit()
    return org, user, uuid.UUID(str(enc["id"]))


async def _articles(db, enc_id):
    return [
        (a.libelle, Decimal(a.montant))
        for a in (await db.execute(
            select(EncaissementArticle).where(EncaissementArticle.encaissement_id == enc_id)
            .order_by(EncaissementArticle.sort_order)
        )).scalars().all()
    ]


@pytest.mark.asyncio
async def test_le_reste_annule_porte_sur_les_dernieres_lignes(db_session, monkeypatch):
    from app.services.encaissement_payments import cancel_encaissement_payment, record_encaissement_payment

    db = db_session
    org, user, enc_id = await _note(db, monkeypatch)
    versement = await record_encaissement_payment(
        db, organisation_id=org.id, encaissement_id=enc_id, montant=Decimal("300"),
        mode_paiement="cash", reference=None, notes=None, user_id=user.id,
    )
    await db.commit()

    # Pas d'annulation avant que quelque chose ne reste ; motif obligatoire.
    with pytest.raises(HTTPException):
        await annuler_reste_du(db, organisation_id=org.id, encaissement_id=enc_id, motif="", user_id=user.id)

    await annuler_reste_du(db, organisation_id=org.id, encaissement_id=enc_id,
                           motif="Pénalité contestée, accordée", user_id=user.id)
    await db.commit()
    note = await db.get(Encaissement, enc_id)
    await db.refresh(note)
    assert (Decimal(note.montant_total), Decimal(note.montant_paye), note.statut_paiement) == (
        Decimal("300"), Decimal("300"), "complet",
    )
    assert Decimal(note.reste_annule_montant) == Decimal("100")
    assert note.reste_annule_motif == "Pénalité contestée, accordée"
    # La Situation impute la dette la plus ancienne d'abord : le reste était sur la pénalité.
    assert await _articles(db, enc_id) == [("Cotisation annuelle", Decimal("300")), ("Pénalité de retard", Decimal("0"))]

    with pytest.raises(HTTPException) as exc:
        await annuler_reste_du(db, organisation_id=org.id, encaissement_id=enc_id, motif="Encore", user_id=user.id)
    assert "Il ne reste rien" in exc.value.detail

    # Le versement mal saisi s'annule seul : la note redevient due de ce montant.
    await cancel_encaissement_payment(
        db, organisation_id=org.id, payment_id=versement.id, motif_annulation="Mauvaise saisie", user_id=user.id,
    )
    await db.commit()
    await db.refresh(note)
    assert (Decimal(note.montant_total), Decimal(note.montant_paye), note.statut_paiement) == (
        Decimal("300"), Decimal("0"), "non_paye",
    )


@pytest.mark.asyncio
async def test_sans_versement_on_annule_l_operation_pas_le_reste(db_session, monkeypatch):
    db = db_session
    org, user, enc_id = await _note(db, monkeypatch)
    with pytest.raises(HTTPException) as exc:
        await annuler_reste_du(db, organisation_id=org.id, encaissement_id=enc_id, motif="Réclamation", user_id=user.id)
    assert "annulez l'opération entière" in exc.value.detail

"""POST /requisitions/{id}/reject refuse une pièce payée, en décaissement ou déjà rejetée.

L'écran Validation masquait déjà le bouton dans ces cas ; le serveur, lui,
acceptait tout, et rejeter une réquisition payée libérait son engagement
budgétaire alors que l'argent était sorti.
"""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.requisition import Requisition
from app.models.service import Service


async def _requisition(async_engine, user, *, statut: str, type_requisition: str = "classique") -> uuid.UUID:
    async with AsyncSession(async_engine) as db:
        service = Service(
            organisation_id=user.organisation_id, code=f"S{uuid.uuid4().hex[:4]}", libelle=f"Service {uuid.uuid4().hex[:6]}", is_active=True
        )
        db.add(service)
        await db.flush()
        req = Requisition(
            organisation_id=user.organisation_id,
            service_id=service.id,
            numero_requisition=f"REQ-{uuid.uuid4().hex[:8]}",
            reference_numero=f"REF-{uuid.uuid4().hex[:8]}",
            objet="Rejet",
            mode_paiement="cash",
            type_requisition=type_requisition,
            status=statut,
            examen_status="VALIDE",
            montant_total=10,
            devise="USD",
            created_by=user.id,
        )
        db.add(req)
        await db.flush()
        rid = req.id
        await db.commit()
        return rid


def _entetes(token, user):
    return {"Authorization": f"Bearer {token}", "X-Tenant-ID": str(user.organisation_id)}


@pytest.mark.parametrize("statut", ["PAYEE", "EN_DECAISSEMENT", "REJETEE"])
async def test_rejet_refuse_hors_decision(app_client, admin_access_token, test_admin_user, async_engine, statut):
    rid = await _requisition(async_engine, test_admin_user, statut=statut)
    r = await app_client.post(
        f"/api/v1/requisitions/{rid}/reject",
        json={"motif_rejet": "Trop tard"},
        headers=_entetes(admin_access_token, test_admin_user),
    )
    assert r.status_code == 400, r.text
    async with AsyncSession(async_engine) as db:
        assert (await db.get(Requisition, rid)).status == statut


@pytest.mark.parametrize(
    "statut,type_requisition",
    [("EN_ATTENTE", "classique"), ("AUTORISEE", "remboursement_transport"), ("APPROUVEE", "classique")],
)
async def test_rejet_accepte_en_cours_de_decision(
    app_client, admin_access_token, test_admin_user, async_engine, statut, type_requisition
):
    rid = await _requisition(async_engine, test_admin_user, statut=statut, type_requisition=type_requisition)
    r = await app_client.post(
        f"/api/v1/requisitions/{rid}/reject",
        json={"motif_rejet": "Pièces manquantes"},
        headers=_entetes(admin_access_token, test_admin_user),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "REJETEE"


async def test_la_liste_des_rejets_suit_la_date_du_rejet(app_client, admin_access_token, test_admin_user, async_engine):
    """Créée il y a deux mois, rejetée aujourd'hui : elle figure dans les rejets d'aujourd'hui."""
    from datetime import datetime, timedelta, timezone

    maintenant = datetime.now(timezone.utc)
    ancien = maintenant - timedelta(days=60)
    bureau = await _requisition(async_engine, test_admin_user, statut="REJETEE")
    examen = await _requisition(async_engine, test_admin_user, statut="BROUILLON")
    vieux_rejet = await _requisition(async_engine, test_admin_user, statut="REJETEE")
    en_cours = await _requisition(async_engine, test_admin_user, statut="EN_ATTENTE")
    async with AsyncSession(async_engine) as db:
        for rid, champs in {
            bureau: {"created_at": ancien, "examen_status": "EXAMINE", "validee_le": maintenant, "motif_rejet": "Hors budget"},
            examen: {"created_at": ancien, "examen_status": "REJETE", "examen_le": maintenant, "examen_commentaire": "Facture absente"},
            vieux_rejet: {"created_at": ancien, "examen_status": "EXAMINE", "validee_le": ancien},
            en_cours: {"examen_status": "EXAMINE"},
        }.items():
            req = await db.get(Requisition, rid)
            for cle, valeur in champs.items():
                setattr(req, cle, valeur)
        await db.commit()

    async def ids(**params):
        r = await app_client.get(
            "/api/v1/requisitions", params={"limit": 500, **params}, headers=_entetes(admin_access_token, test_admin_user),
        )
        assert r.status_code == 200, r.text
        return {ligne["id"]: ligne for ligne in r.json()}

    hier = (maintenant - timedelta(days=1)).date().isoformat()
    demain = (maintenant + timedelta(days=1)).date().isoformat()
    vues = await ids(rejetees="true", date_debut=hier, date_fin=demain)
    assert {str(bureau), str(examen)} <= vues.keys()
    assert not {str(vieux_rejet), str(en_cours)} & vues.keys()
    assert vues[str(bureau)]["motif_rejet"] == "Hors budget"
    assert vues[str(examen)]["examen_commentaire"] == "Facture absente"
    # Sans période, tous les rejets ; sans le filtre, la période reste celle de la création.
    assert str(vieux_rejet) in await ids(rejetees="true")
    assert str(bureau) not in await ids(date_debut=hier, date_fin=demain)

"""Examen : l'examinateur est prévenu, puis relancé une fois.

Une pièce soumise à l'examen part chez les destinataires choisis dans les
Paramètres. Sans validation ni
rejet 24 heures ouvrées plus tard — le week-end ne compte pas —, une relance
unique part, avec la « Copie de la relance » en copie. Dix pièces en retard
font un seul message, pas dix.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.models.organisation import Organisation
from app.models.requisition import Requisition
from app.models.service import Service
from app.models.system_settings import SystemSettings
from app.models.user import User
from app.services import examen_notifications as en
from app.services.email_config import SMTPConfig
from app.services.notifications import events

KIN = ZoneInfo("Africa/Kinshasa")


def _kin(annee, mois, jour, heure=0, minute=0):
    return datetime(annee, mois, jour, heure, minute, tzinfo=KIN)


# ── Délai ouvré ──────────────────────────────────────────────────────────────


def test_un_jour_de_semaine_compte_24_heures():
    # Lundi 7 décembre 2026, 9 h → mardi 9 h.
    assert en.echeance_ouvree(_kin(2026, 12, 7, 9), fuseau=KIN) == _kin(2026, 12, 8, 9)


def test_le_vendredi_soir_se_relance_le_lundi_soir():
    # Vendredi 11 décembre, 17 h : le week-end ne compte pas.
    assert en.echeance_ouvree(_kin(2026, 12, 11, 17), fuseau=KIN) == _kin(2026, 12, 14, 17)


def test_une_soumission_du_samedi_commence_le_lundi():
    assert en.echeance_ouvree(_kin(2026, 12, 12, 10), fuseau=KIN) == _kin(2026, 12, 15, 0)


# ── Parcours en base ─────────────────────────────────────────────────────────


@pytest.fixture
def envois(monkeypatch):
    """Ni SMTP, ni WhatsApp réels : on capture ce qui partirait."""
    capture: dict[str, list] = {"emails": [], "whatsapp": []}

    monkeypatch.setattr(
        en, "resolve_smtp_config",
        lambda ns: SMTPConfig(host="smtp.test", port=465, user="app@test", password="x", sender="app@test"),
    )

    async def faux_thread(fn, /, **kwargs):
        capture["emails"].append(kwargs)
        return True

    monkeypatch.setattr(en, "send_in_thread", faux_thread)

    async def faux_whatsapp(db, background_tasks, **kwargs):
        capture["whatsapp"].append(kwargs)
        return len(kwargs["recipients"])

    monkeypatch.setattr(en, "notify_whatsapp", faux_whatsapp)
    return capture


async def _contexte(db, *, avec_destinataires=True, whatsapp=True):
    org = Organisation(nom="Examen", slug=f"ex-{uuid.uuid4().hex[:8]}", is_active=True)
    db.add(org)
    await db.flush()
    service = Service(organisation_id=org.id, code=f"S{uuid.uuid4().hex[:4]}", libelle="Secrétariat", is_active=True)
    db.add(service)
    await db.flush()
    db.add(
        SystemSettings(
            organisation_id=org.id,
            email_validation_1="rapporteur@ex.org",
            examen_destinataire_emails="se@ex.org" if avec_destinataires else "",
            examen_destinataire_whatsapp="243810000009" if avec_destinataires else "",
            examen_relance_copie_emails="president@ex.org, rapporteur@ex.org",
            examen_relance_copie_whatsapp="+243 820 000 001",
            whatsapp_enabled=whatsapp,
            whatsapp_notify_examens=whatsapp,
        )
    )
    demandeur = User(id=uuid.uuid4(), email=f"d{uuid.uuid4().hex[:6]}@ex.org", prenom="Awa", nom="Mbuyi",
                     role="agent", organisation_id=org.id)
    db.add(demandeur)
    await db.commit()
    return org, service, demandeur


async def _requisition(db, org, service, demandeur, *, soumise_le, statut_examen="EN_EXAMEN", type_req="classique"):
    req = Requisition(
        organisation_id=org.id, service_id=service.id,
        numero_requisition=f"REQ-{uuid.uuid4().hex[:6]}", reference_numero=f"R-{uuid.uuid4().hex[:6]}",
        objet="Fournitures de bureau", mode_paiement="cash", type_requisition=type_req,
        status="EN_ATTENTE", examen_status=statut_examen, montant_total=Decimal("150"), devise="USD",
        created_by=demandeur.id, examen_soumis_le=soumise_le,
    )
    db.add(req)
    await db.commit()
    return req


@pytest.mark.asyncio
async def test_les_destinataires_sont_ceux_des_parametres(db_session):
    org, _, _ = await _contexte(db_session)
    ns = await db_session.scalar(select(SystemSettings).where(SystemSettings.organisation_id == org.id))

    dest = en.destinataires_examen(ns)

    assert dest.emails == ["se@ex.org"]
    assert dest.telephones == ["243810000009"]


@pytest.mark.asyncio
async def test_sans_destinataire_l_email_rapporteur_sert_de_repli(db_session):
    org, _, _ = await _contexte(db_session, avec_destinataires=False)
    ns = await db_session.scalar(select(SystemSettings).where(SystemSettings.organisation_id == org.id))

    dest = en.destinataires_examen(ns)

    assert dest.emails == ["rapporteur@ex.org"]
    assert dest.telephones == []


@pytest.mark.asyncio
async def test_la_soumission_previent_le_se_par_email_et_whatsapp(db_session, envois):
    org, service, demandeur = await _contexte(db_session)
    req = await _requisition(db_session, org, service, demandeur, soumise_le=datetime.now(timezone.utc),
                             statut_examen="EN_EXAMEN")

    await en.notifier_soumission(
        db_session, None, organisation_id=org.id,
        pieces=[await en.piece_depuis_requisition(db_session, req)],
        entity_type=en.ENTITY_REQUISITION, entity_id=str(req.id), acteur=demandeur,
        motif_rejet_precedent="Facture manquante",
    )

    assert len(envois["emails"]) == 1
    mail = envois["emails"][0]
    assert mail["recipient"] == "se@ex.org"
    assert mail["cc_emails"] is None  # pas de copie à la soumission
    assert req.numero_requisition in mail["subject"]
    assert any("Facture manquante" in l for l in mail["body_lines"])
    assert any("Awa Mbuyi" in l for l in mail["body_lines"])

    assert len(envois["whatsapp"]) == 1
    wa = envois["whatsapp"][0]
    assert wa["event_type"] == events.EXAMEN_SOUMISSION
    assert [r.phone for r in wa["recipients"]] == ["243810000009"]
    assert wa["variables"]["nature"] == "Réquisition"


@pytest.mark.asyncio
async def test_whatsapp_ferme_seul_l_email_part(db_session, envois):
    org, service, demandeur = await _contexte(db_session, whatsapp=False)
    req = await _requisition(db_session, org, service, demandeur, soumise_le=datetime.now(timezone.utc))

    await en.notifier_soumission(
        db_session, None, organisation_id=org.id,
        pieces=[await en.piece_depuis_requisition(db_session, req)],
        entity_type=en.ENTITY_REQUISITION, entity_id=str(req.id), acteur=demandeur,
    )

    assert len(envois["emails"]) == 1
    assert envois["whatsapp"] == []


@pytest.mark.asyncio
async def test_le_destinataire_qui_soumet_lui_meme_n_est_pas_prevenu(db_session, envois):
    org, service, demandeur = await _contexte(db_session)
    req = await _requisition(db_session, org, service, demandeur, soumise_le=datetime.now(timezone.utc))
    lui = User(id=uuid.uuid4(), email="se@ex.org", telephone="+243 810 000 009", role="agent", organisation_id=org.id)
    db_session.add(lui)
    await db_session.commit()

    await en.notifier_soumission(
        db_session, None, organisation_id=org.id,
        pieces=[await en.piece_depuis_requisition(db_session, req)],
        entity_type=en.ENTITY_REQUISITION, entity_id=str(req.id), acteur=lui,
    )

    assert envois["emails"] == [] and envois["whatsapp"] == []


@pytest.mark.asyncio
async def test_une_seule_relance_un_seul_message_pour_toutes_les_pieces(db_session, envois):
    org, service, demandeur = await _contexte(db_session)
    # Mardi 8 décembre 2026, 10 h à Kinshasa.
    maintenant = _kin(2026, 12, 8, 10).astimezone(timezone.utc)
    en_retard_1 = await _requisition(db_session, org, service, demandeur, soumise_le=_kin(2026, 12, 4, 9))
    en_retard_2 = await _requisition(db_session, org, service, demandeur, soumise_le=_kin(2026, 12, 7, 8),
                                     type_req="remboursement_transport")
    # Vendredi 17 h : le week-end ne compte pas, relance lundi 17 h → déjà dû.
    vendredi_soir = await _requisition(db_session, org, service, demandeur, soumise_le=_kin(2026, 12, 4, 17))
    # Soumise lundi 15 h : pas encore 24 h ouvrées.
    trop_recente = await _requisition(db_session, org, service, demandeur, soumise_le=_kin(2026, 12, 7, 15))
    # Déjà examinée : jamais relancée.
    examinee = await _requisition(db_session, org, service, demandeur, soumise_le=_kin(2026, 12, 1, 9),
                                  statut_examen="EXAMINE")

    relancees = await en.relancer_examens(db_session, org.id, now=maintenant)

    assert relancees == 3
    assert len(envois["emails"]) == 1
    mail = envois["emails"][0]
    assert mail["recipient"] == "se@ex.org"
    # La copie désignée dans les Paramètres, sans doublon de l'examinateur.
    assert mail["cc_emails"] == "president@ex.org, rapporteur@ex.org"
    texte = "\n".join(mail["body_lines"])
    for req in (en_retard_1, vendredi_soir):
        assert req.numero_requisition in texte
    assert "Remboursement de transport" in texte
    assert trop_recente.numero_requisition not in texte
    assert examinee.numero_requisition not in texte

    assert len(envois["whatsapp"]) == 1
    wa = envois["whatsapp"][0]
    assert wa["event_type"] == events.EXAMEN_RELANCE
    assert [r.phone for r in wa["recipients"]] == ["243810000009", "243820000001"]

    # Une seule relance : le passage suivant ne renvoie rien.
    envois["emails"].clear()
    envois["whatsapp"].clear()
    assert await en.relancer_examens(db_session, org.id, now=maintenant + timedelta(days=3)) == 1
    texte = "\n".join(envois["emails"][0]["body_lines"])
    assert trop_recente.numero_requisition in texte
    assert en_retard_1.numero_requisition not in texte

    relance = await db_session.scalar(select(Requisition.examen_relance_le).where(Requisition.id == en_retard_2.id))
    assert relance is not None


@pytest.mark.asyncio
async def test_l_utilisateur_de_session_sans_telephone_ne_bloque_pas_l_envoi(db_session, envois):
    """En production, l'acteur est l'`AuthUser` de la session : ni téléphone, ni nom."""
    from types import SimpleNamespace

    org, service, demandeur = await _contexte(db_session)
    req = await _requisition(db_session, org, service, demandeur, soumise_le=datetime.now(timezone.utc))
    session = SimpleNamespace(id=uuid.uuid4(), email="agent@ex.org", organisation_id=org.id)

    await en.notifier_soumission(
        db_session, None, organisation_id=org.id,
        pieces=[await en.piece_depuis_requisition(db_session, req)],
        entity_type=en.ENTITY_REQUISITION, entity_id=str(req.id), acteur=session,
    )

    assert [m["recipient"] for m in envois["emails"]] == ["se@ex.org"]
    assert len(envois["whatsapp"]) == 1

"""Exports Excel d'un espace de trésorerie : la poche de l'espace, rien d'autre.

Défauts corrigés :

- l'export des encaissements d'un compte reprenait les versements arrivés
  sur les autres comptes (transferts internes filtrés par canal seulement) ;
- l'export des sorties de l'espace Banque, ou d'une autre caisse, reprenait
  les retours en caisse de toute l'organisation.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.api.v1.endpoints.exports import (
    construire_classeur_encaissements,
    construire_classeur_sorties_fonds,
)
from app.api.v1.endpoints.retours_caisse import create_retour_caisse
from app.models.banque import Banque
from app.models.caisse_centrale import CaisseCentrale
from app.models.compte_bancaire import CompteBancaire
from app.models.organisation import Organisation
from app.models.sortie_fonds import SortieFonds
from app.models.user import User
from app.schemas.retour_caisse import RetourCaisseCreate
from tests.test_retours_caisse import _setup_sortie


def _cellules(classeur) -> set[str]:
    ws = classeur.worksheets[0]
    return {str(c) for row in ws.iter_rows(values_only=True) for c in row if c is not None}


@pytest.mark.asyncio
async def test_export_encaissements_d_un_compte_sans_les_versements_des_autres(db_session):
    db = db_session
    org = Organisation(nom="Export espace", slug=f"exp-esp-{uuid.uuid4().hex[:8]}", is_active=True)
    db.add(org)
    await db.flush()
    user = User(id=uuid.uuid4(), email=f"exp-{uuid.uuid4().hex[:6]}@example.com", role="admin", organisation_id=org.id)
    banque = Banque(organisation_id=org.id, nom="Equity BCDC", code="EQ", is_active=True)
    db.add_all([user, banque, CaisseCentrale(organisation_id=org.id, solde_usd=Decimal("1000"), est_ouverte=True)])
    await db.flush()
    comptes = []
    for numero in ("EQ-A", "EQ-B"):
        compte = CompteBancaire(
            organisation_id=org.id, banque_id=banque.id, intitule=f"Compte {numero}", numero_compte=numero,
            devise="USD", solde_initial=Decimal("0"), solde_actuel=Decimal("0"), is_active=True, account_type="BANK",
        )
        db.add(compte)
        comptes.append(compte)
    await db.flush()
    a, b = comptes
    db.add(SortieFonds(
        organisation_id=org.id, type_sortie="versement_banque", montant_paye=Decimal("300"), mode_paiement="cash",
        devise="USD", canal="CAISSE", compte_bancaire_id=a.id, motif="Dépôt", beneficiaire="Equity BCDC",
        statut="VALIDE", date_paiement=datetime(2026, 8, 28, 15, 0, tzinfo=timezone.utc), created_by=user.id,
        reference_numero="PAY-VERS-A",
    ))
    await db.commit()

    async def exporter(compte_id):
        classeur, _ = await construire_classeur_encaissements(
            db, org.id, date_debut="2026-01-01", date_fin="2026-12-31", canal="BANQUE", compte_bancaire_id=compte_id,
        )
        return _cellules(classeur)

    assert "PAY-VERS-A" in await exporter(a.id)
    # L'en-tête dit de quel compte vient l'export.
    assert any("Compte : Equity BCDC — Compte EQ-A" in c for c in await exporter(a.id))
    assert any("Tous les comptes" in c for c in await exporter(None))
    assert "PAY-VERS-A" not in await exporter(b.id)
    # Tous les comptes : le versement y est.
    assert "PAY-VERS-A" in await exporter(None)


@pytest.mark.asyncio
async def test_export_sorties_de_la_banque_sans_les_retours_en_caisse(db_session):
    db = db_session
    org, user, _poste, caisse, sortie = await _setup_sortie(db)
    retour = await create_retour_caisse(
        payload=RetourCaisseCreate(sortie_fonds_id=sortie.id, montant=Decimal("30")),
        request=None, user=user, tenant_id=org.id, db=db,
    )
    numero = retour.reference_numero
    assert numero

    async def exporter(**filtres):
        classeur, _ = await construire_classeur_sorties_fonds(
            db, org.id, date_debut="2020-01-01", date_fin="2100-12-31", **filtres,
        )
        return " ".join(_cellules(classeur))

    assert numero in await exporter(canal="CAISSE", caisse_id=caisse.id)
    assert "Caisse :" in await exporter(canal="CAISSE", caisse_id=caisse.id)
    assert numero not in await exporter(canal="BANQUE")
    autre = CaisseCentrale(organisation_id=org.id, nom="Guichet", is_default=False, est_ouverte=True, solde_usd=0, solde_cdf=0)
    db.add(autre)
    await db.commit()
    assert numero not in await exporter(canal="CAISSE", caisse_id=autre.id)
    # Sans espace, tout l'historique, retours compris.
    assert numero in await exporter()


async def _bytes(response) -> bytes:
    corps = b""
    async for morceau in response.body_iterator:
        corps += morceau if isinstance(morceau, bytes) else morceau.encode()
    return corps


@pytest.mark.asyncio
async def test_export_des_clotures_d_une_caisse(db_session):
    """« Exporter l'historique » depuis l'espace d'une caisse : ses clôtures seulement."""
    from io import BytesIO

    from openpyxl import load_workbook

    from app.api.v1.endpoints.clotures import export_clotures_xlsx
    from app.models.cloture_caisse import ClotureCaisse

    db = db_session
    org = Organisation(nom="Export clôtures", slug=f"exp-clo-{uuid.uuid4().hex[:8]}", is_active=True)
    db.add(org)
    await db.flush()
    principale = CaisseCentrale(organisation_id=org.id, nom="Principale", is_default=True, est_ouverte=True)
    guichet = CaisseCentrale(organisation_id=org.id, nom="Guichet", is_default=False, est_ouverte=True)
    db.add_all([principale, guichet])
    await db.flush()
    for caisse, ref in ((principale, "CLO-PRINC"), (guichet, "CLO-GUICH")):
        db.add(ClotureCaisse(
            organisation_id=org.id, caisse_id=caisse.id, reference_numero=ref,
            date_cloture=datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc),
        ))
    await db.commit()

    async def exporter(caisse_id):
        rep = await export_clotures_xlsx(limit=5000, offset=0, caisse_id=caisse_id, db=db, tenant_id=org.id)
        ws = load_workbook(BytesIO(await _bytes(rep))).worksheets[0]
        return {str(c) for row in ws.iter_rows(values_only=True) for c in row if c is not None}

    cellules = await exporter(guichet.id)
    assert "CLO-GUICH" in cellules and "CLO-PRINC" not in cellules
    assert "Caisse : Guichet" in cellules
    tout = await exporter(None)
    assert {"CLO-GUICH", "CLO-PRINC"} <= tout and "Toutes les caisses" in tout


@pytest.mark.asyncio
async def test_le_pv_de_cloture_nomme_sa_caisse(db_session):
    from app.api.v1.endpoints.clotures import construire_pv_cloture
    from app.models.cloture_caisse import ClotureCaisse

    db = db_session
    org = Organisation(nom="PV caisse", slug=f"pv-{uuid.uuid4().hex[:8]}", is_active=True)
    db.add(org)
    await db.flush()
    guichet = CaisseCentrale(organisation_id=org.id, nom="Guichet", is_default=True, est_ouverte=True)
    db.add(guichet)
    await db.flush()
    cloture = ClotureCaisse(
        organisation_id=org.id, caisse_id=guichet.id, reference_numero="CLO-PV-1",
        date_debut=datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc),
        date_cloture=datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc),
    )
    db.add(cloture)
    await db.commit()

    donnees = await construire_pv_cloture(db, cloture)
    assert donnees.caisse_nom == "Guichet"


@pytest.mark.asyncio
async def test_ecarts_en_attente_d_une_caisse(db_session):
    """L'écran Clôture d'une caisse ne liste que ses écarts non régularisés."""
    from app.api.v1.endpoints.clotures import list_ecarts_caisse
    from app.models.cloture_caisse import ClotureCaisse

    db = db_session
    org = Organisation(nom="Écarts", slug=f"ecarts-{uuid.uuid4().hex[:8]}", is_active=True)
    db.add(org)
    await db.flush()
    principale = CaisseCentrale(organisation_id=org.id, nom="Principale", is_default=True, est_ouverte=True)
    guichet = CaisseCentrale(organisation_id=org.id, nom="Guichet", is_default=False, est_ouverte=True)
    db.add_all([principale, guichet])
    await db.flush()
    for caisse, ref in ((principale, "CLO-EC-P"), (guichet, "CLO-EC-G")):
        db.add(ClotureCaisse(
            organisation_id=org.id, caisse_id=caisse.id, reference_numero=ref, ecart_usd=Decimal("-5"),
            date_cloture=datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc),
        ))
    await db.commit()

    async def references(caisse_id):
        lignes = await list_ecarts_caisse(
            non_regularises_seulement=True, limit=100, caisse_id=caisse_id, tenant_id=org.id, db=db,
        )
        return {l["reference_numero"] for l in lignes}

    assert await references(guichet.id) == {"CLO-EC-G"}
    assert await references(None) == {"CLO-EC-P", "CLO-EC-G"}

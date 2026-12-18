"""Liste des opérations à comptabiliser à la main.

La route filtrait les sorties sur une colonne `is_deleted` qui n'existe pas :
chaque appel finissait en erreur 500. Une sortie ne se supprime pas, elle
s'annule ; annulée, elle n'a plus rien à comptabiliser.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.models.encaissement import Encaissement
from app.models.organisation import Organisation
from app.models.sortie_fonds import SortieFonds
from app.models.user import User
from app.modules.comptabilite.routers.ecritures import list_operations_a_comptabiliser

A_COMPTABILISER = "A_COMPTABILISER_MANUELLEMENT"
MOMENT = datetime(2026, 6, 15, 10, tzinfo=timezone.utc)


def _sortie(org, user, *, statut: str, motif: str, comptabilisation: str = A_COMPTABILISER) -> SortieFonds:
    return SortieFonds(
        organisation_id=org.id, type_sortie="autre", montant_paye=Decimal("60"),
        mode_paiement="cash", devise="USD", canal="CAISSE",
        motif=motif, beneficiaire="Fournisseur", statut=statut,
        statut_comptabilisation=comptabilisation,
        date_paiement=MOMENT, created_by=user.id,
        reference_numero=f"PAY-{uuid.uuid4().hex[:8]}",
    )


@pytest.mark.asyncio
async def test_liste_les_operations_a_comptabiliser_sans_les_sorties_annulees(db_session):
    db = db_session
    org = Organisation(nom="Compta manuelle", slug=f"cm-{uuid.uuid4().hex[:8]}", is_active=True)
    db.add(org)
    await db.flush()
    user = User(
        id=uuid.uuid4(), email=f"c{uuid.uuid4().hex[:6]}@ex.com", role="comptable",
        prenom="Ada", nom="Byron", organisation_id=org.id,
    )
    db.add(user)
    await db.flush()
    db.add_all([
        _sortie(org, user, statut="VALIDE", motif="Sortie valide"),
        _sortie(org, user, statut="ANNULEE", motif="Sortie annulée"),
        _sortie(org, user, statut="VALIDE", motif="Sortie déjà comptabilisée", comptabilisation="COMPTABILISEE"),
        Encaissement(
            numero_recu=f"ND-{uuid.uuid4().hex[:8]}", organisation_id=org.id,
            type_client="personne_physique", client_nom="Client", libelle="Encaissement manuel",
            montant=Decimal("100"), montant_total=Decimal("100"), montant_paye=Decimal("100"),
            montant_percu=Decimal("100"), devise_perception="USD", taux_change_applique=Decimal("1"),
            canal="CAISSE", statut_paiement="complet", mode_paiement="cash",
            date_encaissement=MOMENT, created_by=user.id,
            statut_comptabilisation=A_COMPTABILISER,
        ),
    ])
    await db.flush()

    resultat = await list_operations_a_comptabiliser(limit=50, offset=0, tenant_id=org.id, db=db)

    assert resultat.total == 2
    assert sorted((item.type_operation, item.libelle) for item in resultat.items) == [
        ("encaissement", "Encaissement manuel"),
        ("sortie_fonds", "Sortie valide"),
    ]

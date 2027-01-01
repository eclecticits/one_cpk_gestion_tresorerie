"""Une cotisation 2026 encaissée en 2027 reste de l'exercice 2026.

Sans exercice, la note prend l'année de sa date : le Tableau la comptait en 2027
et laissait le membre non en règle pour 2026.
"""
from decimal import Decimal

import pytest
from fastapi import BackgroundTasks

from app.models.expert_comptable import ExpertComptable
from app.schemas.payment import EncaissementCreate
from app.services.notes_debit_import import cle_numero_ordre
from app.services.notes_debit_situation import cotisations_par_numero
from test_report_creances import _cloturer, _contexte, _numero_recu  # noqa: F401
from test_notes_debit_import import _suffixe


@pytest.mark.parametrize(("poste", "cloture", "libelle"), [
    ("cot26", False, "Cotisation annuelle"),
    ("cot27", True, "Cotisation annuelle"),
    # Payée en 2027 comme arriéré : elle met quand même le membre en règle pour 2026.
    ("arr_cot27", True, "Cotisation annuelle"),
    ("arr_cot27", True, "Arriérés de cotisation 2026"),
])
async def test_l_exercice_saisi_a_la_caisse_fait_foi(db_session, poste, cloture, libelle):
    from app.api.v1.endpoints.encaissements import create_encaissement

    db = db_session
    org, user, service, _e26, _e27, postes = await _contexte(db)
    expert = ExpertComptable(
        numero_ordre=f"EC-{_suffixe()}", nom_denomination="KABONGO Jean", type_ec="EC", active=True,
    )
    db.add(expert)
    await db.commit()
    if cloture:
        await _cloturer(db, org, user)

    await create_encaissement(
        payload=EncaissementCreate(
            type_client="expert_comptable", expert_comptable_id=expert.id, libelle=libelle,
            exercice=2026, montant=Decimal("300"), montant_total=Decimal("300"), montant_paye=Decimal("300"),
            mode_paiement="cash", canal="CAISSE", service_id=service.id, budget_poste_id=postes[poste].id,
        ),
        background_tasks=BackgroundTasks(), user=user, tenant_id=org.id, db=db,
    )
    await db.commit()

    situation = (await cotisations_par_numero(db, org.id, 2026))[cle_numero_ordre(expert.numero_ordre)]
    assert situation["etat"] == "payee"


async def test_une_cotisation_2026_sur_le_budget_2027_suit_les_postes_regles_de_2027(db_session):
    """Budget 2026 clôturé : une ligne « Relevé » 2026 n'est reconnue que par les postes de 2027."""
    from app.api.v1.endpoints.encaissements import create_encaissement
    from app.modules.tableau.models import TableauReglagesConseil

    db = db_session
    org, user, service, _e26, _e27, postes = await _contexte(db)
    expert = ExpertComptable(
        numero_ordre=f"EC-{_suffixe()}", nom_denomination="LUBAMBA Paul", type_ec="EC", active=True,
    )
    reglages = TableauReglagesConseil(organisation_id=org.id, reglages={"postes_cotisation": {"2026": ["R.1"]}})
    db.add_all([expert, reglages])
    await db.commit()
    await _cloturer(db, org, user)
    await create_encaissement(
        payload=EncaissementCreate(
            type_client="expert_comptable", expert_comptable_id=expert.id, libelle="Relevé", exercice=2026,
            montant=Decimal("300"), montant_total=Decimal("300"), montant_paye=Decimal("300"),
            mode_paiement="cash", canal="CAISSE", service_id=service.id, budget_poste_id=postes["cot27"].id,
        ),
        background_tasks=BackgroundTasks(), user=user, tenant_id=org.id, db=db,
    )
    await db.commit()

    assert await cotisations_par_numero(db, org.id, 2026) == {}

    reglages.reglages = {"postes_cotisation": {"2026": ["R.1"], "2027": ["R.1"]}}
    await db.commit()
    situation = (await cotisations_par_numero(db, org.id, 2026))[cle_numero_ordre(expert.numero_ordre)]
    assert (situation["etat"], situation["du_n"]) == ("payee", "300.00")


async def test_les_postes_de_cotisation_sont_proposes_pour_chaque_budget(db_session):
    """Proposé : le poste rangé sous une rubrique de cotisation, même si son libellé n'en dit rien."""
    from app.modules.tableau.service import _postes_cotisation_options
    from test_report_creances import _poste

    db = db_session
    org, _user, _service, _e26, e27, _postes = await _contexte(db)
    rubrique = _poste(org.id, e27.id, "I.3", "COTISATION ANNUELLE", None)
    db.add(rubrique)
    await db.flush()
    cabinet = _poste(org.id, e27.id, "I.3.1", "EC-en cabinet", None)
    cabinet.parent_id = rubrique.id
    db.add_all([cabinet, _poste(org.id, e27.id, "I.7.4", "Pénalité de retard de cotisation", None)])
    await db.commit()

    options = await _postes_cotisation_options(db, org.id)
    proposes = {annee: [p["code"] for p in postes if p["propose"]] for annee, postes in options.items()}
    assert proposes == {"2026": ["R.1"], "2027": ["I.3.1", "R.1", "R.9.1"]}
    assert "I.3" not in {p["code"] for p in options["2027"]}

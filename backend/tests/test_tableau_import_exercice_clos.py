"""Importer en N+1 les fichiers de l'exercice N : le bilan 2026 établi en janvier 2027."""
from datetime import date

import pytest
from fastapi import HTTPException

from app.modules.tableau import service as tableau_service
from app.modules.tableau.repository import dernier_exercice
from app.modules.tableau.service import (
    _assurance_effective, apercu_bilan_forco, get_base_tableau, import_source_snapshot, valider_date_situation,
)
from test_tableau_bilan_forco_modes import MODE_2, _ligne_2
from test_tableau_corrections import _xlsx

JANVIER = date(2027, 1, 15)
PP = ["N°Ordrre", "Nom", "Statut", "Province"]


@pytest.fixture(autouse=True)
def en_janvier_2027(monkeypatch):
    monkeypatch.setattr(tableau_service, "_today", lambda: JANVIER)


async def _importer(db, user, source, contenu, exercice, jour, **options):
    return await import_source_snapshot(
        db, user, user.organisation_id, f"{source}.xlsx", contenu, source, exercice, jour, **options,
    )


def _pp(*numeros):
    return _xlsx(PP, [[n, f"MEMBRE {n}", "salarié", "KINSHASA"] for n in numeros])


def _bilan(sigma):
    return _xlsx(MODE_2, [_ligne_2("EC/18.99001", "MEMBRE", (40, 40, 40), (40, 40, 40), (40, 40, sigma - 80), sigma)])


@pytest.mark.parametrize("exercice, jour", [
    ("2026", date(2026, 12, 31)),
    ("2026", date(2027, 1, 1)),
    ("2026", JANVIER),
    ("2025-2026", JANVIER),
])
def test_dates_admises(exercice, jour):
    valider_date_situation(exercice, jour)


@pytest.mark.parametrize("exercice, jour", [
    ("2026", date(2025, 12, 31)),
    ("2026", date(2027, 2, 1)),  # à venir
    ("2026", date(2028, 1, 1)),
    ("2025", JANVIER),
])
def test_dates_refusees(exercice, jour):
    with pytest.raises(HTTPException) as erreur:
        valider_date_situation(exercice, jour)
    assert erreur.value.status_code == 422


async def test_le_bilan_de_janvier_prime_sur_celui_de_decembre(db_session, admin_isole):
    org = admin_isole.organisation_id
    await _importer(db_session, admin_isole, "personnes_physiques", _pp("EC/18.99001"), "2026", date(2026, 12, 28))
    await _importer(db_session, admin_isole, "bilan_forco", _bilan(100), "2026", date(2026, 12, 28), bilan_mode=2)

    apercu = await apercu_bilan_forco(
        db_session, admin_isole, org, "bilan.xlsx", _bilan(120), "2026", JANVIER, 2,
    )
    assert (apercu["refus"], apercu["avertissements"]) == ([], [])

    resultat = await _importer(db_session, admin_isole, "bilan_forco", _bilan(120), "2026", JANVIER, bilan_mode=2)
    assert (resultat.imp.exercice, resultat.imp.date_situation) == ("2026", JANVIER)
    membre = (await get_base_tableau(db_session, [org], exercice="2026"))["membres_a_completer"][0]
    assert membre["nhv"] == 120


async def test_un_fichier_2026_plus_recent_ne_masque_pas_2027(db_session, admin_isole):
    await _importer(db_session, admin_isole, "personnes_physiques", _pp("EC/18.99001"), "2027", date(2027, 1, 2))
    await _importer(db_session, admin_isole, "personnes_physiques", _pp("EC/18.99002"), "2026", JANVIER)
    assert await dernier_exercice(db_session, [admin_isole.organisation_id]) == "2027"


async def test_le_meme_fichier_sert_aux_deux_exercices(db_session, admin_isole):
    contenu = _pp("EC/18.99001")
    premier = await _importer(db_session, admin_isole, "personnes_physiques", contenu, "2026", JANVIER)
    second = await _importer(db_session, admin_isole, "personnes_physiques", contenu, "2027", JANVIER)
    encore = await _importer(db_session, admin_isole, "personnes_physiques", contenu, "2026", JANVIER)
    assert not second.duplicate_detected and second.imp.exercice == "2027"
    assert encore.duplicate_detected and encore.imp.id == premier.imp.id


def test_assurance_echue_au_31_decembre_couvre_l_exercice():
    def valide(fin, exercice):
        couvertures = {"EC/18.99001": {"souscrit": True, "debut": None, "fin": fin}}
        return _assurance_effective("EC/18.99001", "EC Indépendant", None, couvertures, None, JANVIER, exercice)

    assert valide(date(2026, 12, 31), "2026") is True
    assert valide(date(2026, 12, 30), "2026") is False
    assert valide(date(2026, 12, 31), "2027") is False

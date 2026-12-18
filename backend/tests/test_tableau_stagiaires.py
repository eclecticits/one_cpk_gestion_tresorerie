"""Tableau : la liste des stagiaires, source d'import au format de la trésorerie."""

from __future__ import annotations

import io
from datetime import date

import openpyxl

import app.modules.tableau.service as tableau_service
from app.modules.tableau.service import import_source_snapshot

ENTETES = [
    "N° d'ordre", "Noms", "Sexe", "Province d'attache", "Maître de stage", "Cabinet de stage",
    "Date de début du stage", "N° de téléphone", "E-mail", "Situation",
]


def _xlsx(headers: list[str], rows: list[list[object]]) -> bytes:
    wb = openpyxl.Workbook()
    wb.active.append(headers)
    for row in rows:
        wb.active.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


async def _importer(db, user, headers, rows):
    return await import_source_snapshot(
        db, user, user.organisation_id, "stagiaires.xlsx", _xlsx(headers, rows), "stagiaires", "2026", date(2026, 10, 31),
    )


async def _base(db, user, **filtres):
    base = await tableau_service.get_base_tableau(db, [user.organisation_id], exercice="2026", limit=50, **filtres)
    return {m["numero_ordre"]: m for m in base["membres_a_completer"]}


async def test_un_stagiaire_entre_dans_la_base_avec_son_stage(db_session, admin_isole):
    outcome = await _importer(db_session, admin_isole, ENTETES, [[
        "ECS/24.99101", "MUKENDI Anne", "F", "Kinshasa", "KALALA Marie", "CABINET EXEMPLE SARL",
        "02/09/2024", "+243810000000", "anne@exemple.cd", "Actif",
    ]])
    assert outcome.imp.status == "completed"
    assert outcome.errors == []
    membre = (await _base(db_session, admin_isole, categorie="Stagiaire"))["ECS/24.99101"]
    assert membre["categorie"] == "Stagiaire"
    assert membre["maitre_stage"] == "KALALA Marie"
    assert membre["cabinet"] == "CABINET EXEMPLE SARL"
    assert membre["date_debut_stage"] == date(2024, 9, 2)
    assert membre["actif"] is True


async def test_seuls_le_numero_et_le_nom_sont_exiges(db_session, admin_isole):
    outcome = await _importer(db_session, admin_isole, ["N° d'ordre", "Noms"], [["ECS/25.99102", "TSHIBANDA Paul"]])
    assert outcome.imp.status == "completed"
    assert outcome.errors == []
    membre = (await _base(db_session, admin_isole))["ECS/25.99102"]
    assert membre["categorie"] == "Stagiaire"
    assert membre["maitre_stage"] is None and membre["date_debut_stage"] is None


async def test_sans_noms_le_fichier_est_refuse(db_session, admin_isole):
    outcome = await _importer(db_session, admin_isole, ["N° d'ordre", "Sexe", "Maître de stage"], [["ECS/25.99103", "M", "X"]])
    assert outcome.imp.status == "error"


async def test_date_illisible_et_numero_d_expert_signales(db_session, admin_isole):
    outcome = await _importer(db_session, admin_isole, ENTETES, [
        ["ECS/24.99104", "KASONGO Luc", "M", "", "", "", "début septembre", "", "", ""],
        ["EC/19.99105", "MBUYI Rose", "F", "", "", "", "", "", "", ""],
    ])
    messages = {e["message"] for e in outcome.errors}
    assert any("Date de début du stage illisible" in m for m in messages)
    assert "N° d'expert inscrit dans le fichier des stagiaires" in messages
    # Signalés, jamais écartés.
    assert set(await _base(db_session, admin_isole, categorie="Stagiaire")) >= {"ECS/24.99104", "EC/19.99105"}

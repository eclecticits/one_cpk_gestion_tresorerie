"""Corriger à la main les informations d'un membre de la Base, sauf le n° d'ordre."""

from __future__ import annotations

import io
from datetime import date, datetime, timezone

import openpyxl
import pytest
from fastapi import HTTPException
from sqlalchemy import update

import app.modules.tableau.service as tableau_service
from app.modules.tableau import corrections
from app.modules.tableau.models import TableauCorrectionMembre
from app.modules.tableau.service import import_source_snapshot

SEC = "SEC/16.99961"
EC = "EC/16.99962"
ENTETES_PP = ["N° Ordre", "Nom", "Statut", "Sexe", "Email", "Province", "Actif"]


def _xlsx(headers: list[str], rows: list[list[object]]) -> bytes:
    wb = openpyxl.Workbook()
    wb.active.append(headers)
    for row in rows:
        wb.active.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


async def _pp(db, user, ligne, jour, nom="pp.xlsx"):
    await import_source_snapshot(
        db, user, user.organisation_id, nom, _xlsx(ENTETES_PP, [ligne]), "personnes_physiques", "2026", jour,
    )


async def _membres(db, user):
    await import_source_snapshot(
        db, user, user.organisation_id, "pm-corr.xlsx",
        _xlsx(["N° Ordre", "Société", "Numéro impôt"], [[SEC, "ALPHA AUDIT SARL", "A1"]]),
        "personnes_morales", "2026", date(2026, 10, 31),
    )
    await _pp(db, user, [EC, "KABONGO Jean", "salarié", "M", "jean@exemple.org", "Kinshasa", "oui"], date(2026, 10, 31))


async def _ligne(db, user, numero):
    base = await tableau_service.get_base_tableau(db, [user.organisation_id], exercice="2026", limit=50)
    return next(m for m in base["membres_a_completer"] if m["numero_ordre"] == numero)


async def _corriger(db, user, numero, motif="Fiche erronée", **changes):
    membre = await corrections.situation_du_membre(db, user.organisation_id, "2026", numero)
    return await corrections.corriger(db, user, user.organisation_id, membre=membre, changes=changes, motif=motif)


async def test_la_correction_s_applique_et_garde_la_valeur_du_fichier(db_session, admin_isole):
    await _membres(db_session, admin_isole)
    await _corriger(
        db_session, admin_isole, EC,
        nom="KABONGO MUTOMBO Jean", email="jean.k@exemple.org", province="haut-katanga", categorie="EC Cabinet",
    )
    ligne = await _ligne(db_session, admin_isole, EC)
    assert (ligne["nom"], ligne["email"], ligne["province"], ligne["categorie"]) == (
        "KABONGO MUTOMBO Jean", "jean.k@exemple.org", "HAUT-KATANGA", "EC Cabinet",
    )
    assert ligne["corrections"]["nom"]["valeur_fichier"] == "KABONGO Jean"
    assert ligne["corrections"]["nom"]["applique"] is True
    # Les filtres voient la valeur corrigée.
    base = await tableau_service.get_base_tableau(
        db_session, [admin_isole.organisation_id], exercice="2026", province="HAUT-KATANGA", categorie="EC Cabinet",
    )
    assert [m["numero_ordre"] for m in base["membres_a_completer"]] == [EC]


async def test_un_reimport_garde_la_correction_un_fichier_plus_recent_la_remplace(db_session, admin_isole):
    await _membres(db_session, admin_isole)
    await _corriger(db_session, admin_isole, EC, email="jean.k@exemple.org", sexe="F")
    # Réimport d'un fichier de même date : la correction tient.
    await _pp(db_session, admin_isole, [EC, "KABONGO Jean", "salarié", "M", "jean@exemple.org", "Kinshasa", "oui"],
              date(2026, 10, 31), nom="pp-bis.xlsx")
    assert (await _ligne(db_session, admin_isole, EC))["email"] == "jean.k@exemple.org"
    # Un fichier daté après la correction l'emporte, sauf là où il est vide.
    # La correction est ramenée au 1er novembre, pour qu'un fichier de l'exercice lui succède.
    await db_session.execute(
        update(TableauCorrectionMembre)
        .where(TableauCorrectionMembre.numero_ordre == EC)
        .values(created_at=datetime(2026, 11, 1, 10, tzinfo=timezone.utc))
    )
    await _pp(db_session, admin_isole, [EC, "KABONGO Jean", "salarié", None, "nouveau@exemple.org", "Kinshasa", "oui"],
              date(2026, 11, 15), nom="pp-nov.xlsx")
    ligne = await _ligne(db_session, admin_isole, EC)
    assert ligne["email"] == "nouveau@exemple.org"
    assert ligne["corrections"]["email"]["applique"] is False
    assert ligne["sexe"] == "F"


async def test_annuler_ou_revenir_au_fichier(db_session, admin_isole):
    await _membres(db_session, admin_isole)
    await _corriger(db_session, admin_isole, SEC, nom="ALPHA AUDIT & CONSEIL", raison_sociale="SARL")
    ligne = await _ligne(db_session, admin_isole, SEC)
    assert ligne["nom"] == "ALPHA AUDIT & CONSEIL"

    await corrections.annuler(
        db_session, admin_isole, admin_isole.organisation_id, ligne["corrections"]["nom"]["id"], "Erreur de saisie",
    )
    # Remettre la valeur du fichier revient à annuler.
    await _corriger(db_session, admin_isole, SEC, motif="Retour au fichier", raison_sociale=None)
    ligne = await _ligne(db_session, admin_isole, SEC)
    assert (ligne["nom"], ligne["raison_sociale"], ligne["corrections"]) == ("ALPHA AUDIT SARL", None, {})
    historique = await corrections.historique(db_session, admin_isole.organisation_id, SEC)
    assert {h["motif_annulation"] for h in historique} == {"Erreur de saisie", "Retour au fichier"}


@pytest.mark.parametrize("changes, message", [
    ({"numero_ordre": "EC/16.00001"}, "n° d'ordre"),
    ({"nhv": "120"}, "non modifiable"),
    ({"nom": ""}, "nom est obligatoire"),
    ({"categorie": "Stagiaire"}, "Catégorie inconnue"),
    ({"email": "pas-une-adresse"}, "invalide"),
    ({"nom": "KABONGO Jean"}, "Aucune modification"),
])
async def test_refus(db_session, admin_isole, changes, message):
    await _membres(db_session, admin_isole)
    with pytest.raises(HTTPException) as exc:
        await _corriger(db_session, admin_isole, EC, **changes)
    assert message in exc.value.detail


async def test_une_societe_n_a_pas_de_categorie_a_corriger(db_session, admin_isole):
    await _membres(db_session, admin_isole)
    with pytest.raises(HTTPException) as exc:
        await _corriger(db_session, admin_isole, SEC, categorie="EC Cabinet")
    assert "non modifiable" in exc.value.detail


async def test_api_modifier_puis_revenir_au_fichier(app_client, admin_access_token, db_session, test_admin_user):
    """Parcours de l'écran : lire, modifier, voir la Base, refuser le n° d'ordre, annuler."""
    numero = "EC/41.99963"
    await import_source_snapshot(
        db_session, test_admin_user, test_admin_user.organisation_id, "pp-api-corr.xlsx",
        _xlsx(ENTETES_PP, [[numero, "MBUYI Paul", "en cabinet", "M", "paul@exemple.org", "Kasaï", "oui"]]),
        "personnes_physiques", "2026", date(2026, 3, 1),
    )
    await db_session.commit()
    headers = {"Authorization": f"Bearer {admin_access_token}", "X-Tenant-ID": str(test_admin_user.organisation_id)}
    url = "/api/v1/tableau/membres/corrections"

    assert (await app_client.get(url, params={"numero_ordre": numero, "exercice": "2026"})).status_code == 401
    lu = await app_client.get(url, params={"numero_ordre": numero, "exercice": "2026"}, headers=headers)
    assert lu.status_code == 200, lu.text
    assert lu.json()["personne"] == "PP" and lu.json()["valeurs"]["email"] == "paul@exemple.org"

    refuse = await app_client.post(url, headers=headers, json={
        "numero_ordre": numero, "exercice": "2026", "changes": {"numero_ordre": "EC/26.00001"}, "motif": "Essai",
    })
    assert refuse.status_code == 422 and "n° d'ordre" in refuse.json()["detail"]

    fait = await app_client.post(url, headers=headers, json={
        "numero_ordre": numero, "exercice": "2026", "changes": {"email": "p.mbuyi@exemple.org", "telephone": "+243 81 000 00 00"},
        "motif": "Confirmé par le membre",
    })
    assert fait.status_code == 200, fait.text
    assert fait.json()["champs"] == ["email", "telephone"]

    base = await app_client.get("/api/v1/tableau/base", params={"exercice": "2026", "q": numero}, headers=headers)
    assert base.status_code == 200, base.text
    ligne = base.json()["membres_a_completer"][0]
    assert (ligne["email"], ligne["telephone"]) == ("p.mbuyi@exemple.org", "+243 81 000 00 00")
    assert ligne["corrections"]["email"]["applique"] is True
    assert ligne["corrections"]["email"]["valeur_fichier"] == "paul@exemple.org"

    annule = await app_client.post(
        f"{url}/{ligne['corrections']['email']['id']}/annulation", headers=headers, json={"motif": "Erreur"},
    )
    assert annule.status_code == 204
    relu = (await app_client.get(url, params={"numero_ordre": numero, "exercice": "2026"}, headers=headers)).json()
    assert relu["valeurs"]["email"] == "paul@exemple.org"
    assert set(relu["corrections"]) == {"telephone"}
    assert [h["champ"] for h in relu["historique"] if h["annule_le"]] == ["email"]


async def test_un_fichier_sans_province_garde_la_derniere_connue(db_session, admin_isole):
    """Les fichiers récents portent « Ville » au lieu de « Province » : le filtre doit toujours trouver."""
    await _pp(db_session, admin_isole, [EC, "KABONGO Jean", "salarié", "M", None, "Kinshasa", "oui"], date(2026, 10, 1))
    await import_source_snapshot(
        db_session, admin_isole, admin_isole.organisation_id, "pp-ville.xlsx",
        _xlsx(["N° Ordre", "Nom", "Statut", "Ville"], [[EC, "KABONGO Jean", "salarié", "Kinshasa"]]),
        "personnes_physiques", "2026", date(2026, 11, 23),
    )
    base = await tableau_service.get_base_tableau(
        db_session, [admin_isole.organisation_id], exercice="2026", province="KINSHASA",
    )
    assert [(m["numero_ordre"], m["province"]) for m in base["membres_a_completer"]] == [(EC, "KINSHASA")]
    assert base["province_options"] == ["KINSHASA"]

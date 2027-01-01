"""Travailler sur un exercice passé, ou sur deux à la fois.

L'exercice 2026 prépare le Tableau 2027 : il se travaille encore en janvier
2027. Un premier fichier de l'exercice suivant ne doit pas le faire disparaître.
"""
from datetime import date

from app.modules.tableau.repository import dernier_exercice
from app.modules.tableau.service import get_base_tableau, get_stats_tableau, import_source_snapshot
from test_tableau_corrections import _xlsx

PP = ["N°Ordrre", "Nom", "Statut", "Sexe", "Email", "Province", "Actif"]
CA = ["N° d'ordre", "Membre", "Actif", "AN.", "Dev", "CA facturé", "CA collecté", "Date maj"]


async def _pp(db, user, exercice, jour, *numeros):
    contenu = _xlsx(PP, [[n, f"MEMBRE {n}", "salarié", "M", None, "Kinshasa", "oui"] for n in numeros])
    await import_source_snapshot(
        db, user, user.organisation_id, "pp.xlsx", contenu, "personnes_physiques", exercice, jour,
    )


async def test_un_fichier_sans_membres_ne_change_pas_d_exercice(db_session, admin_isole):
    org = admin_isole.organisation_id
    await _pp(db_session, admin_isole, "2026", date(2026, 12, 31), "EC/18.99001", "EC/18.99002")
    await import_source_snapshot(
        db_session, admin_isole, org, "ca.xlsx",
        _xlsx(CA, [["EC/18.99001", "MEMBRE", "oui", 2027, "USD", 10, 10, "02/01/2027"]]),
        "chiffres_affaires", "2027", date(2027, 1, 2),
    )

    assert await dernier_exercice(db_session, [org]) == "2026"
    stats = await get_stats_tableau(db_session, org)
    assert (stats["last_exercice"], stats["membres_base"]) == ("2026", 2)


async def test_deux_exercices_se_consultent_en_parallele(db_session, admin_isole):
    org = admin_isole.organisation_id
    await _pp(db_session, admin_isole, "2026", date(2026, 12, 31), "EC/18.99001", "EC/18.99002")
    await _pp(db_session, admin_isole, "2027", date(2027, 1, 2), "EC/18.99001")

    for exercice, membres in (("2026", 2), ("2027", 1)):
        stats = await get_stats_tableau(db_session, org, exercice=exercice)
        assert (stats["last_exercice"], stats["membres_base"]) == (exercice, membres)
        assert (await get_base_tableau(db_session, [org], exercice=exercice))["total_membres"] == membres
    # Sans choix : le plus récent qui ait des membres.
    assert (await get_stats_tableau(db_session, org))["last_exercice"] == "2027"


async def test_un_exercice_sans_import_se_lit_vide(db_session, admin_isole):
    await _pp(db_session, admin_isole, "2026", date(2026, 12, 31), "EC/18.99001")
    stats = await get_stats_tableau(db_session, admin_isole.organisation_id, exercice="2027")
    assert (stats["last_exercice"], stats["membres_base"]) == ("2027", 0)


async def test_api_stats_suit_l_exercice_demande(app_client, admin_access_token):
    reponse = await app_client.get(
        "/api/v1/tableau/stats", params={"exercice": "2019"},
        headers={"Authorization": f"Bearer {admin_access_token}"},
    )
    assert reponse.status_code == 200
    assert reponse.json()["last_exercice"] == "2019"

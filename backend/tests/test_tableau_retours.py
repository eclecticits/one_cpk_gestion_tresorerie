"""Retour au Tableau après une interruption : la formation se juge depuis le retour."""

from __future__ import annotations

import io
from datetime import date

import openpyxl
import pytest
from fastapi import HTTPException

import app.modules.tableau.service as tableau_service
from app.modules.tableau import statuts_actifs
from app.modules.tableau import verdict as v
from app.modules.tableau.retours import retours_du_conseil
from app.modules.tableau.service import import_source_snapshot
from app.modules.tableau.sorties import declarer_sortie, enregistrer_retour

ANCIEN = "EC/12.98801"


# ---- Années civiles d'interruption (janvier - décembre) -------------------

@pytest.mark.parametrize("debut, fin, attendu", [
    (date(2022, 3, 1), date(2025, 10, 1), 2),   # 2023 et 2024
    (date(2023, 3, 1), date(2024, 10, 1), 0),   # aucune année entière
    (date(2023, 1, 1), date(2024, 2, 1), 1),    # 2023 entière, dès le 1er janvier
    (date(2023, 12, 31), date(2025, 1, 1), 1),  # 2024
    (date(2025, 1, 1), date(2024, 1, 1), 0),    # retour avant la sortie
])
def test_annees_completes(debut, fin, attendu):
    assert v.annees_completes(debut, fin) == attendu


# ---- La ligne qui juge le membre ------------------------------------------


def test_sans_retour_l_ancien_releve_de_la_derniere_ligne():
    reglages = v.TableauReglages()
    assert reglages.palier_formation(ANCIEN, 2026) is reglages.formation_paliers[-1]


def test_de_retour_l_anciennete_repart_de_l_annee_du_retour():
    reglages = v.TableauReglages()
    reglages.retours = {ANCIEN: 2025}
    paliers = reglages.formation_paliers
    # L'année du retour : comme une inscription, non applicable.
    assert reglages.palier_formation(ANCIEN, 2025)["colonnes"] == []
    # L'exercice qui suit : la ligne « De retour ».
    assert reglages.palier_formation(ANCIEN, 2026) is reglages.formation_retour
    # Ensuite, les lignes d'ancienneté, comptées depuis le retour.
    assert reglages.palier_formation(ANCIEN, 2027) is paliers[2]
    assert reglages.palier_formation(ANCIEN, 2030) is paliers[-1]
    # Un exercice antérieur au retour garde l'ancienneté du N° d'ordre.
    assert reglages.palier_formation(" ec/12.98801 ", 2024) is paliers[-1]


def test_la_ligne_de_retour_par_defaut_garde_les_trois_annees_et_40_h():
    retour = v.TableauReglages().formation_retour
    assert retour == {"colonnes": ["Hv1", "Hv2", "Hv3"], "par_an_min": None, "cumul": False, "total_min": 40.0}


def _membre(heures: dict[str, float]) -> dict:
    return {
        "categorie": "EC Salarié", "numero_ordre": ANCIEN, "cotisation_payee": True,
        "heures_bilan": heures, "heures_forco": sum(heures.values()),
    }


def test_de_retour_40_h_sur_les_trois_annees_suffisent():
    reglages = v.TableauReglages()
    reglages.retours = {ANCIEN: 2025}
    assert v.evaluer(_membre({"Hv1": 0, "Hv2": 0, "Hv3": 40}), 2026, reglages)["conclusion"] == v.INSCRIT
    resultat = v.evaluer(_membre({"Hv1": 0, "Hv2": 0, "Hv3": 30}), 2026, reglages)
    assert resultat["conclusion"] == v.NON_INSCRIT
    assert "de retour au Tableau en 2025" in resultat["motif"]
    # Sans retour, les mêmes 40 h ne suffisent pas à un ancien.
    assert v.evaluer(_membre({"Hv1": 0, "Hv2": 0, "Hv3": 40}), 2026, v.TableauReglages())["conclusion"] == v.NON_INSCRIT


def test_l_annee_du_retour_vaut_exemption():
    reglages = v.TableauReglages()
    reglages.retours = {ANCIEN: 2026}
    resultat = v.evaluer(_membre({}), 2026, reglages)
    assert "de retour au Tableau en 2026 : formation non requise" in resultat["exemptions"]


def test_reglages_valides_et_retours_jamais_enregistres():
    reglages = v.TableauReglages.from_dict({
        "formation_retour": {"colonnes": ["Hv3", "X"], "par_an_min": -5, "total_min": 60},
        "retour_annees_min": 0,
        "retours": {ANCIEN: 2020},
    })
    assert reglages.formation_retour == {"colonnes": ["Hv3"], "par_an_min": None, "cumul": False, "total_min": 60.0}
    assert reglages.retour_annees_min == v.DEFAULT_RETOUR_ANNEES_MIN
    assert reglages.retours == {}
    reglages.retours = {ANCIEN: 2025}
    assert "retours" not in reglages.a_enregistrer()


# ---- Les deux chemins du retour, en base ----------------------------------

def _xlsx(headers: list[str], rows: list[list[object]]) -> bytes:
    wb = openpyxl.Workbook()
    wb.active.append(headers)
    for row in rows:
        wb.active.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


async def _base(db, user, exercice: str):
    await import_source_snapshot(
        db, user, user.organisation_id, f"pp-retour-{exercice}.xlsx",
        _xlsx(["N° Ordre", "Nom", "Statut", "Actif"], [[ANCIEN, "LUBAMBA Marc", "salarié", "Oui"]]),
        "personnes_physiques", exercice, date(int(exercice), 6, 1),
    )


async def _present(db, user, exercice: str) -> bool:
    base = await tableau_service.get_base_tableau(db, [user.organisation_id], exercice=exercice)
    return any(m["numero_ordre"] == ANCIEN for m in base["membres_a_completer"])


async def test_un_omis_qui_revient_compte_de_nouveau_et_se_juge_depuis_son_retour(db_session, admin_isole):
    org = admin_isole.organisation_id
    await _base(db_session, admin_isole, "2024")
    await _base(db_session, admin_isole, "2026")
    sortie = await declarer_sortie(
        db_session, admin_isole, org, "tenant", numero_ordre=ANCIEN, nom="LUBAMBA Marc", categorie="EC Salarié",
        situation="OMIS", date_effet=date(2022, 3, 1), reference_decision="CN/2022/14",
    )
    assert not await _present(db_session, admin_isole, "2026")

    sortie = await enregistrer_retour(
        db_session, admin_isole, org, sortie.id, date_retour=date(2025, 10, 1), reference_retour="CN/2025/03",
    )
    assert sortie.date_retour == date(2025, 10, 1)
    assert await _present(db_session, admin_isole, "2026")
    # Avant le retour, il reste sorti.
    assert not await _present(db_session, admin_isole, "2024")
    assert await retours_du_conseil(db_session, org, 1) == {ANCIEN: 2025}
    reglages = await tableau_service.reglages_conseil(db_session, org)
    assert reglages.palier_formation(ANCIEN, 2026) is reglages.formation_retour

    # Le retour retiré, la sortie vaut de nouveau.
    await enregistrer_retour(db_session, admin_isole, org, sortie.id, date_retour=None)
    assert not await _present(db_session, admin_isole, "2026")
    assert await retours_du_conseil(db_session, org, 1) == {}


async def test_une_interruption_trop_courte_n_est_pas_un_retour(db_session, admin_isole):
    org = admin_isole.organisation_id
    await _base(db_session, admin_isole, "2026")
    sortie = await declarer_sortie(
        db_session, admin_isole, org, "tenant", numero_ordre=ANCIEN, nom="LUBAMBA Marc", categorie="EC Salarié",
        situation="DEMISSIONNAIRE", date_effet=date(2024, 9, 1),
    )
    await enregistrer_retour(db_session, admin_isole, org, sortie.id, date_retour=date(2025, 8, 1))
    # De nouveau au Tableau, mais jugé comme un ancien : aucune année civile entière d'interruption.
    assert await _present(db_session, admin_isole, "2026")
    assert await retours_du_conseil(db_session, org, 1) == {}


async def test_retour_refuse_apres_un_deces_ou_avant_la_sortie(db_session, admin_isole):
    org = admin_isole.organisation_id
    await _base(db_session, admin_isole, "2026")
    deces = await declarer_sortie(
        db_session, admin_isole, org, "tenant", numero_ordre=ANCIEN, nom="LUBAMBA Marc", categorie="EC Salarié",
        situation="DECEDE", date_effet=date(2023, 1, 5), lieu_deces="Lubumbashi",
    )
    with pytest.raises(HTTPException) as refus:
        await enregistrer_retour(db_session, admin_isole, org, deces.id, date_retour=date(2025, 1, 1))
    assert "omis, démissionnaire ou radié" in refus.value.detail

    radie = await declarer_sortie(
        db_session, admin_isole, org, "tenant", numero_ordre=ANCIEN, nom="LUBAMBA Marc", categorie="EC Salarié",
        situation="RADIE", date_effet=date(2023, 1, 5), reference_decision="CN/2023/01",
    )
    with pytest.raises(HTTPException) as avant:
        await enregistrer_retour(db_session, admin_isole, org, radie.id, date_retour=date(2022, 1, 1))
    assert "doit suivre" in avant.value.detail
    # Un radié peut revenir.
    await enregistrer_retour(db_session, admin_isole, org, radie.id, date_retour=date(2025, 1, 1))
    assert await retours_du_conseil(db_session, org, 1) == {ANCIEN: 2025}


async def test_une_reactivation_reprend_la_date_d_inactivite(db_session, admin_isole):
    org = admin_isole.organisation_id
    await _base(db_session, admin_isole, "2026")

    async def declarer(actif: bool, date_effet: date, motif: str):
        membre = await statuts_actifs.situation_du_membre(db_session, org, "2026", ANCIEN)
        return await statuts_actifs.declarer(
            db_session, admin_isole, org, "tenant", membre=membre, actif=actif, date_effet=date_effet, motif=motif,
        )

    await declarer(False, date(2022, 1, 10), "Cessation temporaire d'activité déclarée")
    reprise = await declarer(True, date(2025, 9, 1), "Reprise d'activité déclarée")
    assert reprise.inactif_depuis == date(2022, 1, 10)
    assert statuts_actifs.statut_payload(reprise)["annees_interruption"] == 2  # 2023 et 2024
    assert await retours_du_conseil(db_session, org, 1) == {ANCIEN: 2025}
    # Deux années exigées : toujours un retour ; trois, non.
    assert await retours_du_conseil(db_session, org, 2) == {ANCIEN: 2025}
    assert await retours_du_conseil(db_session, org, 3) == {}

    # Une réactivation annulée à tort n'est plus un retour.
    await statuts_actifs.annuler(db_session, admin_isole, org, reprise.id, "Saisie erronée")
    assert await retours_du_conseil(db_session, org, 1) == {}


# ---- Reconnu d'office : inactif, cotisation et arriérés soldés --------------

from app.modules.tableau.retours import annees_d_arrieres, est_retour_reconnu, retours_reconnus  # noqa: E402

SOLDE_AVEC_ARRIERES = {"etat": "payee", "du_n": "600.00", "du_anterieur": "1200.00", "reste_anterieur": "0.00"}


def test_annees_d_arrieres():
    assert annees_d_arrieres(SOLDE_AVEC_ARRIERES) == 2
    assert annees_d_arrieres({"du_n": "600.00", "du_anterieur": "0.00"}) == 0
    assert annees_d_arrieres({"du_n": "600.00", "du_anterieur": "100.00"}) == 1   # au moins une
    assert annees_d_arrieres({"du_n": "0.00", "du_anterieur": "300.00"}) == 1


def test_est_retour_reconnu():
    assert est_retour_reconnu(False, SOLDE_AVEC_ARRIERES, 1)
    assert est_retour_reconnu(False, SOLDE_AVEC_ARRIERES, 2)
    assert not est_retour_reconnu(False, SOLDE_AVEC_ARRIERES, 3)          # arriérés de 2 ans seulement
    assert not est_retour_reconnu(True, SOLDE_AVEC_ARRIERES, 1)           # il était actif
    assert not est_retour_reconnu(False, {**SOLDE_AVEC_ARRIERES, "etat": "partielle"}, 1)
    assert not est_retour_reconnu(False, {"etat": "payee", "du_n": "600.00", "du_anterieur": "0.00"}, 1)  # pas d'arriérés
    assert not est_retour_reconnu(False, None, 1)


async def test_un_inactif_qui_solde_cotisation_et_arrieres_est_reconnu_de_retour(db_session, admin_isole, monkeypatch):
    org = admin_isole.organisation_id
    await import_source_snapshot(
        db_session, admin_isole, org, "pp-inactif-2026.xlsx",
        _xlsx(["N° Ordre", "Nom", "Statut", "Actif"], [[ANCIEN, "LUBAMBA Marc", "salarié", "Non"], ["EC/12.98802", "TSHIBANGU Eric", "salarié", "Non"]]),
        "personnes_physiques", "2026", date(2026, 10, 31),
    )

    async def notes(_db, _org, exercice):
        assert exercice == "2026"
        # Le premier a tout soldé, arriérés compris ; le second n'a payé que l'année.
        return {"EC1298801": SOLDE_AVEC_ARRIERES, "EC1298802": {"etat": "payee", "du_n": "600.00", "du_anterieur": "0.00"}}

    monkeypatch.setattr(tableau_service, "_cotisations_notes", notes)
    assert await retours_reconnus(db_session, org, 1) == {ANCIEN: 2026}
    reglages = await tableau_service.reglages_conseil(db_session, org)
    assert reglages.annee_retour(ANCIEN, 2026) == 2026
    assert reglages.palier_formation(ANCIEN, 2027) is reglages.formation_retour
    assert reglages.annee_retour("EC/12.98802", 2026) is None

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
    # L'exercice du retour (il prépare le Tableau suivant) : la ligne « De retour ».
    assert reglages.palier_formation(ANCIEN, 2025) is reglages.formation_retour
    # Ensuite, les lignes d'ancienneté, comptées depuis le retour.
    assert reglages.palier_formation(ANCIEN, 2026) is paliers[1]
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
    reglages.retours = {ANCIEN: 2026}
    assert v.evaluer(_membre({"Hv1": 0, "Hv2": 0, "Hv3": 40}), 2026, reglages)["conclusion"] == v.INSCRIT
    resultat = v.evaluer(_membre({"Hv1": 0, "Hv2": 0, "Hv3": 30}), 2026, reglages)
    assert resultat["conclusion"] == v.NON_INSCRIT
    assert "de retour au Tableau en 2026" in resultat["motif"]
    # Sans retour, les mêmes 40 h ne suffisent pas à un ancien.
    assert v.evaluer(_membre({"Hv1": 0, "Hv2": 0, "Hv3": 40}), 2026, v.TableauReglages())["conclusion"] == v.NON_INSCRIT


def test_etre_de_retour_ne_met_pas_en_regle():
    """Inactif revenu en soldant : de retour, mais sans heures, pas en règle pour le Tableau suivant."""
    reglages = v.TableauReglages()
    reglages.retours = {ANCIEN: 2026}
    resultat = v.evaluer(_membre({"Hv1": 0, "Hv2": 0, "Hv3": 0}), 2026, reglages)
    assert resultat["conclusion"] == v.NON_INSCRIT
    assert not any("formation non requise" in e for e in resultat["exemptions"])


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
    assert reglages.palier_formation(ANCIEN, 2025) is reglages.formation_retour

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
    # Deux conditions : inactif, cotisation soldée. Aucun minimum d'arriérés.
    assert est_retour_reconnu(False, SOLDE_AVEC_ARRIERES)
    assert est_retour_reconnu(False, {"etat": "payee", "du_n": "600.00", "du_anterieur": "0.00"})  # sans arriérés
    # Attestation comptable, sans note de débit : soldé aussi.
    assert est_retour_reconnu(False, {"etat": "payee", "du_n": "0.00", "du_anterieur": "0.00", "nb_notes": 0, "attestee": True})
    assert not est_retour_reconnu(True, SOLDE_AVEC_ARRIERES)           # il était actif
    assert not est_retour_reconnu(None, SOLDE_AVEC_ARRIERES)           # statut non renseigné
    assert not est_retour_reconnu(False, {**SOLDE_AVEC_ARRIERES, "etat": "partielle"})
    assert not est_retour_reconnu(False, None)


async def test_un_inactif_qui_solde_cotisation_et_arrieres_est_reconnu_de_retour(db_session, admin_isole, monkeypatch):
    org = admin_isole.organisation_id
    await import_source_snapshot(
        db_session, admin_isole, org, "pp-inactif-2026.xlsx",
        _xlsx(["N° Ordre", "Nom", "Statut", "Actif"], [[ANCIEN, "LUBAMBA Marc", "salarié", "Non"], ["EC/12.98802", "TSHIBANGU Eric", "salarié", "Non"]]),
        "personnes_physiques", "2026", date(2026, 10, 31),
    )

    async def notes(_db, _org, exercice):
        assert exercice == "2026"
        # Le premier a tout soldé, arriérés compris ; le second n'a soldé que partiellement.
        return {"EC1298801": SOLDE_AVEC_ARRIERES, "EC1298802": {**SOLDE_AVEC_ARRIERES, "etat": "partielle"}}

    monkeypatch.setattr(tableau_service, "_cotisations_notes", notes)
    assert await retours_reconnus(db_session, org) == {ANCIEN: 2026}
    reglages = await tableau_service.reglages_conseil(db_session, org)
    assert reglages.annee_retour(ANCIEN, 2026) == 2026
    assert reglages.palier_formation(ANCIEN, 2026) is reglages.formation_retour
    assert reglages.annee_retour("EC/12.98802", 2026) is None


async def test_un_membre_de_retour_compte_en_exercice_et_se_filtre_a_part(db_session, admin_isole, monkeypatch):
    """Le fichier le dit inactif ; revenu en soldant, il compte en exercice, jamais parmi
    les inactifs, et le filtre « retour » ne garde que lui."""
    org = admin_isole.organisation_id
    await import_source_snapshot(
        db_session, admin_isole, org, "pp-retour-filtre-2026.xlsx",
        _xlsx(["N° Ordre", "Nom", "Statut", "Actif"], [
            [ANCIEN, "LUBAMBA Marc", "salarié", "Non"],
            ["EC/12.98802", "TSHIBANGU Eric", "salarié", "Non"],
            ["EC/12.98803", "KASONGO Paul", "salarié", "Oui"],
        ]),
        "personnes_physiques", "2026", date(2026, 10, 31),
    )

    async def notes(_db, _org, exercice):
        return {"EC1298801": SOLDE_AVEC_ARRIERES}

    monkeypatch.setattr(tableau_service, "_cotisations_notes", notes)

    async def numeros(actif):
        base = await tableau_service.get_base_tableau(db_session, [org], exercice="2026", actif=actif, avec_effectifs=True)
        return {m["numero_ordre"] for m in base["membres_a_completer"]}, base["effectifs_situation"]

    en_exercice, effectifs = await numeros(True)
    assert en_exercice == {ANCIEN, "EC/12.98803"}
    assert (await numeros(False))[0] == {"EC/12.98802"}
    assert (await numeros("retour"))[0] == {ANCIEN}
    assert (effectifs["en_exercice:true"], effectifs["en_exercice:false"], effectifs["en_exercice:retour"]) == (2, 1, 1)
    # « En exercice » sans les retours : le choix du rapport, repris dans la Base.
    assert (await numeros("sans_retour"))[0] == {"EC/12.98803"}
    assert effectifs["en_exercice:sans_retour"] == 1


def test_le_rapport_compte_les_retours_en_exercice_et_les_liste_a_part():
    from app.modules.tableau import rapport_complet

    revenu = {"categorie": "EC Salarié", "actif": False, "de_retour": True, "numero_ordre": ANCIEN, "nom": "LUBAMBA Marc",
              "conclusion": "INSCRIT", "annees_arrieres": 2}
    inactif = {"categorie": "EC Salarié", "actif": False, "numero_ordre": "EC/12.98802", "nom": "TSHIBANGU Eric"}
    actif = {"categorie": "EC Salarié", "actif": True, "numero_ordre": "EC/12.98803", "nom": "KASONGO Paul"}
    garde = lambda filtre: [d["nom"] for d in (revenu, inactif, actif) if rapport_complet.dans_le_filtre(d, "toutes", filtre)]
    assert garde("oui_retour") == ["LUBAMBA Marc", "KASONGO Paul"]
    assert garde("oui") == ["KASONGO Paul"]
    assert garde("retour") == ["LUBAMBA Marc"]
    assert garde("non") == ["TSHIBANGU Eric"]

    section = rapport_complet._section_retours([revenu, actif], rapport_complet.ContexteRapport(
        exercice="2026", date_situation=None, source="", organisation="", contact="", logo=None,
        reglages=None, exercice_annee=2026, genere_le=date(2026, 12, 19),
    ))
    assert section["titre"] == "MEMBRES DE RETOUR AU TABLEAU EN 2026" and section["total"] == 1
    assert section["lignes"][0][5] == "Cotisation et arriérés soldés (2 ans)"
    donnees = {"sections": [{"titre": "SECTION A3"}], "retours": section, "retours_seuls": True}
    assert rapport_complet.sections_a_lister(donnees) == [section]

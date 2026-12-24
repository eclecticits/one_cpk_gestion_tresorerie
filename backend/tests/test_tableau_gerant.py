"""Condition facultative des sociétés : l'associé gérant lui-même en règle."""

from __future__ import annotations

import io
from datetime import date

import openpyxl
import pytest
from sqlalchemy import select

import app.modules.tableau.service as tableau_service
from app.modules.tableau import deliberations, releves, verdict as verdict_engine
from app.modules.tableau.gerants import Gerants
from app.modules.tableau.models import TableauReglagesConseil
from app.modules.tableau.service import import_source_snapshot
from app.modules.tableau.sorties import declarer_sortie
from tests.test_tableau_deliberations import _xlsx

SOCIETE = "SEC/18.99921"
GERANT = "EC/16.99921"


def _gerants(*membres):
    return Gerants([{"nom": n, "numero_ordre": o, "etat": e, "sortie": None} for n, o, e in membres])


def test_le_gerant_se_retrouve_malgre_l_ordre_les_accents_et_une_faute():
    g = _gerants(("MUNKENI KIEKIE Eliane", "EC/1", "non_en_regle"), ("MAMBU LUYALU MUSONGA'KEL Egide", "EC/2", "en_regle"))
    assert g.situation("Éliane Munkeni KIEKIE")["numero_ordre"] == "EC/1"
    assert g.situation("MUNKENI KIEKE Eliane")["numero_ordre"] == "EC/1"
    assert g.situation("MAMBU LUYALU MUSONGA KEL")["etat"] == "en_regle"
    # Même post-nom ou même prénom ne suffisent pas.
    assert g.situation("MUNKENI KASONGO Paul")["etat"] == "introuvable"
    assert g.situation("KASONGO Eliane")["etat"] == "introuvable"
    assert g.situation(None)["libelle"] == "associé gérant non renseigné"


def test_des_homonymes_ne_se_departagent_pas_au_hasard():
    assert _gerants(("MBO Jean", "EC/1", "en_regle"), ("MBO Jean", "EC/2", "non_en_regle")).situation("MBO Jean")["etat"] == "introuvable"
    assert _gerants(("MBO Jean", "EC/1", "en_regle"), ("MBO Jean", "EC/2", "en_regle")).situation("MBO Jean")["etat"] == "en_regle"


def _conclure(etat, mode="bloquant", **ecarts):
    reglages = verdict_engine.TableauReglages.from_dict({"criteres_par_categorie": {"Société": {"gerant": mode}}})
    dossier = {
        "categorie": "Société", "numero_ordre": SOCIETE, "cotisation_payee": True, "assurance": True, "chiffre_affaires": True,
        "gerant_situation": {"etat": etat, "libelle": "motif du gérant"}, **ecarts,
    }
    return verdict_engine.evaluer(dossier, 2026, reglages)


@pytest.mark.parametrize("etat, mode, attendu", [
    ("en_regle", "bloquant", verdict_engine.INSCRIT),
    ("non_en_regle", "bloquant", verdict_engine.NON_INSCRIT),
    ("non_en_regle", "a_deliberer", verdict_engine.A_DELIBERER),
    ("non_en_regle", "ignore", verdict_engine.INSCRIT),
    ("a_deliberer", "bloquant", verdict_engine.A_DELIBERER),
    ("introuvable", "bloquant", verdict_engine.A_DELIBERER),
])
def test_ce_que_le_gerant_fait_a_la_societe(etat, mode, attendu):
    verdict = _conclure(etat, mode)
    assert verdict["conclusion"] == attendu
    assert ("motif du gérant" in verdict["motif"]) is (attendu != verdict_engine.INSCRIT)


def test_un_gerant_en_regle_ne_sauve_pas_une_societe_en_defaut_et_la_condition_est_desactivee_au_depart():
    assert _conclure("en_regle", cotisation_payee=False)["conclusion"] == verdict_engine.NON_INSCRIT
    assert _conclure("introuvable", cotisation_payee=False)["conclusion"] == verdict_engine.NON_INSCRIT
    assert "gerant" not in verdict_engine.criteres_requis("Société")
    assert verdict_engine.bareme_categorie("Société")["gerant"] == "ignore"


async def _preparer(db, user, mode):
    """Une société qui n'a que la condition du gérant, et un gérant sans rien de réglé."""
    org = user.organisation_id
    await import_source_snapshot(
        db, user, org, "pp-ger.xlsx",
        _xlsx(["N° Ordre", "Nom", "Statut", "N° impôt"], [[GERANT, "KALALA MBUYI André", "salarié", None]]),
        "personnes_physiques", "2026", date(2026, 10, 31),
    )
    importe = await import_source_snapshot(
        db, user, org, "pm-ger.xlsx",
        _xlsx(["N° Ordre", "Société", "Associé gérant", "Numéro impôt"], [[SOCIETE, "AUDIT SA", "André KALALA MBUYI", "A1X"]]),
        "personnes_morales", "2026", date(2026, 10, 31),
    )
    ignores = {c: "ignore" for c in ("cotisation", "assurance", "chiffre_affaires")}
    db.add(TableauReglagesConseil(organisation_id=org, reglages={
        "criteres_par_categorie": {"Société": {**ignores, "gerant": mode}},
    }))
    await db.commit()
    return importe


async def _societe(db, user, **filtres):
    # Une seule société par page : son gérant n'est pas chargé avec elle.
    base = await tableau_service.get_base_tableau(
        db, [user.organisation_id], exercice="2026", personne="morale", limit=1, **filtres,
    )
    return next(iter(base["membres_a_completer"]), None)


async def test_la_societe_suit_la_conclusion_de_son_gerant(db_session, admin_isole):
    org = admin_isole.organisation_id
    await _preparer(db_session, admin_isole, "bloquant")
    societe = await _societe(db_session, admin_isole)
    assert societe["conclusion"] == verdict_engine.NON_INSCRIT
    assert GERANT in societe["conclusion_motif"] and "non en règle" in societe["conclusion_motif"]
    assert (await _societe(db_session, admin_isole, gerant="non_en_regle"))["numero_ordre"] == SOCIETE
    assert await _societe(db_session, admin_isole, gerant="introuvable") is None

    # Relevé, tableau de bord et rapport disent la même chose.
    explication = await releves.explication(db_session, org, "2026", SOCIETE)
    assert [(c["critere"], c["conforme"]) for c in explication["criteres"]] == [("gerant", False)]
    assert "à titre personnel" in explication["motifs"][0]
    stats = await tableau_service.get_stats_tableau(db_session, org, personne="morale", actif="tous")
    assert stats["criteres"]["gerant"] == {"ok": 0, "ko": 1, "inconnu": 0}

    # La commission met le gérant en règle : la société se relève avec lui.
    membre = await deliberations.situation_du_membre(db_session, org, "2026", GERANT)
    await deliberations.deliberer(
        db_session, admin_isole, org, "tenant", exercice="2026", numero_ordre=GERANT, nom=membre["nom"],
        categorie=membre["categorie"], conclusion=verdict_engine.INSCRIT,
        conclusion_automatique=membre["conclusion_automatique"], criteres=["cotisation"], motif="Preuve reçue", portee="justifiee",
    )
    assert (await _societe(db_session, admin_isole))["conclusion"] == verdict_engine.INSCRIT

    # Sorti du Tableau : il ne peut plus porter la société.
    await declarer_sortie(
        db_session, admin_isole, org, "tenant", numero_ordre=GERANT, nom="KALALA MBUYI André",
        categorie="EC Salarié", situation="DEMISSIONNAIRE", date_effet=date(2026, 6, 1),
    )
    societe = await _societe(db_session, admin_isole)
    assert societe["conclusion"] == verdict_engine.NON_INSCRIT
    assert "sorti du Tableau" in societe["conclusion_motif"]


async def test_condition_non_exigee_rien_ne_change(db_session, admin_isole):
    await _preparer(db_session, admin_isole, "ignore")
    societe = await _societe(db_session, admin_isole)
    assert societe["gerant_situation"] is None
    assert "gérant" not in (societe["conclusion_motif"] or "")


async def test_le_reglage_s_enregistre_et_le_rapport_l_applique(db_session, admin_isole):
    org = admin_isole.organisation_id
    importe = await _preparer(db_session, admin_isole, "ignore")
    import_id = importe.imp.id
    rendu = await tableau_service.set_reglages(
        db_session, org, import_id,
        {"criteres_par_categorie": {"Société": {"cotisation": "ignore", "assurance": "ignore", "chiffre_affaires": "ignore", "gerant": "bloquant"}}},
    )
    assert rendu["bareme"]["Société"]["gerant"] == "ignore"
    ligne = (await db_session.execute(select(TableauReglagesConseil).where(TableauReglagesConseil.organisation_id == org))).scalar_one()
    assert ligne.reglages["criteres_par_categorie"]["Société"]["gerant"] == "bloquant"

    contenu, _ = await tableau_service.export_rapport_complet(
        db_session, org, import_id, format_sortie="xlsx", scope="base", categorie="Société",
    )
    lignes = [[c.value for c in r] for f in openpyxl.load_workbook(io.BytesIO(contenu)) for r in f.iter_rows()]
    entete = next(ligne for ligne in lignes if "Gérant en règle" in ligne)
    societe = next(ligne for ligne in lignes if SOCIETE in ligne)
    assert societe[entete.index("Gérant en règle")] == "NON"
    assert societe[entete.index("Conclusion")] == "Non en règle"


def _releve(etat, **gerant):
    membre = {
        "numero_ordre": SOCIETE, "nom": "AUDIT SA", "categorie": "Société", "email": "a@example.cd",
        "associe_gerant": "KALALA André", "cotisation_etat": "payee", "assurance": True, "chiffre_affaires": True,
        "conclusion": verdict_engine.INSCRIT if etat == "en_regle" else verdict_engine.NON_INSCRIT,
        "gerant_situation": {"etat": etat, "nom": "KALALA MBUYI André", "numero_ordre": GERANT, "libelle": "", **gerant},
    }
    reglages = verdict_engine.TableauReglages.from_dict({"criteres_par_categorie": {"Société": {"gerant": "bloquant"}}})
    return releves.construire_releve(membre, exercice="2026", reglages=reglages, organisation="ONEC")


def test_le_message_nomme_le_gerant_dit_pourquoi_et_quoi_faire():
    releve = _releve("non_en_regle")
    whatsapp = releves.variables_whatsapp(releve)
    for texte in (releve.corps, releves.html_releve(releve).replace("&#x27;", "'"), " ".join(whatsapp.values())):
        assert "KALALA MBUYI André n'est pas en règle à titre personnel" in texte
        assert "sera revue dès que son associé gérant aura régularisé la sienne" in texte
    assert "*Associé gérant* _(KALALA MBUYI André)_ : *non en règle*" in whatsapp["resume"]
    en_regle = _releve("en_regle")
    assert "Associé gérant (KALALA MBUYI André) : en règle" in en_regle.corps
    assert "régularisé" not in en_regle.corps


def test_un_gerant_sorti_du_tableau_n_est_ni_le_destinataire_ni_invite_a_regulariser():
    corps = _releve("non_en_regle", sorti=True).corps
    assert "À l'attention de" not in corps and "régularisé" not in corps
    assert "ne figure plus au Tableau de l'Ordre" in corps and "associé gérant actuel" in corps

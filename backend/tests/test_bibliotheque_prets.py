"""Bibliothèque, lot 3 : lecteurs, prêts, retours et visites."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from app.modules.bibliotheque.services import regles
from app.modules.bibliotheque.services.calendrier import Calendrier, fin_de_journee, jour_local
from app.modules.bibliotheque.services.prets import evaluer_prolongation
from app.modules.bibliotheque.services.regles import EtatExemplaire, EtatLecteur, Regle, evaluer_pret, regle_applicable
from tests.biblio_outils import PUBLIC, avec_droits, creer_biblio, creer_expert, sql

pytestmark = pytest.mark.asyncio

INSTANT = datetime(2027, 1, 11, 9, 0, tzinfo=timezone.utc)  # un lundi
MOTIF = "Accord du responsable de salle"


# --- evaluer_pret : un cas par code -------------------------------------------


def _codes(lecteur=None, regles_=regles.REGLES_DEFAUT, **exemplaire) -> list[tuple[str, str]]:
    livre = EtatExemplaire(id=1, code="BIB-00001", titre="Audit", **exemplaire)
    lecteur = lecteur or EtatLecteur(profil="EXPERT")
    return [(s.code, s.effet) for s in evaluer_pret(lecteur, [livre], regles_, INSTANT)]


@pytest.mark.parametrize(
    "exemplaire, attendu",
    [
        ({}, []),
        ({"pret_ouvert_id": 7}, [("EXEMPLAIRE_DEJA_PRETE", "DEFINITIF")]),
        ({"statut": "RETIRE"}, [("EXEMPLAIRE_RETIRE", "DEFINITIF")]),
        ({"format": "ELECTRONIQUE"}, [("EXEMPLAIRE_ELECTRONIQUE", "DEFINITIF")]),
        ({"statut": "PERDU"}, [("EXEMPLAIRE_PERDU", "A_RETROUVER")]),
        ({"type_ouvrage": "REFERENCE"}, [("CONSULTATION_SUR_PLACE", "DEROGEABLE")]),
        ({"pret_autorise": False}, [("CONSULTATION_SUR_PLACE", "DEROGEABLE")]),
        ({"statut": "EN_REPARATION"}, [("EXEMPLAIRE_EN_REPARATION", "DEROGEABLE")]),
        ({"reserve_a_un_autre": True}, [("RESERVE_AUTRE_LECTEUR", "DEROGEABLE")]),
        ({"deja_emprunte": True}, [("DEJA_EMPRUNTE", "AVERTISSEMENT")]),
    ],
)
async def test_codes_de_l_exemplaire(exemplaire, attendu):
    assert _codes(**exemplaire) == attendu


@pytest.mark.parametrize(
    "lecteur, attendu",
    [
        ({"suspendu_jusqu_au": INSTANT + timedelta(days=1)}, [("LECTEUR_SUSPENDU", "DEROGEABLE")]),
        ({"suspendu_jusqu_au": INSTANT - timedelta(days=1)}, []),
        ({"nb_retards": 1}, [("LECTEUR_EN_RETARD", "DEROGEABLE")]),
        ({"a_un_contact": False}, [("FICHE_INCOMPLETE", "AVERTISSEMENT")]),
        ({"types_en_cours": ("STANDARD",) * 2}, []),
        ({"types_en_cours": ("STANDARD",) * 3}, [("QUOTA_ATTEINT", "DEROGEABLE")]),
    ],
)
async def test_codes_du_lecteur(lecteur, attendu):
    assert _codes(EtatLecteur(profil="EXPERT", **lecteur)) == attendu


async def test_meme_lecteur_propose_la_prolongation():
    livre = EtatExemplaire(id=1, code="BIB-00001", titre="Audit", pret_ouvert_id=7, prete_au_meme_lecteur=True)
    situation, = evaluer_pret(EtatLecteur(profil="EXPERT"), [livre], regles.REGLES_DEFAUT, INSTANT)
    assert situation.pret_id == 7 and "prolongez" in situation.message


async def test_quota_compte_les_livres_de_la_demande():
    livres = [EtatExemplaire(id=i, code=f"BIB-{i}", titre="T") for i in (1, 2, 3)]
    situations = evaluer_pret(EtatLecteur(profil="STAGIAIRE"), livres, regles.REGLES_DEFAUT, INSTANT)
    assert [(s.code, s.exemplaire_id) for s in situations] == [("QUOTA_ATTEINT", 3)]


async def test_regle_la_plus_precise_l_emporte():
    generale, revues = Regle(None, None, 9, 9, 9, 9), Regle(None, "REVUE", 8, 3, 0, 0)
    expert, expert_revue = Regle("EXPERT", None, 3, 14, 1, 2), Regle("EXPERT", "REVUE", 5, 7, 0, 0)
    toutes = [generale, revues, expert, expert_revue]
    assert regle_applicable(toutes, "EXPERT", "REVUE") is expert_revue
    assert regle_applicable(toutes, "EXPERT", "STANDARD") is expert
    assert regle_applicable(toutes, "STAGIAIRE", "REVUE") is revues
    assert regle_applicable(toutes, "STAGIAIRE", "STANDARD") is generale
    # Trois livres pris n'empêchent pas une revue, qui a sa propre règle.
    lecteur = EtatLecteur(profil="EXPERT", types_en_cours=("STANDARD",) * 3)
    assert _codes(lecteur, toutes, type_ouvrage="REVUE") == []
    assert _codes(lecteur, toutes) == [("QUOTA_ATTEINT", "DEROGEABLE")]


# --- Calendrier ---------------------------------------------------------------


async def test_echeance_en_fin_de_journee_a_kinshasa():
    echeance = Calendrier.creer([1, 2, 3, 4, 5]).echeance(INSTANT, 14)
    assert echeance == datetime(2027, 1, 25, 22, 59, 59, tzinfo=timezone.utc)
    # 23 h 30 en temps universel, c'est déjà le lendemain à Kinshasa.
    assert jour_local(datetime(2027, 1, 11, 23, 30, tzinfo=timezone.utc)) == date(2027, 1, 12)


async def test_echeance_repoussee_par_une_fermeture_ou_un_week_end():
    ferme = Calendrier.creer([1, 2, 3, 4, 5], [(date(2027, 1, 25), date(2027, 1, 28))])
    assert jour_local(ferme.echeance(INSTANT, 14)) == date(2027, 1, 29)
    # Fermé jusqu'au vendredi : le lundi suivant.
    ferme = Calendrier.creer([1, 2, 3, 4, 5], [(date(2027, 1, 25), date(2027, 1, 29))])
    assert jour_local(ferme.echeance(INSTANT, 14)) == date(2027, 2, 1)
    # Un samedi passe au lundi ; toujours fermé, le calcul s'arrête quand même.
    assert jour_local(Calendrier.creer([1, 2, 3, 4, 5]).echeance(INSTANT, 5)) == date(2027, 1, 18)
    assert Calendrier.creer([]).echeance(INSTANT, 1) == fin_de_journee(date(2027, 1, 12))


async def test_fermeture_prise_en_compte_par_l_api(biblio):
    await biblio.appel("PUT", "/reglages", attendu=200, json={"jours_ouverture": [1, 2, 3, 4, 5, 6, 7]})
    lecteur = await biblio.impetrant()
    prevue = jour_local(datetime.now(timezone.utc)) + timedelta(days=7)
    fermeture = {"du": str(prevue), "au": str(prevue + timedelta(days=2)), "motif": "Inventaire"}
    creee = (await biblio.appel("POST", "/fermetures", attendu=201, json=fermeture)).json()
    bon = await biblio.preter(lecteur["id"], (await biblio.exemplaire())["id"])
    echeance = datetime.fromisoformat(bon["prets"][0]["echeance"])
    assert jour_local(echeance) == prevue + timedelta(days=3)
    await biblio.appel("DELETE", f"/fermetures/{creee['id']}", attendu=204)
    assert await biblio.lire("/fermetures") == []


# --- Prêter -------------------------------------------------------------------


async def test_pret_d_un_membre_sans_fiche(async_engine, biblio):
    expert = await creer_expert(async_engine, nom_denomination="TSHIBANGU Rose")
    un, deux = await biblio.exemplaire("Audit"), await biblio.exemplaire("Fiscalité")
    trouve, = await biblio.lire("/lecteurs/recherche", q=expert["numero_ordre"])
    assert trouve["id"] is None and trouve["profil"] == "EXPERT"
    corps = {"expert_id": expert["id"], "exemplaire_ids": [un["id"], deux["id"]]}
    vu = (await biblio.appel("POST", "/prets/evaluer", attendu=200, json=corps)).json()
    assert vu["accorde"] and vu["lecteur"]["nom"] == "TSHIBANGU Rose" and len(vu["livres"]) == 2
    assert (await biblio.lire("/lecteurs"))["total"] == 0, "L'aperçu ne crée pas la fiche."
    bon = (await biblio.appel("POST", "/prets", attendu=201, json=corps)).json()
    assert bon["numero_bon"].startswith("BIB-20") and bon["numero_bon"].endswith("-00001")
    assert {p["numero_bon"] for p in bon["prets"]} == {bon["numero_bon"]}
    fiche, = await sql(
        async_engine, "SELECT nom, email, telephone, profil FROM biblio_lecteurs WHERE organisation_id = :o", o=biblio.org_id
    )
    assert tuple(fiche) == (None, None, None, "EXPERT"), "Nom et contact ne sont pas recopiés."
    pdf = await biblio.appel("GET", f"/bons/{bon['numero_bon']}", attendu=200)
    assert pdf.content.startswith(b"%PDF")
    assert (await biblio.lire(f"/ouvrages/{un['ouvrage_id']}"))["disponibilite"] == "PRETE"
    assert (await biblio.lire("/ouvrages", disponible=True))["total"] == 0


async def test_deux_prets_simultanes_un_seul_reussit(biblio):
    exemplaire = await biblio.exemplaire()
    lecteurs = [await biblio.impetrant(f"Lecteur {i}") for i in range(4)]
    reponses = await asyncio.gather(*(
        biblio.appel("POST", "/prets", json={"lecteur_id": l["id"], "exemplaire_ids": [exemplaire["id"]]}) for l in lecteurs
    ))
    assert sorted(r.status_code for r in reponses) == [201, 409, 409, 409]
    refus = next(r for r in reponses if r.status_code == 409).json()["detail"]
    assert refus["code"] == "PRET_REFUSE" and [b["code"] for b in refus["blocages"]] == ["EXEMPLAIRE_DEJA_PRETE"]


async def test_double_validation_et_quota_sous_concurrence(biblio):
    lecteur = await biblio.impetrant()
    un, deux = await biblio.exemplaire("Un"), await biblio.exemplaire("Deux")
    # Le même envoi deux fois, puis deux livres différents pour un quota de 1.
    corps = {"lecteur_id": lecteur["id"], "exemplaire_ids": [un["id"]]}
    reponses = await asyncio.gather(*(biblio.appel("POST", "/prets", json=corps) for _ in range(2)))
    assert sorted(r.status_code for r in reponses) == [201, 409]
    await biblio.rendre(un["code_inventaire"])
    reponses = await asyncio.gather(*(
        biblio.appel("POST", "/prets", json={"lecteur_id": lecteur["id"], "exemplaire_ids": [e["id"]]}) for e in (un, deux)
    ))
    assert sorted(r.status_code for r in reponses) == [201, 409]
    assert (await biblio.lire("/prets", ouverts=True))["total"] == 1


async def test_derogation_exige_permission_et_motif(async_engine, biblio):
    lecteur = await biblio.impetrant()
    reference = await biblio.exemplaire("Code OHADA", type_ouvrage="REFERENCE")
    agent = await avec_droits(async_engine, biblio, "bibliotheque.prets", "bibliotheque.view")
    refus = await agent.preter(lecteur["id"], reference["id"], attendu=409)
    assert [b["code"] for b in refus["detail"]["blocages"]] == ["CONSULTATION_SUR_PLACE"]
    corps = {"lecteur_id": lecteur["id"], "exemplaire_ids": [reference["id"]]}
    assert not (await agent.appel("POST", "/prets/evaluer", json=corps)).json()["derogation_possible"]
    interdit = await agent.preter(lecteur["id"], reference["id"], attendu=403, derogation_motif=MOTIF)
    assert interdit["detail"]["code"] == "DEROGATION_INTERDITE"
    chef = await avec_droits(async_engine, biblio, "bibliotheque.prets", "bibliotheque.deroger")
    await chef.preter(lecteur["id"], reference["id"], attendu=422, derogation_motif="court")
    await chef.preter(lecteur["id"], reference["id"], attendu=422, derogation_motif="  a          ")
    bon = await chef.preter(lecteur["id"], reference["id"], derogation_motif=MOTIF)
    assert bon["prets"][0]["derogation_motif"] == MOTIF
    ligne = (await biblio.lire("/journal", action="pret.creer"))["items"][0]
    assert ligne["details"]["derogation"] == ["CONSULTATION_SUR_PLACE"] and MOTIF not in str(ligne)


async def test_derogation_sans_effet_sur_un_blocage_definitif(biblio):
    exemplaire = await biblio.exemplaire()
    await biblio.preter((await biblio.impetrant("ALPHA"))["id"], exemplaire["id"])
    autre = await biblio.impetrant("BETA")
    refus = await biblio.preter(autre["id"], exemplaire["id"], attendu=409, derogation_motif=MOTIF)
    assert refus["detail"]["code"] == "PRET_REFUSE"


async def test_lecteur_en_retard_bloque_puis_libere_au_retour(async_engine, biblio):
    await biblio.regle()
    lecteur = await biblio.impetrant()
    un, deux = await biblio.exemplaire("Un"), await biblio.exemplaire("Deux")
    pret = (await biblio.preter(lecteur["id"], un["id"]))["prets"][0]
    await sql(
        async_engine,
        "UPDATE biblio_prets SET sorti_le = now() - interval '20 days', echeance = now() - interval '3 days' WHERE id = :i",
        i=pret["id"],
    )
    refus = await biblio.preter(lecteur["id"], deux["id"], attendu=409)
    assert [b["code"] for b in refus["detail"]["blocages"]] == ["LECTEUR_EN_RETARD"]
    retards = await biblio.lire("/prets", en_retard=True)
    assert retards["total"] == 1 and retards["items"][0]["jours_de_retard"] == 3
    assert (await biblio.lire("/stats"))["en_retard"] == 1
    retour = await biblio.rendre(un["code_inventaire"])
    assert retour["pret"]["jours_de_retard"] == 3 and not retour["pret"]["en_retard"]
    await biblio.preter(lecteur["id"], deux["id"])


# --- Rendre -------------------------------------------------------------------


async def test_retour_simple_par_jeton(biblio):
    emplacement = (await biblio.appel("POST", "/emplacements", attendu=201, json={"armoire": "A", "etagere": "2"})).json()
    exemplaire = await biblio.exemplaire(exemplaire={"emplacement_id": emplacement["id"]})
    await biblio.preter((await biblio.impetrant())["id"], exemplaire["id"])
    retour = await biblio.rendre(f"https://biblio.example.com/b/{exemplaire['jeton']}")
    assert retour["situation"] == "RENDU" and retour["emplacement"] == "Armoire A, étagère 2"
    assert retour["pret"]["statut"] == "RENDU" and retour["pret"]["etat_retour"] == "BON"


async def test_retour_d_un_livre_non_prete(biblio):
    exemplaire = await biblio.exemplaire()
    retour = await biblio.rendre(exemplaire["code_inventaire"])
    assert retour["situation"] == "NON_PRETE" and retour["message"] == "Ce livre n'était pas prêté."
    assert (await biblio.lire(f"/scan/{exemplaire['code_inventaire']}"))["exemplaire"]["vu_le"]
    await biblio.rendre("BIB-99999", attendu=404)


async def test_retour_abime_demande_un_commentaire_et_une_suite(biblio):
    exemplaire = await biblio.exemplaire()
    code = exemplaire["code_inventaire"]
    await biblio.preter((await biblio.impetrant())["id"], exemplaire["id"])
    assert (await biblio.rendre(code, attendu=422, etat="ABIME"))["detail"]["code"] == "ETAT_DEGRADE"
    await biblio.rendre(code, attendu=422, etat="ABIME", commentaire="Pages arrachées")
    retour = await biblio.rendre(code, etat="ABIME", commentaire="Pages arrachées", suite="REPARATION")
    assert retour["pret"]["observations"] == "Pages arrachées"
    scan = await biblio.lire(f"/scan/{code}")
    assert (scan["exemplaire"]["statut"], scan["exemplaire"]["etat"]) == ("EN_REPARATION", "ABIME")


async def test_retour_en_litige_puis_clos(biblio):
    exemplaire = await biblio.exemplaire()
    code = exemplaire["code_inventaire"]
    pret = (await biblio.preter((await biblio.impetrant())["id"], exemplaire["id"]))["prets"][0]
    retour = await biblio.rendre(code, etat="ABIME", commentaire="Conteste le dommage", suite="LITIGE")
    assert retour["situation"] == "LITIGE" and retour["pret"]["statut"] == "LITIGE"
    clos = (await biblio.appel("POST", f"/prets/{pret['id']}/litige", attendu=200, json={"action": "RETROUVE"})).json()
    assert (clos["statut"], clos["etat_retour"]) == ("RENDU", "ABIME")


async def test_date_de_retour_anterieure(async_engine, biblio):
    exemplaire = await biblio.exemplaire()
    code = exemplaire["code_inventaire"]
    pret = (await biblio.preter((await biblio.impetrant())["id"], exemplaire["id"]))["prets"][0]
    await sql(async_engine, "UPDATE biblio_prets SET sorti_le = now() - interval '5 days' WHERE id = :i", i=pret["id"])
    jour = jour_local(datetime.now(timezone.utc))
    assert (await biblio.rendre(code, attendu=422, rendu_le=str(jour + timedelta(days=1))))["detail"]["code"] == "DATE_FUTURE"
    refus = await biblio.rendre(code, attendu=422, rendu_le=str(jour - timedelta(days=6)))
    assert refus["detail"]["code"] == "DATE_AVANT_SORTIE"
    retour = await biblio.rendre(code, rendu_le=str(jour - timedelta(days=2)))
    assert jour_local(datetime.fromisoformat(retour["pret"]["rendu_le"])) == jour - timedelta(days=2)
    assert (await biblio.lire("/journal", action="pret.rendre"))["items"][0]["details"]["date_saisie"] is True


async def test_perte_reglement_et_livre_retrouve(biblio):
    exemplaire = await biblio.exemplaire(exemplaire={"prix": "40.00"})
    code = exemplaire["code_inventaire"]
    lecteur = await biblio.impetrant()
    pret = (await biblio.preter(lecteur["id"], exemplaire["id"]))["prets"][0]
    chemin = f"/prets/{pret['id']}/perte"
    perdu = (await biblio.appel("POST", chemin, attendu=200, json={})).json()
    assert perdu["statut"] == "PERDU" and perdu["dossier_perte"]["montant"] == "40.00" and not perdu["dossier_perte"]["clos_le"]
    refus = await biblio.preter(lecteur["id"], exemplaire["id"], attendu=409, derogation_motif=MOTIF)
    assert refus["detail"]["blocages"][0]["code"] == "EXEMPLAIRE_PERDU"
    incomplet = await biblio.appel("POST", chemin, attendu=422, json={"mode_reglement": "REMBOURSEMENT"})
    assert incomplet.json()["detail"]["code"] == "REGLEMENT_INCOMPLET"
    regle = {"mode_reglement": "REMBOURSEMENT", "reference_recu": "REC-2027-0012"}
    assert (await biblio.appel("POST", chemin, attendu=200, json=regle)).json()["dossier_perte"]["clos_le"]
    await biblio.appel("POST", chemin, attendu=409, json=regle)
    retour = await biblio.rendre(code)
    assert retour["situation"] == "RETROUVE" and retour["pret"]["statut"] == "RENDU"
    await biblio.preter(lecteur["id"], exemplaire["id"])


async def test_livre_prete_ni_retire_ni_declare_perdu_a_la_main(biblio):
    exemplaire = await biblio.exemplaire()
    await biblio.preter((await biblio.impetrant())["id"], exemplaire["id"])
    for methode, chemin, corps in (
        ("POST", f"/exemplaires/{exemplaire['id']}/retrait", {"motif": "DON"}),
        ("PATCH", f"/exemplaires/{exemplaire['id']}", {"statut": "PERDU"}),
    ):
        assert (await biblio.appel(methode, chemin, attendu=409, json=corps)).json()["detail"]["code"] == "EXEMPLAIRE_DEJA_PRETE"


# --- Prolonger ----------------------------------------------------------------


async def test_evaluer_prolongation():
    libre = {"retard": False, "suspendu": False, "reserve": False, "nb_prolongations": 0, "maximum": 1}
    assert evaluer_prolongation(**libre) == []
    for change, code in (
        ({"nb_prolongations": 1}, "PROLONGATIONS_EPUISEES"), ({"reserve": True}, "RESERVE_AUTRE_LECTEUR"),
        ({"retard": True}, "PRET_EN_RETARD"), ({"suspendu": True}, "LECTEUR_SUSPENDU"),
    ):
        assert [s.code for s in evaluer_prolongation(**{**libre, **change})] == [code]


async def test_prolongation_part_de_l_ancienne_echeance(biblio):
    await biblio.regle()
    await biblio.appel("PUT", "/reglages", attendu=200, json={"jours_ouverture": [1, 2, 3, 4, 5, 6, 7]})
    exemplaire = await biblio.exemplaire()
    pret = (await biblio.preter((await biblio.impetrant())["id"], exemplaire["id"]))["prets"][0]
    apres = (await biblio.appel("POST", f"/prets/{pret['id']}/prolonger", attendu=200, json={})).json()
    ecart = datetime.fromisoformat(apres["echeance"]) - datetime.fromisoformat(pret["echeance"])
    assert ecart == timedelta(days=14) and apres["nb_prolongations"] == 1
    refus = await biblio.appel("POST", f"/prets/{pret['id']}/prolonger", attendu=409, json={})
    assert refus.json()["detail"]["blocages"][0]["code"] == "PROLONGATIONS_EPUISEES"
    await biblio.appel("POST", f"/prets/{pret['id']}/prolonger", attendu=200, json={"derogation_motif": MOTIF})


# --- Lecteurs -----------------------------------------------------------------


async def test_societe_et_membre_inactif_non_emprunteurs(async_engine, biblio):
    societe = await creer_expert(async_engine, nom_denomination="CABINET ZOLA SARL", type_ec="SEC")
    inactif = await creer_expert(async_engine, nom_denomination="ZOLA Ancien", active=False)
    assert await biblio.lire("/lecteurs/recherche", q="zola") == []
    refus = await biblio.appel("POST", "/lecteurs", attendu=422, json={"expert_id": societe["id"]})
    assert refus.json()["detail"]["code"] == "SOCIETE_NON_EMPRUNTEUR"
    assert inactif


async def test_recherche_sans_accent_ni_ordre_le_plus_proche_d_abord(async_engine, biblio):
    await creer_expert(async_engine, nom_denomination="KALONJI Désiré")
    await creer_expert(async_engine, nom_denomination="MUTOMBO Désiré KALONJI")
    noms = [l["nom"] for l in await biblio.lire("/lecteurs/recherche", q="desire kalonji")]
    assert set(noms) == {"MUTOMBO Désiré KALONJI", "KALONJI Désiré"}
    noms = [l["nom"] for l in await biblio.lire("/lecteurs/recherche", q="kalonji desire")]
    assert noms[0] == "KALONJI Désiré"


async def test_stagiaire_reconnu(async_engine, biblio):
    stagiaire = await creer_expert(async_engine, statut_professionnel="Stagiaire")
    lecteur = (await biblio.appel("POST", "/lecteurs", attendu=201, json={"expert_id": stagiaire["id"]})).json()
    assert lecteur["profil"] == "STAGIAIRE"
    # Fiche d'origine complète : rien ne s'y corrige d'ici.
    await biblio.appel("PATCH", f"/lecteurs/{lecteur['id']}", attendu=409, json={"email": "autre@example.com"})
    await biblio.appel("PATCH", f"/lecteurs/{lecteur['id']}", attendu=409, json={"nom": "Autre"})


async def test_email_d_impetrant_unique_sans_casse(biblio):
    await biblio.impetrant("Anne", email="Anne.K@example.com")
    double = {"nom": "Autre Anne", "email": "anne.k@EXAMPLE.com", "telephone": "+243811111111"}
    assert (await biblio.appel("POST", "/lecteurs", attendu=409, json=double)).json()["detail"]["code"] == "EMAIL_EXISTANT"
    await biblio.appel("POST", "/lecteurs", attendu=422, json={"nom": "Sans contact"})


async def test_suspension(biblio):
    lecteur = await biblio.impetrant()
    exemplaire = await biblio.exemplaire()
    demain = str(jour_local(datetime.now(timezone.utc)) + timedelta(days=1))
    chemin = f"/lecteurs/{lecteur['id']}/suspension"
    await biblio.appel("POST", chemin, attendu=422, json={"jusqu_au": demain})
    assert (await biblio.appel("POST", chemin, attendu=200, json={"jusqu_au": demain, "motif": "Livre abîmé"})).json()["suspendu"]
    refus = await biblio.preter(lecteur["id"], exemplaire["id"], attendu=409)
    assert refus["detail"]["blocages"][0]["code"] == "LECTEUR_SUSPENDU"
    assert (await biblio.lire("/lecteurs", suspendus=True))["total"] == 1
    assert not (await biblio.appel("POST", chemin, attendu=200, json={})).json()["suspendu"]
    await biblio.preter(lecteur["id"], exemplaire["id"])


@pytest.mark.parametrize("fiche_existante", [False, True])
async def test_rattachement_garde_l_historique(async_engine, biblio, fiche_existante):
    await biblio.regle()
    expert = await creer_expert(async_engine, nom_denomination="KABEYA Anne")
    lecteur = await biblio.impetrant()
    un, deux = await biblio.exemplaire("Un"), await biblio.exemplaire("Deux")
    await biblio.preter(lecteur["id"], un["id"])
    if fiche_existante:
        await biblio.appel("POST", "/prets", attendu=201, json={"expert_id": expert["id"], "exemplaire_ids": [deux["id"]]})
    membre = (
        await biblio.appel("POST", f"/lecteurs/{lecteur['id']}/rattacher", attendu=200, json={"expert_id": expert["id"]})
    ).json()
    assert membre["profil"] == "EXPERT" and membre["numero_ordre"] == expert["numero_ordre"]
    assert membre["prets_ouverts"] == (2 if fiche_existante else 1)
    assert (await biblio.lire("/lecteurs"))["total"] == 1
    await biblio.appel("POST", f"/lecteurs/{membre['id']}/rattacher", attendu=409, json={"expert_id": expert["id"]})


async def test_prets_et_lecteurs_cloisonnes(async_engine, app_client, biblio):
    lecteur, exemplaire = await biblio.impetrant("WEMBO Unique"), await biblio.exemplaire()
    bon = await biblio.preter(lecteur["id"], exemplaire["id"])
    autre = await creer_biblio(async_engine, app_client)
    mien = await autre.exemplaire()
    for chemin in (f"/lecteurs/{lecteur['id']}", f"/prets/{bon['prets'][0]['id']}", f"/bons/{bon['numero_bon']}"):
        await autre.appel("GET", chemin, attendu=404)
    assert (await autre.lire("/prets"))["total"] == 0 and (await autre.lire("/lecteurs"))["total"] == 0
    assert await autre.lire("/lecteurs/recherche", q="wembo unique") == []
    await autre.preter(lecteur["id"], mien["id"], attendu=404)
    await autre.preter((await autre.impetrant())["id"], exemplaire["id"], attendu=404)
    await autre.rendre(exemplaire["code_inventaire"])  # le BIB-00001 de cet autre conseil
    assert (await biblio.lire(f"/prets/{bon['prets'][0]['id']}"))["statut"] == "EN_COURS"


async def test_registre_cherche_par_lecteur_titre_et_bon(async_engine, biblio):
    expert = await creer_expert(async_engine, nom_denomination="LUKUSA Désiré")
    exemplaire = await biblio.exemplaire("Contrôle de gestion")
    corps = {"expert_id": expert["id"], "exemplaire_ids": [exemplaire["id"]]}
    bon = (await biblio.appel("POST", "/prets", attendu=201, json=corps)).json()
    for q in ("desire lukusa", "controle", bon["numero_bon"], exemplaire["code_inventaire"], "gestion lukusa"):
        assert (await biblio.lire("/prets", q=q))["total"] == 1, q
    assert (await biblio.lire("/prets", q="inconnu"))["total"] == 0


# --- Visites et consultations -------------------------------------------------


async def test_visite_publique_meme_reponse_connu_ou_non(async_engine, app_client, biblio):
    expert = await creer_expert(async_engine, nom_denomination="SECRET Nom")
    chemin = f"{PUBLIC}/{biblio.slug}/visites"
    reponses = [
        await app_client.post(chemin, json={"identifiant": qui, "motif": "LECTURE"})
        for qui in (expert["numero_ordre"], expert["email"].upper(), "inconnu@example.com", "EC/00.00000")
    ]
    assert {(r.status_code, r.text) for r in reponses} == {(200, '{"message":"Merci, votre visite est enregistrée."}')}
    visites = await biblio.lire("/visites")
    # Le numéro puis l'e-mail désignent la même personne : une seule visite.
    assert visites["total"] == 3
    assert sorted((v["a_verifier"], bool(v["lecteur"])) for v in visites["items"]) == [(False, True), (True, False), (True, False)]
    connue = next(v for v in visites["items"] if v["lecteur"])
    assert connue["identifiant_saisi"] is None and connue["source"] == "QR"
    journal = await biblio.lire("/journal", action="visite.creer")
    assert "inconnu@example.com" not in str(journal)


async def test_visite_une_fois_par_tranche_de_deux_heures(async_engine, biblio):
    lecteur = await biblio.impetrant()
    corps = {"lecteur_id": lecteur["id"], "motif": "LECTURE"}
    reponses = await asyncio.gather(*(biblio.appel("POST", "/visites", attendu=201, json=corps) for _ in range(3)))
    assert sorted(r.json()["nouvelle"] for r in reponses) == [False, False, True]
    await sql(async_engine, "UPDATE biblio_visites SET visite_le = visite_le - interval '2 hours 1 minute' WHERE organisation_id = :o", o=biblio.org_id)
    assert (await biblio.appel("POST", "/visites", attendu=201, json=corps)).json()["nouvelle"]
    # Saisie après une coupure, avec sa date réelle.
    hier = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    passee = (await biblio.appel("POST", "/visites", attendu=201, json={**corps, "visite_le": hier})).json()
    assert passee["nouvelle"]
    demain = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    await biblio.appel("POST", "/visites", attendu=422, json={**corps, "visite_le": demain})


async def test_visite_a_verifier_puis_reconnue(biblio):
    visite = (await biblio.appel("POST", "/visites", attendu=201, json={"identifiant": "kabeya", "motif": "AUTRE"})).json()["visite"]
    assert visite["a_verifier"] and visite["identifiant_saisi"] == "kabeya"
    lecteur = await biblio.impetrant()
    corrigee = (await biblio.appel("PATCH", f"/visites/{visite['id']}", attendu=200, json={"lecteur_id": lecteur["id"]})).json()
    assert not corrigee["a_verifier"] and corrigee["identifiant_saisi"] is None and corrigee["lecteur"]["id"] == lecteur["id"]


async def test_visites_publiques_fermees(app_client, biblio):
    salle = (await app_client.get(f"{PUBLIC}/{biblio.slug}/salle")).json()
    assert salle["nom"] == "Conseil de test" and salle["visites_ouvertes"] and salle["conservation_mois"] == 12
    await biblio.appel("PUT", "/reglages", attendu=200, json={"visites_publiques": False})
    refus = await app_client.post(f"{PUBLIC}/{biblio.slug}/visites", json={"identifiant": "abc", "motif": "LECTURE"})
    assert refus.status_code == 404


async def test_consultation_sur_place(async_engine, biblio):
    exemplaire = await biblio.exemplaire()
    vu = (await biblio.appel("POST", "/consultations", attendu=201, json={"code": exemplaire["jeton"]})).json()
    assert vu["code_inventaire"] == exemplaire["code_inventaire"]
    assert (await sql(async_engine, "SELECT count(*) FROM biblio_consultations WHERE organisation_id = :o", o=biblio.org_id))[0][0] == 1


async def test_regles_reglables(biblio):
    regles_ = await biblio.lire("/regles")
    assert {r["profil"]: (r["max_prets"], r["duree_jours"], r["max_prolongations"], r["max_reservations"]) for r in regles_} == {
        "EXPERT": (3, 14, 1, 2), "STAGIAIRE": (2, 14, 1, 2), "IMPETRANT": (1, 7, 0, 1),
    }
    await biblio.appel("PUT", "/regles", attendu=422, json={"regles": [regles_[0], regles_[0]]})
    regles_[0]["max_prets"] = 4
    assert (await biblio.appel("PUT", "/regles", attendu=200, json={"regles": regles_})).json()[0]["max_prets"] == 4


async def test_litige_garde_la_date_ou_le_livre_a_ete_rapporte(biblio, async_engine):
    exemplaire = await biblio.exemplaire()
    pret = (await biblio.preter((await biblio.impetrant())["id"], exemplaire["id"]))["prets"][0]
    await sql(async_engine, "UPDATE biblio_prets SET sorti_le = now() - interval '20 days' WHERE id = :id", id=pret["id"])
    rapporte = jour_local(datetime.now(timezone.utc)) - timedelta(days=10)
    await biblio.rendre(exemplaire["code_inventaire"], suite="LITIGE", commentaire="Conteste", rendu_le=rapporte.isoformat())
    clos = (await biblio.appel("POST", f"/prets/{pret['id']}/litige", attendu=200, json={"action": "RETROUVE"})).json()
    assert jour_local(datetime.fromisoformat(clos["rendu_le"])) == rapporte


async def test_journal_ne_nomme_pas_l_emprunteur(biblio):
    exemplaire = await biblio.exemplaire()
    lecteur = await biblio.impetrant()
    await biblio.preter(lecteur["id"], exemplaire["id"])
    await biblio.appel("POST", "/reservations", attendu=201, json={
        "lecteur_id": (await biblio.impetrant("MBALA Jean"))["id"], "ouvrage_id": exemplaire["ouvrage_id"],
    })
    for action in ("pret.creer", "reservation.creer"):
        ligne = (await biblio.lire("/journal", action=action))["items"][0]
        assert "lecteur_id" not in ligne["details"], ligne


async def test_lecteur_trouve_par_son_telephone(biblio, async_engine):
    fin = f"81{uuid.uuid4().int % 10**7:07d}"
    impetrant = await biblio.impetrant(telephone=f"+243 {fin[:3]} {fin[3:6]} {fin[6:]}")
    membre = await creer_expert(async_engine, telephone=f"0{fin}")
    for saisie in (f"0{fin}", f"+243{fin}", f"0{fin[:3]} {fin[3:]}"):
        trouves = await biblio.lire("/lecteurs/recherche", q=saisie)
        assert {t["id"] for t in trouves if t["id"]} == {impetrant["id"]}, saisie
        assert {t["expert_id"] for t in trouves if t["expert_id"]} == {membre["id"]}, saisie
    assert [l["id"] for l in (await biblio.lire("/lecteurs", q=f"0{fin}"))["items"]] == [impetrant["id"]]


async def test_visite_publique_avec_caracteres_de_controle(biblio):
    for saisie in ("abc\u0001def", "abc\u0000xyz"):
        reponse = await biblio.client.post(f"{PUBLIC}/{biblio.slug}/visites", json={"identifiant": saisie, "motif": "LECTURE"})
        assert reponse.status_code == 200, reponse.text
    await biblio.appel("GET", "/rapports/visites", attendu=200, params={"format": "xlsx"})

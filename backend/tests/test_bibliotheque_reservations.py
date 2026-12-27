"""Bibliothèque, lot 4 : réservations, rappels et conservation."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.bibliotheque.services import conservation, rappels, taches
from app.modules.bibliotheque.services.calendrier import Calendrier, jour_local
from tests.biblio_outils import sql

pytestmark = pytest.mark.asyncio


def sessions(engine):
    return async_sessionmaker(bind=engine, expire_on_commit=False, class_=AsyncSession)


async def reserver(biblio, lecteur: dict, ouvrage_id: int, attendu: int = 201) -> dict:
    corps = {"lecteur_id": lecteur["id"], "ouvrage_id": ouvrage_id}
    return (await biblio.appel("POST", "/reservations", attendu=attendu, json=corps)).json()


async def statut(biblio, reservation: dict) -> str:
    lignes = (await biblio.lire("/reservations", limit=200))["items"]
    return next(r["statut"] for r in lignes if r["id"] == reservation["id"])


# --- Réservations -------------------------------------------------------------


async def test_file_dans_l_ordre_et_livre_mis_de_cote_au_retour(biblio):
    exemplaire = await biblio.exemplaire()
    code, ouvrage = exemplaire["code_inventaire"], exemplaire["ouvrage_id"]
    alpha, beta, gamma = [await biblio.impetrant(n) for n in ("ALPHA Un", "BETA Deux", "GAMMA Trois")]
    await biblio.preter(alpha["id"], exemplaire["id"])
    premiere, seconde = await reserver(biblio, beta, ouvrage), await reserver(biblio, gamma, ouvrage)
    assert (premiere["statut"], premiere["rang"], seconde["rang"]) == ("EN_ATTENTE", 1, 2)
    assert (await reserver(biblio, beta, ouvrage, 409))["detail"]["code"] in ("DEJA_RESERVE", "QUOTA_RESERVATIONS")

    retour = await biblio.rendre(code)
    assert retour["reserve_pour"] == "BETA Deux"
    assert await statut(biblio, premiere) == "DISPONIBLE"
    assert (await biblio.lire(f"/ouvrages/{ouvrage}"))["disponibilite"] == "RESERVE"
    assert (await biblio.lire("/ouvrages", disponible=True))["total"] == 0
    assert (await biblio.lire("/stats"))["reservations_a_servir"] == 1
    # Le lecteur est prévenu, une fois.
    assert [(m["to_email"], m["subject"]) for m in biblio.envois] == [
        (beta["email"], "Bibliothèque : votre livre réservé vous attend")
    ]
    refus = await biblio.preter(gamma["id"], exemplaire["id"], attendu=409)
    assert refus["detail"]["blocages"][0]["code"] == "RESERVE_AUTRE_LECTEUR"
    await biblio.preter(beta["id"], exemplaire["id"])
    assert await statut(biblio, premiere) == "HONOREE" and await statut(biblio, seconde) == "EN_ATTENTE"


async def test_derogation_sur_un_livre_reserve_garde_la_place(biblio):
    exemplaire = await biblio.exemplaire()
    alpha, beta = await biblio.impetrant("ALPHA"), await biblio.impetrant("BETA")
    reservation = await reserver(biblio, alpha, exemplaire["ouvrage_id"])
    assert reservation["statut"] == "DISPONIBLE", "Un livre libre est mis de côté tout de suite."
    await biblio.preter(beta["id"], exemplaire["id"], derogation_motif="Urgence validée par le responsable")
    assert await statut(biblio, reservation) == "EN_ATTENTE"
    await biblio.rendre(exemplaire["code_inventaire"])
    assert await statut(biblio, reservation) == "DISPONIBLE"


async def test_reservation_expiree_sert_le_suivant(async_engine, biblio):
    exemplaire = await biblio.exemplaire()
    alpha, beta = await biblio.impetrant("ALPHA"), await biblio.impetrant("BETA")
    premiere, seconde = await reserver(biblio, alpha, exemplaire["ouvrage_id"]), await reserver(biblio, beta, exemplaire["ouvrage_id"])
    await sql(async_engine, "UPDATE biblio_reservations SET expire_le = now() - interval '1 hour' WHERE id = :i", i=premiere["id"])
    biblio.envois.clear()
    # Deux processus lancent la tâche en même temps.
    await asyncio.gather(*(taches.run_biblio_reservations(sessions(async_engine)) for _ in range(2)))
    assert await statut(biblio, premiere) == "EXPIREE" and await statut(biblio, seconde) == "DISPONIBLE"
    assert [m["to_email"] for m in biblio.envois] == [beta["email"]]


async def test_annuler_sert_le_suivant(biblio):
    exemplaire = await biblio.exemplaire()
    alpha, beta = await biblio.impetrant("ALPHA"), await biblio.impetrant("BETA")
    premiere, seconde = await reserver(biblio, alpha, exemplaire["ouvrage_id"]), await reserver(biblio, beta, exemplaire["ouvrage_id"])
    annulee = (await biblio.appel("POST", f"/reservations/{premiere['id']}/annuler", attendu=200)).json()
    assert annulee["statut"] == "ANNULEE" and await statut(biblio, seconde) == "DISPONIBLE"
    await biblio.appel("POST", f"/reservations/{premiere['id']}/annuler", attendu=409)


async def test_exemplaire_reserve_retire_ou_en_reparation(biblio):
    ouvrage = await biblio.ouvrage(nombre=2)
    un, deux = ouvrage["exemplaires"]
    reservation = await reserver(biblio, await biblio.impetrant("ALPHA"), ouvrage["id"])
    # Le premier exemplaire part en réparation : le second prend sa place.
    await biblio.appel("PATCH", f"/exemplaires/{un['id']}", attendu=200, json={"statut": "EN_REPARATION"})
    ligne = (await biblio.lire("/reservations"))["items"][0]
    assert ligne["statut"] == "DISPONIBLE" and ligne["code_inventaire"] == deux["code_inventaire"]
    await biblio.appel("POST", f"/exemplaires/{deux['id']}/retrait", attendu=200, json={"motif": "ABIME"})
    assert await statut(biblio, reservation) == "EN_ATTENTE"
    await biblio.appel("PATCH", f"/exemplaires/{un['id']}", attendu=200, json={"statut": "EN_SERVICE"})
    assert await statut(biblio, reservation) == "DISPONIBLE"


async def test_prolongation_refusee_si_reserve(biblio):
    await biblio.regle()
    exemplaire = await biblio.exemplaire()
    alpha, beta = await biblio.impetrant("ALPHA"), await biblio.impetrant("BETA")
    pret = (await biblio.preter(alpha["id"], exemplaire["id"]))["prets"][0]
    await reserver(biblio, beta, exemplaire["ouvrage_id"])
    refus = (await biblio.appel("POST", f"/prets/{pret['id']}/prolonger", attendu=409, json={})).json()["detail"]
    assert [b["code"] for b in refus["blocages"]] == ["RESERVE_AUTRE_LECTEUR"]


async def test_reservations_refusees(biblio):
    alpha = await biblio.impetrant("ALPHA")
    reference = await biblio.exemplaire("Code", type_ouvrage="REFERENCE")
    assert (await reserver(biblio, alpha, reference["ouvrage_id"], 409))["detail"]["code"] == "NON_RESERVABLE"
    un, deux = await biblio.exemplaire("Un"), await biblio.exemplaire("Deux")
    await biblio.preter(alpha["id"], un["id"])
    assert (await reserver(biblio, alpha, un["ouvrage_id"], 409))["detail"]["code"] == "DEJA_EN_PRET"
    await reserver(biblio, alpha, deux["ouvrage_id"])
    trois = await biblio.exemplaire("Trois")
    assert (await reserver(biblio, alpha, trois["ouvrage_id"], 409))["detail"]["code"] == "QUOTA_RESERVATIONS"


async def test_retours_simultanes_de_deux_exemplaires(biblio):
    """Deux exemplaires rendus ensemble servent deux lecteurs, sans interblocage."""
    await biblio.regle()
    ouvrage = await biblio.ouvrage(nombre=2)
    alpha, beta, gamma = [await biblio.impetrant(n) for n in ("ALPHA", "BETA", "GAMMA")]
    await biblio.preter(alpha["id"], *(e["id"] for e in ouvrage["exemplaires"]))
    for lecteur in (beta, gamma):
        await reserver(biblio, lecteur, ouvrage["id"])
    retours = await asyncio.gather(*(biblio.rendre(e["code_inventaire"]) for e in ouvrage["exemplaires"]))
    assert {r["reserve_pour"] for r in retours} == {"BETA", "GAMMA"}


async def test_delai_en_jours_d_ouverture():
    vendredi = datetime(2027, 1, 15, 9, tzinfo=timezone.utc)
    ouverture = Calendrier.creer([1, 2, 3, 4, 5])
    assert jour_local(ouverture.apres_jours_ouverts(vendredi, 3)).isoformat() == "2027-01-20"


# --- Rappels ------------------------------------------------------------------


@pytest.mark.parametrize(
    "ecart, attendu",
    [(-3, None), (-2, "AVANT_2"), (0, "AVANT_2"), (1, "RETARD_1"), (6, "RETARD_1"), (7, "RETARD_7"), (30, "RETARD_15")],
)
async def test_type_de_rappel(ecart, attendu):
    echeance = datetime(2027, 1, 15, 22, 59, 59, tzinfo=timezone.utc)
    assert rappels.type_de_rappel(echeance, echeance + timedelta(days=ecart), [2], [1, 7, 15]) == attendu


async def _en_retard(engine, pret_id: int, jours: int) -> None:
    await sql(
        engine,
        "UPDATE biblio_prets SET sorti_le = now() - make_interval(days => :n), echeance = now() - make_interval(days => :j) WHERE id = :i",
        i=pret_id, j=jours, n=jours + 14,
    )


async def test_rappels_simultanes_un_seul_message(async_engine, biblio):
    await biblio.regle()
    lecteur = await biblio.impetrant("ALPHA Rose")
    un, deux = await biblio.exemplaire("Premier livre"), await biblio.exemplaire("Second livre")
    bon = await biblio.preter(lecteur["id"], un["id"], deux["id"])
    for pret in bon["prets"]:
        await _en_retard(async_engine, pret["id"], 1)
    await asyncio.gather(*(taches.run_biblio_rappels(sessions(async_engine)) for _ in range(3)))
    miens = [m for m in biblio.envois if m["to_email"] == lecteur["email"]]
    livres = "".join(m["texte"] for m in miens)
    # Chaque livre n'est annoncé qu'une fois, quel que soit le processus qui l'a pris.
    assert livres.count("Premier livre") == livres.count("Second livre") == 1 and "retard" in livres
    await taches.run_biblio_rappels(sessions(async_engine))
    assert len([m for m in biblio.envois if m["to_email"] == lecteur["email"]]) == len(miens)
    # Au septième jour, un nouveau rappel.
    await sql(async_engine, "UPDATE biblio_notifications SET echeance_visee = echeance_visee - interval '6 days' WHERE organisation_id = :o", o=biblio.org_id)
    for pret in bon["prets"]:
        await sql(async_engine, "UPDATE biblio_prets SET echeance = echeance - interval '6 days' WHERE id = :i", i=pret["id"])
    await taches.run_biblio_rappels(sessions(async_engine))
    assert len([m for m in biblio.envois if m["to_email"] == lecteur["email"]]) == len(miens) + 1, "Un message pour les deux livres."


async def test_echec_d_envoi_note_et_repris(async_engine, biblio, monkeypatch):
    lecteur = await biblio.impetrant()
    pret = (await biblio.preter(lecteur["id"], (await biblio.exemplaire())["id"]))["prets"][0]
    await _en_retard(async_engine, pret["id"], 1)
    bon_envoi = rappels.send_bibliotheque_email

    def panne(**message):
        raise OSError(f"refus pour {message['to_email']}")

    monkeypatch.setattr(rappels, "send_bibliotheque_email", panne)
    await taches.run_biblio_rappels(sessions(async_engine))
    ligne, = await sql(async_engine, "SELECT statut, erreur, envoye_le FROM biblio_notifications WHERE pret_id = :i", i=pret["id"])
    assert ligne.statut == "ECHEC" and lecteur["email"] not in ligne.erreur and ligne.envoye_le is None
    monkeypatch.setattr(rappels, "send_bibliotheque_email", bon_envoi)
    await taches.run_biblio_rappels(sessions(async_engine))
    ligne, = await sql(async_engine, "SELECT statut, erreur, envoye_le FROM biblio_notifications WHERE pret_id = :i", i=pret["id"])
    assert ligne.statut == "ENVOYE" and ligne.erreur is None and ligne.envoye_le
    assert len(biblio.envois) == 1


async def test_pas_de_rappel_en_litige_ni_module_ferme(async_engine, biblio):
    lecteur = await biblio.impetrant()
    pret = (await biblio.preter(lecteur["id"], (await biblio.exemplaire())["id"]))["prets"][0]
    await _en_retard(async_engine, pret["id"], 1)
    await biblio.appel("POST", f"/prets/{pret['id']}/litige", attendu=200, json={"action": "OUVRIR", "commentaire": "Dit l'avoir rendu"})
    await taches.run_biblio_rappels(sessions(async_engine))
    assert biblio.envois == []
    await sql(async_engine, "UPDATE biblio_prets SET statut = 'EN_COURS' WHERE id = :i", i=pret["id"])
    await sql(async_engine, "UPDATE organisation_settings SET modules_config = '{}' WHERE organisation_id = :o", o=biblio.org_id)
    await taches.run_biblio_rappels(sessions(async_engine))
    assert biblio.envois == []


async def test_message_sans_emoji_ni_donnee_d_un_autre(biblio, async_engine):
    from app.services import mailer

    partis = []
    vrai, mailer._send_email_message = mailer._send_email_message, lambda **k: partis.append(k["msg"])
    try:
        mailer.send_bibliotheque_email(
            smtp_host="x", smtp_port=465, smtp_user="x", smtp_password="x", sender="b@example.com", to_email="l@example.com",
            subject="Objet", titre="Titre", texte="Bonjour <b>Rose</b>", brand_label="Conseil",
        )
    finally:
        mailer._send_email_message = vrai
    corps = partis[0].get_body(("html",)).get_content()
    assert "&lt;b&gt;Rose" in corps and partis[0]["To"] == "l@example.com" and partis[0]["Cc"] is None


# --- Conservation -------------------------------------------------------------


async def test_limite_de_conservation():
    assert conservation.limite(datetime(2027, 3, 31), 1) == datetime(2027, 2, 28)
    assert conservation.limite(datetime(2027, 1, 15), 12) == datetime(2026, 1, 15)


async def test_anonymisation_garde_les_totaux_et_epargne_les_dossiers_ouverts(async_engine, biblio):
    await biblio.regle(max_prets=9)
    ancien, encore = await biblio.impetrant("ANCIEN Lecteur"), await biblio.impetrant("ENCORE Lecteur")
    livres = [await biblio.exemplaire(f"Livre {i}") for i in range(5)]
    rendu = (await biblio.preter(ancien["id"], livres[0]["id"], observations="Texte libre"))["prets"][0]
    await biblio.rendre(livres[0]["code_inventaire"])
    ouvert, litige, perdu, regle = [
        (await biblio.preter(encore["id"], livre["id"]))["prets"][0] for livre in livres[1:]
    ]
    await biblio.appel("POST", f"/prets/{litige['id']}/litige", attendu=200, json={"action": "OUVRIR"})
    await biblio.appel("POST", f"/prets/{perdu['id']}/perte", attendu=200, json={})
    await biblio.appel("POST", f"/prets/{regle['id']}/perte", attendu=200, json={"mode_reglement": "REMPLACEMENT"})
    await biblio.appel("POST", "/visites", attendu=201, json={"lecteur_id": ancien["id"]})
    await biblio.appel("POST", "/visites", attendu=201, json={"identifiant": "inconnu@example.com"})
    avant = await biblio.lire("/indicateurs", du="2024-01-01")
    o = {"o": biblio.org_id}
    for requete in (
        "UPDATE biblio_prets SET sorti_le = sorti_le - interval '2 years', echeance = echeance - interval '2 years', "
        "rendu_le = rendu_le - interval '2 years' WHERE organisation_id = :o",
        "UPDATE biblio_dossiers_perte SET clos_le = clos_le - interval '2 years' WHERE organisation_id = :o",
        "UPDATE biblio_visites SET visite_le = visite_le - interval '2 years' WHERE organisation_id = :o",
        "UPDATE biblio_lecteurs SET updated_at = updated_at - interval '2 years' WHERE organisation_id = :o",
    ):
        await sql(async_engine, requete, **o)
    await taches.run_biblio_conservation(sessions(async_engine))
    await taches.run_biblio_conservation(sessions(async_engine))  # Sans effet la seconde fois.

    noms = {p["id"]: p["lecteur"]["nom"] for p in (await biblio.lire("/prets"))["items"]}
    assert noms[rendu["id"]] == noms[regle["id"]] == "Lecteur anonyme"
    assert {noms[p["id"]] for p in (ouvert, litige, perdu)} == {"ENCORE Lecteur"}
    anonyme = await biblio.lire(f"/prets/{rendu['id']}")
    assert anonyme["observations"] is None and anonyme["lecteur"]["profil"] == "IMPETRANT"
    apres = await biblio.lire("/indicateurs", du="2024-01-01")
    assert (apres["prets"], apres["visites"], apres["retours"]) == (avant["prets"], avant["visites"], avant["retours"]) == (5, 2, 1)
    assert apres["lecteurs_actifs_partiel"] and not avant["lecteurs_actifs_partiel"]
    restes = await sql(async_engine, "SELECT identifiant_saisi FROM biblio_visites WHERE organisation_id = :o AND identifiant_saisi IS NOT NULL", **o)
    assert restes == []
    # La fiche que plus rien ne cite est supprimée ; l'autre reste.
    assert [l["nom"] for l in (await biblio.lire("/lecteurs"))["items"]] == ["ENCORE Lecteur"]


async def test_taches_planifiees_enregistrees():
    from app.utils import scheduler

    scheduler.stop_schedulers()
    try:
        scheduler.start_bibliotheque_schedulers()
        taches_ = {j.id: str(j.trigger) for j in scheduler._scheduler.get_jobs()}
        assert set(taches_) == {"biblio_rappels", "biblio_reservations", "biblio_conservation"}
        assert "hour='8'" in taches_["biblio_rappels"] and "minute='30'" in taches_["biblio_reservations"]
        assert "day='1'" in taches_["biblio_conservation"]
    finally:
        scheduler.stop_schedulers()


async def test_ouvrage_reserve_ne_devient_pas_consultable_sur_place(biblio):
    exemplaire = await biblio.exemplaire()
    await biblio.preter((await biblio.impetrant())["id"], exemplaire["id"])
    ouvrage_id = exemplaire["ouvrage_id"]
    resa = (await biblio.appel("POST", "/reservations", attendu=201, json={
        "lecteur_id": (await biblio.impetrant("MBALA Jean"))["id"], "ouvrage_id": ouvrage_id,
    })).json()
    for champs in ({"type_ouvrage": "REFERENCE"}, {"format": "ELECTRONIQUE"}):
        refus = await biblio.appel("PATCH", f"/ouvrages/{ouvrage_id}", attendu=409, json=champs)
        assert refus.json()["detail"]["code"] == "RESERVATIONS_ACTIVES"
    await biblio.appel("PATCH", f"/ouvrages/{ouvrage_id}", attendu=200, json={"titre": "Autre titre"})
    await biblio.appel("POST", f"/reservations/{resa['id']}/annuler", attendu=200)
    await biblio.appel("PATCH", f"/ouvrages/{ouvrage_id}", attendu=200, json={"type_ouvrage": "REFERENCE"})

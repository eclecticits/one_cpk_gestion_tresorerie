"""Bibliothèque, lot 1 : socle, catalogue et pages publiques."""

from __future__ import annotations

import asyncio
import importlib.util
import io
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import text

from app.modules.bibliotheque import models
from app.modules.bibliotheque.permissions import BIBLIOTHEQUE_PERMISSIONS
from app.modules.bibliotheque.services.activation import module_actif
from app.modules.bibliotheque.services import codes
from tests.biblio_outils import API, PUBLIC, avec_droits, creer_biblio

pytestmark = pytest.mark.asyncio

CLES_PUBLIQUES = {
    "titre", "auteurs", "editeur", "annee", "domaine", "resume", "couverture", "cote", "emplacement", "disponibilite",
}


# --- Fonctions pures ----------------------------------------------------------


@pytest.mark.parametrize(
    "saisie, attendu",
    [
        ("978-2-1234-5680-3", "9782123456803"),
        ("2-07-036822-X", "9782070368228"),
        ("0-306-40615-2", "9780306406157"),
        ("  ", None),
        (None, None),
    ],
)
async def test_isbn_normalise(saisie, attendu):
    assert codes.normaliser_isbn(saisie) == attendu


@pytest.mark.parametrize("saisie", ["9782123456804", "0306406153", "12345", "1234567890123", "abc"])
async def test_isbn_invalide(saisie):
    with pytest.raises(ValueError):
        codes.normaliser_isbn(saisie)


@pytest.mark.parametrize(
    "auteurs, titre, annee, attendu",
    [
        (["MBAYE Keba"], "Audit", 2021, "AUD MBA 2021"),
        (["Mbaye, Keba"], "Audit", 2021, "AUD MBA 2021"),
        (["Keba MBAYE"], "Audit", 2021, "AUD MBA 2021"),
        (["Éric Œil"], "Audit", None, "AUD ERI"),
        ([], "L'œuvre", 1999, "AUD LOE 1999"),
    ],
)
async def test_cote_proposee(auteurs, titre, annee, attendu):
    assert codes.proposer_cote("AUD", auteurs, titre, annee) == attendu


async def test_jeton_sans_caractere_ambigu():
    jetons = {codes.nouveau_jeton() for _ in range(500)}
    assert len(jetons) == 500
    assert all(len(j) == 10 and not set(j) & set("0O1Il") for j in jetons)


async def test_lire_code_accepte_les_trois_formes():
    jeton = codes.nouveau_jeton()
    assert codes.lire_code(f"https://cpk.onec-rdc.org/b/{jeton}") == ("jeton", jeton)
    assert codes.lire_code(f"  {jeton} ") == ("jeton", jeton)
    assert codes.lire_code("bib-125") == ("code", "BIB-00125")
    assert codes.lire_code("https://ailleurs.org/x/y") is None
    assert codes.lire_code("n'importe quoi") is None


# --- Activation, droits, cloisonnement ----------------------------------------


async def test_module_desactive_ferme_la_gestion_et_le_public(async_engine, app_client, biblio):
    ferme = await creer_biblio(async_engine, app_client, actif=False)
    await ferme.appel("GET", "/ouvrages", attendu=403)
    assert (await app_client.get(f"{PUBLIC}/{ferme.slug}/ouvrages")).status_code == 404
    assert (await app_client.get(f"{PUBLIC}/{biblio.slug}/ouvrages")).status_code == 200


async def test_regle_d_activation_publique():
    assert module_actif(None)
    assert module_actif({"bibliotheque": {"enabled": True}})
    assert not module_actif({"bibliotheque": {"enabled": False}})
    assert not module_actif({"tableau": {"enabled": True}})


async def test_chaque_route_de_gestion_exige_un_droit(app_client, async_engine, biblio):
    """Un agent sans aucun droit est refusé partout, sans compte aussi."""
    from app.main import app

    sans_droit = await avec_droits(async_engine, biblio)
    routes = [
        (methode, route.path.replace("{code:path}", "BIB-1"))
        for route in app.routes
        if getattr(route, "path", "").startswith(API)
        for methode in route.methods - {"HEAD", "OPTIONS"}
    ]
    assert len(routes) >= 65
    for methode, chemin in routes:
        for morceau in [m for m in chemin.split("/") if m.startswith("{")]:
            chemin = chemin.replace(morceau, "1")
        refus = await app_client.request(methode, chemin, headers=sans_droit.entetes, json={})
        assert refus.status_code == 403, f"{methode} {chemin} : {refus.status_code}"
        anonyme = await app_client.request(methode, chemin, json={})
        assert anonyme.status_code == 401, f"{methode} {chemin} sans compte : {anonyme.status_code}"


async def test_droits_separes(async_engine, biblio):
    ouvrage = await biblio.ouvrage()
    exemplaire = ouvrage["exemplaires"][0]["id"]
    lecteur = await avec_droits(async_engine, biblio, "bibliotheque.view")
    await lecteur.appel("GET", "/ouvrages", attendu=200)
    await lecteur.appel("POST", "/ouvrages", attendu=403, json={"titre": "X", "domaine_id": 1})
    catalogueur = await avec_droits(async_engine, biblio, "bibliotheque.view", "bibliotheque.catalogue")
    await catalogueur.appel("PATCH", f"/exemplaires/{exemplaire}", attendu=200, json={"etat": "USAGE"})
    await catalogueur.appel("POST", f"/exemplaires/{exemplaire}/retrait", attendu=403, json={"motif": "DON"})
    await catalogueur.appel("PUT", "/reglages", attendu=403, json={})


async def test_cloisonnement_entre_organisations(async_engine, app_client, biblio):
    autre = await creer_biblio(async_engine, app_client)
    ouvrage = await biblio.ouvrage("Secret de l'autre conseil", exemplaire={"cote": "AUD SEC"})
    exemplaire = ouvrage["exemplaires"][0]
    emplacement = (await biblio.appel("POST", "/emplacements", attendu=201, json={"armoire": "A"})).json()

    assert (await autre.lire("/ouvrages"))["total"] == 0
    assert await autre.lire("/emplacements") == []
    for chemin in (f"/ouvrages/{ouvrage['id']}", f"/scan/{exemplaire['code_inventaire']}", f"/scan/{exemplaire['jeton']}"):
        await autre.appel("GET", chemin, attendu=404)
    await autre.appel("PATCH", f"/ouvrages/{ouvrage['id']}", attendu=404, json={"titre": "Volé"})
    await autre.appel("POST", f"/ouvrages/{ouvrage['id']}/exemplaires", attendu=404, json={})
    await autre.appel("PATCH", f"/exemplaires/{exemplaire['id']}", attendu=404, json={"etat": "ABIME"})
    await autre.appel("POST", f"/exemplaires/{exemplaire['id']}/retrait", attendu=404, json={"motif": "DON"})
    await autre.appel("DELETE", f"/emplacements/{emplacement['id']}", attendu=404)
    # Ni le domaine ni l'emplacement d'un autre conseil ne se rattachent.
    await autre.appel("POST", "/ouvrages", attendu=404, json={"titre": "X", "domaine_id": ouvrage["domaine_id"]})
    mien = await autre.ouvrage("Le mien")
    await autre.appel(
        "PATCH", f"/exemplaires/{mien['exemplaires'][0]['id']}", attendu=404, json={"emplacement_id": emplacement["id"]}
    )
    assert (await app_client.get(f"{PUBLIC}/{autre.slug}/ouvrages/{ouvrage['id']}")).status_code == 404
    journal = await autre.lire("/journal")
    assert all("Secret" not in str(ligne["details"]) for ligne in journal["items"])


async def test_toutes_les_tables_sont_cloisonnees():
    """Une table absente de `_tenant_loader_options` laisserait voir les autres conseils."""
    from app.db.base import Base
    from app.db.session import _tenant_loader_options

    filtrees = {option.root_entity or option.entity.class_ for option in _tenant_loader_options(1)}
    tables = {m.class_ for m in Base.registry.mappers if m.class_.__module__ == models.__name__}
    assert tables and tables <= filtrees


# --- Catalogue ----------------------------------------------------------------


async def test_domaines_par_defaut_une_seule_fois(biblio):
    reponses = await asyncio.gather(*(biblio.lire("/domaines") for _ in range(4)))
    assert all([d["code"] for d in r] == ["CPT", "ANA", "AUD", "FIS", "DRT", "GES", "REV"] for r in reponses)
    domaine = reponses[0][0]["id"]
    await biblio.appel("PATCH", f"/domaines/{domaine}", attendu=200, json={"code": "COM"})
    assert [d["code"] for d in await biblio.lire("/domaines")][0] == "COM"
    doublon = await biblio.appel("POST", "/domaines", attendu=409, json={"code": "aud", "libelle": "Double"})
    assert doublon.json()["detail"]["code"] == "DOMAINE_EXISTANT"


async def test_trois_exemplaires_trois_codes_trois_jetons(biblio):
    ouvrage = await biblio.ouvrage(nombre=3, auteurs=["MBAYE Keba"], annee=2021)
    exemplaires = ouvrage["exemplaires"]
    assert [e["code_inventaire"] for e in exemplaires] == ["BIB-00001", "BIB-00002", "BIB-00003"]
    assert len({e["jeton"] for e in exemplaires}) == 3
    assert {e["cote"] for e in exemplaires} == {"AUD MBA 2021"}


async def test_exemplaires_crees_en_parallele(biblio):
    ouvrage = await biblio.ouvrage(nombre=0)
    await asyncio.gather(
        *(biblio.appel("POST", f"/ouvrages/{ouvrage['id']}/exemplaires", attendu=201, json={"nombre": 2}) for _ in range(6))
    )
    exemplaires = (await biblio.lire(f"/ouvrages/{ouvrage['id']}"))["exemplaires"]
    assert len({e["code_inventaire"] for e in exemplaires}) == 12
    assert len({e["jeton"] for e in exemplaires}) == 12


async def test_isbn_refuse_converti_et_unique(biblio):
    domaine = await biblio.domaine()
    refus = await biblio.appel("POST", "/ouvrages", attendu=422, json={"titre": "X", "domaine_id": domaine, "isbn13": "123"})
    assert "ISBN invalide" in refus.text
    ouvrage = await biblio.ouvrage(isbn13="0-306-40615-2")
    assert ouvrage["isbn13"] == "9780306406157"
    corps = {"titre": "Autre", "domaine_id": domaine, "isbn13": "978-0-306-40615-7"}
    conflit = (await biblio.appel("POST", "/ouvrages", attendu=409, json=corps)).json()["detail"]
    assert conflit["code"] == "OUVRAGE_EXISTANT" and conflit["ouvrage_id"] == ouvrage["id"]


async def test_verification_avant_catalogage(biblio):
    ouvrage = await biblio.ouvrage("Comptabilité générale approfondie", isbn13="9780306406157")
    trouve = await biblio.lire("/ouvrages/verification", isbn="0306406152")
    assert trouve["existant"]["id"] == ouvrage["id"]
    proche = await biblio.lire("/ouvrages/verification", titre="Comptabilite generale aprofondie")
    assert [p["id"] for p in proche["proches"]] == [ouvrage["id"]]
    assert (await biblio.lire("/ouvrages/verification", titre="Droit fiscal congolais"))["proches"] == []
    await biblio.appel("GET", "/ouvrages/verification", attendu=422, params={"isbn": "999"})


async def test_recherche_sans_accents_ni_ordre(biblio):
    cible = await biblio.ouvrage(
        "Révision légale des comptes", auteurs=["N'GOY Éric"], editeur="Foucher", mots_cles=["SYSCOHADA"],
        isbn13="9780306406157",
    )
    await biblio.ouvrage("Fiscalité des entreprises")
    for q in ("comptes revision", "eric ngoy", "syscohada foucher", "9780306406157", "0-306-40615-2", "BIB-1", "RÉVISION"):
        page = await biblio.lire("/ouvrages", q=q)
        assert [o["id"] for o in page["items"]] == [cible["id"]], q
    assert (await biblio.lire("/ouvrages", q="introuvable"))["total"] == 0
    assert (await biblio.lire("/ouvrages", q="%"))["total"] == 0
    page = await biblio.lire("/ouvrages", limit=1)
    assert page["total"] == 2 and len(page["items"]) == 1
    await biblio.appel("GET", "/ouvrages", attendu=422, params={"limit": 201})


async def test_modifier_un_ouvrage_met_a_jour_la_recherche(biblio):
    ouvrage = await biblio.ouvrage("Ancien titre")
    await biblio.appel("PATCH", f"/ouvrages/{ouvrage['id']}", attendu=200, json={"titre": "Nouvel intitulé"})
    assert (await biblio.lire("/ouvrages", q="intitule"))["total"] == 1
    assert (await biblio.lire("/ouvrages", q="ancien"))["total"] == 0
    await biblio.appel("PATCH", f"/ouvrages/{ouvrage['id']}", attendu=422, json={"titre": None})


async def test_disponibilite_calculee(biblio):
    ouvrage = await biblio.ouvrage(nombre=2)
    premier, second = (e["id"] for e in ouvrage["exemplaires"])
    assert ouvrage["disponibilite"] == "DISPONIBLE" and ouvrage["nb_disponibles"] == 2
    await biblio.appel("PATCH", f"/exemplaires/{premier}", attendu=200, json={"statut": "EN_REPARATION"})
    fiche = (await biblio.appel("PATCH", f"/exemplaires/{second}", attendu=200, json={"pret_autorise": False})).json()
    assert [e["disponibilite"] for e in fiche["exemplaires"]] == ["EN_REPARATION", "SUR_PLACE"]
    assert fiche["disponibilite"] == "SUR_PLACE"
    assert (await biblio.lire("/ouvrages", disponible=True))["total"] == 0
    reference = await biblio.ouvrage("Code OHADA", type_ouvrage="REFERENCE")
    assert reference["disponibilite"] == "SUR_PLACE"


async def test_retrait_motive_et_definitif(biblio):
    ouvrage = await biblio.ouvrage(nombre=2)
    exemplaire = ouvrage["exemplaires"][0]["id"]
    await biblio.appel("POST", f"/exemplaires/{exemplaire}/retrait", attendu=422, json={})
    await biblio.appel("PATCH", f"/exemplaires/{exemplaire}", attendu=422, json={"statut": "RETIRE"})
    fiche = (await biblio.appel("POST", f"/exemplaires/{exemplaire}/retrait", attendu=200, json={"motif": "OBSOLETE"})).json()
    retire = fiche["exemplaires"][0]
    assert retire["statut"] == "RETIRE" and retire["motif_retrait"] == "OBSOLETE" and retire["retire_le"]
    assert fiche["nb_exemplaires"] == 1
    await biblio.appel("POST", f"/exemplaires/{exemplaire}/retrait", attendu=409, json={"motif": "DON"})
    await biblio.appel("PATCH", f"/exemplaires/{exemplaire}", attendu=409, json={"etat": "BON"})


async def test_emplacement_utilise_non_supprimable(biblio):
    emplacement = (await biblio.appel("POST", "/emplacements", attendu=201, json={"armoire": "A", "etagere": "2"})).json()
    assert emplacement["libelle"] == "Armoire A, étagère 2"
    await biblio.appel("POST", "/emplacements", attendu=409, json={"armoire": "A", "etagere": "2"})
    ouvrage = await biblio.ouvrage(exemplaire={"emplacement_id": emplacement["id"]})
    await biblio.appel("DELETE", f"/emplacements/{emplacement['id']}", attendu=409)
    exemplaire = ouvrage["exemplaires"][0]["id"]
    await biblio.appel("PATCH", f"/exemplaires/{exemplaire}", attendu=200, json={"emplacement_id": None})
    await biblio.appel("DELETE", f"/emplacements/{emplacement['id']}", attendu=204)


async def test_reglages(biblio):
    reglages = (await biblio.appel("PUT", "/reglages", attendu=200, json={"url_publique": "https://cpk.example.org/"})).json()
    assert reglages["url_publique"] == "https://cpk.example.org"
    for mauvais in ({"url_publique": "javascript:alert(1)"}, {"prochain_numero": 1}, {"conservation_mois": 0}):
        await biblio.appel("PUT", "/reglages", attendu=422, json=mauvais)


async def test_journal_trace_sans_donnee_sensible(biblio):
    ouvrage = await biblio.ouvrage("Traçable", resume="texte libre")
    jeton = ouvrage["exemplaires"][0]["jeton"]
    journal = await biblio.lire("/journal")
    assert {"ouvrage.creer", "exemplaire.creer"} <= {ligne["action"] for ligne in journal["items"]}
    assert jeton not in str(journal) and "texte libre" not in str(journal)


async def test_stats(biblio):
    await biblio.ouvrage(nombre=2)
    stats = await biblio.lire("/stats")
    assert stats["ouvrages"] == 1 and stats["exemplaires"] == 2 and stats["sans_emplacement"] == 2
    assert next(d for d in stats["domaines"] if d["code"] == "AUD")["ouvrages"] == 1


# --- Couverture ---------------------------------------------------------------


def _image(largeur=700, hauteur=1000, format="PNG") -> bytes:
    sortie = io.BytesIO()
    Image.effect_noise((largeur, hauteur), 80).convert("RGB").save(sortie, format=format)
    return sortie.getvalue()


async def test_couverture_reencodee_et_servie_par_identifiant(app_client, biblio, tmp_path, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    ouvrage = await biblio.ouvrage()
    chemin = f"/ouvrages/{ouvrage['id']}/couverture"
    refus = await biblio.appel("POST", chemin, attendu=422, files={"fichier": ("x.png", b"<svg/>", "image/png")})
    assert refus.json()["detail"]["code"] == "IMAGE_ILLISIBLE"
    fiche = (await biblio.appel("POST", chemin, attendu=200, files={"fichier": ("../../x.png", _image(), "image/png")})).json()
    image = await app_client.get("/api/v1" + fiche["couverture"])
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
    assert len(image.content) <= 100 * 1024 and Image.open(io.BytesIO(image.content)).width <= 400
    await biblio.appel("POST", chemin, attendu=200, files={"fichier": ("y.webp", _image(300, 300, "WEBP"), "image/webp")})
    assert len(list(tmp_path.rglob("*.jpg"))) == 1


# --- Pages publiques ----------------------------------------------------------


async def test_reponse_publique_limitee_aux_champs_autorises(app_client, biblio):
    ouvrage = await biblio.ouvrage(exemplaire={"prix": "45.50"}, resume="Résumé")
    exemplaire = ouvrage["exemplaires"][0]
    fiche = await app_client.get(f"{PUBLIC}/b/{exemplaire['jeton']}")
    assert fiche.status_code == 200 and set(fiche.json()) == CLES_PUBLIQUES
    liste = (await app_client.get(f"{PUBLIC}/{biblio.slug}/ouvrages", params={"q": "audit"})).json()
    assert liste["total"] == 1 and set(liste["items"][0]) == CLES_PUBLIQUES | {"id"}
    detail = await app_client.get(f"{PUBLIC}/{biblio.slug}/ouvrages/{ouvrage['id']}")
    assert set(detail.json()) == CLES_PUBLIQUES | {"id"}
    for reponse in (fiche.text, str(liste), detail.text):
        assert exemplaire["code_inventaire"] not in reponse and exemplaire["jeton"] not in reponse and "45.5" not in reponse


async def test_public_introuvable_et_ouvrage_retire(app_client, biblio):
    for chemin in ("b/zzzzzzzzzz", "b/BIB-00001", "conseil-inconnu/ouvrages"):
        assert (await app_client.get(f"{PUBLIC}/{chemin}")).status_code == 404
    ouvrage = await biblio.ouvrage()
    exemplaire = ouvrage["exemplaires"][0]
    await biblio.appel("POST", f"/exemplaires/{exemplaire['id']}/retrait", attendu=200, json={"motif": "DON"})
    assert (await app_client.get(f"{PUBLIC}/{biblio.slug}/ouvrages")).json()["total"] == 0
    assert (await app_client.get(f"{PUBLIC}/b/{exemplaire['jeton']}")).json()["disponibilite"] == "RETIRE"


async def test_page_publique_remet_le_contexte_precedent(db_session, biblio):
    from app.core.tenant_context import get_current_tenant_id, set_current_tenant_id
    from app.models.organisation import Organisation
    from app.modules.bibliotheque.router_public import _bibliotheque

    set_current_tenant_id(987654)
    try:
        async with _bibliotheque(db_session, Organisation.slug == biblio.slug) as (organisation_id, _):
            assert get_current_tenant_id() == organisation_id == biblio.org_id
        assert get_current_tenant_id() == 987654
    finally:
        set_current_tenant_id(None)


async def test_limite_de_frequence(app_client, biblio, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "biblio_limite_recherche", "2/minute")
    statuts = [(await app_client.get(f"{PUBLIC}/{biblio.slug}/ouvrages")).status_code for _ in range(3)]
    assert statuts == [200, 200, 429]


# --- Migration ----------------------------------------------------------------


async def test_migration_droits_sans_attribution_et_module_ferme(db_session):
    chemin = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "20261228_bibliotheque_socle.py"
    spec = importlib.util.spec_from_file_location("migration_bibliotheque", chemin)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.PERMISSIONS == BIBLIOTHEQUE_PERMISSIONS and len(migration.revision) < 32

    from app.models.organisation import Organisation
    from app.models.organisation_settings import OrganisationSettings

    organisations = {}
    for nom, config in (("configuree", {"tableau": {"enabled": True}}), ("deja", {"bibliotheque": {"enabled": True}})):
        org = Organisation(nom=nom, slug=f"mig-{nom}-{codes.nouveau_jeton().lower()}")
        db_session.add(org)
        await db_session.flush()
        db_session.add(OrganisationSettings(organisation_id=org.id, modules_config=config))
        organisations[nom] = org.id
    await db_session.flush()
    for requete, parametres in migration.instructions():
        await db_session.execute(text(requete), parametres)
    lignes = dict(
        (
            await db_session.execute(
                text("SELECT organisation_id, modules_config->'bibliotheque'->>'enabled' FROM organisation_settings"
                     " WHERE organisation_id = ANY(:ids)"),
                {"ids": list(organisations.values())},
            )
        ).all()
    )
    assert lignes == {organisations["configuree"]: "false", organisations["deja"]: "true"}
    codes_semes = set((await db_session.scalars(text("SELECT code FROM permissions"))).all())
    assert {code for code, _ in BIBLIOTHEQUE_PERMISSIONS} <= codes_semes

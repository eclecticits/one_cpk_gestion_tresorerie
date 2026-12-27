"""Bibliothèque, lots 4 et 5 : rapports, récolement, notices en ligne, aide au retrait."""

from __future__ import annotations

import io
from pathlib import Path

import httpx
import pytest
from openpyxl import load_workbook
from PIL import Image

from app.modules.bibliotheque.services import notices, recolement
from app.modules.bibliotheque.services.documents import classeur
from tests.biblio_outils import creer_biblio, sql

pytestmark = pytest.mark.asyncio

DONNEES = Path(__file__).parent / "donnees" / "bibliotheque"


# --- Rapports -----------------------------------------------------------------


@pytest.mark.parametrize("type_", ["inventaire", "prets", "retards", "visites", "activite"])
async def test_rapports_pdf_et_excel(async_engine, biblio, type_):
    lecteur = await biblio.impetrant("=HYPERLINK(\"http://piege\")")
    exemplaire = await biblio.exemplaire("=1+1", auteurs=["@auteur"])
    pret = (await biblio.preter(lecteur["id"], exemplaire["id"]))["prets"][0]
    await sql(async_engine, "UPDATE biblio_prets SET sorti_le = now() - interval '9 days', echeance = now() - interval '2 days' WHERE id = :i", i=pret["id"])
    await biblio.appel("POST", "/visites", attendu=201, json={"lecteur_id": lecteur["id"]})
    pdf = await biblio.appel("GET", f"/rapports/{type_}", attendu=200)
    assert pdf.content.startswith(b"%PDF") and f"bibliotheque_{type_}" in pdf.headers["content-disposition"]
    xlsx = await biblio.appel("GET", f"/rapports/{type_}", attendu=200, params={"format": "xlsx"})
    cellules = [c for ws in load_workbook(io.BytesIO(xlsx.content)) for ligne in ws.iter_rows() for c in ligne]
    assert all(c.data_type != "f" for c in cellules)
    if type_ != "activite":
        piege = next(c for c in cellules if isinstance(c.value, str) and c.value.startswith("="))
        assert piege.quotePrefix
    assert (await biblio.lire("/journal", action="rapport.exporter"))["total"] == 2


async def test_classeur_neutralise_les_formules():
    pieges = ["=1+1", "+243810000000", "-5", "@somme"]
    contenu = classeur((("Test", ("Valeur",), [(p,) for p in pieges]),))
    lues = [ligne[0] for ligne in load_workbook(io.BytesIO(contenu)).active.iter_rows(min_row=2)]
    # La valeur affichée reste exacte : un numéro de téléphone garde son « + ».
    assert [c.value for c in lues] == pieges and all(c.data_type == "s" and c.quotePrefix for c in lues)


async def test_indicateurs(async_engine, biblio):
    await biblio.regle()
    un, deux = await biblio.impetrant("UN"), await biblio.impetrant("DEUX")
    livres = [await biblio.exemplaire(f"Livre {i}") for i in range(4)]
    await biblio.exemplaire("Référence", type_ouvrage="REFERENCE")
    a = (await biblio.preter(un["id"], livres[0]["id"]))["prets"][0]
    await sql(async_engine, "UPDATE biblio_prets SET sorti_le = now() - interval '9 days', echeance = now() - interval '2 days' WHERE id = :i", i=a["id"])
    await biblio.rendre(livres[0]["code_inventaire"])
    await biblio.preter(deux["id"], livres[0]["id"], livres[1]["id"])
    await biblio.appel("POST", "/consultations", attendu=201, json={"code": livres[2]["code_inventaire"]})
    i = await biblio.lire("/indicateurs")
    assert len(i["par_mois"]) == 12 and sum(m["prets"] for m in i["par_mois"]) == i["prets"] == 3
    assert (i["lecteurs_actifs"], i["exemplaires_empruntables"], i["rotation"]) == (2, 4, 0.75)
    assert (i["part_fonds_sorti"], i["retours"], i["part_retours_en_retard"]) == (50.0, 1, 100.0)
    assert i["plus_demandes"][0] == {"id": livres[0]["ouvrage_id"], "titre": "Livre 0", "demandes": 2}
    # Un livre lu dans la salle n'est pas « jamais utilisé ».
    assert [o["titre"] for o in i["jamais_utilises"]] == ["Livre 3", "Référence"] and i["nb_jamais_utilises"] == 2
    await biblio.appel("GET", "/indicateurs", attendu=422, params={"du": "2027-02-01", "au": "2027-01-01"})


async def test_aide_au_retrait(async_engine, biblio):
    vieux, abime, ancienne, recente, actif = [
        await biblio.exemplaire(titre, auteurs=["MBAYE Keba"], annee=annee, exemplaire={"etat": etat})
        for titre, annee, etat in (
            ("Vieux", 2001, "BON"), ("Abîmé", 2020, "ABIME"), ("Audit légal", 2010, "BON"), ("Audit légal", 2022, "BON"),
            ("Actif", 2020, "BON"),
        )
    ]
    await sql(async_engine, "UPDATE biblio_exemplaires SET created_at = now() - interval '4 years' WHERE id IN (:a, :b)", a=vieux["id"], b=actif["id"])
    await biblio.appel("POST", "/consultations", attendu=201, json={"code": actif["code_inventaire"]})
    proposes = {p["exemplaire"]["id"]: p["motifs"] for p in await biblio.lire("/retraits/propositions")}
    assert proposes == {vieux["id"]: ["SANS_PRET"], abime["id"]: ["ABIME"], ancienne["id"]: ["EDITION_DEPASSEE"]}
    assert recente["id"] not in proposes


# --- Récolement ---------------------------------------------------------------


@pytest.mark.parametrize(
    "champs, attendu",
    [
        ({}, "PRESENT"),
        ({"trouve": ("b", "1")}, "MAL_RANGE"),
        ({"prevu": None}, "MAL_RANGE"),
        ({"trouve": None}, "PRESENT"),
        ({"pret_ouvert": True}, "PRETE_PRESENT"),
        ({"statut": "PERDU"}, "RETROUVE"),
        ({"statut": "RETIRE", "attendu": False}, "RETROUVE"),
        ({"attendu": False}, "HORS_PERIMETRE"),
    ],
)
async def test_classer_un_livre_scanne(champs, attendu):
    base = {"statut": "EN_SERVICE", "pret_ouvert": False, "attendu": True, "prevu": ("a", "1"), "trouve": ("a", "1")}
    assert recolement.classer_scan(**{**base, **champs}) == attendu


async def test_campagne_complete_les_huit_resultats(biblio):
    await biblio.regle()
    places = {
        a: (await biblio.appel("POST", "/emplacements", attendu=201, json={"armoire": a, "etagere": "1"})).json()["id"] for a in "AB"
    }

    async def livre(titre: str, armoire: str = "A") -> dict:
        return await biblio.exemplaire(titre, exemplaire={"emplacement_id": places[armoire]})

    present, mal_range, prete_present, perdu, sorti, manquant = [
        await livre(t) for t in ("Présent", "Mal rangé", "Prêté présent", "Perdu", "Sorti", "Manquant")
    ]
    ailleurs = await livre("Armoire B", "B")
    lecteur = await biblio.impetrant()
    await biblio.preter(lecteur["id"], prete_present["id"], sorti["id"])
    await biblio.appel("PATCH", f"/exemplaires/{perdu['id']}", attendu=200, json={"statut": "PERDU"})

    campagne = (await biblio.appel("POST", "/recolements", attendu=201, json={"type": "ARMOIRE", "armoire": "A"})).json()
    base = f"/recolements/{campagne['id']}"
    assert campagne["compte"]["MANQUANT"] == 3 and campagne["compte"]["EN_PRET"] == 2, "Le livre perdu n'est pas attendu."
    double = await biblio.appel("POST", "/recolements", attendu=409, json={"type": "ARMOIRE", "armoire": "a"})
    assert double.json()["detail"]["code"] == "RECOLEMENT_DEJA_OUVERT"

    async def scan(code: str, armoire: str = "A") -> dict:
        corps = {"code": code, "emplacement_id": places[armoire]}
        return (await biblio.appel("POST", f"{base}/scans", attendu=200, json=corps)).json()

    for exemplaire, armoire, attendu in (
        (present, "A", "PRESENT"), (mal_range, "B", "MAL_RANGE"), (prete_present, "A", "PRETE_PRESENT"),
        (perdu, "A", "RETROUVE"), (ailleurs, "A", "HORS_PERIMETRE"),
    ):
        vu = await scan(exemplaire["jeton"], armoire)
        assert vu["ligne"]["resultat"] == attendu and not vu["deja_scanne"], exemplaire
    assert (await scan("9782070368228"))["ligne"]["resultat"] == "CODE_INCONNU"
    assert (await scan("9782070368228"))["deja_scanne"] and (await scan(present["code_inventaire"]))["deja_scanne"]
    compte = (await biblio.lire(base))["compte"]
    assert compte == {r: 1 for r in recolement.DECISIONS}, compte

    # Aucune correction d'office.
    assert (await biblio.lire(f"/scan/{perdu['jeton']}"))["exemplaire"]["statut"] == "PERDU"
    lignes = {l["resultat"]: l for l in (await biblio.lire(f"{base}/lignes"))["items"]}

    async def decider(resultat: str, decision: str, attendu: int = 200):
        corps = {"ligne_ids": [lignes[resultat]["id"]], "decision": decision}
        return await biblio.appel("POST", f"{base}/decisions", attendu=attendu, json=corps)

    assert (await decider("PRESENT", "DECLARER_PERDU", 409)).json()["detail"]["code"] == "DECISION_IMPOSSIBLE"
    await decider("MAL_RANGE", "CORRIGER_EMPLACEMENT")
    await decider("PRETE_PRESENT", "ENREGISTRER_RETOUR")
    await decider("RETROUVE", "REMETTRE_EN_SERVICE")
    await decider("MANQUANT", "DECLARER_PERDU")
    await decider("CODE_INCONNU", "REETIQUETER")

    async def etat(exemplaire: dict) -> dict:
        return (await biblio.lire(f"/scan/{exemplaire['jeton']}"))["exemplaire"]

    assert (await etat(mal_range))["emplacement"] == "Armoire B, étagère 1"
    assert (await etat(prete_present))["disponibilite"] == "DISPONIBLE"
    assert (await etat(perdu))["statut"] == "EN_SERVICE" and (await etat(manquant))["statut"] == "PERDU"
    assert (await etat(sorti))["disponibilite"] == "PRETE"

    await biblio.appel("GET", f"{base}/pv", attendu=409)
    close = (await biblio.appel("POST", f"{base}/cloture", attendu=200)).json()
    assert close["statut"] == "CLOS" and close["compte"] == compte
    pv = await biblio.appel("GET", f"{base}/pv", attendu=200)
    import pdfplumber

    with pdfplumber.open(io.BytesIO(pv.content)) as document:
        texte = "".join(p.extract_text() for p in document.pages)
    assert "Livres attendus 5" in texte and "Déclaré perdu" in texte and "Sans décision" in texte

    # Une campagne close ne change plus, même si le catalogue bouge.
    for chemin, corps in (
        ("scans", {"code": present["jeton"]}), ("cloture", {}),
        ("decisions", {"ligne_ids": [lignes["MANQUANT"]["id"]], "decision": "RECHERCHER"}),
    ):
        refus = await biblio.appel("POST", f"{base}/{chemin}", attendu=409, json=corps)
        assert refus.json()["detail"]["code"] == "RECOLEMENT_CLOS"
    await biblio.rendre(sorti["code_inventaire"])
    assert (await biblio.lire(base))["compte"]["EN_PRET"] == 1
    # Close, elle libère son périmètre.
    await biblio.appel("POST", "/recolements", attendu=201, json={"type": "ARMOIRE", "armoire": "A"})


async def test_recolement_cloisonne(async_engine, app_client, biblio):
    await biblio.exemplaire()
    campagne = (await biblio.appel("POST", "/recolements", attendu=201, json={"type": "TOUT"})).json()
    autre = await creer_biblio(async_engine, app_client)
    for methode, suite in (("GET", ""), ("GET", "/lignes"), ("GET", "/pv"), ("POST", "/cloture")):
        await autre.appel(methode, f"/recolements/{campagne['id']}{suite}", attendu=404)
    await autre.appel("POST", f"/recolements/{campagne['id']}/scans", attendu=404, json={"code": "BIB-00001"})
    vide = await autre.appel("POST", "/recolements", attendu=409, json={"type": "TOUT"})
    assert vide.json()["detail"]["code"] == "PERIMETRE_VIDE"


# --- Notices en ligne ---------------------------------------------------------


def lire_donnee(nom: str) -> bytes:
    return (DONNEES / nom).read_bytes()


async def test_isbn10():
    assert notices.isbn10("9782070368228") == "207036822X" and notices.isbn10("9791234567896") is None


async def test_analyse_des_vraies_reponses_de_la_bnf():
    orwell = notices.analyser_bnf(lire_donnee("bnf_1984.xml"))
    assert (orwell["titre"], orwell["auteurs"], orwell["editeur"], orwell["annee"], orwell["langue"]) == (
        "1984", ["ORWELL George"], "Gallimard", 1991, "fr",
    )
    langlois = notices.analyser_bnf(lire_donnee("bnf_langlois.xml"))
    assert langlois["titre"] == "Comptabilité financière" and langlois["sous_titre"] == "comptabilité générale : manuel, exercices"
    assert langlois["auteurs"] == ["LANGLOIS Georges", "FRIÉDÉRICH Micheline"] and langlois["edition"] == "24e éd."
    assert notices.analyser_bnf(lire_donnee("bnf_vide.xml")) is None


async def test_analyse_open_library():
    notice = notices.analyser_openlibrary(lire_donnee("ol_9782070368228.json"), ["ORWELL George"])
    assert (notice["titre"], notice["editeur"], notice["annee"], notice["langue"]) == ("1984", "Gallimard", 1993, "fr")
    assert notices._auteurs_openlibrary(lire_donnee("ol_9782070368228.json")) == ["/authors/OL118077A"]


@pytest.mark.parametrize("contenu", [b"<html>", b"", b'<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'])
async def test_xml_inattendu_ou_piege_refuse(contenu):
    with pytest.raises(notices.ServiceIndisponible):
        notices.analyser_bnf(contenu)


def _services(monkeypatch, repondre) -> list[str]:
    """Remplace le réseau : `repondre(requete)` rend la réponse. Rend la liste des adresses appelées."""
    appels: list[str] = []

    def transport(requete: httpx.Request) -> httpx.Response:
        appels.append(str(requete.url))
        return repondre(requete)

    vrai = httpx.AsyncClient
    monkeypatch.setattr(
        notices.httpx, "AsyncClient", lambda **options: vrai(**options, transport=httpx.MockTransport(transport))
    )
    return appels


async def test_catalogage_possible_quand_les_deux_services_sont_en_panne(biblio, monkeypatch):
    def panne(requete):
        raise httpx.ConnectTimeout("panne", request=requete)

    appels = _services(monkeypatch, panne)
    vu = await biblio.lire("/notices/9782070368228")
    assert vu == {"isbn13": "9782070368228", "trouve": False, "indisponible": True, "notice": None} and len(appels) == 2
    ouvrage = await biblio.ouvrage("1984", isbn13="9782070368228")
    await biblio.appel("POST", f"/ouvrages/{ouvrage['id']}/couverture-en-ligne", attendu=404)
    await biblio.appel("GET", "/notices/123", attendu=422)


async def test_bnf_puis_open_library(biblio, monkeypatch):
    def repondre(requete):
        hote = requete.url.host
        if hote == "catalogue.bnf.fr":
            assert "207036822X" in str(requete.url)
            return httpx.Response(200, content=lire_donnee("bnf_vide.xml"))
        if requete.url.path == "/isbn/9782070368228.json":
            return httpx.Response(302, headers={"location": "/books/OL8838059M.json"})
        if requete.url.path == "/books/OL8838059M.json":
            return httpx.Response(200, content=lire_donnee("ol_9782070368228.json"))
        return httpx.Response(200, content=lire_donnee("ol_auteur.json"))

    _services(monkeypatch, repondre)
    vu = await biblio.lire("/notices/2-07-036822-X")
    assert vu["trouve"] and vu["notice"]["source"] == "OPEN_LIBRARY" and vu["notice"]["auteurs"] == ["ORWELL George"]
    assert (await biblio.lire("/ouvrages"))["total"] == 0, "Rien n'est enregistré sans validation."


async def test_redirection_vers_un_autre_hote_refusee(monkeypatch):
    appels = _services(monkeypatch, lambda r: httpx.Response(302, headers={"location": "http://169.254.169.254/secret"}))
    assert await notices.couverture("9782070368228") is None and len(appels) == 1


async def test_couverture_en_ligne_reencodee(app_client, biblio, monkeypatch, tmp_path):
    from app.modules.bibliotheque.services import couvertures

    monkeypatch.setattr(couvertures.settings, "upload_dir", str(tmp_path))
    image = io.BytesIO()
    Image.new("RGB", (900, 1200), "navy").save(image, "PNG")
    _services(monkeypatch, lambda r: httpx.Response(200, content=image.getvalue()))
    ouvrage = await biblio.ouvrage("1984", isbn13="9782070368228", source_notice="BNF")
    fiche = (await biblio.appel("POST", f"/ouvrages/{ouvrage['id']}/couverture-en-ligne", attendu=200)).json()
    servie = await app_client.get(f"/api/v1{fiche['couverture']}")
    assert servie.headers["content-type"] == "image/jpeg" and Image.open(io.BytesIO(servie.content)).width == 400


async def test_second_scan_garde_la_decision_deja_appliquee(biblio):
    exemplaire = await biblio.exemplaire()
    code = exemplaire["code_inventaire"]
    campagne = (await biblio.appel("POST", "/recolements", attendu=201, json={"type": "TOUT"})).json()
    base = f"/recolements/{campagne['id']}"
    await biblio.appel("POST", f"/exemplaires/{exemplaire['id']}/retrait", attendu=200, json={"motif": "OBSOLETE"})
    vu = (await biblio.appel("POST", f"{base}/scans", json={"code": code})).json()["ligne"]
    assert vu["resultat"] == "RETROUVE"
    await biblio.appel("POST", f"{base}/decisions", attendu=200, json={"ligne_ids": [vu["id"]], "decision": "REMETTRE_EN_SERVICE"})
    encore = (await biblio.appel("POST", f"{base}/scans", json={"code": code})).json()
    assert encore["deja_scanne"] is True
    assert (encore["ligne"]["resultat"], encore["ligne"]["decision"]) == ("RETROUVE", "REMETTRE_EN_SERVICE")

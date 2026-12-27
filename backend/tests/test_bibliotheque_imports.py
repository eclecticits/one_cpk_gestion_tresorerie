"""Bibliothèque, lot 2 : import Excel et étiquettes."""

from __future__ import annotations

import io

import pytest
from openpyxl import Workbook, load_workbook

from app.modules.bibliotheque.services import etiquettes, imports
from tests.biblio_outils import creer_biblio, sql

pytestmark = pytest.mark.asyncio

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def classeur(*lignes: dict, colonnes=None) -> bytes:
    colonnes = colonnes or list(dict.fromkeys(c for ligne in lignes for c in ligne))
    wb = Workbook()
    wb.active.append(colonnes)
    for ligne in lignes:
        wb.active.append([ligne.get(c) for c in colonnes])
    sortie = io.BytesIO()
    wb.save(sortie)
    return sortie.getvalue()


async def apercu(biblio, contenu: bytes, attendu: int = 201, nom: str = "livres.xlsx") -> dict:
    return (
        await biblio.appel("POST", "/imports/apercu", attendu=attendu, files={"fichier": (nom, contenu, XLSX)})
    ).json()


async def confirmer(biblio, import_id: int, attendu: int = 200, **corps) -> dict:
    return (await biblio.appel("POST", f"/imports/{import_id}/confirmer", attendu=attendu, json=corps)).json()


LIVRES = (
    {"titre*": "Audit légal", "auteurs": "MBAYE Keba", "annee": 2021, "isbn": "978-0-306-40615-7", "domaine*": "AUD",
     "nb_exemplaires": 2, "armoire": "A", "etagere": 3, "prix": "45,50", "date_acquisition": "15/01/2026"},
    {"titre*": "Fiscalité", "auteurs": "NGOY Paul ; ILUNGA Marie", "annee": 2020, "domaine*": "Fiscalité et finances publiques",
     "pret_autorise": "non"},
)


async def test_apercu_n_ecrit_ni_ouvrage_ni_exemplaire(biblio):
    vu = await apercu(biblio, classeur(*LIVRES))
    assert (vu["nouveaux"], vu["ajoutes"], vu["doublons"], vu["erreurs"], vu["exemplaires"]) == (2, 0, 0, 0, 3)
    stats = await biblio.lire("/stats")
    assert stats["ouvrages"] == stats["exemplaires"] == 0 and await biblio.lire("/emplacements") == []


async def test_confirmation_cree_tout(biblio):
    vu = await apercu(biblio, classeur(*LIVRES))
    await confirmer(biblio, vu["id"])
    audit = (await biblio.lire("/ouvrages", q="audit"))["items"][0]
    fiche = await biblio.lire(f"/ouvrages/{audit['id']}")
    premier, second = fiche["exemplaires"]
    assert fiche["isbn13"] == "9780306406157" and fiche["cote_proposee"] == premier["cote"] == "AUD MBA 2021"
    assert (premier["prix"], premier["date_acquisition"]) == ("45.50", "2026-01-15")
    assert premier["emplacement"] == second["emplacement"] == "Armoire A, étagère 3"
    assert premier["jeton"] != second["jeton"] and premier["code_inventaire"] != second["code_inventaire"]
    fiscalite = (await biblio.lire("/ouvrages", q="ilunga"))["items"][0]
    assert fiscalite["disponibilite"] == "SUR_PLACE"


async def test_meme_fichier_deux_fois_sans_doublon(biblio):
    contenu = classeur(*LIVRES)
    premier = await apercu(biblio, contenu)
    second = await apercu(biblio, contenu)
    await confirmer(biblio, premier["id"])
    # Un aperçu fait avant la confirmation de l'autre ne passe pas en force.
    assert (await confirmer(biblio, second["id"], attendu=409))["detail"]["code"] == "APERCU_PERIME"
    # Même contenu réenregistré par Excel : octets différents, mêmes lignes.
    relu = await apercu(biblio, classeur(*LIVRES, colonnes=[*LIVRES[0], "pret_autorise", "langue"]))
    assert relu["doublons"] == 2 and "Déjà importée" in relu["lignes"][0]["motif"]
    assert (await confirmer(biblio, relu["id"], attendu=409))["detail"]["code"] == "RIEN_A_IMPORTER"
    assert (await confirmer(biblio, premier["id"], attendu=409))["detail"]["code"] == "IMPORT_DEJA_TRAITE"
    stats = await biblio.lire("/stats")
    assert (stats["ouvrages"], stats["exemplaires"]) == (2, 3)


async def test_classement_ligne_par_ligne(biblio):
    await biblio.ouvrage("Audit légal", isbn13="9780306406157")
    await biblio.ouvrage("Droit OHADA", auteurs=["DIOP Awa"], annee=2019)
    vu = await apercu(biblio, classeur(
        {"titre": "Autre titre", "isbn": 9780306406157.0, "domaine": "AUD"},
        {"titre": "droit ohada", "auteurs": "Diop  Awa", "annee": 2019, "domaine": "DRT"},
        {"titre": "Nouveau", "domaine": "cpt"},
        {"titre": "NOUVEAU", "domaine": "CPT", "nb_exemplaires": 3},
        {"titre": "Nouveau", "domaine": "cpt"},
        {"titre": "", "domaine": "CPT", "annee": 2020},
        {"titre": "Sans domaine", "domaine": "XYZ"},
        {"titre": "Faux ISBN", "domaine": "CPT", "isbn": "9780306406158"},
        {"titre": "Date folle", "domaine": "CPT", "date_acquisition": "hier"},
    ))
    assert [(l["ligne"], l["statut"]) for l in vu["lignes"]] == [
        (2, "EXEMPLAIRE_AJOUTE"), (3, "EXEMPLAIRE_AJOUTE"), (4, "NOUVEAU"), (5, "EXEMPLAIRE_AJOUTE"), (6, "DOUBLON"),
        (7, "ERREUR"), (8, "ERREUR"), (9, "ERREUR"), (10, "ERREUR"),
    ]
    motifs = {l["ligne"]: l["motif"] for l in vu["lignes"]}
    assert "ligne 4" in motifs[5] and "ligne 4" in motifs[6]
    assert motifs[7] == "Titre manquant." and "XYZ" in motifs[8] and "clé de contrôle" in motifs[9]
    assert (await confirmer(biblio, vu["id"], attendu=409))["detail"]["code"] == "LIGNES_EN_ERREUR"
    await confirmer(biblio, vu["id"], exclure_erreurs=True)
    stats = await biblio.lire("/stats")
    assert (stats["ouvrages"], stats["exemplaires"]) == (3, 8)


async def test_erreur_pendant_la_confirmation_n_enregistre_rien(biblio, monkeypatch):
    vu = await apercu(biblio, classeur(*LIVRES))
    vrai = imports.codes.nouveau_jeton
    appels = []

    def jeton_defaillant():
        appels.append(1)
        if len(appels) == 3:
            raise RuntimeError("panne au troisième exemplaire")
        return vrai()

    monkeypatch.setattr(imports.codes, "nouveau_jeton", jeton_defaillant)
    # L'application transforme la panne en erreur 500 ; rien ne doit rester en base.
    await confirmer(biblio, vu["id"], attendu=500)
    monkeypatch.setattr(imports.codes, "nouveau_jeton", vrai)
    stats = await biblio.lire("/stats")
    assert stats["ouvrages"] == stats["exemplaires"] == 0 and await biblio.lire("/emplacements") == []
    assert (await biblio.lire(f"/imports/{vu['id']}"))["statut"] == "APERCU"
    assert (await biblio.ouvrage())["exemplaires"][0]["code_inventaire"] == "BIB-00001"


async def test_annulation_tant_que_rien_n_a_servi(biblio):
    garde = await biblio.ouvrage("Droit OHADA", auteurs=["DIOP Awa"], annee=2019)
    contenu = classeur(*LIVRES, {"titre*": "Droit OHADA", "auteurs": "DIOP Awa", "annee": 2019, "domaine*": "DRT"})
    vu = await apercu(biblio, contenu)
    await confirmer(biblio, vu["id"])
    annule = (await biblio.appel("POST", f"/imports/{vu['id']}/annuler", attendu=200)).json()
    assert annule["statut"] == "ANNULE"
    stats = await biblio.lire("/stats")
    assert (stats["ouvrages"], stats["exemplaires"]) == (1, 1)
    assert (await biblio.lire(f"/ouvrages/{garde['id']}"))["nb_exemplaires"] == 1
    # Annulé, le même fichier redevient importable.
    refait = await apercu(biblio, contenu)
    assert refait["doublons"] == 0
    await confirmer(biblio, refait["id"])
    lecteur = await biblio.impetrant()
    exemplaire = (await biblio.lire("/exemplaires", import_id=refait["id"], q="audit"))["items"][0]
    await biblio.preter(lecteur["id"], exemplaire["id"])
    await biblio.rendre(exemplaire["code_inventaire"])
    refus = (await biblio.appel("POST", f"/imports/{refait['id']}/annuler", attendu=409)).json()["detail"]
    assert refus["code"] == "IMPORT_UTILISE" and "prêté" in refus["message"]


async def test_fichiers_refuses(biblio, monkeypatch):
    assert (await apercu(biblio, b"pas un classeur", 422))["detail"]["code"] == "FICHIER_ILLISIBLE"
    assert (await apercu(biblio, classeur(*LIVRES), 422, nom="livres.csv"))["detail"]["code"] == "FICHIER_ILLISIBLE"
    assert (await apercu(biblio, classeur({"auteurs": "X"}), 422))["detail"]["code"] == "COLONNES_MANQUANTES"
    assert (await apercu(biblio, classeur({"titre": None, "domaine": None}), 422))["detail"]["code"] == "FICHIER_VIDE"
    monkeypatch.setattr(imports, "LIGNES_MAX", 1)
    assert (await apercu(biblio, classeur(*LIVRES), 422))["detail"]["code"] == "TROP_DE_LIGNES"
    monkeypatch.setattr(imports, "TAILLE_DEPLIEE_MAX", 10)
    assert (await apercu(biblio, classeur(*LIVRES), 422))["detail"]["code"] == "FICHIER_TROP_LOURD"


async def test_modele_telechargeable_et_importable(biblio):
    reponse = await biblio.appel("GET", "/imports/modele", attendu=200)
    entete = next(load_workbook(io.BytesIO(reponse.content)).worksheets[0].iter_rows(values_only=True))
    assert tuple(c.rstrip("*") for c in entete) == imports.COLONNES
    assert [c for c in entete if c.endswith("*")] == ["titre*", "domaine*"]
    # L'exemple est dans l'aide : dans « Livres », il serait importé comme un vrai livre.
    livre = load_workbook(io.BytesIO(reponse.content))
    assert livre["Livres"]["A2"].value is None
    aide = list(livre["Aide"].iter_rows(values_only=True))
    exemple = next(l for i, l in enumerate(aide) if aide[i - 1][: len(imports.COLONNES)] == imports.COLONNES)
    livre["Livres"].append(exemple)
    rempli = io.BytesIO()
    livre.save(rempli)
    vu = await apercu(biblio, rempli.getvalue())
    assert (vu["nouveaux"], vu["erreurs"]) == (1, 0), vu["lignes"]


def test_prix_non_fini_refuse():
    for prix in ("nan", "NaN", "Infinity", "-1"):
        with pytest.raises(ValueError, match="Prix invalide"):
            imports._prix(prix)


async def test_import_d_une_autre_organisation(async_engine, app_client, biblio):
    vu = await apercu(biblio, classeur(*LIVRES))
    autre = await creer_biblio(async_engine, app_client)
    for methode, suite in (("GET", ""), ("POST", "/confirmer"), ("POST", "/annuler")):
        await autre.appel(methode, f"/imports/{vu['id']}{suite}", attendu=404, json={})


# --- Étiquettes ---------------------------------------------------------------


async def test_etiquettes(biblio, async_engine):
    ouvrage = await biblio.ouvrage(nombre=3)
    ids = [e["id"] for e in ouvrage["exemplaires"]]
    refus = await biblio.appel("POST", "/etiquettes", attendu=409, json={"exemplaire_ids": ids})
    assert refus.json()["detail"]["code"] == "ADRESSE_PUBLIQUE_MANQUANTE"
    await biblio.appel("PUT", "/reglages", attendu=200, json={"url_publique": "https://biblio.example.com"})
    pdf = await biblio.appel("POST", "/etiquettes", attendu=200, json={"exemplaire_ids": ids, "premiere_case": 23})
    assert pdf.content.startswith(b"%PDF")

    import pdfplumber

    with pdfplumber.open(io.BytesIO(pdf.content)) as document:
        # Cases 23 et 24 de la première planche, puis une seconde planche.
        assert len(document.pages) == 2
        textes = [page.extract_text() for page in document.pages]
    assert "BIB-00001" in textes[0] and "BIB-00002" in textes[0] and "BIB-00003" in textes[1]
    assert ouvrage["exemplaires"][0]["cote"].split()[0] in textes[0]
    petite = await biblio.appel("POST", "/etiquettes", attendu=422, json={"exemplaire_ids": ids, "lignes": 20})
    assert petite.json()["detail"]["code"] == "ETIQUETTE_TROP_PETITE"
    await biblio.appel("POST", "/etiquettes", attendu=422, json={"exemplaire_ids": ids, "premiere_case": 25})
    await biblio.appel("POST", "/etiquettes", attendu=404, json={"exemplaire_ids": [ids[0] + 100000]})
    journal = await sql(
        async_engine, "SELECT metadata_json FROM biblio_journal WHERE organisation_id = :o AND action = 'etiquettes.imprimer'",
        o=biblio.org_id,
    )
    assert len(journal) == 1 and journal[0][0]["nombre"] == 3


async def test_qr_code_de_deux_centimetres_avec_marge():
    for longueur in (40, 60, 90):
        modules = etiquettes._modules("x" * longueur)
        cote = etiquettes._cote_avec_marge(modules)
        assert cote * modules / (modules + 8) == pytest.approx(20)
    assert etiquettes.sigle("Conseil Provincial de Kinshasa", "cpk") == "CPK"

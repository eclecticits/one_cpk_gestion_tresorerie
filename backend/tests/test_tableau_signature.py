"""Signature des rapports du Tableau : Commission Tableau du conseil, Président ou Présidente, puis le nom."""
from __future__ import annotations

import io
from datetime import date

import openpyxl
import pdfplumber
import pytest
from sqlalchemy import delete

from app.models.commission_member import CommissionMember, CommissionRole
from app.models.service import Service
from app.modules.tableau import rapport_complet as R
from app.modules.tableau import verdict as V
from app.modules.tableau.report_generator import generate_analyse_report
from app.modules.tableau.signature import Signature, commission_du_conseil, qualite_president, signature_commission


def test_commission_du_conseil():
    assert commission_du_conseil("Conseil Provincial de Kinshasa") == "Commission Tableau du Conseil Provincial de Kinshasa"
    assert commission_du_conseil("Conseil National") == "Commission Tableau du Conseil National"
    assert commission_du_conseil("") == "Commission Tableau"


def test_qualite_selon_le_sexe():
    assert qualite_president("M") == "Président"
    assert qualite_president("F") == "Présidente"
    # Sexe inconnu : on n'accorde pas au hasard.
    assert qualite_president(None) == "Président(e)"


SIGNATURE = Signature(commission="Commission Tableau du Conseil Provincial de Kinshasa", qualite="Présidente", nom="KABILA Marie")


def _donnees(definitif: bool = True):
    ctx = R.ContexteRapport(
        exercice="2026", date_situation=date(2026, 1, 10), source="Fichier test.xlsx", organisation="Conseil Provincial de Kinshasa",
        reglages=V.TableauReglages(), exercice_annee=2026, genere_le=date(2026, 11, 8), signature=SIGNATURE, definitif=definitif,
    )
    dossier = {
        "id": 1, "numero_ordre": "EC/16.00001", "nom": "MEMBRE", "prenom": None, "categorie": "EC Cabinet", "cotisation_payee": True,
        "assurance": None, "chiffre_affaires": None, "heures_forco": 130.0, "sexe": "M", "anciennete": "Ancien",
        "telephone": "", "email": "", "conclusion": V.INSCRIT, "conclusion_motif": None, "raw_data": {},
    }
    return R.construire_donnees([dossier], ctx)


def test_la_signature_clot_le_pdf_et_l_excel():
    with pdfplumber.open(io.BytesIO(R.build_pdf(_donnees()))) as pdf:
        derniere = pdf.pages[-1].extract_text() or ""
    lignes = [l.strip() for l in derniere.splitlines()]
    debut = lignes.index(SIGNATURE.commission)
    assert lignes[debut + 1:debut + 3] == ["Présidente", "KABILA Marie"]

    classeur = openpyxl.load_workbook(io.BytesIO(R.build_excel(_donnees())))
    valeurs = [c.value for c in classeur.worksheets[-1]["B"] if c.value]
    assert valeurs[-3:] == SIGNATURE.lignes()


def test_un_projet_ne_porte_pas_la_signature():
    with pdfplumber.open(io.BytesIO(R.build_pdf(_donnees(definitif=False)))) as pdf:
        texte = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert SIGNATURE.nom not in texte
    classeur = openpyxl.load_workbook(io.BytesIO(R.build_excel(_donnees(definitif=False))))
    assert SIGNATURE.nom not in [c.value for c in classeur.worksheets[-1]["B"]]


def test_la_signature_clot_le_rapport_d_analyse():
    texte = generate_analyse_report("2026", {}, [], signature=SIGNATURE.lignes())
    lignes = texte.splitlines()
    assert lignes[lignes.index(SIGNATURE.commission) + 1:lignes.index(SIGNATURE.commission) + 3] == ["Présidente", "KABILA Marie"]
    assert texte.rstrip().endswith("═" * 60)


@pytest.mark.asyncio
async def test_president_de_la_commission_tableau(db_session, test_admin_user):
    org = test_admin_user.organisation_id
    service = Service(code="CTSIGN", libelle="Commission Tableau (test signature)", organisation_id=org)
    db_session.add(service)
    await db_session.flush()
    try:
        # Aucun président désigné : la commission signe seule.
        sans = await signature_commission(db_session, org, "Conseil de test")
        assert sans.lignes() == ["Commission Tableau du Conseil de test", "Président(e)"]

        db_session.add_all([
            CommissionMember(service_id=service.id, full_name="MEMBRE Simple", role_type=CommissionRole.MEMBRE),
            CommissionMember(service_id=service.id, full_name="NSIMBA Claire", role_type=CommissionRole.PRESIDENT, custom_title="Présidente"),
        ])
        await db_session.flush()
        signature = await signature_commission(db_session, org, "Conseil Provincial de Kinshasa")
        assert signature.lignes() == ["Commission Tableau du Conseil Provincial de Kinshasa", "Présidente", "NSIMBA Claire"]
    finally:
        await db_session.rollback()
        await db_session.execute(delete(Service).where(Service.code == "CTSIGN"))
        await db_session.commit()


# ── Signature et sceau : images et valeurs saisies ──────────────────────────


def _png_sur_fond_blanc(largeur: int = 200, hauteur: int = 100) -> bytes:
    """Un trait noir sur fond blanc, comme une signature photographiée."""
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (largeur, hauteur), (250, 250, 248))
    ImageDraw.Draw(image).rectangle((50, 40, 149, 59), fill=(10, 10, 40))
    tampon = io.BytesIO()
    image.save(tampon, format="JPEG")
    return tampon.getvalue()


def test_le_fond_est_retire_et_l_image_recadree():
    from PIL import Image

    from app.modules.tableau.signature import preparer_image

    image = Image.open(io.BytesIO(preparer_image(_png_sur_fond_blanc(), "signature")))
    assert image.format == "PNG" and image.mode == "RGBA"
    # Recadrée sur le trait (à la compression JPEG près).
    assert abs(image.width - 100) <= 4 and abs(image.height - 20) <= 4
    assert image.getpixel((image.width // 2, image.height // 2))[3] == 255


def test_une_image_illisible_ou_vide_est_refusee():
    from fastapi import HTTPException
    from PIL import Image

    from app.modules.tableau.signature import preparer_image

    with pytest.raises(HTTPException) as illisible:
        preparer_image(b"pas une image", "signature")
    assert illisible.value.status_code == 400
    blanc = io.BytesIO()
    Image.new("RGB", (50, 50), "white").save(blanc, format="PNG")
    with pytest.raises(HTTPException) as vide:
        preparer_image(blanc.getvalue(), "sceau")
    assert "vide" in vide.value.detail


def _avec_images(definitif: bool):
    from dataclasses import replace

    from app.modules.tableau.signature import preparer_image

    image = preparer_image(_png_sur_fond_blanc(), "signature")
    donnees = _donnees(definitif=definitif)
    donnees["ctx"].signature = replace(SIGNATURE, image=image, sceau=image)
    return donnees


def test_signature_et_sceau_poses_sur_le_definitif_seulement():
    with pdfplumber.open(io.BytesIO(R.build_pdf(_avec_images(True)))) as pdf:
        assert len(pdf.pages[-1].images) == 2
        lignes = [l.strip() for l in (pdf.pages[-1].extract_text() or "").splitlines()]
    # Le nom reste sous les images, juste après la qualité dans le texte.
    debut = lignes.index(SIGNATURE.commission)
    assert lignes[debut + 1:debut + 3] == ["Présidente", "KABILA Marie"]
    classeur = openpyxl.load_workbook(io.BytesIO(R.build_excel(_avec_images(True))))
    assert len(classeur.worksheets[-1]._images) == 2

    with pdfplumber.open(io.BytesIO(R.build_pdf(_avec_images(False)))) as pdf:
        assert all(not page.images for page in pdf.pages)
    assert not openpyxl.load_workbook(io.BytesIO(R.build_excel(_avec_images(False)))).worksheets[-1]._images


@pytest.mark.asyncio
async def test_le_nom_et_la_qualite_saisis_priment(db_session, test_admin_user):
    from app.modules.tableau.models import TableauSignatureConseil
    from app.modules.tableau.signature import enregistrer_image, enregistrer_signature, etat_signature, preparer_image

    org = test_admin_user.organisation_id
    try:
        await enregistrer_signature(db_session, org, test_admin_user.id, nom="  MUKENDI Paul ", qualite="Président a.i.")
        await enregistrer_image(db_session, org, test_admin_user.id, "signature", preparer_image(_png_sur_fond_blanc(), "signature"))
        signature = await signature_commission(db_session, org, "Conseil de test")
        assert signature.lignes() == ["Commission Tableau du Conseil de test", "Président a.i.", "MUKENDI Paul"]
        assert signature.image and signature.sceau is None
        etat = await etat_signature(db_session, org, "Conseil de test")
        assert (etat["a_signature"], etat["sceau_source"], etat["qualite_calculee"]) == (True, None, "Président(e)")

        # Vider les champs rend la main à la composition de la Commission.
        await enregistrer_signature(db_session, org, test_admin_user.id, nom="", qualite=None)
        assert (await signature_commission(db_session, org, "Conseil de test")).lignes() == ["Commission Tableau du Conseil de test", "Président(e)"]
    finally:
        await db_session.rollback()
        await db_session.execute(delete(TableauSignatureConseil).where(TableauSignatureConseil.organisation_id == org))
        await db_session.commit()


@pytest.mark.asyncio
async def test_routes_signature_et_sceau(app_client, admin_access_token, db_session, test_admin_user):
    from app.modules.tableau.models import TableauSignatureConseil

    session = {"Authorization": f"Bearer {admin_access_token}"}
    try:
        assert (await app_client.get("/api/v1/tableau/signature")).status_code == 401
        assert (await app_client.get("/api/v1/tableau/signature/image/signature", headers=session)).status_code == 404

        envoi = await app_client.post(
            "/api/v1/tableau/signature/image/signature", headers=session,
            files={"file": ("signature.jpg", _png_sur_fond_blanc(), "image/jpeg")},
        )
        assert envoi.status_code == 200, envoi.text
        assert envoi.json()["a_signature"] is True
        image = await app_client.get("/api/v1/tableau/signature/image/signature", headers=session)
        assert image.status_code == 200 and image.headers["content-type"] == "image/png"

        refus = await app_client.post(
            "/api/v1/tableau/signature/image/sceau", headers=session,
            files={"file": ("sceau.png", b"pas une image", "image/png")},
        )
        assert refus.status_code == 400

        maj = await app_client.put("/api/v1/tableau/signature", headers=session, json={"signataire_nom": "NSIMBA Claire", "signataire_qualite": "Présidente"})
        assert maj.status_code == 200 and maj.json()["signataire_nom"] == "NSIMBA Claire"

        retrait = await app_client.delete("/api/v1/tableau/signature/image/signature", headers=session)
        assert retrait.status_code == 200 and retrait.json()["a_signature"] is False
    finally:
        await db_session.rollback()
        await db_session.execute(delete(TableauSignatureConseil).where(TableauSignatureConseil.organisation_id == test_admin_user.organisation_id))
        await db_session.commit()


# ── Disposition choisie par l'utilisateur ───────────────────────────────────


def test_la_disposition_est_completee_et_ramenee_dans_la_zone():
    from app.modules.tableau.signature import DISPOSITION_DEFAUT, LARGEURS_MM, ZONE_HAUTEUR_MM, ZONE_LARGEUR_MM, normaliser_disposition

    assert normaliser_disposition(None) == DISPOSITION_DEFAUT
    dispo = normaliser_disposition({
        "signature": {"x": -10, "y": 500, "largeur": 999},
        "sceau": {"x": "abc", "y": 10, "largeur": 1},
        "sceau_dessus": False,
    })
    assert dispo["signature"] == {"x": 0.0, "y": ZONE_HAUTEUR_MM, "largeur": LARGEURS_MM["signature"][1]}
    assert dispo["sceau"] == {"x": DISPOSITION_DEFAUT["sceau"]["x"], "y": 10.0, "largeur": LARGEURS_MM["sceau"][0]}
    assert dispo["sceau_dessus"] is False
    assert normaliser_disposition({"signature": {"x": ZONE_LARGEUR_MM}})["signature"]["x"] == ZONE_LARGEUR_MM


def test_le_pdf_pose_chaque_image_a_la_place_et_a_la_taille_choisies():
    from dataclasses import replace

    from reportlab.lib.units import mm

    from app.modules.tableau.signature import preparer_image

    image = preparer_image(_png_sur_fond_blanc(), "signature")
    donnees = _donnees(definitif=True)
    donnees["ctx"].signature = replace(SIGNATURE, image=image, sceau=image, disposition={
        "signature": {"x": 60, "y": 18, "largeur": 40},
        "sceau": {"x": 15, "y": 18, "largeur": 20},
        "sceau_dessus": True,
    })
    with pdfplumber.open(io.BytesIO(R.build_pdf(donnees))) as pdf:
        images = sorted(pdf.pages[-1].images, key=lambda i: i["x0"])
        # Marge droite de la page, puis la marge intérieure du cadre (6 pt), que le texte respecte aussi.
        droite_utile = pdf.pages[-1].width - 15 * mm - 6
    sceau, signature = images
    assert abs((signature["x1"] - signature["x0"]) - 40 * mm) < 1
    assert abs((sceau["x1"] - sceau["x0"]) - 20 * mm) < 1
    # Centres : à 60 mm et 15 mm du bord gauche de la zone, elle-même calée à droite (80 mm).
    gauche_zone = droite_utile - 80 * mm
    assert abs((signature["x0"] + signature["x1"]) / 2 - (gauche_zone + 60 * mm)) < 1
    assert abs((sceau["x0"] + sceau["x1"]) / 2 - (gauche_zone + 15 * mm)) < 1

    classeur = openpyxl.load_workbook(io.BytesIO(R.build_excel(donnees)))
    assert len(classeur.worksheets[-1]._images) == 2


@pytest.mark.asyncio
async def test_route_disposition(app_client, admin_access_token, db_session, test_admin_user):
    from app.modules.tableau.models import TableauSignatureConseil
    from app.modules.tableau.signature import DISPOSITION_DEFAUT

    session = {"Authorization": f"Bearer {admin_access_token}"}
    try:
        corps = {"signature": {"x": 40, "y": 10, "largeur": 35}, "sceau": {"x": 70, "y": 25, "largeur": 25}, "sceau_dessus": False}
        reponse = await app_client.put("/api/v1/tableau/signature/disposition", headers=session, json=corps)
        assert reponse.status_code == 200, reponse.text
        assert reponse.json()["disposition"] == {
            "signature": {"x": 40.0, "y": 10.0, "largeur": 35.0}, "sceau": {"x": 70.0, "y": 25.0, "largeur": 25.0}, "sceau_dessus": False,
        }
        assert reponse.json()["disposition_personnalisee"] is True
        defaut = await app_client.put("/api/v1/tableau/signature/disposition", headers=session)
        assert defaut.status_code == 200
        assert defaut.json()["disposition"] == DISPOSITION_DEFAUT
        assert defaut.json()["disposition_personnalisee"] is False
    finally:
        await db_session.rollback()
        await db_session.execute(delete(TableauSignatureConseil).where(TableauSignatureConseil.organisation_id == test_admin_user.organisation_id))
        await db_session.commit()

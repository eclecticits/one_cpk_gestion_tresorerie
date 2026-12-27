"""Planches A4 d'étiquettes à QR code."""

from __future__ import annotations

import io
from dataclasses import dataclass

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.organisation import Organisation
from app.models.user import User

from ..audit import journaliser
from ..erreurs import conflit, introuvable, invalide
from ..models import BiblioExemplaire
from .reglages import lire_reglages

LARGEUR_A4, HAUTEUR_A4 = 210.0, 297.0
#: Côté du QR code, hors marge blanche : en dessous, un téléphone ordinaire peine.
QR_MM = 20.0
MARGE_INTERNE_MM = 1.5
#: Place du texte à droite du QR code.
TEXTE_MIN_MM = 16.0


@dataclass(frozen=True)
class Planche:
    colonnes: int = 3
    lignes: int = 8
    marge_haut: float = 10.0
    marge_gauche: float = 8.0
    ecart_horizontal: float = 2.0
    ecart_vertical: float = 0.0
    premiere_case: int = 1

    @property
    def largeur(self) -> float:
        return (LARGEUR_A4 - 2 * self.marge_gauche - (self.colonnes - 1) * self.ecart_horizontal) / self.colonnes

    @property
    def hauteur(self) -> float:
        return (HAUTEUR_A4 - 2 * self.marge_haut - (self.lignes - 1) * self.ecart_vertical) / self.lignes

    def verifier(self) -> None:
        if self.premiere_case > self.colonnes * self.lignes:
            raise invalide("CASE_HORS_PLANCHE", f"Cette planche n'a que {self.colonnes * self.lignes} cases.")
        cote = _cote_avec_marge(_modules("x" * 60)) + 2 * MARGE_INTERNE_MM
        if self.hauteur < cote or self.largeur < cote + TEXTE_MIN_MM:
            raise invalide(
                "ETIQUETTE_TROP_PETITE",
                f"Étiquettes de {self.largeur:.0f} × {self.hauteur:.0f} mm : trop petites pour un QR code de 2 cm. "
                "Réduisez le nombre de colonnes ou de lignes.",
            )


def _qr(adresse: str):
    from reportlab.graphics.barcode.qr import QrCodeWidget

    return QrCodeWidget(adresse, barLevel="M", barBorder=4)


def _modules(adresse: str) -> int:
    qr = _qr(adresse)
    qr.qr.make()
    return qr.qr.getModuleCount()


def _cote_avec_marge(modules: int) -> float:
    """Quatre modules blancs de chaque côté, exigés par la norme, en plus des 2 cm du code."""
    return QR_MM * (modules + 8) / modules


def _raccourcir(canvas, texte: str, police: str, taille: float, largeur: float) -> str:
    if canvas.stringWidth(texte, police, taille) <= largeur:
        return texte
    while texte and canvas.stringWidth(f"{texte}…", police, taille) > largeur:
        texte = texte[:-1]
    return f"{texte}…"


def dessiner(etiquettes: list[tuple[str, str, str]], sigle: str, planche: Planche) -> bytes:
    """`etiquettes` : (adresse du QR code, code d'inventaire, cote)."""
    from reportlab.graphics import renderPDF
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen.canvas import Canvas

    planche.verifier()
    tampon = io.BytesIO()
    canvas = Canvas(tampon, pagesize=A4)
    canvas.setTitle("Étiquettes de la bibliothèque")
    par_page = planche.colonnes * planche.lignes
    page = 0
    for rang, (adresse, code, cote) in enumerate(etiquettes, start=planche.premiere_case - 1):
        while rang // par_page > page:
            canvas.showPage()
            page += 1
        ligne, colonne = divmod(rang % par_page, planche.colonnes)
        gauche = planche.marge_gauche + colonne * (planche.largeur + planche.ecart_horizontal)
        haut = HAUTEUR_A4 - planche.marge_haut - ligne * (planche.hauteur + planche.ecart_vertical)
        qr = _qr(adresse)
        qr.qr.make()
        cote_mm = _cote_avec_marge(qr.qr.getModuleCount())
        qr.barWidth = qr.barHeight = cote_mm * mm
        dessin = Drawing(cote_mm * mm, cote_mm * mm)
        dessin.add(qr)
        bas = haut - planche.hauteur + (planche.hauteur - cote_mm) / 2
        renderPDF.draw(dessin, canvas, (gauche + MARGE_INTERNE_MM) * mm, bas * mm)
        x = gauche + MARGE_INTERNE_MM + cote_mm + 0.5
        place = (gauche + planche.largeur - MARGE_INTERNE_MM - x) * mm
        milieu = haut - planche.hauteur / 2
        for texte, police, taille, decalage in (
            (sigle, "Helvetica", 7, 7.0), (cote, "Helvetica-Bold", 11, 0.5), (code, "Helvetica", 8.5, -5.5),
        ):
            # La cote doit rester lisible en entier : elle rétrécit plutôt que d'être coupée.
            while taille > 6 and canvas.stringWidth(texte, police, taille) > place:
                taille -= 0.5
            canvas.setFont(police, taille)
            canvas.drawString(x * mm, (milieu + decalage) * mm, _raccourcir(canvas, texte, police, taille, place))
    canvas.showPage()
    canvas.save()
    return tampon.getvalue()


async def imprimer(db: AsyncSession, organisation_id: int, user: User, exemplaire_ids: list[int], planche: Planche) -> bytes:
    reglages = await lire_reglages(db, organisation_id)
    if not reglages.url_publique:
        raise conflit(
            "ADRESSE_PUBLIQUE_MANQUANTE",
            "Indiquez d'abord l'adresse publique dans les réglages : elle est imprimée dans chaque QR code.",
        )
    trouves = {
        e.id: e
        for e in await db.scalars(
            select(BiblioExemplaire).where(
                BiblioExemplaire.organisation_id == organisation_id, BiblioExemplaire.id.in_(exemplaire_ids)
            )
        )
    }
    if len(trouves) != len(set(exemplaire_ids)):
        raise introuvable("Exemplaire")
    if any(e.statut == "RETIRE" for e in trouves.values()):
        raise conflit("EXEMPLAIRE_RETIRE", "Un exemplaire retiré ne s'étiquette plus.")
    organisation = await db.get(Organisation, organisation_id)
    choisis = [trouves[i] for i in dict.fromkeys(exemplaire_ids)]
    lignes = [(f"{reglages.url_publique}/b/{e.jeton}", e.code_inventaire, e.cote) for e in choisis]
    pdf = await run_in_threadpool(dessiner, lignes, sigle(organisation.nom, organisation.slug), planche)
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="etiquettes.imprimer", target_type="exemplaire",
        details={"nombre": len(choisis), "premier": choisis[0].code_inventaire, "dernier": choisis[-1].code_inventaire},
    )
    await db.commit()
    return pdf


def sigle(nom: str, slug: str) -> str:
    """Le nom s'il est court, sinon l'identifiant de l'organisation : « cpk » donne CPK."""
    return nom if len(nom) <= 18 else slug.replace("-", " ").upper()

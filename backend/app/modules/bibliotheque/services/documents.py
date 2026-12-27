"""Mise en page commune des documents de la bibliothèque : bons, rapports, procès-verbaux, étiquettes."""

from __future__ import annotations

import io
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from xml.sax.saxutils import escape

from sqlalchemy.ext.asyncio import AsyncSession

from .calendrier import FUSEAU, maintenant

ENCRE = "#1f2933"
GRIS = "#5b6770"
FILET = "#c9d2d6"
FOND = "#eef3f1"
ACCENT = "#1f4e46"


async def identite(db: AsyncSession, organisation_id: int):
    """Nom, contact et logo de l'organisation, tels que réglés pour ses autres documents."""
    from app.services.journaux_annexes import _identite

    from app.models.organisation import Organisation

    organisation = await db.get(Organisation, organisation_id)
    return await _identite(db, organisation_id, organisation.nom if organisation else "")


def jour(valeur: datetime | date | None, *, heure: bool = False) -> str:
    if valeur is None:
        return ""
    if isinstance(valeur, datetime):
        valeur = valeur.astimezone(FUSEAU)
        return valeur.strftime("%d/%m/%Y %H:%M" if heure else "%d/%m/%Y")
    return valeur.strftime("%d/%m/%Y")


def en_texte(valeur: Any) -> str:
    if valeur is None:
        return ""
    if isinstance(valeur, bool):
        return "Oui" if valeur else "Non"
    if isinstance(valeur, (datetime, date)):
        return jour(valeur)
    if isinstance(valeur, Decimal):
        return f"{valeur:.2f}".replace(".", ",")
    if isinstance(valeur, float):
        return f"{valeur:.1f}".replace(".", ",")
    return str(valeur)


class Document:
    """Un PDF à l'en-tête de l'organisation : on empile des blocs, puis `octets()`."""

    def __init__(self, titre: str, sous_titre: str, organisation, *, paysage: bool = False):
        from reportlab.lib.colors import HexColor
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.units import mm

        self.titre, self.organisation = titre, organisation
        self.page = landscape(A4) if paysage else A4
        self.mm, self.couleur = mm, HexColor
        self.largeur = self.page[0] - 30 * mm
        self.corps = ParagraphStyle("corps", fontName="Helvetica", fontSize=9.5, leading=13, textColor=HexColor(ENCRE))
        self.petit = ParagraphStyle("petit", parent=self.corps, fontSize=8, leading=10.5)
        self.petit_gras = ParagraphStyle("petit_gras", parent=self.petit, fontName="Helvetica-Bold")
        self.gris = ParagraphStyle("gris", parent=self.corps, fontSize=9, textColor=HexColor(GRIS))
        self._titre = ParagraphStyle("titre", parent=self.corps, fontName="Helvetica-Bold", fontSize=15, leading=19, textColor=HexColor(ACCENT))
        self._inter = ParagraphStyle("inter", parent=self.corps, fontName="Helvetica-Bold", fontSize=11, leading=15, spaceBefore=8, spaceAfter=3, keepWithNext=1)
        self.blocs: list = []
        self.paragraphe(titre, self._titre)
        if sous_titre:
            self.paragraphe(sous_titre, self.gris)
        self.espace(4)

    def paragraphe(self, texte: str, style=None) -> None:
        from reportlab.platypus import Paragraph

        self.blocs.append(Paragraph(escape(texte).replace("\n", "<br/>"), style or self.corps))

    def intertitre(self, texte: str) -> None:
        self.paragraphe(texte, self._inter)

    def espace(self, millimetres: float) -> None:
        from reportlab.platypus import Spacer

        self.blocs.append(Spacer(1, millimetres * self.mm))

    def tableau(self, colonnes: Sequence[tuple[str, float]], lignes: Sequence[Sequence[Any]], vide: str = "Aucune ligne.") -> None:
        """`colonnes` : (libellé, part de la largeur). L'en-tête se répète à chaque page."""
        from reportlab.platypus import Paragraph, Table, TableStyle

        if not lignes:
            self.paragraphe(vide, self.gris)
            return
        total = sum(part for _, part in colonnes)
        donnees = [[Paragraph(escape(libelle), self.petit_gras) for libelle, _ in colonnes]]
        donnees += [[Paragraph(escape(en_texte(v)), self.petit) for v in ligne] for ligne in lignes]
        table = Table(donnees, colWidths=[self.largeur * part / total for _, part in colonnes], repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), self.couleur(FOND)),
            ("LINEBELOW", (0, 0), (-1, 0), 0.8, self.couleur(ACCENT)),
            ("LINEBELOW", (0, 1), (-1, -1), 0.3, self.couleur(FILET)),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
        ]))
        self.blocs.append(table)

    def signatures(self, *libelles: str) -> None:
        from reportlab.platypus import KeepTogether, Paragraph, Spacer, Table, TableStyle

        table = Table(
            [[Paragraph(escape(l), self.petit_gras) for l in libelles], [""] * len(libelles)],
            colWidths=[self.largeur / len(libelles)] * len(libelles), rowHeights=[None, 20 * self.mm],
        )
        table.setStyle(TableStyle([
            ("BOX", (i, 0), (i, 1), 0.5, self.couleur(FILET)) for i in range(len(libelles))
        ] + [("VALIGN", (0, 0), (-1, -1), "TOP")]))
        self.blocs.append(KeepTogether([Spacer(1, 6 * self.mm), table]))

    def octets(self) -> bytes:
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.platypus import SimpleDocTemplate

        doc_mm, (largeur, hauteur) = self.mm, self.page
        organisation, titre, couleur = self.organisation, self.titre, self.couleur
        edite = f"Édité le {jour(maintenant(), heure=True)}"

        def entete(canvas, _doc) -> None:
            canvas.saveState()
            haut = hauteur - 9 * doc_mm
            if organisation.logo:
                try:
                    canvas.drawImage(
                        ImageReader(io.BytesIO(organisation.logo)), 15 * doc_mm, haut - 13 * doc_mm, width=30 * doc_mm,
                        height=13 * doc_mm, preserveAspectRatio=True, anchor="w", mask="auto",
                    )
                except (OSError, ValueError):
                    pass  # Un logo illisible ne prive pas du document.
            canvas.setFillColor(couleur(ENCRE))
            canvas.setFont("Helvetica-Bold", 9.5)
            canvas.drawRightString(largeur - 15 * doc_mm, haut - 4.5 * doc_mm, organisation.nom[:90])
            canvas.setFont("Helvetica", 7)
            canvas.setFillColor(couleur(GRIS))
            canvas.drawRightString(largeur - 15 * doc_mm, haut - 9 * doc_mm, (organisation.contact or "")[:140])
            canvas.setStrokeColor(couleur(ACCENT))
            canvas.setLineWidth(1.2)
            canvas.line(15 * doc_mm, haut - 15.5 * doc_mm, largeur - 15 * doc_mm, haut - 15.5 * doc_mm)
            canvas.restoreState()

        class Pagine(Canvas):
            """« Page x / y » une fois le total connu."""

            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self._pages: list[dict] = []

            def showPage(self):
                self._pages.append(dict(self.__dict__))
                self._startPage()

            def save(self):
                for etat in self._pages:
                    self.__dict__.update(etat)
                    self.setFont("Helvetica", 7)
                    self.setFillColor(couleur(GRIS))
                    self.drawString(15 * doc_mm, 9 * doc_mm, edite)
                    self.drawRightString(largeur - 15 * doc_mm, 9 * doc_mm, f"Page {self._pageNumber} / {len(self._pages)}")
                    super().showPage()
                super().save()

        tampon = io.BytesIO()
        SimpleDocTemplate(
            tampon, pagesize=self.page, leftMargin=15 * doc_mm, rightMargin=15 * doc_mm, topMargin=31 * doc_mm,
            bottomMargin=16 * doc_mm, title=titre, author=organisation.nom,
        ).build(self.blocs, onFirstPage=entete, onLaterPages=entete, canvasmaker=Pagine)
        return tampon.getvalue()


def classeur(feuilles: Sequence[tuple[str, Sequence[str], Sequence[Sequence[Any]]]]) -> bytes:
    """Excel : une feuille par (nom, colonnes, lignes). Aucun texte saisi ne peut devenir une formule."""
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    for nom, colonnes, lignes in feuilles:
        ws = wb.create_sheet(nom[:31])
        for rang, libelle in enumerate(colonnes, start=1):
            cellule = ws.cell(1, rang, libelle)
            cellule.font = Font(bold=True, color="FFFFFF")
            cellule.fill = PatternFill("solid", fgColor=ACCENT.lstrip("#"))
        largeurs = [len(c) for c in colonnes]
        for numero, ligne in enumerate(lignes, start=2):
            for rang, valeur in enumerate(ligne, start=1):
                if isinstance(valeur, bool):
                    valeur = en_texte(valeur)
                if isinstance(valeur, datetime):
                    valeur = valeur.astimezone(FUSEAU).replace(tzinfo=None)
                if isinstance(valeur, str):
                    # openpyxl refuse tout le fichier pour un seul caractère de contrôle.
                    valeur = ILLEGAL_CHARACTERS_RE.sub("", valeur)
                cellule = ws.cell(numero, rang)
                cellule.value = valeur
                if isinstance(valeur, str) and valeur[:1] in ("=", "+", "-", "@", "\t", "\r"):
                    # Texte forcé, avec l'apostrophe invisible d'Excel : la valeur affichée reste exacte.
                    cellule.data_type = "s"
                    cellule.quotePrefix = True
                elif isinstance(valeur, datetime):
                    cellule.number_format = "dd/mm/yyyy hh:mm"
                elif isinstance(valeur, date):
                    cellule.number_format = "dd/mm/yyyy"
                largeurs[rang - 1] = min(60, max(largeurs[rang - 1], len(en_texte(valeur))))
        for rang, largeur in enumerate(largeurs, start=1):
            ws.column_dimensions[get_column_letter(rang)].width = largeur + 3
        ws.freeze_panes = "A2"
        if lignes:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(colonnes))}{len(lignes) + 1}"
    sortie = io.BytesIO()
    wb.save(sortie)
    return sortie.getvalue()

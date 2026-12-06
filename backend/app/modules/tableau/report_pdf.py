"""PDF d'un rapport texte du Tableau : procès-verbal ou rapport d'analyse.

Le texte enregistré reste la source : le PDF le met en page sans rien réécrire.
Les filets « ═ » et « ─ » deviennent de vrais traits (ils n'existent pas dans
les polices standard du PDF) ; la première ligne fait le titre ; une ligne en
capitales, non retirée, fait un intertitre.
"""
from __future__ import annotations

import io
import re
from xml.sax.saxutils import escape

from .rapport_complet import GRIS_MOYEN, GRIS_TEXTE, MARINE, MARQUE

_FILET = re.compile(r"^\s*([═─\-=_])\1{5,}\s*$")
# « Dossiers conformes          : 149 » : l'alignement à l'espace ne tient pas en police proportionnelle.
_ESPACES_AVANT_DEUX_POINTS = re.compile(r"(\S) {2,}:")


def _est_filet(ligne: str) -> str | None:
    """« fort » pour ═, « fin » pour ─ ; None si ce n'est pas un filet."""
    m = _FILET.match(ligne)
    if not m:
        return None
    return "fort" if m.group(1) in "═=" else "fin"


def _est_intertitre(ligne: str) -> bool:
    texte = ligne.strip().rstrip(":").strip()
    lettres = [c for c in texte if c.isalpha()]
    return bool(texte) and len(lettres) >= 4 and all(c.isupper() for c in lettres) and not ligne.startswith(" ")


def build_report_pdf(titre: str, contenu: str, organisation: str, contact: str = "", logo: bytes | None = None) -> bytes:
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer

    largeur, hauteur = A4
    marine = HexColor(f"#{MARINE}")
    marque = HexColor(f"#{MARQUE}")
    gris = HexColor(f"#{GRIS_TEXTE}")
    filet = HexColor(f"#{GRIS_MOYEN}")
    style_titre = ParagraphStyle("titre", fontName="Helvetica-Bold", fontSize=15, leading=19, textColor=marque, spaceAfter=6)
    style_inter = ParagraphStyle("inter", fontName="Helvetica-Bold", fontSize=10.5, leading=14, textColor=marine, spaceBefore=6, spaceAfter=2, keepWithNext=1)
    style_corps = ParagraphStyle("corps", fontName="Helvetica", fontSize=9.5, leading=13.5, textColor=HexColor("#1f2933"))

    lignes = (contenu or "").replace("\r\n", "\n").split("\n")
    while lignes and not lignes[-1].strip():
        lignes.pop()

    S: list = []
    premiere = True
    for ligne in lignes:
        if premiere and ligne.strip():
            S.append(Paragraph(escape(ligne.strip()), style_titre))
            premiere = False
            continue
        nature = _est_filet(ligne)
        if nature:
            S.append(HRFlowable(
                width="100%", thickness=1.1 if nature == "fort" else 0.5,
                color=marque if nature == "fort" else filet, spaceBefore=4, spaceAfter=4,
            ))
            continue
        if not ligne.strip():
            S.append(Spacer(1, 2.5 * mm))
            continue
        if _est_intertitre(ligne):
            S.append(Paragraph(escape(ligne.strip()), style_inter))
            continue
        retrait = len(ligne) - len(ligne.lstrip(" "))
        texte = _ESPACES_AVANT_DEUX_POINTS.sub(r"\1 :", ligne.strip())
        style = ParagraphStyle(f"retrait{retrait}", parent=style_corps, leftIndent=retrait * 1.6 * mm)
        S.append(Paragraph(escape(texte), style))

    def entete(canvas, _doc) -> None:
        canvas.saveState()
        haut = hauteur - 10 * mm
        if logo:
            try:
                canvas.drawImage(ImageReader(io.BytesIO(logo)), 15 * mm, haut - 14 * mm, width=30 * mm, height=14 * mm, preserveAspectRatio=True, anchor="w", mask="auto")
            except (OSError, ValueError):
                pass  # Un logo illisible ne prive pas du document.
        canvas.setFillColor(marine)
        canvas.setFont("Helvetica-Bold", 9.5)
        canvas.drawRightString(largeur - 15 * mm, haut - 4.5 * mm, organisation[:80])
        if contact:
            canvas.setFont("Helvetica", 7)
            canvas.setFillColor(gris)
            canvas.drawRightString(largeur - 15 * mm, haut - 9 * mm, contact[:120])
        canvas.setStrokeColor(marque)
        canvas.setLineWidth(1.4)
        canvas.line(15 * mm, haut - 16.5 * mm, largeur - 15 * mm, haut - 16.5 * mm)
        canvas.restoreState()

    class CanevasPagine(Canvas):
        """« Page x / y » une fois le total connu."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._pages: list[dict] = []

        def showPage(self):
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._pages)
            for etat in self._pages:
                self.__dict__.update(etat)
                self.saveState()
                self.setStrokeColor(filet)
                self.setLineWidth(0.5)
                self.line(15 * mm, 14 * mm, largeur - 15 * mm, 14 * mm)
                self.setFont("Helvetica", 7)
                self.setFillColor(gris)
                self.drawCentredString(largeur / 2, 9.5 * mm, titre[:110])
                self.setFillColor(marine)
                self.setFont("Helvetica-Bold", 7)
                self.drawRightString(largeur - 15 * mm, 9.5 * mm, f"Page {self._pageNumber} / {total}")
                self.restoreState()
                super().showPage()
            super().save()

    tampon = io.BytesIO()
    doc = SimpleDocTemplate(
        tampon, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=33 * mm, bottomMargin=20 * mm,
        title=titre, author=organisation,
    )
    doc.build(S or [Paragraph("Contenu non disponible.", style_corps)], onFirstPage=entete, onLaterPages=entete, canvasmaker=CanevasPagine)
    return tampon.getvalue()


def nom_fichier_rapport(titre: str, type_rapport: str, report_id: int) -> str:
    """« PV_Commission_Tableau_2026_4.pdf », sans accent ni espace."""
    import unicodedata

    base = {"pv": "PV"}.get(type_rapport, "")
    texte = unicodedata.normalize("NFKD", titre or "Rapport").encode("ascii", "ignore").decode()
    texte = re.sub(r"(?i)^proces-verbal\s*", "", texte)
    morceau = re.sub(r"_+", "_", re.sub(r"[^0-9A-Za-z]+", "_", texte)).strip("_") or "Rapport"
    return "_".join(filter(None, [base, morceau, str(report_id)])) + ".pdf"

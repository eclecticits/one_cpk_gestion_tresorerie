"""PDF du procès-verbal et du rapport d'analyse : le texte enregistré, mis en page."""
from __future__ import annotations

import io

import pdfplumber
import pytest

from app.modules.tableau.report_generator import generate_pv
from app.modules.tableau.report_pdf import build_report_pdf, nom_fichier_rapport


def _texte(pdf: bytes) -> str:
    with pdfplumber.open(io.BytesIO(pdf)) as document:
        return "\n".join(page.extract_text() or "" for page in document.pages)


def test_le_pv_garde_son_texte_et_perd_ses_filets():
    contenu = generate_pv("2026", {"total_dossiers": 539, "dossiers_complets": 149, "anomalies_count": 12}, [], scope="base")
    pdf = build_report_pdf("Procès-verbal Commission Tableau — 2026", contenu, "Conseil de test")
    assert pdf.startswith(b"%PDF")
    texte = _texte(pdf)
    assert "PROCÈS-VERBAL DE LA COMMISSION TABLEAU — TABLEAU 2027" in texte.replace("\n", " ")
    assert "BILAN DE L'EXAMEN" in texte
    # L'alignement à l'espace se resserre ; les filets deviennent des traits.
    assert "Dossiers conformes : 149" in texte
    assert "═" not in texte and "─" not in texte
    assert "Conseil de test" in texte


def test_nom_du_fichier():
    assert nom_fichier_rapport("Procès-verbal Commission Tableau — 2026", "pv", 4) == "PV_Commission_Tableau_2026_4.pdf"
    assert nom_fichier_rapport("Rapport d'analyse Tableau 2026", "analyse", 1) == "Rapport_d_analyse_Tableau_2026_1.pdf"


@pytest.mark.asyncio
async def test_route_pdf(app_client, admin_access_token, db_session, test_admin_user):
    from app.modules.tableau.models import TableauReport

    report = TableauReport(
        organisation_id=test_admin_user.organisation_id, user_id=test_admin_user.id, exercice="2026",
        type_rapport="pv", titre="Procès-verbal Commission Tableau — 2026", contenu="PROCÈS-VERBAL\n" + "═" * 60 + "\nTexte",
        format_sortie="text", status="draft",
    )
    db_session.add(report)
    await db_session.commit()
    session = {"Authorization": f"Bearer {admin_access_token}"}
    assert (await app_client.get(f"/api/v1/tableau/reports/{report.id}/pdf")).status_code == 401
    reponse = await app_client.get(f"/api/v1/tableau/reports/{report.id}/pdf", headers=session)
    assert reponse.status_code == 200
    assert reponse.headers["content-type"] == "application/pdf"
    assert f'filename="PV_Commission_Tableau_2026_{report.id}.pdf"' in reponse.headers["content-disposition"]
    assert (await app_client.get("/api/v1/tableau/reports/999999/pdf", headers=session)).status_code == 404


def test_seules_les_capitales_font_un_intertitre():
    from app.modules.tableau.report_pdf import _est_intertitre

    assert _est_intertitre("BILAN DE L'EXAMEN")
    assert _est_intertitre("ORDRE DU JOUR :")
    assert not _est_intertitre("Signature du Secrétaire          : _______________________")
    assert not _est_intertitre("  1. Examen du tableau des experts-comptables")

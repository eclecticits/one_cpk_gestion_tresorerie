"""Tableau : corrections à la main des informations d'un membre

Revision ID: 20261205_tableau_corrections
Revises: 20261129_tableau_retours

Les membres de la Base viennent des fichiers des personnes physiques et
morales : corriger la ligne du fichier serait perdu au réimport suivant. La
correction est donc rangée à part, par membre (conseil + n° d'ordre) et par
champ, pour tous les exercices ; un fichier de date de situation postérieure la
remplace. Une seule est en vigueur par champ ; une annulation la garde dans
l'historique.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20261205_tableau_corrections"
down_revision = "20261129_tableau_retours"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tableau_corrections_membres",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("organisation_id", sa.Integer(), sa.ForeignKey("organisations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("numero_ordre", sa.String(50), nullable=False),
        sa.Column("personne", sa.String(2), nullable=False),
        sa.Column("champ", sa.String(30), nullable=False),
        sa.Column("valeur", sa.Text(), nullable=True),
        sa.Column("valeur_fichier", sa.Text(), nullable=True),
        sa.Column("motif", sa.Text(), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("annule_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("annule_par", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("motif_annulation", sa.Text(), nullable=True),
        sa.CheckConstraint("personne IN ('PP', 'PM')", name="ck_tableau_correction_personne"),
    )
    op.create_index("ix_tableau_corrections_membres_org", "tableau_corrections_membres", ["organisation_id"])
    op.create_index("ix_tableau_corrections_membre", "tableau_corrections_membres", ["organisation_id", "numero_ordre"])
    op.create_index(
        "uq_tableau_correction_en_vigueur", "tableau_corrections_membres", ["organisation_id", "numero_ordre", "champ"],
        unique=True, postgresql_where=sa.text("annule_le IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_tableau_correction_en_vigueur", table_name="tableau_corrections_membres")
    op.drop_index("ix_tableau_corrections_membre", table_name="tableau_corrections_membres")
    op.drop_index("ix_tableau_corrections_membres_org", table_name="tableau_corrections_membres")
    op.drop_table("tableau_corrections_membres")

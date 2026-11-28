"""Tableau : anomalies des membres sans dossier du classeur

Revision ID: 20261128_anomalies_membres
Revises: 20261128_forco_trois_ans

Le classeur Tableau n'est plus importé : la base vit des fichiers personnes
physiques et morales, dont les membres n'ont pas de dossier. Une anomalie peut
désormais porter sur un tel membre, désigné par son N° d'ordre et son nom ;
`dossier_id` devient facultatif.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261128_anomalies_membres"
down_revision = "20261128_forco_trois_ans"
branch_labels = None
depends_on = None

TABLE = "secretariat_tableau_anomalies"


def upgrade() -> None:
    op.alter_column(TABLE, "dossier_id", existing_type=sa.Integer(), nullable=True)
    op.add_column(TABLE, sa.Column("numero_ordre", sa.String(length=50), nullable=True))
    op.add_column(TABLE, sa.Column("membre_nom", sa.String(length=255), nullable=True))


def downgrade() -> None:
    # Les anomalies sans dossier n'ont pas d'équivalent dans l'ancien schéma.
    op.execute(f"DELETE FROM {TABLE} WHERE dossier_id IS NULL")
    op.drop_column(TABLE, "membre_nom")
    op.drop_column(TABLE, "numero_ordre")
    op.alter_column(TABLE, "dossier_id", existing_type=sa.Integer(), nullable=False)

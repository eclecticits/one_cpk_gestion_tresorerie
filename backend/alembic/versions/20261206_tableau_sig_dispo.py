"""Tableau : disposition de la signature et du sceau, choisie par l'utilisateur

Revision ID: 20261206_tableau_sig_dispo
Revises: 20261206_tableau_signature

Position (centre, en mm dans la zone de signature), largeur et superposition
de chaque image. Vide : la disposition par défaut.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20261206_tableau_sig_dispo"
down_revision = "20261206_tableau_signature"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tableau_signature_conseil", sa.Column("disposition", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("tableau_signature_conseil", "disposition")

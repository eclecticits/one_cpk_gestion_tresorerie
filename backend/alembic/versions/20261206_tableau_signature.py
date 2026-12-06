"""Tableau : signature du président de la Commission et sceau de l'institution

Revision ID: 20261206_tableau_signature
Revises: 20261205_ventilation_lignes

Une ligne par conseil, séparée des règles de délibération : changer la
signature ne recalcule aucune analyse.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20261206_tableau_signature"
down_revision = "20261205_ventilation_lignes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tableau_signature_conseil",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("organisation_id", sa.Integer(), sa.ForeignKey("organisations.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("signataire_nom", sa.String(200), nullable=True),
        sa.Column("signataire_qualite", sa.String(120), nullable=True),
        sa.Column("signature_image", sa.LargeBinary(), nullable=True),
        sa.Column("sceau_image", sa.LargeBinary(), nullable=True),
        sa.Column("modifie_par", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("tableau_signature_conseil")

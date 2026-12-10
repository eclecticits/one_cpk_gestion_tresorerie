"""Stagiaires : maître de stage, cabinet de stage et date de début.

Revision ID: 20261209_stagiaires_stage
Revises: 20261206_examen_destinataire
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261209_stagiaires_stage"
down_revision = "20261206_examen_destinataire"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("experts_comptables", sa.Column("maitre_stage", sa.String(200), nullable=True))
    op.add_column("experts_comptables", sa.Column("cabinet_stage", sa.String(200), nullable=True))
    op.add_column("experts_comptables", sa.Column("date_debut_stage", sa.Date(), nullable=True))


def downgrade() -> None:
    for colonne in ("date_debut_stage", "cabinet_stage", "maitre_stage"):
        op.drop_column("experts_comptables", colonne)

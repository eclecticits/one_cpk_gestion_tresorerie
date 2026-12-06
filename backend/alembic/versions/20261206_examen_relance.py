"""Examen : prévenir le Secrétaire exécutif, relancer une fois à 24 h ouvrées.

Revision ID: 20261206_examen_relance
Revises: 20261206_frais_bancaires
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261206_examen_relance"
down_revision = "20261206_frais_bancaires"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("requisitions", sa.Column("examen_soumis_le", sa.DateTime(timezone=True), nullable=True))
    op.add_column("requisitions", sa.Column("examen_relance_le", sa.DateTime(timezone=True), nullable=True))
    # Pièces déjà en examen au déploiement : `examen_soumis_le` reste vide, et
    # la relance ne les suit pas. Pas de relance de tout l'arriéré le premier
    # matin ; seules les soumissions à venir sont suivies.

    op.add_column(
        "system_settings",
        sa.Column("examen_relance_copie_emails", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "system_settings",
        sa.Column("examen_relance_copie_whatsapp", sa.Text(), nullable=False, server_default=""),
    )
    # Fermé par défaut, comme les autres familles : une migration ne met pas en
    # marche un canal sortant.
    op.add_column(
        "system_settings",
        sa.Column("whatsapp_notify_examens", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("system_settings", "whatsapp_notify_examens")
    op.drop_column("system_settings", "examen_relance_copie_whatsapp")
    op.drop_column("system_settings", "examen_relance_copie_emails")
    op.drop_column("requisitions", "examen_relance_le")
    op.drop_column("requisitions", "examen_soumis_le")

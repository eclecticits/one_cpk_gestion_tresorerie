"""Examen : destinataires des soumissions choisis dans les Paramètres.

Revision ID: 20261206_examen_destinataire
Revises: 20261206_examen_relance
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261206_examen_destinataire"
down_revision = "20261206_examen_relance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Vides au départ : l'e-mail retombe sur « Email rapporteur (validation 1) »,
    # l'adresse qui recevait déjà les soumissions.
    for colonne in ("examen_destinataire_emails", "examen_destinataire_whatsapp"):
        op.add_column("system_settings", sa.Column(colonne, sa.Text(), nullable=False, server_default=""))


def downgrade() -> None:
    for colonne in ("examen_destinataire_whatsapp", "examen_destinataire_emails"):
        op.drop_column("system_settings", colonne)

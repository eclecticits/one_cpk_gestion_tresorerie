"""Tableau : retour d'un membre après une interruption

Revision ID: 20261129_tableau_retours
Revises: 20261128_anomalies_membres

Un membre omis, démissionnaire ou radié peut revenir au Tableau : la sortie
garde sa date d'effet et reçoit une date de retour, à partir de laquelle elle
cesse de valoir. Un membre réactivé après une période d'inactivité garde la
date depuis laquelle il était inactif. Après au moins une année civile complète
d'interruption, sa formation se juge depuis son retour (ligne « De retour »
des réglages), et non plus depuis son N° d'ordre.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261129_tableau_retours"
down_revision = "20261128_anomalies_membres"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tableau_sorties_membres", sa.Column("date_retour", sa.Date(), nullable=True))
    op.add_column("tableau_sorties_membres", sa.Column("reference_retour", sa.String(length=200), nullable=True))
    op.add_column("tableau_statuts_actifs", sa.Column("inactif_depuis", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("tableau_statuts_actifs", "inactif_depuis")
    op.drop_column("tableau_sorties_membres", "reference_retour")
    op.drop_column("tableau_sorties_membres", "date_retour")

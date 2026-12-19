"""Tableau : portée d'une mise en règle par la commission.

Une mise en règle par délibération dit maintenant si les critères levés sont
remplis (justifiés hors des fichiers) ou s'ils restent à remplir (dérogation),
avec un délai facultatif. Le relevé envoyé au membre en dépend : il ne laisse
plus un membre se croire en règle de plein droit.

Revision ID: 20261219_deliberation_portee
Revises: 20261218b_ix_source_rows_cle
Create Date: 2026-12-19
"""

import sqlalchemy as sa
from alembic import op


revision = "20261219_deliberation_portee"
down_revision = "20261218b_ix_source_rows_cle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tableau_deliberations", sa.Column("portee", sa.String(length=20), nullable=True))
    op.add_column("tableau_deliberations", sa.Column("delai_regularisation", sa.Date(), nullable=True))
    op.create_check_constraint(
        "ck_tableau_deliberation_portee",
        "tableau_deliberations",
        "portee IS NULL OR portee IN ('justifiee', 'derogation')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_tableau_deliberation_portee", "tableau_deliberations", type_="check")
    op.drop_column("tableau_deliberations", "delai_regularisation")
    op.drop_column("tableau_deliberations", "portee")

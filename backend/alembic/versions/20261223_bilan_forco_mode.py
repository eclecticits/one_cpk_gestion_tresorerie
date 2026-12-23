"""Tableau : mode d'import du BilanForco

Revision ID: 20261223_bilan_forco_mode
Revises: 20261220_dotations_reunion

Mode 1 : heures déclarées et validées. Mode 2 : heures retenues en plus. Les
imports BilanForco existants passent en mode 1, leurs lignes ne sont pas lues.
Le mode est aussi copié dans `metadata_json` à l'import : un retour arrière
supprime la colonne sans perdre l'information, et une nouvelle montée la relit.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261223_bilan_forco_mode"
down_revision = "20261220_dotations_reunion"
branch_labels = None
depends_on = None

TABLE = "secretariat_tableau_imports"
CONTRAINTE = "ck_tableau_import_bilan_mode"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("bilan_mode", sa.SmallInteger(), nullable=True))
    op.execute(
        f"UPDATE {TABLE} SET bilan_mode = CASE WHEN metadata_json ->> 'bilan_mode' = '2' THEN 2 ELSE 1 END "
        "WHERE source_type = 'bilan_forco'"
    )
    op.create_check_constraint(
        CONTRAINTE, TABLE, "bilan_mode IS NULL OR (source_type = 'bilan_forco' AND bilan_mode IN (1, 2))",
    )


def downgrade() -> None:
    op.execute(
        f"UPDATE {TABLE} SET metadata_json = "
        "(CASE WHEN jsonb_typeof(metadata_json) = 'object' THEN metadata_json ELSE '{}'::jsonb END) "
        "|| jsonb_build_object('bilan_mode', bilan_mode) WHERE bilan_mode IS NOT NULL"
    )
    op.drop_constraint(CONTRAINTE, TABLE, type_="check")
    op.drop_column(TABLE, "bilan_mode")

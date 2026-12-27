"""Bibliothèque, lot 2 : imports Excel.

Revision ID: 20261229_biblio_imports
Revises: 20261228_bibliotheque_socle
Create Date: 2026-12-29
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20261229_biblio_imports"
down_revision = "20261228_bibliotheque_socle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "biblio_imports",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("organisation_id", sa.Integer(), sa.ForeignKey("organisations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("nom_fichier", sa.String(255), nullable=False),
        sa.Column("empreinte", sa.String(64), nullable=False),
        sa.Column("statut", sa.String(20), nullable=False, server_default="APERCU"),
        sa.Column("lignes", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("cree_par", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("confirme_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("annule_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("statut IN ('APERCU', 'CONFIRME', 'ANNULE')", name="ck_biblio_import_statut"),
    )
    op.create_index("ix_biblio_imports_organisation_id", "biblio_imports", ["organisation_id"])
    op.create_index("ix_biblio_imports_empreinte", "biblio_imports", ["empreinte"])
    op.add_column("biblio_exemplaires", sa.Column("import_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_biblio_exemplaires_import", "biblio_exemplaires", "biblio_imports", ["import_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_index("ix_biblio_exemplaires_import_id", "biblio_exemplaires", ["import_id"])


def downgrade() -> None:
    op.drop_index("ix_biblio_exemplaires_import_id", table_name="biblio_exemplaires")
    op.drop_constraint("fk_biblio_exemplaires_import", "biblio_exemplaires", type_="foreignkey")
    op.drop_column("biblio_exemplaires", "import_id")
    op.drop_table("biblio_imports")

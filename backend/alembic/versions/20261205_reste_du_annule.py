"""Encaissements : annulation du reste dû d'une note après réclamation

Revision ID: 20261205_reste_du_annule
Revises: 20261205_tableau_corrections

Le reste dû d'une note partiellement payée peut être annulé, avec un motif,
par qui peut annuler un encaissement. Les lignes de la note sont ramenées à ce
qui a été payé ; ces colonnes disent combien a été annulé, quand, par qui et
pourquoi, et empêchent un réimport de faire renaître la dette.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20261205_reste_du_annule"
down_revision = "20261205_tableau_corrections"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("encaissements", sa.Column("reste_annule_montant", sa.Numeric(15, 2), nullable=True))
    op.add_column("encaissements", sa.Column("reste_annule_le", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "encaissements",
        sa.Column("reste_annule_par_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    op.add_column("encaissements", sa.Column("reste_annule_motif", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("encaissements", "reste_annule_motif")
    op.drop_column("encaissements", "reste_annule_par_id")
    op.drop_column("encaissements", "reste_annule_le")
    op.drop_column("encaissements", "reste_annule_montant")

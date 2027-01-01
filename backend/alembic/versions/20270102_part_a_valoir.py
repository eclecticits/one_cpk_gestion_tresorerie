"""Part « à valoir » d'une ligne de réquisition

Revision ID: 20270102_part_a_valoir
Revises: 20270101_biblio_recolements
Create Date: 2027-01-02

Sur une réquisition à valoir, une ligne peut n'être remboursée qu'en partie.
`montant_a_valoir` vide : la ligne entière l'est — c'est le sens de toutes les
réquisitions antérieures, qui ne changent donc pas.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20270102_part_a_valoir"
down_revision = "20270101_biblio_recolements"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("lignes_requisition", sa.Column("montant_a_valoir", sa.Numeric(14, 2), nullable=True))
    op.add_column("lignes_requisition", sa.Column("a_valoir_pourcentage", sa.Numeric(5, 2), nullable=True))
    op.create_check_constraint(
        "ck_lignes_req_part_a_valoir",
        "lignes_requisition",
        "(montant_a_valoir IS NULL OR montant_a_valoir >= 0) AND "
        "(a_valoir_pourcentage IS NULL OR a_valoir_pourcentage BETWEEN 0 AND 100)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_lignes_req_part_a_valoir", "lignes_requisition", type_="check")
    op.drop_column("lignes_requisition", "a_valoir_pourcentage")
    op.drop_column("lignes_requisition", "montant_a_valoir")

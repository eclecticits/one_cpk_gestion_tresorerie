"""Tableau : source d'import « Stagiaires »

Revision ID: 20261213_tableau_stagiaires
Revises: 20261212_caisses_multiples

La liste des stagiaires devient une source d'import du Tableau, comme à la
trésorerie : la contrainte sur `source_type` est élargie d'une valeur. Un
stagiaire est une personne physique : sa fiche rejoint celles des experts,
avec le maître de stage, le cabinet de stage et la date de début du stage.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261213_tableau_stagiaires"
down_revision = "20261212_caisses_multiples"
branch_labels = None
depends_on = None

TABLE = "secretariat_tableau_imports"
CONTRAINTE = "ck_tableau_import_source_type"
AVANT = "'personnes_physiques', 'personnes_morales', 'chiffres_affaires', 'assurances', 'bilan_forco', 'tableau'"
APRES = (
    "'personnes_physiques', 'personnes_morales', 'chiffres_affaires', 'assurances', 'bilan_forco', "
    "'stagiaires', 'tableau'"
)
FICHES = "tableau_personne_physique_snapshots"


def upgrade() -> None:
    op.drop_constraint(CONTRAINTE, TABLE, type_="check")
    op.create_check_constraint(CONTRAINTE, TABLE, f"source_type IN ({APRES})")
    op.add_column(FICHES, sa.Column("maitre_stage", sa.String(200), nullable=True))
    op.add_column(FICHES, sa.Column("cabinet_stage", sa.String(200), nullable=True))
    op.add_column(FICHES, sa.Column("date_debut_stage", sa.Date(), nullable=True))


def downgrade() -> None:
    for colonne in ("date_debut_stage", "cabinet_stage", "maitre_stage"):
        op.drop_column(FICHES, colonne)
    # Échoue tant qu'un import de stagiaires existe : on ne supprime pas des
    # imports pour revenir en arrière.
    op.drop_constraint(CONTRAINTE, TABLE, type_="check")
    op.create_check_constraint(CONTRAINTE, TABLE, f"source_type IN ({AVANT})")

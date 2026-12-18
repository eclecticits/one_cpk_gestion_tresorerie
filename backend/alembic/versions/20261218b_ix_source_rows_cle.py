"""Tableau : index sur le N° d'ordre nettoyé des lignes importées.

La Base du Tableau va chercher, pour chaque fiche, la ligne du membre dans les
bilans Forco par `upper(replace(business_key_candidate, ' ', ''))`. Aucun index
ne portait cette expression : chaque recherche relisait les lignes importées,
et la Base mettait 10 à 17 s sur 540 membres. Avec l'index : environ 1,5 s.

L'expression doit rester celle de `repository.cle_normalisee_source`.

Revision ID: 20261218b_ix_source_rows_cle
Revises: 20261218_espaces_tresorerie
Create Date: 2026-12-18
"""

from alembic import op


revision = "20261218b_ix_source_rows_cle"
down_revision = "20261218_espaces_tresorerie"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_tableau_source_rows_cle_normalisee "
        "ON tableau_source_rows (organisation_id, upper(replace(business_key_candidate, ' ', '')))"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_tableau_source_rows_cle_normalisee")

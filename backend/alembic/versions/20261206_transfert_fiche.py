"""Tableau : la fiche du membre voyage avec son transfert.

Revision ID: 20261206_transfert_fiche
Revises: 20261206_tableau_transferts
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261206_transfert_fiche"
down_revision = "20261206_tableau_transferts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tableau_transferts", sa.Column("fiche", postgresql.JSONB(), nullable=True))
    # Transferts déjà saisis : la fiche du registre national, à défaut de mieux.
    op.execute("""
        UPDATE tableau_transferts t
        SET fiche = jsonb_strip_nulls(jsonb_build_object(
            'source', 'registre',
            'categorie', COALESCE(t.categorie, CASE
                WHEN upper(e.type_ec) = 'SEC' THEN 'Société'
                WHEN e.statut_professionnel ILIKE '%cabinet%' THEN 'EC Cabinet'
                WHEN e.statut_professionnel ILIKE 'salari%' THEN 'EC Salarié'
                WHEN e.statut_professionnel ILIKE 'ind%pendant' THEN 'EC Indépendant'
            END),
            'sexe', NULLIF(trim(e.sexe), ''),
            'email', NULLIF(trim(e.email), ''),
            'telephone', NULLIF(trim(e.telephone), ''),
            'province', NULLIF(trim(e.province_attache), ''),
            'nif', NULLIF(trim(e.nif), ''),
            'cabinet', NULLIF(trim(COALESCE(e.cabinet_attache, e.nom_employeur)), ''),
            'raison_sociale', NULLIF(trim(e.raison_sociale), ''),
            'associe_gerant', NULLIF(trim(e.associe_gerant), '')
        ))
        FROM experts_comptables e
        WHERE t.fiche IS NULL
          AND upper(regexp_replace(e.numero_ordre, '\\s', '', 'g')) = t.numero_ordre
    """)


def downgrade() -> None:
    op.drop_column("tableau_transferts", "fiche")

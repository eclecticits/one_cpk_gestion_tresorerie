"""Sortie directe : constat des frais bancaires.

La banque se sert elle-même : l'ordre de type FRAIS_BANCAIRES constate un
débit déjà passé sur un compte. Il porte ce qui l'identifie sur le relevé
(nature, référence, date de valeur), et un index partiel refuse qu'un même
débit soit constaté deux fois. L'organisation règle le poste proposé d'office
et le seuil au-delà duquel un débit est signalé.

Revision ID: 20261206_frais_bancaires
Revises: 20261206_transfert_fiche
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261206_frais_bancaires"
down_revision = "20261206_transfert_fiche"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ordres_decaissement", sa.Column("frais_nature", sa.String(30), nullable=True))
    op.add_column("ordres_decaissement", sa.Column("frais_reference", sa.String(100), nullable=True))
    op.add_column("ordres_decaissement", sa.Column("frais_date_valeur", sa.Date(), nullable=True))

    op.drop_constraint("ck_ordres_decaissement_type_sortie", "ordres_decaissement", type_="check")
    op.create_check_constraint(
        "ck_ordres_decaissement_type_sortie",
        "ordres_decaissement",
        "type_sortie IN ('SIMPLE','COLLATION','FRAIS_BANCAIRES')",
    )
    op.create_check_constraint(
        "ck_ordres_decaissement_frais_complets",
        "ordres_decaissement",
        """
        type_sortie <> 'FRAIS_BANCAIRES' OR (
            canal = 'BANQUE'
            AND compte_bancaire_id IS NOT NULL
            AND frais_nature IS NOT NULL
            AND frais_reference IS NOT NULL
            AND frais_date_valeur IS NOT NULL
        )
        """,
    )
    op.create_index(
        "uq_ordres_frais_bancaires_debit",
        "ordres_decaissement",
        [
            "organisation_id",
            "compte_bancaire_id",
            "frais_nature",
            "frais_reference",
            "frais_date_valeur",
            "montant",
        ],
        unique=True,
        postgresql_where=sa.text("type_sortie = 'FRAIS_BANCAIRES' AND statut <> 'ANNULE'"),
    )

    op.add_column(
        "organisation_settings",
        sa.Column("frais_bancaires_poste_code", sa.String(50), nullable=True),
    )
    op.add_column(
        "organisation_settings",
        sa.Column(
            "frais_bancaires_seuil_alerte_usd",
            sa.Numeric(14, 2),
            nullable=False,
            server_default="200",
        ),
    )


def downgrade() -> None:
    op.drop_column("organisation_settings", "frais_bancaires_seuil_alerte_usd")
    op.drop_column("organisation_settings", "frais_bancaires_poste_code")
    # Un constat de frais n'a pas d'équivalent dans l'ancien schéma : le
    # retour en arrière échoue tant qu'il en reste, plutôt que de les requalifier.
    op.drop_index("uq_ordres_frais_bancaires_debit", table_name="ordres_decaissement")
    op.drop_constraint("ck_ordres_decaissement_frais_complets", "ordres_decaissement", type_="check")
    op.drop_constraint("ck_ordres_decaissement_type_sortie", "ordres_decaissement", type_="check")
    op.create_check_constraint(
        "ck_ordres_decaissement_type_sortie",
        "ordres_decaissement",
        "type_sortie IN ('SIMPLE','COLLATION')",
    )
    op.drop_column("ordres_decaissement", "frais_date_valeur")
    op.drop_column("ordres_decaissement", "frais_reference")
    op.drop_column("ordres_decaissement", "frais_nature")

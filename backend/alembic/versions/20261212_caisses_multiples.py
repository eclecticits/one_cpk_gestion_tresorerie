"""Caisses multiples : une caisse par défaut, d'autres à ajouter ou retirer.

`caisse_centrale` cesse d'être un singleton par organisation. Chaque ligne est
une caisse : ses deux soldes (USD, CDF), sa session (ouverture, clôture,
billetage) et son compte comptable. La ligne existante devient la « Caisse
principale », caisse par défaut, avec son solde tel quel : aucun chiffre ne
bouge.

Les mouvements qui touchent une caisse portent désormais `caisse_id`. Tout
l'historique est rattaché à la caisse par défaut de son organisation.

Les transferts internes désignent la caisse comme ils désignent un compte
bancaire, par `source_id` / `destination_id` : c'est ce qui rend possible le
transfert caisse → caisse.

Revision ID: 20261212_caisses_multiples
Revises: 20261209_stagiaires_stage
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261212_caisses_multiples"
down_revision = "20261209_stagiaires_stage"
branch_labels = None
depends_on = None

#: Tables dont une ligne touche une caisse, et la condition qui le dit pour
#: l'historique. Une ouverture ou une clôture est toujours une affaire de caisse.
TABLES_MOUVEMENTS: dict[str, str] = {
    "encaissements": "t.canal = 'CAISSE'",
    "payment_history": "upper(t.canal) = 'CAISSE'",
    # L'approvisionnement passe par la banque (canal BANQUE) mais crédite une caisse.
    "sorties_fonds": "(t.canal = 'CAISSE' OR t.type_sortie = 'approvisionnement_caisse')",
    "retours_caisse": "t.canal = 'CAISSE'",
    "ordres_decaissement": "t.canal = 'CAISSE'",
    "ouvertures_caisse": "TRUE",
    "clotures": "TRUE",
}


def upgrade() -> None:
    op.add_column(
        "caisse_centrale",
        sa.Column("nom", sa.String(120), nullable=False, server_default="Caisse principale"),
    )
    op.add_column(
        "caisse_centrale",
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column(
        "caisse_centrale",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column("caisse_centrale", sa.Column("retiree_le", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "caisse_centrale",
        sa.Column(
            "compte_comptable_id",
            sa.Integer(),
            sa.ForeignKey("compta_comptes.id", ondelete="SET NULL", name="fk_caisse_centrale_compte_comptable"),
            nullable=True,
        ),
    )
    # Les lignes à venir ne sont pas « par défaut » d'office.
    op.alter_column("caisse_centrale", "is_default", server_default=sa.text("false"))
    op.alter_column("caisse_centrale", "nom", server_default=None)

    # Chaque organisation a sa caisse par défaut, même celles qui n'avaient
    # encore rien encaissé : l'historique doit pouvoir s'y rattacher.
    op.execute(
        """
        INSERT INTO caisse_centrale
            (organisation_id, nom, is_default, is_active, solde_usd, solde_cdf, derniere_maj, est_ouverte)
        SELECT o.id, 'Caisse principale', TRUE, TRUE, 0, 0, now(), FALSE
        FROM organisations o
        WHERE NOT EXISTS (SELECT 1 FROM caisse_centrale c WHERE c.organisation_id = o.id)
        """
    )

    op.drop_constraint("uq_caisse_centrale_organisation_id", "caisse_centrale", type_="unique")
    op.create_index(
        "uq_caisse_centrale_defaut",
        "caisse_centrale",
        ["organisation_id"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_caisse_centrale_nom ON caisse_centrale (organisation_id, lower(nom))"
    )
    op.create_check_constraint(
        "ck_caisse_centrale_defaut_active",
        "caisse_centrale",
        "NOT is_default OR is_active",
    )

    for table, condition in TABLES_MOUVEMENTS.items():
        op.add_column(
            table,
            sa.Column(
                "caisse_id",
                sa.Integer(),
                sa.ForeignKey("caisse_centrale.id", ondelete="RESTRICT", name=f"fk_{table}_caisse_id"),
                nullable=True,
            ),
        )
        op.create_index(f"ix_{table}_caisse_id", table, ["caisse_id"])
        op.execute(
            f"""
            UPDATE {table} AS t SET caisse_id = c.id
            FROM caisse_centrale c
            WHERE c.organisation_id = t.organisation_id AND c.is_default AND {condition}
            """
        )

    # Transferts : la caisse est désignée par son id, comme un compte bancaire.
    op.drop_constraint("ck_transferts_internes_source_ref", "transferts_internes", type_="check")
    op.drop_constraint("ck_transferts_internes_destination_ref", "transferts_internes", type_="check")
    for cote in ("source", "destination"):
        op.execute(
            f"""
            UPDATE transferts_internes AS t SET {cote}_id = c.id
            FROM caisse_centrale c
            WHERE c.organisation_id = t.organisation_id AND c.is_default
              AND t.{cote}_type = 'CAISSE' AND t.{cote}_id IS NULL
            """
        )
    # Une caisse sans id reste admise : elle désigne la caisse par défaut.
    op.create_check_constraint(
        "ck_transferts_internes_source_ref", "transferts_internes", "source_type = 'CAISSE' OR source_id IS NOT NULL"
    )
    op.create_check_constraint(
        "ck_transferts_internes_destination_ref",
        "transferts_internes",
        "destination_type = 'CAISSE' OR destination_id IS NOT NULL",
    )


def downgrade() -> None:
    op.drop_constraint("ck_transferts_internes_source_ref", "transferts_internes", type_="check")
    op.drop_constraint("ck_transferts_internes_destination_ref", "transferts_internes", type_="check")
    for cote in ("source", "destination"):
        op.execute(f"UPDATE transferts_internes SET {cote}_id = NULL WHERE {cote}_type = 'CAISSE'")
    op.create_check_constraint(
        "ck_transferts_internes_source_ref",
        "transferts_internes",
        "(source_type = 'CAISSE' AND source_id IS NULL) OR (source_type = 'BANQUE' AND source_id IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_transferts_internes_destination_ref",
        "transferts_internes",
        "(destination_type = 'CAISSE' AND destination_id IS NULL) OR "
        "(destination_type = 'BANQUE' AND destination_id IS NOT NULL)",
    )

    for table in TABLES_MOUVEMENTS:
        op.drop_index(f"ix_{table}_caisse_id", table_name=table)
        op.drop_column(table, "caisse_id")

    # Revenir au singleton suppose qu'il n'en reste qu'une par organisation.
    op.execute("DELETE FROM caisse_centrale WHERE NOT is_default")
    op.drop_constraint("ck_caisse_centrale_defaut_active", "caisse_centrale", type_="check")
    op.execute("DROP INDEX IF EXISTS uq_caisse_centrale_nom")
    op.drop_index("uq_caisse_centrale_defaut", table_name="caisse_centrale")
    op.create_unique_constraint("uq_caisse_centrale_organisation_id", "caisse_centrale", ["organisation_id"])
    for colonne in ("compte_comptable_id", "retiree_le", "is_active", "is_default", "nom"):
        op.drop_column("caisse_centrale", colonne)

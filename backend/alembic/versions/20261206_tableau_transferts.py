"""Tableau : transferts de membres d'un conseil à un autre

Revision ID: 20261206_tableau_transferts
Revises: 20261206_tableau_sig_dispo

Un transfert est national : il lie le conseil d'origine et le conseil de
destination, chacun le voit. L'un ou l'autre peut ne pas utiliser ONEC Smart :
son nom seul est alors retenu et le conseil présent valide seul.

À la validation, le conseil d'origine reçoit une sortie « TRANSFERE » : le
membre quitte son Tableau à la date d'effet.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20261206_tableau_transferts"
down_revision = "20261206_tableau_sig_dispo"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tableau_transferts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("numero_ordre", sa.String(50), nullable=False, index=True),
        sa.Column("nom", sa.String(300), nullable=False),
        sa.Column("personne", sa.String(2), nullable=False),
        sa.Column("categorie", sa.String(50), nullable=True),
        sa.Column("origine_id", sa.Integer(), sa.ForeignKey("organisations.id", ondelete="RESTRICT"), nullable=True, index=True),
        sa.Column("origine_libelle", sa.String(200), nullable=False),
        sa.Column("destination_id", sa.Integer(), sa.ForeignKey("organisations.id", ondelete="RESTRICT"), nullable=True, index=True),
        sa.Column("destination_libelle", sa.String(200), nullable=False),
        sa.Column("initie_par_id", sa.Integer(), sa.ForeignKey("organisations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("date_effet", sa.Date(), nullable=False),
        sa.Column("reference", sa.String(200), nullable=True),
        sa.Column("observation", sa.Text(), nullable=True),
        sa.Column("piece_path", sa.String(500), nullable=True),
        sa.Column("piece_nom", sa.String(255), nullable=True),
        sa.Column("accord_origine_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accord_origine_par", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("accord_destination_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accord_destination_par", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("statut", sa.String(20), nullable=False, server_default="EN_COURS", index=True),
        sa.Column("motif_cloture", sa.Text(), nullable=True),
        sa.Column("clos_par_org", sa.Integer(), sa.ForeignKey("organisations.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("clos_par", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("clos_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("effets", postgresql.JSONB(), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("personne IN ('PP', 'PM')", name="ck_tableau_transfert_personne"),
        sa.CheckConstraint("statut IN ('EN_COURS', 'VALIDE', 'REFUSE', 'ANNULE')", name="ck_tableau_transfert_statut"),
        sa.CheckConstraint("origine_id IS NULL OR destination_id IS NULL OR origine_id <> destination_id", name="ck_tableau_transfert_conseils"),
        sa.CheckConstraint("initie_par_id = origine_id OR initie_par_id = destination_id", name="ck_tableau_transfert_initiateur"),
    )
    # Un seul transfert en cours par membre.
    op.create_index(
        "uq_tableau_transfert_en_cours", "tableau_transferts", ["numero_ordre"], unique=True,
        postgresql_where=sa.text("statut = 'EN_COURS'"),
    )

    op.add_column("tableau_sorties_membres", sa.Column(
        "transfert_id", sa.Integer(), sa.ForeignKey("tableau_transferts.id", ondelete="SET NULL"), nullable=True,
    ))
    op.add_column("tableau_sorties_membres", sa.Column("conseil_destination", sa.String(200), nullable=True))
    op.drop_constraint("ck_tableau_sortie_situation", "tableau_sorties_membres", type_="check")
    op.create_check_constraint(
        "ck_tableau_sortie_situation", "tableau_sorties_membres",
        "situation IN ('DECEDE', 'DEMISSIONNAIRE', 'RADIE', 'OMIS', 'CESSE', 'TRANSFERE')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM tableau_sorties_membres WHERE situation = 'TRANSFERE'")
    op.drop_constraint("ck_tableau_sortie_situation", "tableau_sorties_membres", type_="check")
    op.create_check_constraint(
        "ck_tableau_sortie_situation", "tableau_sorties_membres",
        "situation IN ('DECEDE', 'DEMISSIONNAIRE', 'RADIE', 'OMIS', 'CESSE')",
    )
    op.drop_column("tableau_sorties_membres", "conseil_destination")
    op.drop_column("tableau_sorties_membres", "transfert_id")
    op.drop_index("uq_tableau_transfert_en_cours", table_name="tableau_transferts")
    op.drop_table("tableau_transferts")

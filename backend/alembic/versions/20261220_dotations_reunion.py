"""Dotations par unité opérationnelle sur une réquisition qui finance des réunions.

Le demandeur d'une réquisition réserve, par unité et par poste, un plafond
aux réunions de cette unité. Une réunion qui tient dans le restant devient une
tranche autorisée d'office ; au-delà, elle est proposée au demandeur.

Revision ID: 20261220_dotations_reunion
Revises: 20261219b_reunions_imputees
Create Date: 2026-12-20
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20261220_dotations_reunion"
down_revision = "20261219b_reunions_imputees"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dotations_reunion",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organisation_id",
            sa.Integer(),
            sa.ForeignKey("organisations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "requisition_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("requisitions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("service_id", sa.Integer(), sa.ForeignKey("services.id", ondelete="RESTRICT"), nullable=False),
        sa.Column(
            "budget_poste_id",
            sa.Integer(),
            sa.ForeignKey("budget_postes.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("montant", sa.Numeric(14, 2), nullable=False),
        sa.Column("devise", sa.String(length=3), nullable=False),
        sa.Column("statut", sa.String(length=20), nullable=False, server_default="ACTIVE"),
        sa.Column("creee_par", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("creee_le", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("modifiee_par", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("modifiee_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("motif", sa.Text(), nullable=True),
        sa.CheckConstraint("montant > 0", name="ck_dotations_reunion_montant_positif"),
        sa.CheckConstraint("statut IN ('ACTIVE', 'RETIREE', 'CLOTUREE')", name="ck_dotations_reunion_statut"),
    )
    op.create_index("ix_dotations_reunion_organisation_id", "dotations_reunion", ["organisation_id"])
    op.create_index("ix_dotations_reunion_requisition_id", "dotations_reunion", ["requisition_id"])
    op.create_index(
        "uq_dotations_reunion_active",
        "dotations_reunion",
        ["requisition_id", "service_id", "budget_poste_id"],
        unique=True,
        postgresql_where=sa.text("statut = 'ACTIVE'"),
    )

    op.add_column(
        "imputations_reunion",
        sa.Column(
            "dotation_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("dotations_reunion.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_index("ix_imputations_reunion_dotation_id", "imputations_reunion", ["dotation_id"])


def downgrade() -> None:
    op.drop_index("ix_imputations_reunion_dotation_id", table_name="imputations_reunion")
    op.drop_column("imputations_reunion", "dotation_id")
    op.drop_index("uq_dotations_reunion_active", table_name="dotations_reunion")
    op.drop_index("ix_dotations_reunion_requisition_id", table_name="dotations_reunion")
    op.drop_index("ix_dotations_reunion_organisation_id", table_name="dotations_reunion")
    op.drop_table("dotations_reunion")

"""Réunions financées sur le reliquat d'une réquisition existante.

Un remboursement de transport peut maintenant être imputé sur une réquisition
approuvée qui partage son poste budgétaire, au lieu de créer sa propre
réquisition. L'imputation est proposée par le service, puis autorisée par le
demandeur de la réquisition : elle devient alors une tranche (ordre de
décaissement) de cette réquisition, qui bascule en décaissement progressif.

En fin d'exercice, le reliquat d'une réquisition progressive se clôture : ses
lignes sont ramenées au montant consommé, et l'engagement du poste redescend.

Revision ID: 20261219b_reunions_imputees
Revises: 20261219_deliberation_portee
Create Date: 2026-12-19
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20261219b_reunions_imputees"
down_revision = "20261219_deliberation_portee"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- Remboursements : mode de financement et ce qui ne passait que par la réquisition.
    op.add_column(
        "remboursements_transport",
        sa.Column(
            "mode_financement",
            sa.String(length=20),
            nullable=False,
            server_default="REQUISITION_PROPRE",
        ),
    )
    op.add_column("remboursements_transport", sa.Column("service_id", sa.Integer(), nullable=True))
    op.add_column("remboursements_transport", sa.Column("budget_poste_id", sa.Integer(), nullable=True))
    op.add_column(
        "remboursements_transport",
        sa.Column("devise", sa.String(length=3), nullable=False, server_default="USD"),
    )
    op.create_foreign_key(
        "fk_remboursements_transport_service",
        "remboursements_transport",
        "services",
        ["service_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_remboursements_transport_poste",
        "remboursements_transport",
        "budget_postes",
        ["budget_poste_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_remboursements_transport_service_id", "remboursements_transport", ["service_id"])
    op.create_check_constraint(
        "ck_remboursements_transport_mode_financement",
        "remboursements_transport",
        "mode_financement IN ('REQUISITION_PROPRE', 'IMPUTATION')",
    )

    # --- Imputations : proposition, décision, tranche.
    op.create_table(
        "imputations_reunion",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organisation_id",
            sa.Integer(),
            sa.ForeignKey("organisations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "remboursement_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("remboursements_transport.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "requisition_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("requisitions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "budget_poste_id",
            sa.Integer(),
            sa.ForeignKey("budget_postes.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("montant", sa.Numeric(14, 2), nullable=False),
        sa.Column("devise", sa.String(length=3), nullable=False),
        sa.Column("statut", sa.String(length=20), nullable=False, server_default="PROPOSEE"),
        sa.Column(
            "ordre_decaissement_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ordres_decaissement.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("bascule_progressif", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("proposee_par", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("proposee_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decidee_par", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decidee_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("motif", sa.Text(), nullable=True),
        sa.CheckConstraint("montant > 0", name="ck_imputations_reunion_montant_positif"),
        sa.CheckConstraint(
            "statut IN ('PROPOSEE', 'AUTORISEE', 'REFUSEE', 'RETIREE', 'ANNULEE')",
            name="ck_imputations_reunion_statut",
        ),
        sa.CheckConstraint(
            "(statut = 'AUTORISEE') = (ordre_decaissement_id IS NOT NULL) OR statut = 'ANNULEE'",
            name="ck_imputations_reunion_ordre",
        ),
    )
    op.create_index("ix_imputations_reunion_organisation_id", "imputations_reunion", ["organisation_id"])
    op.create_index("ix_imputations_reunion_remboursement_id", "imputations_reunion", ["remboursement_id"])
    op.create_index("ix_imputations_reunion_requisition_id", "imputations_reunion", ["requisition_id"])
    op.create_index("ix_imputations_reunion_ordre", "imputations_reunion", ["ordre_decaissement_id"])
    # Une réunion n'est imputée qu'une fois à la fois.
    op.create_index(
        "uq_imputations_reunion_active",
        "imputations_reunion",
        ["remboursement_id"],
        unique=True,
        postgresql_where=sa.text("statut IN ('PROPOSEE', 'AUTORISEE')"),
    )

    # --- Pièces d'une réunion imputée, annexées à la réquisition qui la finance.
    op.add_column(
        "requisition_annexes",
        sa.Column("remboursement_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_requisition_annexes_remboursement",
        "requisition_annexes",
        "remboursements_transport",
        ["remboursement_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_requisition_annexes_remboursement_id", "requisition_annexes", ["remboursement_id"])

    # --- Clôture du reliquat.
    op.add_column("requisitions", sa.Column("reliquat_cloture_le", sa.DateTime(timezone=True), nullable=True))
    op.add_column("requisitions", sa.Column("reliquat_cloture_par", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("requisitions", sa.Column("montant_avant_cloture", sa.Numeric(14, 2), nullable=True))
    op.add_column("lignes_requisition", sa.Column("montant_avant_cloture", sa.Numeric(14, 2), nullable=True))


def downgrade() -> None:
    op.drop_column("lignes_requisition", "montant_avant_cloture")
    op.drop_column("requisitions", "montant_avant_cloture")
    op.drop_column("requisitions", "reliquat_cloture_par")
    op.drop_column("requisitions", "reliquat_cloture_le")

    op.drop_index("ix_requisition_annexes_remboursement_id", table_name="requisition_annexes")
    op.drop_constraint("fk_requisition_annexes_remboursement", "requisition_annexes", type_="foreignkey")
    op.drop_column("requisition_annexes", "remboursement_id")

    op.drop_index("uq_imputations_reunion_active", table_name="imputations_reunion")
    op.drop_index("ix_imputations_reunion_ordre", table_name="imputations_reunion")
    op.drop_index("ix_imputations_reunion_requisition_id", table_name="imputations_reunion")
    op.drop_index("ix_imputations_reunion_remboursement_id", table_name="imputations_reunion")
    op.drop_index("ix_imputations_reunion_organisation_id", table_name="imputations_reunion")
    op.drop_table("imputations_reunion")

    op.drop_constraint(
        "ck_remboursements_transport_mode_financement", "remboursements_transport", type_="check"
    )
    op.drop_index("ix_remboursements_transport_service_id", table_name="remboursements_transport")
    op.drop_constraint("fk_remboursements_transport_poste", "remboursements_transport", type_="foreignkey")
    op.drop_constraint("fk_remboursements_transport_service", "remboursements_transport", type_="foreignkey")
    op.drop_column("remboursements_transport", "devise")
    op.drop_column("remboursements_transport", "budget_poste_id")
    op.drop_column("remboursements_transport", "service_id")
    op.drop_column("remboursements_transport", "mode_financement")

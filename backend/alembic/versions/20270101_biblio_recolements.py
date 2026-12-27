"""Bibliothèque, lot 5 : campagnes de récolement.

Revision ID: 20270101_biblio_recolements
Revises: 20261231_biblio_reservations
Create Date: 2027-01-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20270101_biblio_recolements"
down_revision = "20261231_biblio_reservations"
branch_labels = None
depends_on = None


def _vers(nom: str, table: str, *, vide: bool = False) -> sa.Column:
    return sa.Column(nom, sa.BigInteger(), sa.ForeignKey(f"{table}.id", ondelete="RESTRICT"), nullable=vide)


def _table(nom: str, *elements, index: tuple[str, ...] = ()) -> None:
    op.create_table(
        nom,
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("organisation_id", sa.Integer(), sa.ForeignKey("organisations.id", ondelete="RESTRICT"), nullable=False),
        *elements,
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    for colonne in ("organisation_id", *index):
        op.create_index(f"ix_{nom}_{colonne}", nom, [colonne])


def upgrade() -> None:
    _table(
        "biblio_recolements",
        sa.Column("libelle", sa.String(200), nullable=False),
        sa.Column("perimetre", postgresql.JSONB(), nullable=False),
        sa.Column("perimetre_cle", sa.String(80), nullable=False),
        sa.Column("statut", sa.String(20), nullable=False, server_default="OUVERT"),
        sa.Column("ouvert_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("clos_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ouvert_par", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("clos_par", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.CheckConstraint("statut IN ('OUVERT', 'CLOS')", name="ck_biblio_recolement_statut"),
    )
    op.create_index(
        "uq_biblio_recolement_ouvert", "biblio_recolements", ["organisation_id", "perimetre_cle"], unique=True,
        postgresql_where=sa.text("statut = 'OUVERT'"),
    )
    _table(
        "biblio_recolement_lignes",
        _vers("recolement_id", "biblio_recolements"),
        _vers("exemplaire_id", "biblio_exemplaires", vide=True),
        sa.Column("attendu", sa.Boolean(), nullable=False),
        sa.Column("code_scanne", sa.String(300), nullable=True),
        _vers("emplacement_attendu_id", "biblio_emplacements", vide=True),
        _vers("emplacement_scanne_id", "biblio_emplacements", vide=True),
        sa.Column("resultat", sa.String(20), nullable=True),
        sa.Column("decision", sa.String(30), nullable=True),
        sa.Column("scanne_le", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "resultat IS NULL OR resultat IN ('PRESENT', 'MAL_RANGE', 'PRETE_PRESENT', 'RETROUVE', 'HORS_PERIMETRE', "
            "'EN_PRET', 'MANQUANT', 'CODE_INCONNU')",
            name="ck_biblio_recolement_resultat",
        ),
        index=("recolement_id", "exemplaire_id"),
    )
    op.create_index(
        "uq_biblio_recolement_exemplaire", "biblio_recolement_lignes", ["recolement_id", "exemplaire_id"], unique=True,
        postgresql_where=sa.text("exemplaire_id IS NOT NULL"),
    )
    op.create_index(
        "uq_biblio_recolement_inconnu", "biblio_recolement_lignes", ["recolement_id", "code_scanne"], unique=True,
        postgresql_where=sa.text("exemplaire_id IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("biblio_recolement_lignes")
    op.drop_table("biblio_recolements")

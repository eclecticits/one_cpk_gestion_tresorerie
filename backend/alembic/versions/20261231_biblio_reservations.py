"""Bibliothèque, lot 4 : réservations et messages envoyés.

Revision ID: 20261231_biblio_reservations
Revises: 20261230_biblio_prets
Create Date: 2026-12-31
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261231_biblio_reservations"
down_revision = "20261230_biblio_prets"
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
        "biblio_reservations",
        _vers("ouvrage_id", "biblio_ouvrages"),
        _vers("lecteur_id", "biblio_lecteurs"),
        sa.Column("statut", sa.String(20), nullable=False, server_default="EN_ATTENTE"),
        _vers("exemplaire_id", "biblio_exemplaires", vide=True),
        sa.Column("disponible_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expire_le", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "statut IN ('EN_ATTENTE', 'DISPONIBLE', 'HONOREE', 'EXPIREE', 'ANNULEE')", name="ck_biblio_reservation_statut"
        ),
        sa.CheckConstraint(
            "(statut = 'DISPONIBLE') = (exemplaire_id IS NOT NULL)", name="ck_biblio_reservation_mise_de_cote"
        ),
        index=("ouvrage_id", "lecteur_id"),
    )
    op.create_index(
        "uq_biblio_resa_active", "biblio_reservations", ["organisation_id", "ouvrage_id", "lecteur_id"], unique=True,
        postgresql_where=sa.text("statut IN ('EN_ATTENTE', 'DISPONIBLE')"),
    )
    op.create_index(
        "uq_biblio_resa_exemplaire", "biblio_reservations", ["exemplaire_id"], unique=True,
        postgresql_where=sa.text("exemplaire_id IS NOT NULL"),
    )
    _table(
        "biblio_notifications",
        _vers("pret_id", "biblio_prets", vide=True),
        _vers("reservation_id", "biblio_reservations", vide=True),
        sa.Column("type", sa.String(40), nullable=False),
        sa.Column("echeance_visee", sa.DateTime(timezone=True), nullable=False),
        sa.Column("statut", sa.String(20), nullable=False, server_default="EN_ENVOI"),
        sa.Column("erreur", sa.String(300), nullable=True),
        sa.Column("envoye_le", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("statut IN ('EN_ENVOI', 'ENVOYE', 'ECHEC')", name="ck_biblio_notification_statut"),
        sa.CheckConstraint("(pret_id IS NULL) <> (reservation_id IS NULL)", name="ck_biblio_notification_objet"),
    )
    op.create_index(
        "uq_biblio_rappel", "biblio_notifications", ["pret_id", "type", "echeance_visee"], unique=True,
        postgresql_where=sa.text("pret_id IS NOT NULL"),
    )
    op.create_index(
        "uq_biblio_avis_reservation", "biblio_notifications", ["reservation_id", "type", "echeance_visee"], unique=True,
        postgresql_where=sa.text("reservation_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("biblio_notifications")
    op.drop_table("biblio_reservations")

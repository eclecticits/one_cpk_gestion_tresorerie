"""Bibliothèque, lot 3 : lecteurs, règles, prêts, pertes, visites, fermetures.

Les garanties (un seul prêt ouvert par exemplaire, une seule fiche par membre,
un e-mail par impétrant) sont portées par la base.

Revision ID: 20261230_biblio_prets
Revises: 20261229_biblio_imports
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20261230_biblio_prets"
down_revision = "20261229_biblio_imports"
branch_labels = None
depends_on = None

PROFILS = "('EXPERT', 'STAGIAIRE', 'IMPETRANT')"
ETATS = "('NEUF', 'BON', 'USAGE', 'ABIME')"


def _date(nom: str, *, vide: bool = True) -> sa.Column:
    return sa.Column(nom, sa.DateTime(timezone=True), nullable=vide)


def _vers(nom: str, table: str, *, vide: bool = False) -> sa.Column:
    return sa.Column(nom, sa.BigInteger(), sa.ForeignKey(f"{table}.id", ondelete="RESTRICT"), nullable=vide)


def _utilisateur(nom: str) -> sa.Column:
    return sa.Column(nom, postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True)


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
        "biblio_lecteurs",
        sa.Column(
            "expert_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("experts_comptables.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("profil", sa.String(20), nullable=False),
        sa.Column("nom", sa.String(200), nullable=True),
        sa.Column("email", sa.String(200), nullable=True),
        sa.Column("telephone", sa.String(50), nullable=True),
        _date("suspendu_jusqu_au"),
        sa.Column("motif_suspension", sa.String(300), nullable=True),
        _date("anonymise_le"),
        sa.CheckConstraint(f"profil IN {PROFILS}", name="ck_biblio_lecteur_profil"),
        sa.CheckConstraint("expert_id IS NOT NULL OR nom IS NOT NULL", name="ck_biblio_lecteur_identite"),
        index=("expert_id",),
    )
    op.create_index(
        "uq_biblio_lecteur_expert", "biblio_lecteurs", ["organisation_id", "expert_id"], unique=True,
        postgresql_where=sa.text("expert_id IS NOT NULL"),
    )
    op.create_index(
        "uq_biblio_lecteur_email", "biblio_lecteurs", ["organisation_id", sa.text("lower(email)")], unique=True,
        postgresql_where=sa.text("expert_id IS NULL AND email IS NOT NULL"),
    )
    _table(
        "biblio_regles_pret",
        sa.Column("profil", sa.String(20), nullable=True),
        sa.Column("type_ouvrage", sa.String(20), nullable=True),
        sa.Column("max_prets", sa.Integer(), nullable=False),
        sa.Column("duree_jours", sa.Integer(), nullable=False),
        sa.Column("max_prolongations", sa.Integer(), nullable=False),
        sa.Column("max_reservations", sa.Integer(), nullable=False),
        sa.CheckConstraint(f"profil IS NULL OR profil IN {PROFILS}", name="ck_biblio_regle_profil"),
        sa.CheckConstraint(
            "type_ouvrage IS NULL OR type_ouvrage IN ('STANDARD', 'REFERENCE', 'REVUE')", name="ck_biblio_regle_type"
        ),
        sa.CheckConstraint(
            "max_prets >= 0 AND duree_jours >= 1 AND max_prolongations >= 0 AND max_reservations >= 0",
            name="ck_biblio_regle_valeurs",
        ),
    )
    op.create_index(
        "uq_biblio_regle", "biblio_regles_pret",
        ["organisation_id", sa.text("coalesce(profil, '')"), sa.text("coalesce(type_ouvrage, '')")], unique=True,
    )
    _table(
        "biblio_prets",
        sa.Column("numero_bon", sa.String(40), nullable=False),
        _vers("exemplaire_id", "biblio_exemplaires"),
        _vers("lecteur_id", "biblio_lecteurs"),
        sa.Column("statut", sa.String(20), nullable=False, server_default="EN_COURS"),
        _date("sorti_le", vide=False),
        _date("echeance", vide=False),
        _date("rendu_le"),
        _date("rapporte_le"),
        sa.Column("etat_sortie", sa.String(20), nullable=False),
        sa.Column("etat_retour", sa.String(20), nullable=True),
        sa.Column("observations", sa.Text(), nullable=True),
        sa.Column("nb_prolongations", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("derogation_motif", sa.String(500), nullable=True),
        _utilisateur("cree_par"),
        _utilisateur("rendu_par"),
        sa.CheckConstraint("statut IN ('EN_COURS', 'RENDU', 'LITIGE', 'PERDU')", name="ck_biblio_pret_statut"),
        sa.CheckConstraint(f"etat_sortie IN {ETATS}", name="ck_biblio_pret_etat_sortie"),
        sa.CheckConstraint(f"etat_retour IS NULL OR etat_retour IN {ETATS}", name="ck_biblio_pret_etat_retour"),
        sa.CheckConstraint("rendu_le IS NULL OR rendu_le >= sorti_le", name="ck_biblio_pret_dates"),
        sa.CheckConstraint("(statut = 'RENDU') = (rendu_le IS NOT NULL)", name="ck_biblio_pret_rendu"),
        index=("exemplaire_id", "lecteur_id"),
    )
    op.create_index(
        "uq_biblio_pret_ouvert", "biblio_prets", ["exemplaire_id"], unique=True,
        postgresql_where=sa.text("statut IN ('EN_COURS', 'LITIGE')"),
    )
    op.create_index("ix_biblio_prets_echeance", "biblio_prets", ["organisation_id", "statut", "echeance"])
    op.create_index("ix_biblio_prets_bon", "biblio_prets", ["organisation_id", "numero_bon"])
    _table(
        "biblio_dossiers_perte",
        _vers("pret_id", "biblio_prets"),
        sa.Column("mode_reglement", sa.String(20), nullable=True),
        sa.Column("montant", sa.Numeric(14, 2), nullable=True),
        sa.Column("devise", sa.String(3), nullable=False, server_default="USD"),
        sa.Column("reference_recu", sa.String(100), nullable=True),
        _date("clos_le"),
        sa.UniqueConstraint("pret_id", name="uq_biblio_dossier_perte_pret"),
        sa.CheckConstraint(
            "mode_reglement IS NULL OR mode_reglement IN ('REMPLACEMENT', 'REMBOURSEMENT')", name="ck_biblio_dossier_mode"
        ),
    )
    _table(
        "biblio_visites",
        _vers("lecteur_id", "biblio_lecteurs", vide=True),
        sa.Column("identifiant_saisi", sa.String(200), nullable=True),
        sa.Column("motif", sa.String(20), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        _date("visite_le", vide=False),
        sa.Column("a_verifier", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.CheckConstraint(
            "motif IN ('LECTURE', 'EMPRUNT', 'RETOUR', 'ORDINATEUR', 'AUTRE')", name="ck_biblio_visite_motif"
        ),
        sa.CheckConstraint("source IN ('QR', 'GESTIONNAIRE')", name="ck_biblio_visite_source"),
        index=("lecteur_id",),
    )
    op.create_index("ix_biblio_visites_date", "biblio_visites", ["organisation_id", "visite_le"])
    _table(
        "biblio_consultations",
        _vers("exemplaire_id", "biblio_exemplaires"),
        _vers("lecteur_id", "biblio_lecteurs", vide=True),
        _date("consulte_le", vide=False),
        index=("exemplaire_id", "lecteur_id"),
    )
    _table(
        "biblio_fermetures",
        sa.Column("du", sa.Date(), nullable=False),
        sa.Column("au", sa.Date(), nullable=False),
        sa.Column("motif", sa.String(200), nullable=True),
        sa.CheckConstraint("au >= du", name="ck_biblio_fermeture_dates"),
    )


def downgrade() -> None:
    for table in (
        "biblio_fermetures", "biblio_consultations", "biblio_visites", "biblio_dossiers_perte", "biblio_prets",
        "biblio_regles_pret", "biblio_lecteurs",
    ):
        op.drop_table(table)

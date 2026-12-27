"""Module Bibliothèque, lot 1 : droits, activation, catalogue.

Les droits du module sont créés sans être attribués : l'administrateur les coche
dans Paramètres, Permissions. Le module arrive désactivé dans les organisations
déjà configurées ; sans cette entrée, le serveur l'autoriserait alors que
l'interface le masque.

Revision ID: 20261228_bibliotheque_socle
Revises: 20261227_cloture_reliquat
Create Date: 2026-12-28
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20261228_bibliotheque_socle"
down_revision = "20261227_cloture_reliquat"
branch_labels = None
depends_on = None


PERMISSIONS: list[tuple[str, str]] = [
    ("menu_bibliotheque", "Accès au module Bibliothèque"),
    ("bibliotheque.view", "Bibliothèque : consulter le catalogue, les registres et les rapports"),
    ("bibliotheque.catalogue", "Bibliothèque : créer et modifier ouvrages, exemplaires et étiquettes"),
    ("bibliotheque.import", "Bibliothèque : importer un fichier Excel"),
    ("bibliotheque.prets", "Bibliothèque : prêter, rendre, prolonger, réserver"),
    ("bibliotheque.deroger", "Bibliothèque : passer outre une règle, avec motif"),
    ("bibliotheque.lecteurs", "Bibliothèque : gérer les lecteurs et les visites"),
    ("bibliotheque.recolement", "Bibliothèque : mener un récolement"),
    ("bibliotheque.retirer", "Bibliothèque : retirer un exemplaire"),
    ("bibliotheque.export", "Bibliothèque : exporter en PDF et en Excel"),
    ("bibliotheque.settings", "Bibliothèque : régler le module"),
    ("bibliotheque.view_audit_logs", "Bibliothèque : consulter le journal"),
]

SEMER_PERMISSION = """
    INSERT INTO permissions (code, description, created_at)
    VALUES (:code, :description, now())
    ON CONFLICT (code) DO UPDATE SET description = EXCLUDED.description
"""

DESACTIVER_PAR_DEFAUT = """
    UPDATE organisation_settings
       SET modules_config = jsonb_set(modules_config, '{bibliotheque}', '{"enabled": false}'::jsonb, true)
     WHERE jsonb_typeof(modules_config) = 'object'
       AND NOT (modules_config ? 'bibliotheque')
"""


def instructions() -> list[tuple[str, dict]]:
    """Le SQL de données, pour que les tests l'éprouvent plutôt que de le recopier."""
    pas = [(SEMER_PERMISSION, {"code": code, "description": description}) for code, description in PERMISSIONS]
    pas.append((DESACTIVER_PAR_DEFAUT, {}))
    return pas


def _communes() -> list[sa.Column]:
    return [
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "organisation_id", sa.Integer(), sa.ForeignKey("organisations.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def _table(nom: str, *elements) -> None:
    op.create_table(
        nom,
        *_communes(),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        *elements,
    )
    op.create_index(f"ix_{nom}_organisation_id", nom, ["organisation_id"])


def upgrade() -> None:
    _table(
        "biblio_reglages",
        sa.Column("url_publique", sa.String(255), nullable=True),
        sa.Column("prochain_numero", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("jours_ouverture", postgresql.JSONB(), nullable=False, server_default=sa.text("'[1, 2, 3, 4, 5]'::jsonb")),
        sa.Column("delai_reservation_jours", sa.Integer(), nullable=False, server_default="3"),
        sa.Column(
            "rappels", postgresql.JSONB(), nullable=False,
            server_default=sa.text("""'{"avant": [2], "apres": [1, 7, 15]}'::jsonb"""),
        ),
        sa.Column("conservation_mois", sa.Integer(), nullable=False, server_default="12"),
        sa.Column("visites_publiques", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("annees_sans_pret", sa.Integer(), nullable=False, server_default="3"),
        sa.UniqueConstraint("organisation_id", name="uq_biblio_reglages_organisation"),
    )
    _table(
        "biblio_domaines",
        sa.Column("code", sa.String(10), nullable=False),
        sa.Column("libelle", sa.String(150), nullable=False),
        sa.Column("dewey", sa.String(60), nullable=True),
        sa.Column("ordre", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("actif", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("organisation_id", "code", name="uq_biblio_domaine_code"),
    )
    _table(
        "biblio_emplacements",
        sa.Column("armoire", sa.String(50), nullable=False),
        sa.Column("etagere", sa.String(50), nullable=False, server_default=""),
        sa.Column("position", sa.String(50), nullable=False, server_default=""),
        sa.Column("description", sa.String(255), nullable=True),
        sa.UniqueConstraint("organisation_id", "armoire", "etagere", "position", name="uq_biblio_emplacement"),
    )
    _table(
        "biblio_ouvrages",
        sa.Column("titre", sa.String(500), nullable=False),
        sa.Column("sous_titre", sa.String(500), nullable=True),
        sa.Column("auteurs", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("editeur", sa.String(200), nullable=True),
        sa.Column("annee", sa.Integer(), nullable=True),
        sa.Column("edition", sa.String(100), nullable=True),
        sa.Column("isbn13", sa.String(13), nullable=True),
        sa.Column("langue", sa.String(30), nullable=False, server_default="fr"),
        sa.Column("domaine_id", sa.BigInteger(), sa.ForeignKey("biblio_domaines.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("type_ouvrage", sa.String(20), nullable=False, server_default="STANDARD"),
        sa.Column("format", sa.String(20), nullable=False, server_default="PAPIER"),
        sa.Column("mots_cles", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("resume", sa.Text(), nullable=True),
        sa.Column("couverture_chemin", sa.String(255), nullable=True),
        sa.Column("poste_lecture", sa.String(150), nullable=True),
        sa.Column("logiciel", sa.String(150), nullable=True),
        sa.Column("nb_licences", sa.Integer(), nullable=True),
        sa.Column("lien", sa.String(500), nullable=True),
        sa.Column("source_notice", sa.String(30), nullable=False, server_default="MANUELLE"),
        sa.Column("recherche", sa.Text(), nullable=False, server_default=""),
        sa.CheckConstraint("type_ouvrage IN ('STANDARD', 'REFERENCE', 'REVUE')", name="ck_biblio_ouvrage_type"),
        sa.CheckConstraint("format IN ('PAPIER', 'ELECTRONIQUE')", name="ck_biblio_ouvrage_format"),
    )
    op.create_index("ix_biblio_ouvrages_domaine_id", "biblio_ouvrages", ["domaine_id"])
    op.create_index(
        "uq_biblio_isbn", "biblio_ouvrages", ["organisation_id", "isbn13"], unique=True,
        postgresql_where=sa.text("isbn13 IS NOT NULL"),
    )
    _table(
        "biblio_exemplaires",
        sa.Column("ouvrage_id", sa.BigInteger(), sa.ForeignKey("biblio_ouvrages.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("code_inventaire", sa.String(20), nullable=False),
        sa.Column("jeton", sa.String(10), nullable=False),
        sa.Column("cote", sa.String(60), nullable=False),
        sa.Column(
            "emplacement_id", sa.BigInteger(), sa.ForeignKey("biblio_emplacements.id", ondelete="RESTRICT"), nullable=True
        ),
        sa.Column("statut", sa.String(20), nullable=False, server_default="EN_SERVICE"),
        sa.Column("etat", sa.String(20), nullable=False, server_default="BON"),
        sa.Column("pret_autorise", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("origine", sa.String(20), nullable=False, server_default="ACHAT"),
        sa.Column("date_acquisition", sa.Date(), nullable=True),
        sa.Column("prix", sa.Numeric(14, 2), nullable=True),
        sa.Column("devise", sa.String(3), nullable=False, server_default="USD"),
        sa.Column(
            "requisition_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("requisitions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("vu_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("motif_retrait", sa.String(20), nullable=True),
        sa.Column("retire_le", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "statut IN ('EN_SERVICE', 'EN_REPARATION', 'PERDU', 'RETIRE')", name="ck_biblio_exemplaire_statut"
        ),
        sa.CheckConstraint("etat IN ('NEUF', 'BON', 'USAGE', 'ABIME')", name="ck_biblio_exemplaire_etat"),
        sa.CheckConstraint("origine IN ('ACHAT', 'DON', 'AUTRE')", name="ck_biblio_exemplaire_origine"),
        sa.CheckConstraint(
            "motif_retrait IS NULL OR motif_retrait IN ('ABIME', 'OBSOLETE', 'DOUBLE', 'DON', 'PERTE_CONFIRMEE')",
            name="ck_biblio_exemplaire_motif",
        ),
        sa.CheckConstraint(
            "(statut = 'RETIRE') = (retire_le IS NOT NULL AND motif_retrait IS NOT NULL)",
            name="ck_biblio_exemplaire_retrait",
        ),
        sa.CheckConstraint("prix IS NULL OR prix >= 0", name="ck_biblio_exemplaire_prix"),
    )
    for colonne in ("ouvrage_id", "emplacement_id", "requisition_id"):
        op.create_index(f"ix_biblio_exemplaires_{colonne}", "biblio_exemplaires", [colonne])
    op.create_index("uq_biblio_code", "biblio_exemplaires", ["organisation_id", "code_inventaire"], unique=True)
    op.create_index("uq_biblio_jeton", "biblio_exemplaires", ["jeton"], unique=True)

    op.create_table(
        "biblio_journal",
        *_communes(),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("target_type", sa.String(60), nullable=True),
        sa.Column("target_id", sa.String(80), nullable=True),
        sa.Column("status", sa.String(30), nullable=False, server_default="success"),
        sa.Column("metadata_json", postgresql.JSONB(), nullable=True),
    )
    for colonne in ("organisation_id", "user_id", "action", "status", "created_at"):
        op.create_index(f"ix_biblio_journal_{colonne}", "biblio_journal", [colonne])

    connexion = op.get_bind()
    for requete, parametres in instructions():
        connexion.execute(sa.text(requete), parametres)


def downgrade() -> None:
    connexion = op.get_bind()
    codes = [code for code, _ in PERMISSIONS]
    connexion.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE code = ANY(:codes))"),
        {"codes": codes},
    )
    connexion.execute(sa.text("DELETE FROM permissions WHERE code = ANY(:codes)"), {"codes": codes})
    connexion.execute(
        sa.text(
            "UPDATE organisation_settings SET modules_config = modules_config - 'bibliotheque' "
            "WHERE jsonb_typeof(modules_config) = 'object'"
        )
    )
    for table in (
        "biblio_journal", "biblio_exemplaires", "biblio_ouvrages", "biblio_emplacements", "biblio_domaines", "biblio_reglages",
    ):
        op.drop_table(table)

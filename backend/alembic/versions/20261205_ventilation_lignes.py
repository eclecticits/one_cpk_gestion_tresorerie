"""Encaissements : part de chaque versement sur chaque ligne de la note

Revision ID: 20261205_ventilation_lignes
Revises: 20261205_reste_du_annule

Une note de deux lignes (100 et 400) réglée 50 + 260 ne retenait que 310 :
le budget et l'export répartissaient au prorata (62 / 248), la Situation des
membres en commençant par la ligne la plus ancienne (100 / 210). Cette table
retient où chaque versement est allé.

Reprise : les versements actifs des notes à plusieurs lignes reçoivent leurs
parts au prorata, origine REPRISE. C'est ce que le budget a déjà imputé : la
ventilation des notes anciennes reste d'accord avec le budget existant.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20261205_ventilation_lignes"
down_revision = "20261205_reste_du_annule"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "encaissement_article_reglements",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organisation_id",
            sa.Integer(),
            sa.ForeignKey("organisations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "payment_history_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("payment_history.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "article_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("encaissement_articles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("montant", sa.Numeric(15, 2), nullable=False),
        sa.Column("origine", sa.String(10), nullable=False, server_default="AUTO"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("payment_history_id", "article_id", name="uq_enc_art_regl_versement_ligne"),
        sa.CheckConstraint("montant >= 0", name="ck_enc_art_regl_montant_nonneg"),
        sa.CheckConstraint("origine IN ('SAISIE','AUTO','REPRISE')", name="ck_enc_art_regl_origine"),
    )
    op.create_index("ix_enc_art_regl_organisation_id", "encaissement_article_reglements", ["organisation_id"])
    op.create_index("ix_enc_art_regl_payment_history_id", "encaissement_article_reglements", ["payment_history_id"])
    op.create_index("ix_enc_art_regl_article_id", "encaissement_article_reglements", ["article_id"])

    # Reprise au prorata, à l'image de `repartir` : chaque part arrondie au
    # centime, l'écart revient à la plus grosse ligne. Le montant du versement
    # est ramené à l'unité de la note (dollars) pour une note payée en francs.
    op.execute(
        """
        WITH versements AS (
            SELECT ph.id AS pid,
                   ph.organisation_id AS org,
                   ph.encaissement_id AS eid,
                   CASE
                       WHEN upper(coalesce(e.devise_perception, 'USD')) = 'CDF'
                            AND coalesce(e.nature_mouvement, '') <> 'A_IDENTIFIER'
                            AND coalesce(e.taux_change_applique, 0) > 0
                       THEN round(ph.montant / e.taux_change_applique, 2)
                       ELSE ph.montant
                   END AS m
            FROM payment_history ph
            JOIN encaissements e ON e.id = ph.encaissement_id
            WHERE ph.statut = 'ACTIF'
        ),
        lignes AS (
            SELECT ea.id AS aid,
                   ea.encaissement_id AS eid,
                   ea.montant AS poids,
                   sum(ea.montant) OVER (PARTITION BY ea.encaissement_id) AS total,
                   count(*) OVER (PARTITION BY ea.encaissement_id) AS n,
                   row_number() OVER (
                       PARTITION BY ea.encaissement_id ORDER BY ea.montant DESC, ea.sort_order, ea.id
                   ) AS rang
            FROM encaissement_articles ea
            WHERE ea.montant > 0
        ),
        parts AS (
            SELECT v.pid, v.org, l.aid, l.rang, v.m,
                   round(v.m * l.poids / l.total, 2) AS part
            FROM versements v
            JOIN lignes l ON l.eid = v.eid
            WHERE l.n >= 2 AND l.total > 0
        ),
        ajustees AS (
            SELECT pid, org, aid,
                   CASE WHEN rang = 1 THEN part + (m - sum(part) OVER (PARTITION BY pid)) ELSE part END AS montant
            FROM parts
        )
        INSERT INTO encaissement_article_reglements
            (id, organisation_id, payment_history_id, article_id, montant, origine, created_at)
        SELECT gen_random_uuid(), org, pid, aid, montant, 'REPRISE', now()
        FROM ajustees
        WHERE montant > 0
        """
    )


def downgrade() -> None:
    op.drop_index("ix_enc_art_regl_article_id", table_name="encaissement_article_reglements")
    op.drop_index("ix_enc_art_regl_payment_history_id", table_name="encaissement_article_reglements")
    op.drop_index("ix_enc_art_regl_organisation_id", table_name="encaissement_article_reglements")
    op.drop_table("encaissement_article_reglements")

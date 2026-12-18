"""Espaces Caisse et Banque : leurs propres permissions.

Les espaces /tresorerie/caisse et /tresorerie/banque s'ouvraient avec
Encaissements ou Sorties de fonds ; les transferts entre caisses ou entre
comptes passaient par Sorties de fonds ; caisses et comptes se géraient avec
« Gérer les paramètres ». Chaque espace reçoit son menu et ses actions :

- menu_espace_caisse / menu_espace_banque : accès à l'espace ;
- treso.espace_*.transfert : transférer depuis une caisse / un compte ;
- treso.espace_*.gerer : ajouter, modifier, retirer caisses / banques et comptes.

La contre-passation d'un transfert reste un geste des Sorties de fonds :
l'interface l'annule depuis la liste des sorties.

Pendant la transition, les menus Encaissements et Sorties de fonds restent
ouverts et inchangés. Personne ne perd rien : chaque rôle reçoit les nouvelles
permissions d'après celles qui lui donnaient déjà le geste. Les administrateurs
les tiennent d'office (court-circuit `admin`).

Idempotente (ON CONFLICT DO NOTHING).

Revision ID: 20261218_espaces_tresorerie
Revises: 20261213_tableau_stagiaires
Create Date: 2026-12-18
"""

from alembic import op


revision = "20261218_espaces_tresorerie"
down_revision = "20261213_tableau_stagiaires"
branch_labels = None
depends_on = None


# (code, description, codes qui donnaient déjà le geste)
PERMISSIONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("menu_espace_caisse", "Accès à l'espace Caisse", ("menu_encaissements", "menu_sorties_fonds")),
    ("treso.espace_caisse.transfert", "Transférer depuis une caisse", ("menu_sorties_fonds",)),
    ("treso.espace_caisse.gerer", "Ajouter, renommer ou retirer une caisse", ("can_edit_settings",)),
    ("menu_espace_banque", "Accès à l'espace Banque", ("menu_encaissements", "menu_sorties_fonds")),
    ("treso.espace_banque.transfert", "Transférer depuis un compte bancaire", ("menu_sorties_fonds",)),
    ("treso.espace_banque.gerer", "Ajouter, modifier ou retirer une banque ou un compte bancaire", ("can_edit_settings",)),
)


def _sql(texte: str) -> str:
    return texte.replace("'", "''")


def upgrade() -> None:
    for code, description, sources in PERMISSIONS:
        op.execute(
            f"""
            INSERT INTO permissions (code, description, created_at)
            VALUES ('{code}', '{_sql(description)}', NOW())
            ON CONFLICT (code) DO UPDATE SET description = EXCLUDED.description;
            """
        )
        liste = ", ".join(f"'{s}'" for s in sources)
        op.execute(
            f"""
            INSERT INTO role_permissions (role_id, permission_id)
            SELECT DISTINCT rp.role_id, target.id
            FROM role_permissions rp
            JOIN permissions source ON source.id = rp.permission_id AND source.code IN ({liste})
            JOIN permissions target ON target.code = '{code}'
            ON CONFLICT DO NOTHING;
            """
        )


def downgrade() -> None:
    codes = ", ".join(f"'{code}'" for code, _, _ in PERMISSIONS)
    op.execute(
        f"""
        DELETE FROM role_permissions
        WHERE permission_id IN (SELECT id FROM permissions WHERE code IN ({codes}));
        """
    )
    op.execute(f"DELETE FROM permissions WHERE code IN ({codes});")

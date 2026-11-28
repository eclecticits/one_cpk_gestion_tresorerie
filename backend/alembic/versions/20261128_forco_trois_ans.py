"""Tableau : bilan Forco sur trois années

Revision ID: 20261128_forco_trois_ans
Revises: 20261124_tableau_statuts_actifs

La synthèse des bilans Forco ne porte plus que trois années (Hv1 à Hv3) au
lieu de quatre (Hv1 à Hv4). L'année la plus récente s'appelle désormais Hv3.
Les paliers de formation enregistrés par conseil sont décalés d'une année pour
garder la même règle : Hv2 devient Hv1, Hv3 devient Hv2, Hv4 devient Hv3.
L'ancienne Hv1 (la plus ancienne des quatre) n'a plus d'équivalent : elle est
retirée du palier qui la citait.
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op


revision = "20261128_forco_trois_ans"
down_revision = "20261124_tableau_statuts_actifs"
branch_labels = None
depends_on = None


VERS_TROIS_ANS = {"Hv2": "Hv1", "Hv3": "Hv2", "Hv4": "Hv3"}
VERS_QUATRE_ANS = {nouveau: ancien for ancien, nouveau in VERS_TROIS_ANS.items()}


def _decaler(correspondance: dict[str, str]) -> None:
    connexion = op.get_bind()
    lignes = connexion.execute(sa.text("SELECT id, reglages FROM tableau_reglages_conseil")).fetchall()
    for identifiant, reglages in lignes:
        if isinstance(reglages, str):
            reglages = json.loads(reglages)
        paliers = reglages.get("formation_paliers") if isinstance(reglages, dict) else None
        if not isinstance(paliers, list):
            continue
        for palier in paliers:
            if isinstance(palier, dict) and isinstance(palier.get("colonnes"), list):
                palier["colonnes"] = [correspondance[c] for c in palier["colonnes"] if c in correspondance]
        connexion.execute(
            sa.text("UPDATE tableau_reglages_conseil SET reglages = CAST(:reglages AS JSONB) WHERE id = :id"),
            {"reglages": json.dumps(reglages, ensure_ascii=False), "id": identifiant},
        )


def upgrade() -> None:
    _decaler(VERS_TROIS_ANS)


def downgrade() -> None:
    _decaler(VERS_QUATRE_ANS)

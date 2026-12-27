"""Laisser la clôture du reliquat ramener une réquisition au montant consommé

Revision ID: 20261227_cloture_reliquat
Revises: 20261223_bilan_forco_mode

La clôture (20261219b_reunions_imputees) baisse les lignes et le total d'une
réquisition approuvée ou en décaissement. Les déclencheurs d'immuabilité
l'interdisaient : toute clôture qui rendait un montant finissait en erreur.

Le drapeau `onec.cloture_reliquat`, posé par le service pour sa seule
transaction, ouvre une porte étroite :

- réquisition à décaissement progressif, approuvée ou en décaissement, dont le
  reliquat n'est pas déjà clôturé ;
- un montant ne peut que baisser, et l'ancien est conservé dans
  `montant_avant_cloture` ;
- aucune autre colonne ne bouge, hormis la trace de la clôture et le passage
  éventuel à PAYEE.
"""

from __future__ import annotations

from importlib import util as _util
from pathlib import Path as _Path

from alembic import op


revision = "20261227_cloture_reliquat"
down_revision = "20261223_bilan_forco_mode"
branch_labels = None
depends_on = None


_COLONNES_LIGNE = ("quantite", "montant_unitaire", "montant_total", "montant_avant_cloture")
_COLONNES_REQUISITION = (
    "montant_total",
    "montant_avant_cloture",
    "reliquat_cloture_le",
    "reliquat_cloture_par",
    "status",
    "payee_par",
    "payee_le",
    "updated_at",
)


def _module(nom: str):
    chemin = _Path(__file__).resolve().parent / f"{nom}.py"
    spec = _util.spec_from_file_location(chemin.stem, chemin)
    module = _util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sans(colonnes: tuple[str, ...], ligne: str) -> str:
    return f"(to_jsonb({ligne})" + "".join(f" - '{c}'" for c in colonnes) + ")"


def _inserer_avant(fonction: str, repere: str, clause: str) -> str:
    """Ajoute la clause juste avant le refus, sans recopier la fonction en place."""
    if fonction.count(repere) != 1:
        raise RuntimeError(f"Repère introuvable ou multiple dans le déclencheur : {repere}")
    return fonction.replace(repere, clause + "\n" + repere)


def fonction_lignes() -> str:
    clause = f"""
    -- Clôture du reliquat : la ligne ne peut que baisser, l'ancien montant est gardé.
    IF TG_OP = 'UPDATE'
       AND current_setting('onec.cloture_reliquat', true) = 'on'
       AND COALESCE(req_progressif, false)
       AND req_status IN ('APPROUVEE', 'EN_DECAISSEMENT')
       AND NOT EXISTS (
            SELECT 1 FROM requisitions WHERE id = req_id AND reliquat_cloture_le IS NOT NULL
       )
       AND NEW.montant_total >= 0
       AND NEW.montant_total < OLD.montant_total
       AND OLD.montant_avant_cloture IS NULL
       AND NEW.montant_avant_cloture = OLD.montant_total
       AND {_sans(_COLONNES_LIGNE, 'NEW')} = {_sans(_COLONNES_LIGNE, 'OLD')}
    THEN
        RETURN NEW;
    END IF;
"""
    precedente = _module("20261113_canal_progressif").fonction_lignes()
    return _inserer_avant(precedente, "    IF req_status IN ", clause)


def fonction_requisitions() -> str:
    clause = f"""
    -- Clôture du reliquat : le total ne peut que baisser, l'ancien montant est gardé.
    IF TG_OP = 'UPDATE'
       AND current_setting('onec.cloture_reliquat', true) = 'on'
       AND COALESCE(OLD.decaissement_progressif, false)
       AND OLD.status IN ('APPROUVEE', 'EN_DECAISSEMENT')
       AND NEW.status IN (OLD.status, 'PAYEE')
       AND OLD.reliquat_cloture_le IS NULL
       AND NEW.reliquat_cloture_le IS NOT NULL
       AND NEW.montant_total >= 0
       AND NEW.montant_total <= OLD.montant_total
       AND NEW.montant_avant_cloture = OLD.montant_total
       AND {_sans(_COLONNES_REQUISITION, 'NEW')} = {_sans(_COLONNES_REQUISITION, 'OLD')}
    THEN
        RETURN NEW;
    END IF;
"""
    precedente = _module("20261113_canal_progressif").fonction_requisitions()
    return _inserer_avant(precedente, "    IF OLD.status IN ('APPROUVEE', 'PAYEE', 'EN_DECAISSEMENT') AND (", clause)


def upgrade() -> None:
    op.execute(fonction_lignes())
    op.execute(fonction_requisitions())


def downgrade() -> None:
    precedente = _module("20261113_canal_progressif")
    op.execute(precedente.fonction_lignes())
    op.execute(precedente.fonction_requisitions())

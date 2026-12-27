"""Journal du module Bibliothèque.

Écrit dans la transaction de l'opération : une action annulée ne laisse pas de
trace, une action enregistrée en laisse toujours une. Ni contact, ni texte
libre, ni jeton n'y sont recopiés.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from .models import BiblioJournal

CLES_SENSIBLES = {
    "commentaire",
    "derogation_motif",
    "description",
    "email",
    "identifiant_saisi",
    "jeton",
    "motif_suspension",
    "nom",
    "observations",
    "reference_recu",
    "resume",
    "telephone",
}


def nettoyer(valeur: Any) -> Any:
    if isinstance(valeur, dict):
        return {cle: nettoyer(item) for cle, item in valeur.items() if cle not in CLES_SENSIBLES}
    if isinstance(valeur, (list, tuple, set)):
        return [nettoyer(item) for item in valeur]
    if isinstance(valeur, (datetime, date, UUID, Decimal)):
        return str(valeur)
    return valeur


async def journaliser(
    db: AsyncSession,
    *,
    organisation_id: int,
    user_id: UUID | None,
    action: str,
    target_type: str | None = None,
    target_id: str | int | None = None,
    details: dict | None = None,
) -> None:
    db.add(
        BiblioJournal(
            organisation_id=organisation_id,
            user_id=user_id,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            metadata_json=nettoyer(details or {}) or None,
        )
    )
    await db.flush()

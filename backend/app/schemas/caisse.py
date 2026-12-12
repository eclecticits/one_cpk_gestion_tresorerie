from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.treasury import TreasuryCaisseItemOut

CaisseOut = TreasuryCaisseItemOut


class CaisseCreate(BaseModel):
    nom: str = Field(min_length=2, max_length=120)
    #: Compte 57x de la caisse ; vide = le compte caisse par défaut de la société.
    compte_comptable_id: int | None = None


class CaisseUpdate(BaseModel):
    nom: str | None = Field(default=None, min_length=2, max_length=120)
    compte_comptable_id: int | None = None
    #: `True` fait de cette caisse la caisse par défaut (l'ancienne cesse de l'être).
    is_default: bool | None = None


class CaisseRetrait(BaseModel):
    """Retirer une caisse vide : on la vide d'abord (transfert ou sortie)."""

    motif: str | None = Field(default=None, max_length=500)

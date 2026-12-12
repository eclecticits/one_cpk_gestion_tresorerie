from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict
from pydantic import Field

from app.schemas.base import DecimalBaseModel
from app.schemas.banque import CompteBancaireOut


class TreasuryCaisseOut(DecimalBaseModel):
    solde_usd: Decimal = Decimal("0")
    solde_cdf: Decimal = Decimal("0")
    derniere_maj: datetime | None = None


class TreasuryCaisseItemOut(DecimalBaseModel):
    """Une caisse : ses deux soldes et l'état de sa session."""

    id: int
    nom: str
    is_default: bool = False
    is_active: bool = True
    est_ouverte: bool = False
    solde_usd: Decimal = Decimal("0")
    solde_cdf: Decimal = Decimal("0")
    derniere_maj: datetime | None = None
    compte_comptable_id: int | None = None

    model_config = ConfigDict(from_attributes=True)


class TreasuryOverviewOut(BaseModel):
    # Somme de toutes les caisses : l'agrégat lu par le tableau de bord.
    caisse: TreasuryCaisseOut
    # Chaque caisse active, la caisse par défaut en tête.
    caisses: list[TreasuryCaisseItemOut] = []
    comptes: list[CompteBancaireOut]


class TreasuryConfirmClassificationRequest(BaseModel):
    label: str = Field(min_length=1, max_length=255)
    account: str = Field(min_length=1, max_length=10)
    confidence_score: float = 1.0


class TreasuryConfirmClassificationResponse(BaseModel):
    status: str

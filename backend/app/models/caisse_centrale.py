from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import uuid

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, Numeric, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class CaisseCentrale(Base):
    """Une caisse : deux soldes (USD, CDF), sa session et son compte comptable.

    Une organisation en a une par défaut, la « Caisse principale » ; d'autres
    s'ajoutent et se retirent (cf. `app.services.caisses`). Une caisse retirée
    reste en base pour l'historique, inactive.
    """

    __tablename__ = "caisse_centrale"
    __table_args__ = (
        CheckConstraint("solde_usd >= 0", name="ck_caisse_centrale_solde_usd_nonnegative"),
        CheckConstraint("solde_cdf >= 0", name="ck_caisse_centrale_solde_cdf_nonnegative"),
        CheckConstraint("NOT is_default OR is_active", name="ck_caisse_centrale_defaut_active"),
        # Une seule caisse par défaut par organisation ; deux caisses ne portent
        # pas le même nom (cf. migration 20261212_caisses_multiples).
        Index(
            "uq_caisse_centrale_defaut",
            "organisation_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
        Index("uq_caisse_centrale_nom", "organisation_id", text("lower(nom)"), unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    organisation_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("organisations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    nom: Mapped[str] = mapped_column(String(120), nullable=False, default="Caisse principale")
    # Vrai par défaut côté ORM : une caisse créée sans plus de précision est LA
    # caisse de l'organisation, comme avant les caisses multiples. Une caisse
    # ajoutée le dit explicitement (cf. `endpoints/caisses.create_caisse`).
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    retiree_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Compte 57x de la caisse. Vide : le compte caisse par défaut de la société.
    compte_comptable_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("compta_comptes.id", ondelete="SET NULL"), nullable=True
    )
    solde_usd: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=0)
    solde_cdf: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=0)
    derniere_maj: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    # État de session de caisse (Modèle B). Une caisse fermée bloque toute
    # opération jusqu'à sa réouverture.
    est_ouverte: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ouverte_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ouverte_par_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

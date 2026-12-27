"""Jours d'ouverture et échéances, en heure de Kinshasa. Fonctions pures, sauf `lire`."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import BiblioFermeture

FUSEAU = ZoneInfo("Africa/Kinshasa")
#: Garde-fou : un calendrier fermé en permanence ne doit pas faire tourner la recherche sans fin.
RECHERCHE_MAX_JOURS = 366


def maintenant() -> datetime:
    return datetime.now(timezone.utc)


def jour_local(instant: datetime) -> date:
    return instant.astimezone(FUSEAU).date()


def debut_de_journee(jour: date) -> datetime:
    return datetime.combine(jour, time.min, FUSEAU).astimezone(timezone.utc)


def fin_de_journee(jour: date) -> datetime:
    return datetime.combine(jour, time(23, 59, 59), FUSEAU).astimezone(timezone.utc)


@dataclass(frozen=True)
class Calendrier:
    #: 1 = lundi … 7 = dimanche.
    jours_ouverture: frozenset[int]
    fermetures: tuple[tuple[date, date], ...] = ()

    @classmethod
    def creer(cls, jours: Iterable[int], fermetures: Iterable[tuple[date, date]] = ()) -> Calendrier:
        return cls(frozenset(jours), tuple(fermetures))

    def ouvert(self, jour: date) -> bool:
        return jour.isoweekday() in self.jours_ouverture and not any(du <= jour <= au for du, au in self.fermetures)

    def premier_ouvert(self, jour: date) -> date:
        for decalage in range(RECHERCHE_MAX_JOURS):
            candidat = jour + timedelta(days=decalage)
            if self.ouvert(candidat):
                return candidat
        return jour

    def echeance(self, depart: datetime, duree_jours: int) -> datetime:
        """Fin de journée, `duree_jours` après le départ ; un jour fermé repousse au jour d'ouverture suivant."""
        return fin_de_journee(self.premier_ouvert(jour_local(depart) + timedelta(days=duree_jours)))

    def apres_jours_ouverts(self, depart: datetime, nombre: int) -> datetime:
        """Fin du `nombre`-ième jour d'ouverture qui suit le départ."""
        jour = jour_local(depart)
        for _ in range(nombre):
            jour = self.premier_ouvert(jour + timedelta(days=1))
        return fin_de_journee(jour)


async def lire(db: AsyncSession, organisation_id: int) -> Calendrier:
    from .reglages import lire_reglages

    reglages = await lire_reglages(db, organisation_id)
    lignes = await db.execute(
        select(BiblioFermeture.du, BiblioFermeture.au).where(BiblioFermeture.organisation_id == organisation_id)
    )
    return Calendrier.creer(reglages.jours_ouverture, [(du, au) for du, au in lignes.all()])

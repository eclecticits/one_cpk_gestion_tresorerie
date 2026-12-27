"""Tâches planifiées. Chacune parcourt les organisations dont le module est activé."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenant_context import get_current_tenant_id, set_current_tenant_id
from app.models.organisation import Organisation
from app.models.organisation_settings import OrganisationSettings

from . import conservation, rappels, reservations
from .activation import module_actif

logger = logging.getLogger("onec_cpk_api.bibliotheque")


async def _pour_chaque_organisation(nom: str, operation: Callable[[AsyncSession, int], Awaitable[Any]], session_factory) -> None:
    if session_factory is None:
        from app.db.session import SessionLocal

        session_factory = SessionLocal
    precedent = get_current_tenant_id()
    set_current_tenant_id(None)
    try:
        async with session_factory() as db:
            lignes = await db.execute(
                select(Organisation.id, OrganisationSettings.modules_config)
                .outerjoin(OrganisationSettings, OrganisationSettings.organisation_id == Organisation.id)
                .where(Organisation.is_active.is_(True))
                .order_by(Organisation.id)
            )
            actives = [i for i, modules in lignes.all() if module_actif(modules)]
        for organisation_id in actives:
            # Une organisation en échec n'arrête pas les suivantes.
            try:
                set_current_tenant_id(organisation_id)
                async with session_factory() as db:
                    resultat = await operation(db, organisation_id)
                if resultat:
                    logger.info("%s org=%s resultat=%s", nom, organisation_id, resultat)
            except Exception:
                logger.exception("%s en échec pour organisation_id=%s", nom, organisation_id)
            finally:
                set_current_tenant_id(None)
    finally:
        set_current_tenant_id(precedent)


async def run_biblio_rappels(session_factory=None) -> None:
    async def rappeler(db: AsyncSession, organisation_id: int) -> int:
        # Les avis de réservation dont l'envoi avait échoué repartent aussi.
        return await rappels.envoyer_rappels(db, organisation_id) + await rappels.prevenir_reservations(db, organisation_id)

    await _pour_chaque_organisation("biblio_rappels", rappeler, session_factory)


async def run_biblio_reservations(session_factory=None) -> None:
    async def expirer(db: AsyncSession, organisation_id: int) -> int:
        servies = await reservations.expirer(db, organisation_id)
        return await rappels.prevenir_reservations(db, organisation_id, servies)

    await _pour_chaque_organisation("biblio_reservations", expirer, session_factory)


async def run_biblio_conservation(session_factory=None) -> None:
    await _pour_chaque_organisation("biblio_conservation", conservation.anonymiser, session_factory)


async def prevenir_en_arriere_plan(organisation_id: int, reservation_ids: list[int]) -> None:
    """Après une réponse HTTP : le comptoir n'attend pas le serveur d'e-mails."""
    if not reservation_ids:
        return
    from app.db.session import SessionLocal

    precedent = get_current_tenant_id()
    set_current_tenant_id(organisation_id)
    try:
        async with SessionLocal() as db:
            await rappels.prevenir_reservations(db, organisation_id, reservation_ids)
    except Exception:
        logger.exception("biblio.avis_reservation org=%s reservations=%s", organisation_id, reservation_ids)
    finally:
        set_current_tenant_id(precedent)

"""Canal temps réel : prévenir les navigateurs d'une organisation qu'une donnée a changé.

Chaque écriture réussie publie un court avis (méthode et chemin, rien d'autre) sur un
canal Redis propre à l'organisation. Chaque worker n'ouvre qu'un abonnement Redis et
redistribue les avis aux navigateurs qui lui sont connectés (route `/evenements`).
Un navigateur prévenu oublie ce qu'il gardait de cette donnée : la modification
faite par un autre utilisateur apparaît d'office.

Sans Redis, rien n'est publié : la route le dit au navigateur, qui ne garde alors
rien en cache.
"""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

import redis.asyncio as aioredis
from redis.exceptions import RedisError

from app.core.cache import get_redis
from app.core.config import settings

logger = logging.getLogger("onec_cpk_temps_reel")

PREFIXE_CANAL = "evenements:"
#: Avis gardés en attente par navigateur ; au-delà, les plus récents sont perdus
#: et le navigateur est prié de tout relire.
TAILLE_FILE = 200
METHODES_ECRITURE = frozenset({"POST", "PUT", "PATCH", "DELETE"})
#: Chemins dont l'écriture ne change aucune donnée partagée.
CHEMINS_IGNORES = ("/auth/", "/evenements", "/ai/", "/health")

_abonnes: dict[int, set[asyncio.Queue]] = {}
_ecoute: asyncio.Task | None = None


def redis_disponible() -> bool:
    return get_redis() is not None


async def publier(organisation_id: int, methode: str, chemin: str) -> None:
    """Publie l'avis d'une écriture ; ne lève jamais (un avis perdu ne doit pas faire échouer l'écriture)."""
    client = get_redis()
    if client is None:
        return
    try:
        await client.publish(f"{PREFIXE_CANAL}{organisation_id}", json.dumps({"methode": methode, "chemin": chemin}))
    except (RedisError, OSError, asyncio.TimeoutError) as exc:
        logger.debug("Avis temps réel non publié (%s %s) : %s", methode, chemin, exc)


def chemin_a_publier(methode: str, chemin: str, statut: int) -> str | None:
    """Le chemin à annoncer (sans le préfixe /api/v1), ou None si l'écriture ne s'annonce pas."""
    if methode not in METHODES_ECRITURE or statut >= 400:
        return None
    relatif = chemin[len("/api/v1"):] if chemin.startswith("/api/v1") else chemin
    if not relatif.startswith("/") or any(relatif.startswith(p) for p in CHEMINS_IGNORES):
        return None
    return relatif


def _distribuer(organisation_id: int, donnees: str) -> None:
    for file in list(_abonnes.get(organisation_id, ())):
        try:
            file.put_nowait(donnees)
        except asyncio.QueueFull:
            # Trop d'avis en retard : on demande au navigateur de tout relire.
            while not file.empty():
                file.get_nowait()
            file.put_nowait(json.dumps({"tout": True}))


async def _ecouter() -> None:
    """Un abonnement Redis par worker, sans délai de lecture (le client partagé en a un de 5 s)."""
    while True:
        client = None
        try:
            client = aioredis.from_url(
                settings.redis_url, encoding="utf-8", decode_responses=True,
                socket_connect_timeout=5, health_check_interval=30,
            )
            pubsub = client.pubsub()
            await pubsub.psubscribe(f"{PREFIXE_CANAL}*")
            async for message in pubsub.listen():
                if message.get("type") != "pmessage":
                    continue
                try:
                    organisation_id = int(str(message["channel"])[len(PREFIXE_CANAL):])
                except ValueError:
                    continue
                _distribuer(organisation_id, str(message["data"]))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # Redis redémarré, réseau coupé : on se réabonne.
            logger.warning("Abonnement temps réel interrompu : %s", exc)
            # Des avis ont pu se perdre : chaque navigateur relira tout.
            for organisation_id in list(_abonnes):
                _distribuer(organisation_id, json.dumps({"tout": True}))
            await asyncio.sleep(2)
        finally:
            if client is not None:
                try:
                    await client.aclose()
                except Exception:
                    pass


@asynccontextmanager
async def abonnement(organisation_id: int) -> AsyncIterator[asyncio.Queue]:
    """La file des avis d'une organisation, pour un navigateur connecté."""
    global _ecoute
    if redis_disponible() and (_ecoute is None or _ecoute.done()):
        _ecoute = asyncio.create_task(_ecouter())
    file: asyncio.Queue = asyncio.Queue(maxsize=TAILLE_FILE)
    _abonnes.setdefault(organisation_id, set()).add(file)
    try:
        yield file
    finally:
        abonnes = _abonnes.get(organisation_id)
        if abonnes is not None:
            abonnes.discard(file)
            if not abonnes:
                _abonnes.pop(organisation_id, None)

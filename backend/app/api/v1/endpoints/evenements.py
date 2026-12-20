"""Flux temps réel (Server-Sent Events) : les avis d'écriture de l'organisation."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.api.deps import get_current_tenant_id
from app.core import temps_reel

router = APIRouter()

#: Un commentaire SSE à cet intervalle garde la connexion ouverte à travers nginx
#: (proxy_read_timeout 130 s) et révèle un navigateur parti.
BATTEMENT_S = 20.0


async def flux_evenements(request: Request, organisation_id: int, battement: float = BATTEMENT_S):
    # La session base de données de l'authentification est déjà rendue (FastAPI 0.115 :
    # les dépendances à yield se ferment avant l'envoi) : un navigateur connecté ne
    # retient aucune connexion du pool.
    disponible = temps_reel.redis_disponible()
    yield f"event: etat\ndata: {json.dumps({'temps_reel': disponible})}\n\n"
    if not disponible:
        return
    async with temps_reel.abonnement(organisation_id) as file:
        while True:
            if await request.is_disconnected():
                return
            try:
                donnees = await asyncio.wait_for(file.get(), timeout=battement)
            except asyncio.TimeoutError:
                yield ": battement\n\n"
                continue
            yield f"data: {donnees}\n\n"


@router.get("/evenements")
async def evenements(request: Request, organisation_id: int = Depends(get_current_tenant_id)) -> StreamingResponse:
    return StreamingResponse(
        flux_evenements(request, organisation_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            # nginx : ne pas retenir le flux en tampon.
            "X-Accel-Buffering": "no",
        },
    )

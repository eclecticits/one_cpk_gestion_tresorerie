from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
import os
import tempfile
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from app.api.router import router
from app.core import temps_reel
from app.core.cache import close_redis, init_redis
from app.core.config import settings
from app.core.limiter import limiter
from app.core.alerts import ErrorTrackingMiddleware, internal_error_handler
from app.core.metrics import setup_metrics
from app.middleware.timing import SlowRequestMiddleware
from app.utils.scheduler import (
    start_weekly_report_scheduler,
    start_monthly_report_scheduler,
    start_monthly_treasury_report_scheduler,
    start_bibliotheque_schedulers,
    start_billing_guard_scheduler,
    start_justificatifs_relance_scheduler,
    start_examen_relance_scheduler,
)
from app.core.audit_context import set_audit_user_id, set_audit_org_id
from app.core.tenant_context import set_current_tenant_id
from app.db.session import log_pool_configuration

app = FastAPI(
    title="ONEC Smart API",
    description="Plateforme intelligente de gestion intégrée de l'ONEC-RDC",
    swagger_ui_parameters={"deepLinking": False},
)
logger = logging.getLogger("onec_cpk_api")

default_origins = []
if settings.env.lower() not in {"prod", "production"}:
    default_origins = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
origins = default_origins + settings.parsed_cors_origins()
origins = list(dict.fromkeys(origins))
cors_origin_regex = (settings.cors_origin_regex or "").strip() or None

app.include_router(router)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)
app.add_middleware(SlowRequestMiddleware)
app.add_middleware(ErrorTrackingMiddleware)

# CORS en DERNIER, donc à l'extérieur : le dernier ajouté enveloppe les autres.
# Placé à l'intérieur, il laissait les 500 d'ErrorTrackingMiddleware (et les 429)
# partir sans en-têtes CORS ; en production, où l'API est sur un autre domaine,
# le navigateur les bloquait et l'interface annonçait « Connexion impossible ».
if origins or cors_origin_regex:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_origin_regex=cors_origin_regex,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        # X-Total-Count : « Page x / y » des listes paginées.
        # Content-Disposition : le nom de fichier choisi par le serveur ; sans lui,
        # le frontend (sur un autre domaine en production) retombe sur un nom générique.
        expose_headers=["X-Total-Count", "Content-Disposition"],
    )

# GZip : DÉLIBÉRÉMENT ABSENT ici, la compression est faite par nginx.
#
# Le commentaire précédent justifiait GZipMiddleware en affirmant que « notre
# location /api/ ne fait que proxy_pass sans compression nginx propre ».
# C'était inexact : frontend/nginx.conf:14-18 pose `gzip on` avec
# `gzip_proxied any`, et `gzip_types` inclut `application/json`. Le nginx placé
# devant l'API compresse donc déjà les réponses proxifiées — il s'en abstenait
# uniquement parce que Python avait posé Content-Encoding avant lui.
#
# Résultat : chaque worker gunicorn payait la compression zlib en Python, sur
# la boucle d'événements, alors que le nginx d'à côté la fait en C pour rien.
# On la lui laisse.
#
# ATTENTION : le backend exposé SANS nginx devant (uvicorn direct sur :8000 en
# développement) ne compresse plus rien. C'est sans conséquence en local ; en
# production, la compression est une responsabilité de frontend/nginx.conf et
# doit y rester.

setup_metrics(app)

UPLOAD_DIR = settings.upload_dir or os.path.join(os.path.dirname(__file__), "uploads")
UPLOAD_DIR = os.path.abspath(UPLOAD_DIR)
os.makedirs(UPLOAD_DIR, exist_ok=True)


def _verifier_ecriture_uploads() -> None:
    """Signale au démarrage un dossier de fichiers où le backend ne peut écrire.

    Le conteneur tourne sous l'utilisateur `app`. Quand le dossier monté
    n'existe pas sur l'hôte, Docker le crée root:root 755 : chaque bon et chaque
    annexe échouait alors en 500, un par un, sans que rien ne désigne la cause —
    pdf_path restait NULL et les mails partaient sans pièce jointe. On essaie
    une vraie écriture plutôt que os.access, qui ignore les ACL et les montages
    en lecture seule.
    """
    try:
        with tempfile.NamedTemporaryFile(dir=UPLOAD_DIR, prefix=".write-check-"):
            pass
    except OSError as exc:
        logger.error(
            "UPLOAD_DIR non accessible en écriture (%s) : bons, annexes et pièces "
            "jointes des mails échoueront. Donner le dossier à l'utilisateur du "
            "conteneur (uid=%s). Erreur : %s",
            UPLOAD_DIR,
            os.getuid(),
            exc,
        )
    else:
        logger.info("UPLOAD_DIR accessible en écriture : %s", UPLOAD_DIR)
if settings.serve_uploads_publicly:
    app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")

STATIC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "static"))
os.makedirs(STATIC_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.on_event("startup")
async def startup_event() -> None:
    log_pool_configuration()
    _verifier_ecriture_uploads()
    await init_redis()
    if settings.schedulers_in_worker:
        # Délégués au conteneur exports-worker. La trace est explicite : sans
        # elle, des rapports qui ne partent plus se diagnostiquent en lisant du
        # code, alors que la réponse tient en une ligne de journal au démarrage.
        logger.info(
            "Ordonnanceurs délégués au worker (SCHEDULERS_IN_WORKER=true) : "
            "le backend HTTP n'en démarre aucun."
        )
    else:
        start_weekly_report_scheduler()
        start_monthly_report_scheduler()
        start_monthly_treasury_report_scheduler()
        start_billing_guard_scheduler()
        start_justificatifs_relance_scheduler()
        start_examen_relance_scheduler()
        start_bibliotheque_schedulers()


@app.on_event("shutdown")
async def shutdown_event() -> None:
    await close_redis()


@app.get("/")
async def root() -> dict:
    return {"name": "onec-cpk-api", "version": "v1"}


@app.middleware("http")
async def audit_context_middleware(request, call_next):
    set_audit_user_id(None)
    set_audit_org_id(None)
    set_current_tenant_id(None)
    response = await call_next(request)
    # Écriture réussie : les navigateurs de l'organisation en sont prévenus (canal
    # temps réel), pour qu'une modification d'un autre utilisateur apparaisse d'office.
    chemin = temps_reel.chemin_a_publier(request.method, request.url.path, response.status_code)
    organisation_id = getattr(request.state, "tenant_id", None)
    if chemin and isinstance(organisation_id, int):
        await temps_reel.publier(organisation_id, request.method, chemin)
    return response

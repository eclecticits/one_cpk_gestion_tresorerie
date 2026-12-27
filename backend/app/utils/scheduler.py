from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.core.config import settings
from app.services.weekly_report import (
    run_monthly_treasury_report,
    run_weekly_report,
    _resolve_timezone as _weekly_tz,
)
from app.services.monthly_report import run_monthly_report, _resolve_timezone as _monthly_tz
from app.services.billing_guard import run_billing_guard
from app.services.justificatifs import run_relances_justificatifs
from app.services.examen_notifications import run_relances_examen
from app.modules.bibliotheque.services.taches import (
    run_biblio_conservation,
    run_biblio_rappels,
    run_biblio_reservations,
)

logger = logging.getLogger("onec_cpk_api.scheduler")

_scheduler: AsyncIOScheduler | None = None

# Par défaut APScheduler abandonne un déclenchement en retard de plus d'UNE
# seconde (« Run time of job was missed »). Une boucle d'événements occupée à
# 7h30 suffisait à faire sauter le rapport de la semaine. Une heure de marge ;
# `coalesce` empêche qu'un retard produise plusieurs envois.
REPORT_MISFIRE_GRACE_SECONDS = 3600


def start_weekly_report_scheduler() -> None:
    global _scheduler
    if not settings.weekly_report_enabled:
        logger.info("Weekly report scheduler disabled (WEEKLY_REPORT_ENABLED=false).")
        return

    if _scheduler and _scheduler.running:
        return

    tz = _weekly_tz()
    trigger = CronTrigger(
        day_of_week=settings.weekly_report_day_of_week,
        hour=settings.weekly_report_hour,
        minute=settings.weekly_report_minute,
        timezone=tz,
    )

    scheduler = AsyncIOScheduler(timezone=tz)
    scheduler.add_job(
        run_weekly_report,
        trigger,
        id="weekly_report_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=REPORT_MISFIRE_GRACE_SECONDS,
    )
    scheduler.start()
    _scheduler = scheduler
    job = scheduler.get_job("weekly_report_job")
    next_run = job.next_run_time.isoformat() if job and job.next_run_time else "unknown"
    logger.info(
        "Weekly report scheduler started: %s %02d:%02d (%s). Next run: %s",
        settings.weekly_report_day_of_week,
        settings.weekly_report_hour,
        settings.weekly_report_minute,
        tz.key,
        next_run,
    )


def start_monthly_treasury_report_scheduler() -> None:
    """Rapport de trésorerie mensuel de chaque organisation (mois écoulé)."""
    global _scheduler
    if not settings.monthly_treasury_report_enabled:
        logger.info("Monthly treasury report scheduler disabled (MONTHLY_TREASURY_REPORT_ENABLED=false).")
        return

    tz = _weekly_tz()
    trigger = CronTrigger(
        day=settings.monthly_treasury_report_day_of_month,
        hour=settings.monthly_treasury_report_hour,
        minute=settings.monthly_treasury_report_minute,
        timezone=tz,
    )
    if _scheduler is None:
        _scheduler = AsyncIOScheduler(timezone=tz)
    scheduler = _scheduler
    scheduler.add_job(
        run_monthly_treasury_report,
        trigger,
        id="monthly_treasury_report_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=REPORT_MISFIRE_GRACE_SECONDS,
    )
    if not scheduler.running:
        scheduler.start()

    job = scheduler.get_job("monthly_treasury_report_job")
    next_run = job.next_run_time.isoformat() if job and job.next_run_time else "unknown"
    logger.info(
        "Monthly treasury report scheduler started: day=%s %02d:%02d (%s). Next run: %s",
        settings.monthly_treasury_report_day_of_month,
        settings.monthly_treasury_report_hour,
        settings.monthly_treasury_report_minute,
        tz.key,
        next_run,
    )


def start_monthly_report_scheduler() -> None:
    global _scheduler
    if not settings.monthly_report_enabled:
        logger.info("Monthly report scheduler disabled (MONTHLY_REPORT_ENABLED=false).")
        return

    if _scheduler and _scheduler.running:
        pass

    tz = _monthly_tz()
    trigger = CronTrigger(
        day=settings.monthly_report_day_of_month,
        hour=settings.monthly_report_hour,
        minute=settings.monthly_report_minute,
        timezone=tz,
    )

    if _scheduler is None:
        scheduler = AsyncIOScheduler(timezone=tz)
        _scheduler = scheduler
    else:
        scheduler = _scheduler

    scheduler.add_job(
        run_monthly_report,
        trigger,
        id="monthly_report_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    if not scheduler.running:
        scheduler.start()

    job = scheduler.get_job("monthly_report_job")
    next_run = job.next_run_time.isoformat() if job and job.next_run_time else "unknown"
    logger.info(
        "Monthly report scheduler started: day=%s %02d:%02d (%s). Next run: %s",
        settings.monthly_report_day_of_month,
        settings.monthly_report_hour,
        settings.monthly_report_minute,
        tz.key,
        next_run,
    )


def start_billing_guard_scheduler() -> None:
    global _scheduler
    if not settings.billing_guard_enabled:
        logger.info("Billing guard scheduler disabled (BILLING_GUARD_ENABLED=false).")
        return

    tz = settings.billing_guard_timezone or "UTC"
    trigger = CronTrigger(
        hour=settings.billing_guard_hour,
        minute=settings.billing_guard_minute,
        timezone=tz,
    )

    if _scheduler is None:
        scheduler = AsyncIOScheduler(timezone=tz)
        _scheduler = scheduler
    else:
        scheduler = _scheduler

    scheduler.add_job(
        run_billing_guard,
        trigger,
        id="billing_guard_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    if not scheduler.running:
        scheduler.start()

    job = scheduler.get_job("billing_guard_job")
    next_run = job.next_run_time.isoformat() if job and job.next_run_time else "unknown"
    logger.info(
        "Billing guard scheduler started: %02d:%02d (%s). Next run: %s",
        settings.billing_guard_hour,
        settings.billing_guard_minute,
        tz,
        next_run,
    )


def start_justificatifs_relance_scheduler() -> None:
    """Relance, une fois, les justificatifs attendus depuis 7 jours.

    Toutes les heures et non une fois par jour : le délai court à partir de
    l'heure du décaissement, et une relance ne doit pas attendre le lendemain
    matin. Le verrou consultatif de `run_relances_justificatifs` départage deux
    processus ; la colonne `justificatif_relance_le` empêche toute seconde relance.
    """
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler = _scheduler
    scheduler.add_job(
        run_relances_justificatifs,
        IntervalTrigger(hours=1),
        id="justificatifs_relance_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=REPORT_MISFIRE_GRACE_SECONDS,
    )
    if not scheduler.running:
        scheduler.start()
    logger.info("Justificatifs relance scheduler started: every hour.")


def start_examen_relance_scheduler() -> None:
    """Relance, une fois, les pièces en examen depuis 24 h ouvrées.

    Toutes les heures, comme les justificatifs : le délai court à partir de
    l'heure de soumission. Le verrou consultatif de `run_relances_examen`
    départage deux processus ; `requisitions.examen_relance_le` empêche toute
    seconde relance.
    """
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler = _scheduler
    scheduler.add_job(
        run_relances_examen,
        IntervalTrigger(hours=1),
        id="examen_relance_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=REPORT_MISFIRE_GRACE_SECONDS,
    )
    if not scheduler.running:
        scheduler.start()
    logger.info("Examen relance scheduler started: every hour.")


def start_bibliotheque_schedulers() -> None:
    """Bibliothèque : réservations échues à 7 h 30, rappels à 8 h, anonymisation le 1er du mois.

    Heures de Kinshasa. Plusieurs processus peuvent les lancer en même temps :
    les réservations se départagent sur un verrou de ligne, les rappels sur la
    ligne `biblio_notifications` insérée avant l'envoi.
    """
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler = _scheduler
    fuseau = "Africa/Kinshasa"
    for identifiant, tache, declencheur in (
        ("biblio_reservations", run_biblio_reservations, CronTrigger(hour=7, minute=30, timezone=fuseau)),
        ("biblio_rappels", run_biblio_rappels, CronTrigger(hour=8, minute=0, timezone=fuseau)),
        ("biblio_conservation", run_biblio_conservation, CronTrigger(day=1, hour=3, minute=0, timezone=fuseau)),
    ):
        scheduler.add_job(
            tache,
            declencheur,
            id=identifiant,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=REPORT_MISFIRE_GRACE_SECONDS,
        )
    if not scheduler.running:
        scheduler.start()
    logger.info("Bibliothèque schedulers started: reservations 07:30, rappels 08:00, conservation monthly.")


def stop_schedulers() -> None:
    """Arrete l'ordonnanceur s'il tourne dans ce processus.

    Les trois ordonnanceurs partagent une seule instance APScheduler (`_scheduler`),
    ce qui rend l'arret unique lui aussi. Sans lui, un conteneur worker qui
    redemarre laissait un ordonnanceur et son pool de threads derriere lui.
    """
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        _scheduler.shutdown(wait=False)
    _scheduler = None


def _hote_des_ordonnanceurs() -> str:
    return "exports-worker" if settings.schedulers_in_worker else "backend"


def get_weekly_report_status() -> dict:
    tz = _weekly_tz()
    running = bool(_scheduler and _scheduler.running)
    job = _scheduler.get_job("weekly_report_job") if running else None
    next_run = job.next_run_time.isoformat() if job and job.next_run_time else None
    return {
        "enabled": settings.weekly_report_enabled,
        # `running` ne vaut que pour CE processus. Quand les ordonnanceurs sont
        # portes par le worker, l'API ne peut pas savoir s'ils tournent : elle
        # le dit (`host`), plutot que de repondre « arrete » — une reponse
        # fausse est pire qu'une reponse qui s'avoue incomplete.
        "host": _hote_des_ordonnanceurs(),
        "running": running,
        "timezone": tz.key,
        "next_run": next_run,
        "schedule": {
            "day_of_week": settings.weekly_report_day_of_week,
            "hour": settings.weekly_report_hour,
            "minute": settings.weekly_report_minute,
        },
    }


def get_monthly_treasury_report_status() -> dict:
    tz = _weekly_tz()
    running = bool(_scheduler and _scheduler.running)
    job = _scheduler.get_job("monthly_treasury_report_job") if running else None
    next_run = job.next_run_time.isoformat() if job and job.next_run_time else None
    return {
        "enabled": settings.monthly_treasury_report_enabled,
        "host": _hote_des_ordonnanceurs(),
        "running": running,
        "timezone": tz.key,
        "next_run": next_run,
        "schedule": {
            "day_of_month": settings.monthly_treasury_report_day_of_month,
            "hour": settings.monthly_treasury_report_hour,
            "minute": settings.monthly_treasury_report_minute,
        },
    }


def get_monthly_report_status() -> dict:
    tz = _monthly_tz()
    running = bool(_scheduler and _scheduler.running)
    job = _scheduler.get_job("monthly_report_job") if running else None
    next_run = job.next_run_time.isoformat() if job and job.next_run_time else None
    return {
        "enabled": settings.monthly_report_enabled,
        # `running` ne vaut que pour CE processus. Quand les ordonnanceurs sont
        # portes par le worker, l'API ne peut pas savoir s'ils tournent : elle
        # le dit (`host`), plutot que de repondre « arrete » — une reponse
        # fausse est pire qu'une reponse qui s'avoue incomplete.
        "host": _hote_des_ordonnanceurs(),
        "running": running,
        "timezone": tz.key,
        "next_run": next_run,
        "schedule": {
            "day_of_month": settings.monthly_report_day_of_month,
            "hour": settings.monthly_report_hour,
            "minute": settings.monthly_report_minute,
        },
    }

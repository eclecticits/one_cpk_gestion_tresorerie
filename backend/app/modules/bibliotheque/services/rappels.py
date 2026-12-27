"""Messages aux lecteurs : rappels d'échéance, retards, réservation disponible.

La ligne `biblio_notifications` est insérée AVANT l'envoi. Celui qui l'insère
envoie ; les autres processus passent leur tour. Un échec est noté et repris au
passage suivant.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.organisation import Organisation
from app.services.email_config import resolve_smtp_config
from app.services.mailer import send_bibliotheque_email, send_in_thread
from app.services.system_settings_service import get_system_settings

from ..models import BiblioNotification, BiblioPret, BiblioReservation
from . import calendrier, lecteurs, prets
from .reglages import lire_reglages

logger = logging.getLogger("onec_cpk_api.bibliotheque")

RESERVATION_DISPONIBLE = "RESERVATION_DISPONIBLE"
#: Un envoi resté « en cours » plus longtemps vient d'un processus arrêté : il est repris.
ENVOI_ABANDONNE = timedelta(hours=6)


def type_de_rappel(echeance: datetime, instant: datetime, avant: list[int], apres: list[int]) -> str | None:
    """Le rappel dû ce jour. Après une interruption, seul le plus récent part : pas de rafale."""
    ecart = (calendrier.jour_local(instant) - calendrier.jour_local(echeance)).days
    if ecart > 0:
        atteints = [n for n in apres if ecart >= n]
        return f"RETARD_{max(atteints)}" if atteints else None
    atteints = [n for n in avant if -ecart <= n]
    return f"AVANT_{min(atteints)}" if atteints else None


async def _reserver_envoi(db: AsyncSession, organisation_id: int, *, type: str, echeance: datetime, **objet) -> int | None:
    """Identifiant de la notification si c'est à nous de l'envoyer, sinon None."""
    instant = calendrier.maintenant()
    identifiant = await db.scalar(
        pg_insert(BiblioNotification)
        .values(organisation_id=organisation_id, type=type, echeance_visee=echeance, statut="EN_ENVOI", **objet)
        .on_conflict_do_nothing()
        .returning(BiblioNotification.id)
    )
    if identifiant is not None:
        return identifiant
    (cle, valeur), = objet.items()
    return await db.scalar(
        update(BiblioNotification)
        .where(
            BiblioNotification.organisation_id == organisation_id,
            getattr(BiblioNotification, cle) == valeur,
            BiblioNotification.type == type,
            BiblioNotification.echeance_visee == echeance,
            or_(
                BiblioNotification.statut == "ECHEC",
                (BiblioNotification.statut == "EN_ENVOI") & (BiblioNotification.updated_at < instant - ENVOI_ABANDONNE),
            ),
        )
        .values(statut="EN_ENVOI", erreur=None, updated_at=instant)
        .returning(BiblioNotification.id)
        .execution_options(synchronize_session=False)
    )


async def _conclure(db: AsyncSession, identifiants: list[int], erreur: str | None) -> None:
    instant = calendrier.maintenant()
    await db.execute(
        update(BiblioNotification)
        .where(BiblioNotification.id.in_(identifiants))
        .values(
            statut="ECHEC" if erreur else "ENVOYE", erreur=erreur, envoye_le=None if erreur else instant, updated_at=instant
        )
        .execution_options(synchronize_session=False)
    )
    await db.commit()


async def _envoyer(
    db: AsyncSession, organisation_id: int, identifiants: list[int], *, a: str | None, sujet: str, titre: str, texte: str
) -> bool:
    erreur = None
    configuration = resolve_smtp_config(await get_system_settings(db, organisation_id))
    organisation = await db.get(Organisation, organisation_id)
    if not a:
        erreur = "Aucune adresse e-mail."
    elif configuration is None:
        erreur = "Envoi d'e-mails non configuré."
    else:
        nom = organisation.nom
        # Rien ne reste verrouillé pendant l'envoi, qui peut durer.
        await db.commit()
        try:
            await send_in_thread(
                send_bibliotheque_email, smtp_host=configuration.host, smtp_port=configuration.port,
                smtp_user=configuration.user, smtp_password=configuration.password, sender=configuration.sender,
                to_email=a, subject=sujet, titre=titre, texte=texte, brand_label=nom,
            )
        except Exception as exc:
            # Le type seul : le détail peut contenir l'adresse du lecteur.
            erreur = f"Envoi refusé ({type(exc).__name__})."
            logger.warning("biblio.envoi org=%s notifications=%s erreur=%s", organisation_id, identifiants, type(exc).__name__)
    await _conclure(db, identifiants, erreur)
    return erreur is None


def _texte_rappel(nom: str, lignes: list[tuple[BiblioPret, str]], instant: datetime) -> tuple[str, str]:
    """Objet et texte. Un seul message par personne, retards d'abord."""
    retards = [p for p, type_ in lignes if type_.startswith("RETARD")]
    a_venir = [p for p, type_ in lignes if type_.startswith("AVANT")]

    def liste(prets_) -> str:
        return "\n".join(
            f"- {p.exemplaire.ouvrage.titre} ({p.exemplaire.code_inventaire}), à rendre le "
            f"{calendrier.jour_local(p.echeance):%d/%m/%Y}"
            + (f", {prets.jours_de_retard(p, instant)} jour(s) de retard" if p in retards else "")
            for p in prets_
        )

    blocs = [f"Bonjour {nom},"]
    if retards:
        blocs.append("La date de retour est dépassée pour :\n" + liste(retards))
        blocs.append("Merci de rapporter ces livres dès que possible. Tant qu'ils ne sont pas rendus, vous ne pouvez pas en emprunter d'autres.")
    if a_venir:
        blocs.append("À rendre bientôt :\n" + liste(a_venir))
    blocs.append("Si vous avez déjà rendu un de ces livres, prévenez la bibliothèque.")
    return ("Bibliothèque : livre à rendre, date dépassée" if retards else "Bibliothèque : livre à rendre bientôt"), "\n\n".join(blocs)


async def envoyer_rappels(db: AsyncSession, organisation_id: int) -> int:
    """Rappels dus aujourd'hui. Rend le nombre de messages partis."""
    reglages = await lire_reglages(db, organisation_id)
    avant, apres = reglages.rappels.get("avant") or [], reglages.rappels.get("apres") or []
    if not avant and not apres:
        return 0
    instant = calendrier.maintenant()
    en_cours = await db.scalars(
        select(BiblioPret)
        .where(
            BiblioPret.organisation_id == organisation_id,
            BiblioPret.statut == "EN_COURS",
            BiblioPret.echeance < instant + timedelta(days=max(avant, default=0) + 1),
        )
        .options(*prets.CHARGEMENTS)
        .order_by(BiblioPret.lecteur_id, BiblioPret.echeance)
    )
    par_lecteur: dict[int, list[tuple[BiblioPret, str, int]]] = defaultdict(list)
    for pret in list(en_cours):
        type_ = type_de_rappel(pret.echeance, instant, avant, apres)
        if type_ is None:
            continue
        identifiant = await _reserver_envoi(
            db, organisation_id, type=type_, echeance=pret.echeance, pret_id=pret.id
        )
        if identifiant is not None:
            par_lecteur[pret.lecteur_id].append((pret, type_, identifiant))
    # Les messages sont préparés avant le commit, qui périmerait les objets chargés.
    messages = []
    for lignes in par_lecteur.values():
        lecteur = lignes[0][0].lecteur
        sujet, texte = _texte_rappel(lecteurs.nom_de(lecteur), [(p, t) for p, t, _ in lignes], instant)
        messages.append(([i for _, _, i in lignes], lecteurs.email_de(lecteur), sujet, texte))
    await db.commit()
    partis = 0
    for identifiants, adresse, sujet, texte in messages:
        partis += await _envoyer(
            db, organisation_id, identifiants, a=adresse, sujet=sujet, titre=sujet.split(" : ")[1].capitalize(), texte=texte
        )
    return partis


async def prevenir_reservations(db: AsyncSession, organisation_id: int, reservation_ids: list[int] | None = None) -> int:
    """« Votre livre vous attend ». Sans liste : toutes les réservations servies et pas encore annoncées."""
    conditions = [BiblioReservation.organisation_id == organisation_id, BiblioReservation.statut == "DISPONIBLE"]
    if reservation_ids is not None:
        if not reservation_ids:
            return 0
        conditions.append(BiblioReservation.id.in_(reservation_ids))
    messages = []
    for r in list(
        await db.scalars(
            select(BiblioReservation).where(*conditions)
            .options(selectinload(BiblioReservation.lecteur), selectinload(BiblioReservation.ouvrage))
        )
    ):
        identifiant = await _reserver_envoi(
            db, organisation_id, type=RESERVATION_DISPONIBLE, echeance=r.expire_le, reservation_id=r.id
        )
        if identifiant is None:
            continue
        texte = (
            f"Bonjour {lecteurs.nom_de(r.lecteur)},\n\n"
            f"Le livre que vous avez réservé vous attend à la bibliothèque :\n- {r.ouvrage.titre}\n\n"
            f"Il est mis de côté jusqu'au {calendrier.jour_local(r.expire_le):%d/%m/%Y}. "
            "Passé cette date, il sera proposé au lecteur suivant."
        )
        messages.append(([identifiant], lecteurs.email_de(r.lecteur), texte))
    await db.commit()
    partis = 0
    for identifiants, adresse, texte in messages:
        partis += await _envoyer(
            db, organisation_id, identifiants, a=adresse, sujet="Bibliothèque : votre livre réservé vous attend",
            titre="Votre livre réservé vous attend", texte=texte,
        )
    return partis

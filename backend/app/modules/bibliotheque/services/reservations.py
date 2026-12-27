"""Réservations : une file par ouvrage, servie dans l'ordre d'arrivée.

`servir_file` est le seul endroit qui met un exemplaire de côté. Tout ce qui
libère un exemplaire l'appelle, dans la même transaction.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.user import User

from ..audit import journaliser
from ..erreurs import conflit, introuvable
from ..models import PRET_OUVERT, RESERVATION_ACTIVE, BiblioExemplaire, BiblioOuvrage, BiblioPret, BiblioReservation
from . import calendrier, lecteurs
from .regles import lire_regles, regle_applicable

_CHARGEMENTS = (
    selectinload(BiblioReservation.ouvrage),
    selectinload(BiblioReservation.lecteur),
    selectinload(BiblioReservation.exemplaire).selectinload(BiblioExemplaire.emplacement),
)


async def lire(db: AsyncSession, organisation_id: int, reservation_id: int) -> BiblioReservation:
    reservation = await db.scalar(
        select(BiblioReservation)
        .where(BiblioReservation.id == reservation_id, BiblioReservation.organisation_id == organisation_id)
        .options(*_CHARGEMENTS)
        .execution_options(populate_existing=True)
    )
    if reservation is None:
        raise introuvable("Réservation")
    return reservation


async def lister(
    db: AsyncSession, organisation_id: int, *, statut: str | None, actives: bool, lecteur_id: int | None,
    ouvrage_id: int | None, limit: int, offset: int,
) -> tuple[list[BiblioReservation], int]:
    conditions = [BiblioReservation.organisation_id == organisation_id]
    if statut:
        conditions.append(BiblioReservation.statut == statut)
    if actives:
        conditions.append(BiblioReservation.statut.in_(RESERVATION_ACTIVE))
    if lecteur_id is not None:
        conditions.append(BiblioReservation.lecteur_id == lecteur_id)
    if ouvrage_id is not None:
        conditions.append(BiblioReservation.ouvrage_id == ouvrage_id)
    total = await db.scalar(select(func.count(BiblioReservation.id)).where(*conditions))
    lignes = await db.scalars(
        select(BiblioReservation).where(*conditions).options(*_CHARGEMENTS)
        # À remettre d'abord, puis la file d'attente dans son ordre.
        .order_by(BiblioReservation.statut != "DISPONIBLE", BiblioReservation.statut != "EN_ATTENTE", BiblioReservation.id)
        .limit(limit).offset(offset)
    )
    return list(lignes), int(total or 0)


async def rangs(db: AsyncSession, organisation_id: int, ouvrage_ids: list[int]) -> dict[int, int]:
    """Place de chaque réservation en attente dans la file de son ouvrage."""
    if not ouvrage_ids:
        return {}
    lignes = await db.execute(
        select(BiblioReservation.id, BiblioReservation.ouvrage_id)
        .where(
            BiblioReservation.organisation_id == organisation_id,
            BiblioReservation.ouvrage_id.in_(set(ouvrage_ids)),
            BiblioReservation.statut == "EN_ATTENTE",
        )
        .order_by(BiblioReservation.id)
    )
    compte: dict[int, int] = {}
    places = {}
    for reservation_id, ouvrage_id in lignes.all():
        compte[ouvrage_id] = places[reservation_id] = compte.get(ouvrage_id, 0) + 1
    return places


async def verrouiller_ouvrages(db: AsyncSession, organisation_id: int, ouvrage_ids: set[int]) -> None:
    """Toujours avant de toucher à une réservation : même ordre partout, donc pas d'interblocage."""
    await db.execute(
        select(BiblioOuvrage.id)
        .where(BiblioOuvrage.id.in_(ouvrage_ids), BiblioOuvrage.organisation_id == organisation_id)
        .order_by(BiblioOuvrage.id)
        .with_for_update()
    )


async def servir_file(db: AsyncSession, organisation_id: int, ouvrage_id: int) -> list[int]:
    """Met de côté les exemplaires libres pour les premiers de la file. Rend les réservations servies.

    Le verrou sur l'ouvrage sérialise deux retours simultanés ; sans commit.
    """
    await verrouiller_ouvrages(db, organisation_id, {ouvrage_id})
    ouvrage = await db.scalar(
        select(BiblioOuvrage).where(BiblioOuvrage.id == ouvrage_id, BiblioOuvrage.organisation_id == organisation_id)
    )
    if ouvrage is None or ouvrage.format == "ELECTRONIQUE" or ouvrage.type_ouvrage == "REFERENCE":
        return []
    attente = list(
        await db.scalars(
            select(BiblioReservation)
            .where(
                BiblioReservation.organisation_id == organisation_id,
                BiblioReservation.ouvrage_id == ouvrage_id,
                BiblioReservation.statut == "EN_ATTENTE",
            )
            .order_by(BiblioReservation.id)
            .with_for_update()
        )
    )
    if not attente:
        return []
    pris = select(BiblioPret.exemplaire_id).where(
        BiblioPret.organisation_id == organisation_id, BiblioPret.statut.in_(PRET_OUVERT)
    )
    de_cote = select(BiblioReservation.exemplaire_id).where(
        BiblioReservation.organisation_id == organisation_id, BiblioReservation.exemplaire_id.is_not(None)
    )
    libres = list(
        await db.scalars(
            select(BiblioExemplaire.id)
            .where(
                BiblioExemplaire.organisation_id == organisation_id,
                BiblioExemplaire.ouvrage_id == ouvrage_id,
                BiblioExemplaire.statut == "EN_SERVICE",
                BiblioExemplaire.pret_autorise.is_(True),
                BiblioExemplaire.id.not_in(pris),
                BiblioExemplaire.id.not_in(de_cote),
            )
            .order_by(BiblioExemplaire.id)
        )
    )
    if not libres:
        return []
    from .reglages import lire_reglages

    reglages = await lire_reglages(db, organisation_id)
    ouverture = await calendrier.lire(db, organisation_id)
    instant = calendrier.maintenant()
    servies = []
    for reservation, exemplaire_id in zip(attente, libres):
        reservation.statut = "DISPONIBLE"
        reservation.exemplaire_id = exemplaire_id
        reservation.disponible_le = instant
        reservation.expire_le = ouverture.apres_jours_ouverts(instant, reglages.delai_reservation_jours)
        servies.append(reservation.id)
    await db.flush()
    for reservation_id in servies:
        await journaliser(
            db, organisation_id=organisation_id, user_id=None, action="reservation.servir",
            target_type="reservation", target_id=reservation_id, details={"ouvrage_id": ouvrage_id},
        )
    return servies


async def remettre_en_attente(db: AsyncSession, organisation_id: int, exemplaire_id: int) -> int | None:
    """L'exemplaire mis de côté n'est plus disponible : son lecteur garde sa place dans la file."""
    reservation_id = await db.scalar(
        select(BiblioReservation.id).where(
            BiblioReservation.organisation_id == organisation_id, BiblioReservation.exemplaire_id == exemplaire_id
        )
    )
    reservation = await _verrouiller(db, organisation_id, reservation_id) if reservation_id is not None else None
    if reservation is None or reservation.exemplaire_id != exemplaire_id:
        return None
    reservation.statut = "EN_ATTENTE"
    reservation.exemplaire_id = reservation.disponible_le = reservation.expire_le = None
    await db.flush()
    return reservation.ouvrage_id


async def honorer(db: AsyncSession, organisation_id: int, ouvrage_id: int, lecteur_id: int) -> bool:
    """Le lecteur emprunte l'ouvrage : sa réservation est close. Vrai si elle retenait un exemplaire."""
    reservation = await db.scalar(
        select(BiblioReservation)
        .where(
            BiblioReservation.organisation_id == organisation_id,
            BiblioReservation.ouvrage_id == ouvrage_id,
            BiblioReservation.lecteur_id == lecteur_id,
            BiblioReservation.statut.in_(RESERVATION_ACTIVE),
        )
        .with_for_update()
    )
    if reservation is None:
        return False
    retenait = reservation.exemplaire_id is not None
    reservation.statut = "HONOREE"
    reservation.exemplaire_id = None
    await db.flush()
    return retenait


async def attendue_par_un_autre(db: AsyncSession, organisation_id: int, ouvrage_id: int, lecteur_id: int) -> bool:
    return await db.scalar(
        select(BiblioReservation.id)
        .where(
            BiblioReservation.organisation_id == organisation_id,
            BiblioReservation.ouvrage_id == ouvrage_id,
            BiblioReservation.lecteur_id != lecteur_id,
            BiblioReservation.statut == "EN_ATTENTE",
        )
        .limit(1)
    ) is not None


async def creer(
    db: AsyncSession, organisation_id: int, user: User, *, ouvrage_id: int, lecteur_id: int | None, expert_id
) -> tuple[BiblioReservation, list[int]]:
    from .catalogue import trouver_ouvrage

    regles = await lire_regles(db, organisation_id)
    ouvrage = await trouver_ouvrage(db, organisation_id, ouvrage_id)
    if ouvrage.format == "ELECTRONIQUE" or ouvrage.type_ouvrage == "REFERENCE":
        raise conflit("NON_RESERVABLE", "Cet ouvrage se consulte sur place : il ne se réserve pas.")
    if not any(e.statut in ("EN_SERVICE", "EN_REPARATION") and e.pret_autorise for e in ouvrage.exemplaires):
        raise conflit("NON_RESERVABLE", "Aucun exemplaire de cet ouvrage ne peut être prêté.")
    lecteur = await lecteurs.resoudre(db, organisation_id, lecteur_id=lecteur_id, expert_id=expert_id)
    await verrouiller_ouvrages(db, organisation_id, {ouvrage_id})
    lecteur = await lecteurs.trouver(db, organisation_id, lecteur.id, verrouiller=True)
    if lecteur.suspendu_jusqu_au and lecteur.suspendu_jusqu_au > calendrier.maintenant():
        raise conflit("LECTEUR_SUSPENDU", "Ce lecteur est suspendu : il ne peut pas réserver.")
    deja_chez_lui = await db.scalar(
        select(BiblioPret.id)
        .join(BiblioExemplaire, BiblioExemplaire.id == BiblioPret.exemplaire_id)
        .where(
            BiblioPret.organisation_id == organisation_id, BiblioPret.lecteur_id == lecteur.id,
            BiblioPret.statut.in_(PRET_OUVERT), BiblioExemplaire.ouvrage_id == ouvrage_id,
        ).limit(1)
    )
    if deja_chez_lui is not None:
        raise conflit("DEJA_EN_PRET", "Ce lecteur a déjà cet ouvrage chez lui.")
    regle = regle_applicable(regles, lecteur.profil, ouvrage.type_ouvrage)
    actives = list(await db.scalars(
        select(BiblioOuvrage.type_ouvrage)
        .join(BiblioReservation, BiblioReservation.ouvrage_id == BiblioOuvrage.id)
        .where(
            BiblioReservation.organisation_id == organisation_id, BiblioReservation.lecteur_id == lecteur.id,
            BiblioReservation.statut.in_(RESERVATION_ACTIVE), BiblioReservation.ouvrage_id != ouvrage_id,
        )
    ))
    if sum(regle_applicable(regles, lecteur.profil, t) == regle for t in actives) >= regle.max_reservations:
        raise conflit("QUOTA_RESERVATIONS", f"Limite atteinte : {regle.max_reservations} réservation(s) à la fois.")
    reservation = BiblioReservation(organisation_id=organisation_id, ouvrage_id=ouvrage_id, lecteur_id=lecteur.id)
    db.add(reservation)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if "uq_biblio_resa_active" in str(exc.orig):
            raise conflit("DEJA_RESERVE", "Ce lecteur a déjà réservé cet ouvrage.") from exc
        raise
    reservation_id = reservation.id
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="reservation.creer",
        target_type="reservation", target_id=reservation_id, details={"ouvrage_id": ouvrage_id},
    )
    servies = await servir_file(db, organisation_id, ouvrage_id)
    await db.commit()
    return await lire(db, organisation_id, reservation_id), servies


async def _clore(db: AsyncSession, organisation_id: int, reservation: BiblioReservation, statut: str, user_id) -> list[int]:
    ouvrage_id, reservation_id = reservation.ouvrage_id, reservation.id
    reservation.statut = statut
    reservation.exemplaire_id = None
    await db.flush()
    await journaliser(
        db, organisation_id=organisation_id, user_id=user_id,
        action="reservation.annuler" if statut == "ANNULEE" else "reservation.expirer",
        target_type="reservation", target_id=reservation_id, details={"ouvrage_id": ouvrage_id},
    )
    return await servir_file(db, organisation_id, ouvrage_id)


async def _verrouiller(db: AsyncSession, organisation_id: int, reservation_id: int) -> BiblioReservation | None:
    condition = (BiblioReservation.id == reservation_id, BiblioReservation.organisation_id == organisation_id)
    ouvrage_id = await db.scalar(select(BiblioReservation.ouvrage_id).where(*condition))
    if ouvrage_id is None:
        return None
    await verrouiller_ouvrages(db, organisation_id, {ouvrage_id})
    return await db.scalar(
        select(BiblioReservation).where(*condition).with_for_update().execution_options(populate_existing=True)
    )


async def annuler(db: AsyncSession, organisation_id: int, user: User, reservation_id: int) -> tuple[BiblioReservation, list[int]]:
    reservation = await _verrouiller(db, organisation_id, reservation_id)
    if reservation is None:
        raise introuvable("Réservation")
    if reservation.statut not in RESERVATION_ACTIVE:
        raise conflit("RESERVATION_CLOSE", "Cette réservation est déjà close.")
    servies = await _clore(db, organisation_id, reservation, "ANNULEE", user.id)
    await db.commit()
    return await lire(db, organisation_id, reservation_id), servies


async def expirer(db: AsyncSession, organisation_id: int) -> list[int]:
    """Tâche du matin : les délais passés tombent, le suivant est servi. Rend les réservations servies.

    Une transaction par réservation ; deux processus simultanés se suivent sur le
    verrou, et le second trouve la réservation déjà close.
    """
    instant = calendrier.maintenant()
    echues = list(
        await db.scalars(
            select(BiblioReservation.id)
            .where(
                BiblioReservation.organisation_id == organisation_id,
                BiblioReservation.statut == "DISPONIBLE",
                BiblioReservation.expire_le < instant,
            )
            .order_by(BiblioReservation.id)
        )
    )
    servies: list[int] = []
    for reservation_id in echues:
        reservation = await _verrouiller(db, organisation_id, reservation_id)
        if reservation is not None and reservation.statut == "DISPONIBLE" and reservation.expire_le < instant:
            servies += await _clore(db, organisation_id, reservation, "EXPIREE", None)
        await db.commit()
    return servies

"""Visites de la salle et consultations sur place."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.user import User

from ..audit import journaliser
from ..erreurs import introuvable, invalide
from ..models import BiblioConsultation, BiblioVisite
from . import calendrier, lecteurs
from .catalogue import resoudre_code, trouver_exemplaire

TRANCHE = timedelta(hours=2)


def _identifiant_normalise(valeur: str) -> str:
    return " ".join(valeur.split()).lower()[:200]


async def lire(db: AsyncSession, organisation_id: int, visite_id: int) -> BiblioVisite:
    visite = await db.scalar(
        select(BiblioVisite)
        .where(BiblioVisite.id == visite_id, BiblioVisite.organisation_id == organisation_id)
        .options(selectinload(BiblioVisite.lecteur))
        .execution_options(populate_existing=True)
    )
    if visite is None:
        raise introuvable("Visite")
    return visite


async def enregistrer(
    db: AsyncSession, organisation_id: int, *, motif: str, source: str, user: User | None = None,
    identifiant: str | None = None, lecteur_id: int | None = None, expert_id: uuid.UUID | None = None,
    visite_le: datetime | None = None,
) -> tuple[int, bool]:
    """Rend la visite et « nouvelle ». Une même personne ne compte qu'une fois par tranche de 2 heures."""
    instant = calendrier.maintenant()
    visite_le = visite_le or instant
    if visite_le > instant + timedelta(minutes=5):
        raise invalide("DATE_FUTURE", "Une visite ne peut pas être dans le futur.")
    if lecteur_id is not None or expert_id is not None:
        lecteur = await lecteurs.resoudre(db, organisation_id, lecteur_id=lecteur_id, expert_id=expert_id)
    elif identifiant and identifiant.strip():
        lecteur = await lecteurs.reconnaitre(db, organisation_id, identifiant)
    else:
        raise invalide("IDENTIFIANT_MANQUANT", "Indiquez un numéro d'ordre ou un e-mail.")
    saisi = None if lecteur else _identifiant_normalise(identifiant or "")
    qui = f"{organisation_id}:{lecteur.id if lecteur else saisi}"
    # Deux envois simultanés du même visiteur se suivent : le second voit le premier.
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:cle))"), {"cle": f"biblio_visite:{qui}"})
    deja = await db.scalar(
        select(BiblioVisite.id)
        .where(
            BiblioVisite.organisation_id == organisation_id,
            BiblioVisite.lecteur_id == lecteur.id if lecteur else BiblioVisite.identifiant_saisi == saisi,
            BiblioVisite.visite_le > visite_le - TRANCHE,
            BiblioVisite.visite_le < visite_le + TRANCHE,
        )
        .limit(1)
    )
    if deja is not None:
        await db.commit()
        return deja, False
    visite = BiblioVisite(
        organisation_id=organisation_id, lecteur_id=lecteur.id if lecteur else None, identifiant_saisi=saisi, motif=motif,
        source=source, visite_le=visite_le, a_verifier=lecteur is None,
    )
    db.add(visite)
    await db.flush()
    visite_id = visite.id
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id if user else None, action="visite.creer",
        target_type="visite", target_id=visite_id, details={"motif": motif, "source": source},
    )
    await db.commit()
    return visite_id, True


async def lister(
    db: AsyncSession, organisation_id: int, *, du: date, au: date, a_verifier: bool = False,
    lecteur_id: int | None = None, limit: int | None = 50, offset: int = 0,
) -> tuple[list[BiblioVisite], int]:
    conditions = [
        BiblioVisite.organisation_id == organisation_id,
        BiblioVisite.visite_le >= calendrier.debut_de_journee(du),
        BiblioVisite.visite_le <= calendrier.fin_de_journee(au),
    ]
    if a_verifier:
        conditions.append(BiblioVisite.a_verifier.is_(True))
    if lecteur_id is not None:
        conditions.append(BiblioVisite.lecteur_id == lecteur_id)
    total = await db.scalar(select(func.count(BiblioVisite.id)).where(*conditions))
    requete = (
        select(BiblioVisite).where(*conditions).options(selectinload(BiblioVisite.lecteur))
        .order_by(BiblioVisite.visite_le.desc(), BiblioVisite.id.desc()).offset(offset)
    )
    if limit is not None:
        requete = requete.limit(limit)
    return list(await db.scalars(requete)), int(total or 0)


async def modifier(db: AsyncSession, organisation_id: int, user: User, visite_id: int, changements: dict) -> BiblioVisite:
    visite = await lire(db, organisation_id, visite_id)
    lecteur_id, expert_id = changements.pop("lecteur_id", None), changements.pop("expert_id", None)
    champs = sorted(changements)
    if lecteur_id is not None or expert_id is not None:
        lecteur = await lecteurs.resoudre(db, organisation_id, lecteur_id=lecteur_id, expert_id=expert_id)
        visite.lecteur_id = lecteur.id
        visite.identifiant_saisi = None
        visite.a_verifier = False
        champs.append("lecteur_id")
    for cle, valeur in changements.items():
        setattr(visite, cle, valeur)
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="visite.modifier", target_type="visite",
        target_id=visite_id, details={"champs": champs},
    )
    await db.commit()
    return await lire(db, organisation_id, visite_id)


async def consulter(
    db: AsyncSession, organisation_id: int, user: User, code: str, lecteur_id: int | None = None
) -> int:
    """Un livre lu dans la salle. Rend l'exemplaire."""
    trouve = await resoudre_code(db, organisation_id, code)
    exemplaire = await trouver_exemplaire(db, organisation_id, trouve.id, verrouiller=True)
    if lecteur_id is not None:
        await lecteurs.trouver(db, organisation_id, lecteur_id)
    instant = calendrier.maintenant()
    exemplaire.vu_le = instant
    db.add(
        BiblioConsultation(
            organisation_id=organisation_id, exemplaire_id=exemplaire.id, lecteur_id=lecteur_id, consulte_le=instant
        )
    )
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="exemplaire.consulter", target_type="exemplaire",
        target_id=exemplaire.id, details={"code": exemplaire.code_inventaire},
    )
    identifiant = exemplaire.id
    await db.commit()
    return identifiant

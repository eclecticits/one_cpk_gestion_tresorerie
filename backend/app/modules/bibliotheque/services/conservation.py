"""Durée de conservation : passé le délai, l'historique ne désigne plus personne.

Les prêts et les visites restent, rattachés à une fiche anonyme de même profil :
les totaux ne changent pas. Prêts ouverts, litiges et pertes non réglées sont
épargnés.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import journaliser
from ..models import (
    PROFILS, RESERVATION_ACTIVE, BiblioConsultation, BiblioDossierPerte, BiblioLecteur, BiblioPret, BiblioReservation,
    BiblioVisite,
)
from . import calendrier
from .lecteurs import NOM_ANONYME
from .reglages import lire_reglages

MOTIF_EFFACE = "(effacé)"


def limite(instant: datetime, mois: int) -> datetime:
    """Le même jour, `mois` mois plus tôt (ou le dernier jour de ce mois-là)."""
    total = instant.year * 12 + instant.month - 1 - mois
    annee, rang = divmod(total, 12)
    for jour in range(instant.day, 0, -1):
        try:
            return instant.replace(year=annee, month=rang + 1, day=jour)
        except ValueError:
            continue
    raise AssertionError("mois sans jour")


async def _fiches_anonymes(db: AsyncSession, organisation_id: int, instant: datetime) -> dict[str, int]:
    connues = {}
    for identifiant, profil in (
        await db.execute(
            select(BiblioLecteur.id, BiblioLecteur.profil)
            .where(BiblioLecteur.organisation_id == organisation_id, BiblioLecteur.anonymise_le.is_not(None))
            .order_by(BiblioLecteur.id)
        )
    ).all():
        connues.setdefault(profil, identifiant)
    for profil in PROFILS:
        if profil not in connues:
            fiche = BiblioLecteur(organisation_id=organisation_id, profil=profil, nom=NOM_ANONYME, anonymise_le=instant)
            db.add(fiche)
            await db.flush()
            connues[profil] = fiche.id
    return connues


async def anonymiser(db: AsyncSession, organisation_id: int) -> dict[str, int]:
    """Une transaction par organisation. La relancer ne change rien de plus."""
    reglages = await lire_reglages(db, organisation_id)
    instant = calendrier.maintenant()
    avant = limite(instant, reglages.conservation_mois)
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"biblio_conservation:{organisation_id}"))))
    anonymes = await _fiches_anonymes(db, organisation_id, instant)
    compte = {"prets": 0, "visites": 0, "reservations": 0, "consultations": 0, "fiches": 0}

    perte_reglee = exists().where(
        BiblioDossierPerte.pret_id == BiblioPret.id, BiblioDossierPerte.clos_le.is_not(None), BiblioDossierPerte.clos_le < avant
    )
    anciens = {
        "prets": (BiblioPret, or_(
            and_(BiblioPret.statut == "RENDU", BiblioPret.rendu_le < avant), and_(BiblioPret.statut == "PERDU", perte_reglee),
        )),
        "visites": (BiblioVisite, BiblioVisite.visite_le < avant),
        "reservations": (BiblioReservation, and_(
            BiblioReservation.statut.not_in(RESERVATION_ACTIVE), BiblioReservation.updated_at < avant,
        )),
        "consultations": (BiblioConsultation, BiblioConsultation.consulte_le < avant),
    }
    for nom, (modele, condition) in anciens.items():
        for profil, anonyme in anonymes.items():
            du_profil = select(BiblioLecteur.id).where(
                BiblioLecteur.organisation_id == organisation_id, BiblioLecteur.profil == profil,
                BiblioLecteur.anonymise_le.is_(None),
            )
            valeurs: dict = {"lecteur_id": anonyme}
            if modele is BiblioPret:
                valeurs |= {
                    "observations": None,
                    # Le fait qu'il y a eu dérogation reste, pas ce qui a été écrit.
                    "derogation_motif": func.replace(
                        BiblioPret.derogation_motif, BiblioPret.derogation_motif, MOTIF_EFFACE
                    ),
                }
            resultat = await db.execute(
                update(modele)
                .where(modele.organisation_id == organisation_id, condition, modele.lecteur_id.in_(du_profil))
                .values(**valeurs)
                .execution_options(synchronize_session=False)
            )
            compte[nom] += resultat.rowcount
    await db.execute(
        update(BiblioVisite)
        .where(
            BiblioVisite.organisation_id == organisation_id, BiblioVisite.visite_le < avant,
            BiblioVisite.identifiant_saisi.is_not(None),
        )
        .values(identifiant_saisi=None, a_verifier=False)
        .execution_options(synchronize_session=False)
    )
    # Une fiche que plus rien ne cite ne sert plus : ses coordonnées partent avec elle.
    sans_trace = [
        ~exists().where(modele.lecteur_id == BiblioLecteur.id)
        for modele in (BiblioPret, BiblioVisite, BiblioReservation, BiblioConsultation)
    ]
    resultat = await db.execute(
        delete(BiblioLecteur)
        .where(
            BiblioLecteur.organisation_id == organisation_id, BiblioLecteur.anonymise_le.is_(None),
            BiblioLecteur.updated_at < avant,
            or_(BiblioLecteur.suspendu_jusqu_au.is_(None), BiblioLecteur.suspendu_jusqu_au < instant),
            *sans_trace,
        )
        .execution_options(synchronize_session=False)
    )
    compte["fiches"] = resultat.rowcount
    if any(compte.values()):
        await journaliser(
            db, organisation_id=organisation_id, user_id=None, action="conservation.anonymiser", details=compte
        )
    await db.commit()
    return compte

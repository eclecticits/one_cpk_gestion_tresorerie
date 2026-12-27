"""Réglages, domaines et emplacements d'une bibliothèque."""

from __future__ import annotations

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User

from ..audit import journaliser
from ..erreurs import conflit, introuvable
from ..models import BiblioDomaine, BiblioEmplacement, BiblioExemplaire, BiblioReglages

DOMAINES_DEFAUT: tuple[tuple[str, str, str], ...] = (
    ("CPT", "Comptabilité générale et normes (SYSCOHADA, IFRS)", "657"),
    ("ANA", "Comptabilité analytique et contrôle de gestion", "657.4 ; 658.15"),
    ("AUD", "Audit et commissariat aux comptes", "657.45"),
    ("FIS", "Fiscalité et finances publiques", "336"),
    ("DRT", "Droit des affaires, OHADA, textes de l'Ordre", "340 et suivants"),
    ("GES", "Gestion, finance et management", "658"),
    ("REV", "Revues, mémoires, actes de congrès", "Selon le sujet"),
)


async def initialiser(db: AsyncSession, organisation_id: int) -> None:
    """Réglages et domaines par défaut, au premier usage. Sans effet ensuite.

    Les domaines ne sont semés que par celui qui crée les réglages : un domaine
    renommé plus tard ne réapparaît pas.
    """
    deja = await db.scalar(select(BiblioReglages.id).where(BiblioReglages.organisation_id == organisation_id))
    if deja is not None:
        return
    cree = await db.scalar(
        pg_insert(BiblioReglages)
        .values(organisation_id=organisation_id)
        .on_conflict_do_nothing(index_elements=["organisation_id"])
        .returning(BiblioReglages.id)
    )
    if cree is not None:
        await db.execute(
            pg_insert(BiblioDomaine)
            .values(
                [
                    {"organisation_id": organisation_id, "code": c, "libelle": l, "dewey": d, "ordre": rang, "actif": True}
                    for rang, (c, l, d) in enumerate(DOMAINES_DEFAUT, start=1)
                ]
            )
            .on_conflict_do_nothing(index_elements=["organisation_id", "code"])
        )
    await db.commit()


async def lire_reglages(db: AsyncSession, organisation_id: int) -> BiblioReglages:
    await initialiser(db, organisation_id)
    return (
        await db.execute(select(BiblioReglages).where(BiblioReglages.organisation_id == organisation_id))
    ).scalar_one()


async def reserver_numeros(db: AsyncSession, organisation_id: int, nombre: int) -> int:
    """Premier numéro d'une plage réservée. L'UPDATE verrouille la ligne : deux créations se suivent."""
    suivant = await db.scalar(
        update(BiblioReglages)
        .where(BiblioReglages.organisation_id == organisation_id)
        .values(prochain_numero=BiblioReglages.prochain_numero + nombre)
        .returning(BiblioReglages.prochain_numero)
        .execution_options(synchronize_session=False)
    )
    return suivant - nombre


async def modifier_reglages(db: AsyncSession, organisation_id: int, user: User, changements: dict) -> BiblioReglages:
    reglages = await lire_reglages(db, organisation_id)
    for cle, valeur in changements.items():
        setattr(reglages, cle, valeur)
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="reglages.modifier",
        target_type="reglages", target_id=reglages.id, details=changements,
    )
    await db.commit()
    await db.refresh(reglages)
    return reglages


async def lister_domaines(db: AsyncSession, organisation_id: int) -> list[BiblioDomaine]:
    await initialiser(db, organisation_id)
    return list(
        await db.scalars(
            select(BiblioDomaine)
            .where(BiblioDomaine.organisation_id == organisation_id)
            .order_by(BiblioDomaine.ordre, BiblioDomaine.code)
        )
    )


async def lister_emplacements(db: AsyncSession, organisation_id: int) -> list[tuple[BiblioEmplacement, int]]:
    """Emplacements et nombre d'exemplaires qui y sont rattachés."""
    lignes = await db.execute(
        select(BiblioEmplacement, func.count(BiblioExemplaire.id))
        .outerjoin(BiblioExemplaire, BiblioExemplaire.emplacement_id == BiblioEmplacement.id)
        .where(BiblioEmplacement.organisation_id == organisation_id)
        .group_by(BiblioEmplacement.id)
        .order_by(BiblioEmplacement.armoire, BiblioEmplacement.etagere, BiblioEmplacement.position)
    )
    return [(emplacement, nombre) for emplacement, nombre in lignes.all()]


async def _trouver(db: AsyncSession, modele, organisation_id: int, identifiant: int, quoi: str):
    objet = await db.scalar(
        select(modele).where(modele.id == identifiant, modele.organisation_id == organisation_id)
    )
    if objet is None:
        raise introuvable(quoi)
    return objet


async def trouver_domaine(db: AsyncSession, organisation_id: int, identifiant: int) -> BiblioDomaine:
    return await _trouver(db, BiblioDomaine, organisation_id, identifiant, "Domaine")


async def trouver_emplacement(db: AsyncSession, organisation_id: int, identifiant: int) -> BiblioEmplacement:
    return await _trouver(db, BiblioEmplacement, organisation_id, identifiant, "Emplacement")


async def enregistrer(db: AsyncSession, organisation_id: int, user: User, objet, valeurs: dict, *, genre: str, doublon: str):
    """Crée ou modifie un domaine ou un emplacement."""
    nouveau = objet.id is None
    for cle, valeur in valeurs.items():
        setattr(objet, cle, valeur)
    db.add(objet)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise conflit(f"{genre.upper()}_EXISTANT", doublon) from exc
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id,
        action=f"{genre}.{'creer' if nouveau else 'modifier'}", target_type=genre, target_id=objet.id, details=valeurs,
    )
    await db.commit()
    await db.refresh(objet)
    return objet


async def supprimer_emplacement(db: AsyncSession, organisation_id: int, user: User, identifiant: int) -> None:
    emplacement = await trouver_emplacement(db, organisation_id, identifiant)
    utilise = await db.scalar(
        select(func.count(BiblioExemplaire.id)).where(
            BiblioExemplaire.organisation_id == organisation_id, BiblioExemplaire.emplacement_id == identifiant
        )
    )
    if utilise:
        raise conflit("EMPLACEMENT_UTILISE", f"{utilise} exemplaire(s) sont rangés ici : déplacez-les d'abord.")
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="emplacement.supprimer",
        target_type="emplacement", target_id=identifiant, details={"libelle": emplacement.libelle},
    )
    await db.delete(emplacement)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise conflit("EMPLACEMENT_UTILISE", "Un exemplaire vient d'être rangé ici : déplacez-le d'abord.") from exc

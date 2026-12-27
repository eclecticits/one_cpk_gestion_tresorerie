"""Lecteurs : membres lus dans le référentiel commun, impétrants tenus ici.

Une fiche expert n'est jamais modifiée depuis ce module.
"""

from __future__ import annotations

import re
import uuid
from datetime import date

from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from app.models.expert_comptable import ExpertComptable
from app.models.user import User
from app.services.recherche_nom import compact_sql, sans_accents_sql

from ..audit import journaliser
from ..erreurs import conflit, introuvable, invalide
from ..models import (
    PRET_OUVERT, RESERVATION_ACTIVE, BiblioConsultation, BiblioLecteur, BiblioPret, BiblioReservation, BiblioVisite,
)
from . import calendrier, codes

NOM_ANONYME = "Lecteur anonyme"


# --- Identité -----------------------------------------------------------------


def profil_expert(expert: ExpertComptable) -> str:
    return "STAGIAIRE" if (expert.statut_professionnel or "").strip().lower() == "stagiaire" else "EXPERT"


def nom_de(lecteur: BiblioLecteur) -> str:
    return lecteur.expert.nom_denomination if lecteur.expert else (lecteur.nom or NOM_ANONYME)


def email_de(lecteur: BiblioLecteur) -> str | None:
    return ((lecteur.expert.email if lecteur.expert else None) or lecteur.email or "").strip() or None


def telephone_de(lecteur: BiblioLecteur) -> str | None:
    return ((lecteur.expert.telephone if lecteur.expert else None) or lecteur.telephone or "").strip() or None


def _emprunteurs_possibles():
    """Les personnes physiques actives du référentiel : une société n'emprunte pas."""
    return and_(ExpertComptable.active.is_(True), func.upper(func.coalesce(ExpertComptable.type_ec, "EC")) != "SEC")


# --- Lecture ------------------------------------------------------------------


async def trouver(
    db: AsyncSession, organisation_id: int, lecteur_id: int, *, verrouiller: bool = False
) -> BiblioLecteur:
    requete = select(BiblioLecteur).where(
        BiblioLecteur.id == lecteur_id, BiblioLecteur.organisation_id == organisation_id
    ).execution_options(populate_existing=True)
    if verrouiller:
        requete = requete.with_for_update(of=BiblioLecteur)
    lecteur = await db.scalar(requete)
    if lecteur is None:
        raise introuvable("Lecteur")
    return lecteur


async def _expert(db: AsyncSession, expert_id: uuid.UUID) -> ExpertComptable:
    expert = await db.scalar(select(ExpertComptable).where(ExpertComptable.id == expert_id))
    if expert is None:
        raise introuvable("Membre")
    if (expert.type_ec or "").upper() == "SEC":
        raise invalide("SOCIETE_NON_EMPRUNTEUR", "Une société n'emprunte pas : choisissez la personne qui prend le livre.")
    return expert


async def fiche_membre(db: AsyncSession, organisation_id: int, expert_id: uuid.UUID, *, creer: bool = True) -> BiblioLecteur:
    """La fiche d'un membre, créée au premier usage. Sans `creer`, une fiche provisoire hors base."""
    expert = await _expert(db, expert_id)
    profil = profil_expert(expert)
    requete = select(BiblioLecteur).where(
        BiblioLecteur.organisation_id == organisation_id, BiblioLecteur.expert_id == expert_id
    )
    lecteur = await db.scalar(requete)
    if lecteur is None and not creer:
        provisoire = BiblioLecteur(organisation_id=organisation_id, profil=profil, expert_id=expert_id)
        set_committed_value(provisoire, "expert", expert)
        return provisoire
    if lecteur is None:
        await db.execute(
            pg_insert(BiblioLecteur)
            .values(organisation_id=organisation_id, expert_id=expert_id, profil=profil)
            .on_conflict_do_nothing()
        )
        lecteur = (await db.execute(requete)).scalar_one()
    elif lecteur.profil != profil:
        # Un stagiaire inscrit au Tableau change de règle dès son passage suivant.
        lecteur.profil = profil
        await db.flush()
    return lecteur


async def resoudre(
    db: AsyncSession, organisation_id: int, *, lecteur_id: int | None, expert_id: uuid.UUID | None, creer: bool = True
) -> BiblioLecteur:
    if lecteur_id is not None:
        lecteur = await trouver(db, organisation_id, lecteur_id)
        if lecteur.anonymise_le is not None:
            raise introuvable("Lecteur")
        if lecteur.expert_id is None:
            return lecteur
        expert_id = lecteur.expert_id
    if expert_id is None:
        raise invalide("LECTEUR_MANQUANT", "Choisissez un lecteur.")
    return await fiche_membre(db, organisation_id, expert_id, creer=creer)


async def reconnaitre(db: AsyncSession, organisation_id: int, identifiant: str) -> BiblioLecteur | None:
    """La personne désignée par un numéro d'ordre ou un e-mail saisi en entier, sinon None."""
    saisi = identifiant.strip()
    if "@" in saisi:
        impetrant = await db.scalar(
            select(BiblioLecteur).where(
                BiblioLecteur.organisation_id == organisation_id,
                BiblioLecteur.expert_id.is_(None),
                func.lower(BiblioLecteur.email) == saisi.lower(),
            )
        )
        if impetrant is not None:
            return impetrant
        condition = func.lower(func.trim(ExpertComptable.email)) == saisi.lower()
    else:
        compact = "".join(codes.mots(saisi))
        if len(compact) < 4:
            return None
        condition = compact_sql(ExpertComptable.numero_ordre) == compact
    trouves = list(await db.scalars(select(ExpertComptable.id).where(condition, _emprunteurs_possibles()).limit(2)))
    # Un e-mail partagé par deux membres ne désigne personne.
    return await fiche_membre(db, organisation_id, trouves[0]) if len(trouves) == 1 else None


def _telephone(colonne, q: str) -> list:
    """« 0812 345 678 » et « +243812345678 » désignent la même ligne : les neuf derniers chiffres comptent."""
    chiffres = re.sub(r"\D", "", q)
    if len(chiffres) < 6 or re.search(r"[^\d\s()+./-]", q):
        return []
    fin = chiffres[-9:] if len(chiffres) >= 9 else chiffres.lstrip("0")
    return [func.regexp_replace(func.coalesce(colonne, ""), r"\D", "", "g").like(f"%{fin}%")] if fin else []


def _conditions_membre(mots: list[str]) -> list:
    return [
        or_(
            compact_sql(ExpertComptable.nom_denomination).like(f"%{mot}%"),
            compact_sql(ExpertComptable.numero_ordre).like(f"%{mot}%"),
            func.lower(ExpertComptable.email).like(f"%{mot}%"),
        )
        for mot in mots
    ]


def _conditions_impetrant(mots: list[str]) -> list:
    return [
        or_(compact_sql(BiblioLecteur.nom).like(f"%{mot}%"), func.lower(BiblioLecteur.email).like(f"%{mot}%"))
        for mot in mots
    ]


def _rang(numero, nom, mots: list[str]):
    """Le plus proche d'abord, comme à l'encaissement : numéro exact, numéro qui commence, nom qui commence."""
    return case(
        (numero == "".join(mots), 0),
        (numero.like(f"{mots[0]}%"), 1),
        (nom.like(f"{mots[0]}%"), 2),
        (nom.like(f"% {mots[0]}%"), 3),
        else_=4,
    )


async def chercher(db: AsyncSession, organisation_id: int, q: str, limite: int = 10) -> list[BiblioLecteur | ExpertComptable]:
    """Au comptoir : les lecteurs connus et les membres qui n'ont encore rien emprunté."""
    mots = codes.mots(q)
    if not mots:
        return []
    numero = compact_sql(ExpertComptable.numero_ordre)
    nom = sans_accents_sql(ExpertComptable.nom_denomination)
    experts = list(
        await db.scalars(
            select(ExpertComptable)
            .where(_emprunteurs_possibles(), or_(and_(*_conditions_membre(mots)), *_telephone(ExpertComptable.telephone, q)))
            .order_by(_rang(numero, nom, mots), ExpertComptable.nom_denomination)
            .limit(limite)
        )
    )
    impetrants = list(
        await db.scalars(
            select(BiblioLecteur)
            .where(
                BiblioLecteur.organisation_id == organisation_id,
                BiblioLecteur.expert_id.is_(None),
                BiblioLecteur.anonymise_le.is_(None),
                or_(and_(*_conditions_impetrant(mots)), *_telephone(BiblioLecteur.telephone, q)),
            )
            .order_by(case((sans_accents_sql(BiblioLecteur.nom).like(f"{mots[0]}%"), 0), else_=1), BiblioLecteur.nom)
            .limit(limite)
        )
    )
    fiches = {
        f.expert_id: f
        for f in await db.scalars(
            select(BiblioLecteur).where(
                BiblioLecteur.organisation_id == organisation_id, BiblioLecteur.expert_id.in_([e.id for e in experts])
            )
        )
    } if experts else {}
    return [*impetrants, *(fiches.get(e.id, e) for e in experts)][:limite]


async def lister(
    db: AsyncSession, organisation_id: int, *, q: str | None, profil: str | None, suspendus: bool, limit: int, offset: int
) -> tuple[list[BiblioLecteur], int]:
    conditions = [BiblioLecteur.organisation_id == organisation_id, BiblioLecteur.anonymise_le.is_(None)]
    mots = codes.mots(q)
    if mots:
        conditions.append(
            or_(
                and_(BiblioLecteur.expert_id.is_(None), *_conditions_impetrant(mots)),
                *_telephone(BiblioLecteur.telephone, q),
                BiblioLecteur.expert_id.in_(select(ExpertComptable.id).where(
                    or_(and_(*_conditions_membre(mots)), *_telephone(ExpertComptable.telephone, q))
                )),
            )
        )
    if profil:
        conditions.append(BiblioLecteur.profil == profil)
    if suspendus:
        conditions.append(BiblioLecteur.suspendu_jusqu_au > calendrier.maintenant())
    total = await db.scalar(select(func.count(BiblioLecteur.id)).where(*conditions))
    nom = (
        select(ExpertComptable.nom_denomination)
        .where(ExpertComptable.id == BiblioLecteur.expert_id)
        .correlate(BiblioLecteur)
        .scalar_subquery()
    )
    lignes = await db.scalars(
        select(BiblioLecteur)
        .where(*conditions)
        .order_by(func.lower(func.coalesce(nom, BiblioLecteur.nom)), BiblioLecteur.id)
        .limit(limit)
        .offset(offset)
    )
    return list(lignes), int(total or 0)


async def compteurs(db: AsyncSession, organisation_id: int, lecteur_ids: list[int]) -> dict[int, tuple[int, int]]:
    """Prêts ouverts et retards de chaque lecteur."""
    if not lecteur_ids:
        return {}
    en_retard = and_(BiblioPret.statut == "EN_COURS", BiblioPret.echeance < calendrier.maintenant())
    lignes = await db.execute(
        select(BiblioPret.lecteur_id, func.count(BiblioPret.id), func.count(BiblioPret.id).filter(en_retard))
        .where(
            BiblioPret.organisation_id == organisation_id,
            BiblioPret.lecteur_id.in_(lecteur_ids),
            BiblioPret.statut.in_(PRET_OUVERT),
        )
        .group_by(BiblioPret.lecteur_id)
    )
    return {lecteur: (ouverts, retards) for lecteur, ouverts, retards in lignes.all()}


# --- Écriture -----------------------------------------------------------------


def _email_deja_pris(exc: IntegrityError) -> bool:
    return "uq_biblio_lecteur_email" in str(exc.orig)


async def _enregistrer(db: AsyncSession, organisation_id: int, user: User, lecteur: BiblioLecteur, action: str, details: dict):
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if _email_deja_pris(exc):
            raise conflit("EMAIL_EXISTANT", "Un lecteur porte déjà cet e-mail : retrouvez sa fiche.") from exc
        raise
    lecteur_id = lecteur.id
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action=action, target_type="lecteur",
        target_id=lecteur_id, details=details,
    )
    await db.commit()
    return await trouver(db, organisation_id, lecteur_id)


async def creer(db: AsyncSession, organisation_id: int, user: User, valeurs: dict) -> BiblioLecteur:
    expert_id = valeurs.pop("expert_id", None)
    if expert_id is not None:
        lecteur = await fiche_membre(db, organisation_id, expert_id)
        return await _enregistrer(db, organisation_id, user, lecteur, "lecteur.creer", {"profil": lecteur.profil})
    lecteur = BiblioLecteur(organisation_id=organisation_id, profil="IMPETRANT", **valeurs)
    db.add(lecteur)
    return await _enregistrer(db, organisation_id, user, lecteur, "lecteur.creer", {"profil": "IMPETRANT"})


async def modifier(db: AsyncSession, organisation_id: int, user: User, lecteur_id: int, changements: dict) -> BiblioLecteur:
    lecteur = await trouver(db, organisation_id, lecteur_id, verrouiller=True)
    if lecteur.anonymise_le is not None:
        raise conflit("LECTEUR_ANONYME", "Cette fiche est anonyme : elle n'est plus modifiable.")
    if lecteur.expert_id is not None:
        if "nom" in changements:
            raise conflit("FICHE_MEMBRE", "Le nom d'un membre se corrige dans le module Experts-comptables.")
        # Seul ce qui manque à la fiche d'origine peut être complété ici.
        for champ, libelle in (("email", "L'e-mail"), ("telephone", "Le téléphone")):
            if champ in changements and (getattr(lecteur.expert, champ) or "").strip():
                raise conflit("FICHE_MEMBRE", f"{libelle} d'un membre se corrige dans le module Experts-comptables.")
    champs = [cle for cle, valeur in changements.items() if getattr(lecteur, cle) != valeur]
    for cle in champs:
        setattr(lecteur, cle, changements[cle])
    return await _enregistrer(db, organisation_id, user, lecteur, "lecteur.modifier", {"champs": champs})


async def suspendre(
    db: AsyncSession, organisation_id: int, user: User, lecteur_id: int, jusqu_au: date | None, motif: str | None
) -> BiblioLecteur:
    lecteur = await trouver(db, organisation_id, lecteur_id, verrouiller=True)
    if jusqu_au is None:
        lecteur.suspendu_jusqu_au = lecteur.motif_suspension = None
        return await _enregistrer(db, organisation_id, user, lecteur, "lecteur.lever_suspension", {})
    if jusqu_au < calendrier.jour_local(calendrier.maintenant()):
        raise invalide("DATE_PASSEE", "La suspension doit finir aujourd'hui ou plus tard.")
    lecteur.suspendu_jusqu_au = calendrier.fin_de_journee(jusqu_au)
    lecteur.motif_suspension = motif
    return await _enregistrer(db, organisation_id, user, lecteur, "lecteur.suspendre", {"jusqu_au": jusqu_au})


async def rattacher(db: AsyncSession, organisation_id: int, user: User, lecteur_id: int, expert_id: uuid.UUID) -> BiblioLecteur:
    """Un impétrant devenu membre garde son historique, même si une fiche de membre existait déjà."""
    lecteur = await trouver(db, organisation_id, lecteur_id, verrouiller=True)
    if lecteur.expert_id is not None:
        raise conflit("DEJA_RATTACHE", "Ce lecteur est déjà rattaché à un membre.")
    if lecteur.anonymise_le is not None:
        raise conflit("LECTEUR_ANONYME", "Cette fiche est anonyme : elle ne peut plus être rattachée.")
    expert = await _expert(db, expert_id)
    membre = await db.scalar(
        select(BiblioLecteur)
        .where(BiblioLecteur.organisation_id == organisation_id, BiblioLecteur.expert_id == expert_id)
        .with_for_update(of=BiblioLecteur)
    )
    if membre is None:
        lecteur.expert_id = expert_id
        lecteur.profil = profil_expert(expert)
        lecteur.nom = None
        # Le contact déjà connu sert encore si la fiche d'origine n'en a pas.
        if (expert.email or "").strip():
            lecteur.email = None
        if (expert.telephone or "").strip():
            lecteur.telephone = None
        return await _enregistrer(db, organisation_id, user, lecteur, "lecteur.rattacher", {"profil": lecteur.profil})

    # Deux réservations actives du même ouvrage : celle de la fiche de membre reste.
    du_membre = select(BiblioReservation.ouvrage_id).where(
        BiblioReservation.lecteur_id == membre.id, BiblioReservation.statut.in_(RESERVATION_ACTIVE)
    )
    en_double = list(await db.scalars(
        update(BiblioReservation)
        .where(
            BiblioReservation.organisation_id == organisation_id,
            BiblioReservation.lecteur_id == lecteur.id,
            BiblioReservation.statut.in_(RESERVATION_ACTIVE),
            BiblioReservation.ouvrage_id.in_(du_membre),
        )
        .values(statut="ANNULEE", exemplaire_id=None)
        .returning(BiblioReservation.ouvrage_id)
        .execution_options(synchronize_session=False)
    ))
    for modele in (BiblioPret, BiblioReservation, BiblioVisite, BiblioConsultation):
        await db.execute(
            update(modele)
            .where(modele.organisation_id == organisation_id, modele.lecteur_id == lecteur.id)
            .values(lecteur_id=membre.id)
            .execution_options(synchronize_session=False)
        )
    fins = [d for d in (membre.suspendu_jusqu_au, lecteur.suspendu_jusqu_au) if d]
    if fins and max(fins) != membre.suspendu_jusqu_au:
        membre.suspendu_jusqu_au, membre.motif_suspension = lecteur.suspendu_jusqu_au, lecteur.motif_suspension
    membre.email = membre.email or lecteur.email
    membre.telephone = membre.telephone or lecteur.telephone
    await db.delete(lecteur)
    await db.flush()
    if en_double:
        from .reservations import servir_file

        for ouvrage_id in en_double:
            await servir_file(db, organisation_id, ouvrage_id)
    return await _enregistrer(
        db, organisation_id, user, membre, "lecteur.rattacher", {"ancienne_fiche": lecteur_id, "profil": membre.profil}
    )

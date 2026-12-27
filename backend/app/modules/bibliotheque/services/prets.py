"""Prêts et retours. Toutes les règles sont vérifiées ici, verrous posés, quoi qu'ait affiché l'écran.

Ordre des verrous, le même partout : exemplaires, ouvrages, lecteur.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import has_permission
from app.models.expert_comptable import ExpertComptable
from app.models.user import User
from app.services.document_sequences import generate_document_number
from app.services.recherche_nom import compact_sql

from ..audit import journaliser
from ..erreurs import conflit, erreur, introuvable, invalide
from ..models import (
    ETATS, PRET_OUVERT, BiblioDossierPerte, BiblioExemplaire, BiblioLecteur, BiblioOuvrage, BiblioPret,
    BiblioReservation,
)
from . import calendrier, codes, lecteurs, reservations
from .catalogue import trouver_exemplaire
from .regles import (
    DEFINITIF, DEROGEABLE, EtatExemplaire, EtatLecteur, Regle, Situation, evaluer_pret, lire_regles,
    regle_applicable,
)

MOTIF_DEROGATION_MIN = 10

CHARGEMENTS = (
    selectinload(BiblioPret.lecteur),
    selectinload(BiblioPret.dossier_perte),
    selectinload(BiblioPret.exemplaire).selectinload(BiblioExemplaire.ouvrage),
    selectinload(BiblioPret.exemplaire).selectinload(BiblioExemplaire.emplacement),
)


def en_retard(pret: BiblioPret, instant: datetime | None = None) -> bool:
    return pret.statut == "EN_COURS" and pret.echeance < (instant or calendrier.maintenant())


def jours_de_retard(pret: BiblioPret, instant: datetime | None = None) -> int:
    """Jours de calendrier entre l'échéance et le retour (ou maintenant)."""
    fin = pret.rendu_le or (instant or calendrier.maintenant())
    if pret.statut not in ("EN_COURS", "RENDU") or fin <= pret.echeance:
        return 0
    return (calendrier.jour_local(fin) - calendrier.jour_local(pret.echeance)).days


async def peut_deroger(db: AsyncSession, user: User) -> bool:
    try:
        await has_permission("bibliotheque.deroger")(user=user, db=db)
    except HTTPException:
        return False
    return True


def _situation_en_clair(s: Situation) -> dict:
    return {
        "code": s.code, "effet": s.effet, "message": s.message, "exemplaire_id": s.exemplaire_id, "pret_id": s.pret_id,
    }


async def _exiger(
    db: AsyncSession, user: User, situations: list[Situation], motif: str | None, *, code: str, refus: str
) -> str | None:
    """Laisse passer, ou lève. Rend le motif quand il a vraiment servi."""
    blocages = [s for s in situations if s.bloque]
    if not blocages:
        return None
    liste = [_situation_en_clair(s) for s in blocages]
    message = f"{refus} {' '.join(s.message for s in blocages)}"
    if any(s.effet != DEROGEABLE for s in blocages) or motif is None:
        raise conflit(code, message, blocages=liste)
    if len(motif.strip()) < MOTIF_DEROGATION_MIN:
        raise erreur(
            422, "MOTIF_TROP_COURT", f"Motif de dérogation : {MOTIF_DEROGATION_MIN} caractères au moins.", blocages=liste
        )
    if not await peut_deroger(db, user):
        raise erreur(403, "DEROGATION_INTERDITE", "Vous n'avez pas le droit d'accorder une dérogation.", blocages=liste)
    return motif.strip()


# --- Lecture ------------------------------------------------------------------


async def lire(db: AsyncSession, organisation_id: int, pret_id: int) -> BiblioPret:
    pret = await db.scalar(
        select(BiblioPret)
        .where(BiblioPret.id == pret_id, BiblioPret.organisation_id == organisation_id)
        .options(*CHARGEMENTS)
        .execution_options(populate_existing=True)
    )
    if pret is None:
        raise introuvable("Prêt")
    return pret


async def lire_bon(db: AsyncSession, organisation_id: int, numero: str) -> list[BiblioPret]:
    lignes = list(
        await db.scalars(
            select(BiblioPret)
            .where(BiblioPret.numero_bon == numero, BiblioPret.organisation_id == organisation_id)
            .options(*CHARGEMENTS)
            .order_by(BiblioPret.id)
            .execution_options(populate_existing=True)
        )
    )
    if not lignes:
        raise introuvable("Bon")
    return lignes


async def lister(
    db: AsyncSession, organisation_id: int, *, q: str | None = None, statut: str | None = None, retard: bool = False,
    ouverts: bool = False, lecteur_id: int | None = None, ouvrage_id: int | None = None,
    exemplaire_id: int | None = None, du: date | None = None, au: date | None = None,
    limit: int | None = 50, offset: int = 0,
) -> tuple[list[BiblioPret], int]:
    conditions = [BiblioPret.organisation_id == organisation_id]
    if statut:
        conditions.append(BiblioPret.statut == statut)
    if ouverts:
        conditions.append(BiblioPret.statut.in_(PRET_OUVERT))
    if retard:
        conditions += [BiblioPret.statut == "EN_COURS", BiblioPret.echeance < calendrier.maintenant()]
    if lecteur_id is not None:
        conditions.append(BiblioPret.lecteur_id == lecteur_id)
    if exemplaire_id is not None:
        conditions.append(BiblioPret.exemplaire_id == exemplaire_id)
    if ouvrage_id is not None:
        conditions.append(BiblioExemplaire.ouvrage_id == ouvrage_id)
    if du:
        conditions.append(BiblioPret.sorti_le >= calendrier.debut_de_journee(du))
    if au:
        conditions.append(BiblioPret.sorti_le <= calendrier.fin_de_journee(au))
    for mot in codes.mots(q):
        conditions.append(
            or_(
                compact_sql(BiblioPret.numero_bon).like(f"%{mot}%"),
                compact_sql(BiblioExemplaire.code_inventaire).like(f"%{mot}%"),
                BiblioOuvrage.recherche.like(f"%{mot}%"),
                compact_sql(BiblioLecteur.nom).like(f"%{mot}%"),
                compact_sql(ExpertComptable.nom_denomination).like(f"%{mot}%"),
                compact_sql(ExpertComptable.numero_ordre).like(f"%{mot}%"),
            )
        )

    def joindre(requete):
        return (
            requete.join(BiblioExemplaire, BiblioExemplaire.id == BiblioPret.exemplaire_id)
            .join(BiblioOuvrage, BiblioOuvrage.id == BiblioExemplaire.ouvrage_id)
            .join(BiblioLecteur, BiblioLecteur.id == BiblioPret.lecteur_id)
            .outerjoin(ExpertComptable, ExpertComptable.id == BiblioLecteur.expert_id)
            .where(*conditions)
        )

    total = await db.scalar(joindre(select(func.count(BiblioPret.id)).select_from(BiblioPret)))
    # En retard : le plus ancien d'abord. Sinon, le dernier sorti d'abord.
    ordre = (BiblioPret.echeance, BiblioPret.id) if retard else (BiblioPret.sorti_le.desc(), BiblioPret.id.desc())
    requete = joindre(select(BiblioPret)).options(*CHARGEMENTS).order_by(*ordre).offset(offset)
    if limit is not None:
        requete = requete.limit(limit)
    return list(await db.scalars(requete)), int(total or 0)


# --- Prêter -------------------------------------------------------------------


@dataclass
class Evaluation:
    lecteur: BiblioLecteur
    exemplaires: list[BiblioExemplaire]
    situations: list[Situation]
    echeances: dict[int, datetime]
    regles: list[Regle] = field(default_factory=list)


async def _evaluer(
    db: AsyncSession, organisation_id: int, lecteur: BiblioLecteur, exemplaires: list[BiblioExemplaire], instant: datetime,
) -> Evaluation:
    """Rassemble l'état du lecteur et des exemplaires, puis applique la fonction pure."""
    regles = await lire_regles(db, organisation_id)
    ouverture = await calendrier.lire(db, organisation_id)
    identifiants = [e.id for e in exemplaires]
    en_cours = (
        await db.execute(
            select(BiblioPret.statut, BiblioPret.echeance, BiblioOuvrage.type_ouvrage)
            .join(BiblioExemplaire, BiblioExemplaire.id == BiblioPret.exemplaire_id)
            .join(BiblioOuvrage, BiblioOuvrage.id == BiblioExemplaire.ouvrage_id)
            .where(
                BiblioPret.organisation_id == organisation_id, BiblioPret.lecteur_id == lecteur.id,
                BiblioPret.statut.in_(PRET_OUVERT),
            )
        )
    ).all() if lecteur.id is not None else []
    ouverts = {
        exemplaire_id: (pret_id, lecteur_id)
        for pret_id, exemplaire_id, lecteur_id in (
            await db.execute(
                select(BiblioPret.id, BiblioPret.exemplaire_id, BiblioPret.lecteur_id).where(
                    BiblioPret.organisation_id == organisation_id, BiblioPret.exemplaire_id.in_(identifiants),
                    BiblioPret.statut.in_(PRET_OUVERT),
                )
            )
        ).all()
    }
    de_cote = dict(
        (
            await db.execute(
                select(BiblioReservation.exemplaire_id, BiblioReservation.lecteur_id).where(
                    BiblioReservation.organisation_id == organisation_id, BiblioReservation.exemplaire_id.in_(identifiants)
                )
            )
        ).all()
    )
    deja_lus = set(
        await db.scalars(
            select(BiblioExemplaire.ouvrage_id)
            .join(BiblioPret, BiblioPret.exemplaire_id == BiblioExemplaire.id)
            .where(
                BiblioPret.organisation_id == organisation_id, BiblioPret.lecteur_id == lecteur.id,
                BiblioPret.statut == "RENDU", BiblioExemplaire.ouvrage_id.in_([e.ouvrage_id for e in exemplaires]),
            )
        )
    ) if lecteur.id is not None else set()

    situations = evaluer_pret(
        EtatLecteur(
            profil=lecteur.profil,
            suspendu_jusqu_au=lecteur.suspendu_jusqu_au,
            nb_retards=sum(statut == "EN_COURS" and echeance < instant for statut, echeance, _ in en_cours),
            a_un_contact=bool(lecteurs.email_de(lecteur) or lecteurs.telephone_de(lecteur)),
            types_en_cours=tuple(type_ouvrage for _, _, type_ouvrage in en_cours),
        ),
        [
            EtatExemplaire(
                id=e.id, code=e.code_inventaire, titre=e.ouvrage.titre, type_ouvrage=e.ouvrage.type_ouvrage,
                format=e.ouvrage.format, statut=e.statut, pret_autorise=e.pret_autorise,
                pret_ouvert_id=ouverts[e.id][0] if e.id in ouverts else None,
                prete_au_meme_lecteur=e.id in ouverts and ouverts[e.id][1] == lecteur.id,
                reserve_a_un_autre=e.id in de_cote and de_cote[e.id] != lecteur.id,
                deja_emprunte=e.ouvrage_id in deja_lus,
            )
            for e in exemplaires
        ],
        regles,
        instant,
    )
    return Evaluation(
        lecteur=lecteur,
        exemplaires=exemplaires,
        situations=situations,
        echeances={
            e.id: ouverture.echeance(
                instant, regle_applicable(regles, lecteur.profil, e.ouvrage.type_ouvrage).duree_jours
            )
            for e in exemplaires
        },
        regles=regles,
    )


async def _exemplaires(
    db: AsyncSession, organisation_id: int, identifiants: list[int], *, verrouiller: bool = False
) -> list[BiblioExemplaire]:
    requete = (
        select(BiblioExemplaire)
        .where(BiblioExemplaire.organisation_id == organisation_id, BiblioExemplaire.id.in_(identifiants))
        .order_by(BiblioExemplaire.id)
        .options(selectinload(BiblioExemplaire.ouvrage), selectinload(BiblioExemplaire.emplacement))
        .execution_options(populate_existing=True)
    )
    if verrouiller:
        # Triés par identifiant : deux demandes croisées ne s'attendent pas l'une l'autre.
        requete = requete.with_for_update(of=BiblioExemplaire)
    trouves = {e.id: e for e in await db.scalars(requete)}
    if len(trouves) != len(set(identifiants)):
        raise introuvable("Exemplaire")
    return [trouves[i] for i in dict.fromkeys(identifiants)]


async def apercu(
    db: AsyncSession, organisation_id: int, *, lecteur_id: int | None, expert_id: uuid.UUID | None, exemplaire_ids: list[int]
) -> Evaluation:
    """Ce que dirait la validation, sans rien écrire."""
    lecteur = await lecteurs.resoudre(db, organisation_id, lecteur_id=lecteur_id, expert_id=expert_id, creer=False)
    exemplaires = await _exemplaires(db, organisation_id, exemplaire_ids)
    return await _evaluer(db, organisation_id, lecteur, exemplaires, calendrier.maintenant())


async def preter(
    db: AsyncSession, organisation_id: int, user: User, *, lecteur_id: int | None, expert_id: uuid.UUID | None,
    exemplaire_ids: list[int], derogation_motif: str | None = None, observations: str | None = None,
) -> tuple[list[BiblioPret], list[int]]:
    """Un prêt par exemplaire, un numéro de bon commun. Tout ou rien."""
    await lire_regles(db, organisation_id)  # Les crée au besoin avant de poser les verrous.
    lecteur = await lecteurs.resoudre(db, organisation_id, lecteur_id=lecteur_id, expert_id=expert_id)
    exemplaires = await _exemplaires(db, organisation_id, exemplaire_ids, verrouiller=True)
    ouvrage_ids = {e.ouvrage_id for e in exemplaires}
    await reservations.verrouiller_ouvrages(db, organisation_id, ouvrage_ids)
    lecteur = await lecteurs.trouver(db, organisation_id, lecteur.id, verrouiller=True)
    instant = calendrier.maintenant()
    evaluation = await _evaluer(db, organisation_id, lecteur, exemplaires, instant)
    motif = await _exiger(
        db, user, evaluation.situations, derogation_motif, code="PRET_REFUSE", refus="Prêt refusé."
    )
    numero = await generate_document_number(db, "BIB", organisation_id)
    prets = []
    for exemplaire in exemplaires:
        # Une dérogation peut porter sur un livre mis de côté ou en réparation.
        await reservations.remettre_en_attente(db, organisation_id, exemplaire.id)
        exemplaire.statut = "EN_SERVICE"
        exemplaire.vu_le = instant
        pret = BiblioPret(
            organisation_id=organisation_id, numero_bon=numero, exemplaire_id=exemplaire.id, lecteur_id=lecteur.id,
            sorti_le=instant, echeance=evaluation.echeances[exemplaire.id], etat_sortie=exemplaire.etat,
            derogation_motif=motif, observations=observations, cree_par=user.id,
        )
        db.add(pret)
        prets.append(pret)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if "uq_biblio_pret_ouvert" in str(exc.orig):
            raise conflit(
                "PRET_REFUSE", "Prêt refusé. L'un de ces livres vient d'être prêté.",
                blocages=[{
                    "code": "EXEMPLAIRE_DEJA_PRETE", "effet": DEFINITIF, "message": "L'un de ces livres vient d'être prêté.",
                    "exemplaire_id": None, "pret_id": None,
                }],
            ) from exc
        raise
    derogations = sorted({s.code for s in evaluation.situations if s.effet == DEROGEABLE})
    for pret, exemplaire in zip(prets, exemplaires):
        # Pas de lecteur ici : le journal survit à l'anonymisation du prêt, qui le nomme déjà.
        await journaliser(
            db, organisation_id=organisation_id, user_id=user.id, action="pret.creer", target_type="pret",
            target_id=pret.id,
            details={
                "bon": numero, "code": exemplaire.code_inventaire, "echeance": pret.echeance,
                **({"derogation": derogations} if motif else {}),
            },
        )
    servies: list[int] = []
    for ouvrage_id in sorted(ouvrage_ids):
        await reservations.honorer(db, organisation_id, ouvrage_id, lecteur.id)
        servies += await reservations.servir_file(db, organisation_id, ouvrage_id)
    await db.commit()
    return await lire_bon(db, organisation_id, numero), servies


# --- Rendre -------------------------------------------------------------------


@dataclass
class Retour:
    """Ce que le comptoir doit afficher après un retour."""

    situation: str  # RENDU, LITIGE, RETROUVE, NON_PRETE, RETIRE
    exemplaire_id: int
    pret_id: int | None = None
    servies: list[int] = field(default_factory=list)


def _noter(pret: BiblioPret, commentaire: str | None) -> None:
    if commentaire:
        pret.observations = f"{pret.observations}\n{commentaire}" if pret.observations else commentaire


def _instant_du_retour(pret: BiblioPret, jour: date | None, instant: datetime) -> datetime:
    if jour is None:
        return instant
    if jour > calendrier.jour_local(instant):
        raise invalide("DATE_FUTURE", "La date de retour ne peut pas être dans le futur.")
    if jour < calendrier.jour_local(pret.sorti_le):
        raise invalide("DATE_AVANT_SORTIE", "La date de retour ne peut pas précéder la sortie du livre.")
    return max(pret.sorti_le, min(instant, calendrier.fin_de_journee(jour)))


async def rendre_exemplaire(
    db: AsyncSession, organisation_id: int, user: User, exemplaire: BiblioExemplaire, *, etat: str | None = None,
    suite: str | None = None, commentaire: str | None = None, rendu_le: date | None = None,
) -> Retour:
    """Enregistre le passage d'un exemplaire déjà verrouillé. Sans commit."""
    instant = calendrier.maintenant()
    exemplaire.vu_le = instant
    pret = await db.scalar(
        select(BiblioPret)
        .where(
            BiblioPret.organisation_id == organisation_id, BiblioPret.exemplaire_id == exemplaire.id,
            or_(
                BiblioPret.statut.in_(PRET_OUVERT),
                # Perdu puis retrouvé : c'est ce prêt-là qui se ferme.
                and_(BiblioPret.statut == "PERDU", exemplaire.statut == "PERDU"),
            ),
        )
        .order_by(BiblioPret.id.desc())
        .limit(1)
        .with_for_update()
    )
    if exemplaire.statut == "RETIRE":
        await db.flush()
        return Retour("RETIRE", exemplaire.id)
    if pret is None and exemplaire.statut != "PERDU":
        await journaliser(
            db, organisation_id=organisation_id, user_id=user.id, action="exemplaire.vu", target_type="exemplaire",
            target_id=exemplaire.id, details={"code": exemplaire.code_inventaire},
        )
        return Retour("NON_PRETE", exemplaire.id)

    retrouve = exemplaire.statut == "PERDU"
    reference = pret.etat_sortie if pret else exemplaire.etat
    etat = etat or (pret.etat_retour if pret else None) or reference
    if ETATS.index(etat) > ETATS.index(reference) and (pret is None or pret.etat_retour != etat):
        if not commentaire or suite is None:
            raise invalide(
                "ETAT_DEGRADE", "Le livre revient en moins bon état : décrivez le dommage et choisissez la suite."
            )
    if suite == "LITIGE":
        if pret is None or retrouve:
            raise conflit("SANS_PRET", "Un litige se rattache à un prêt en cours.")
        pret.statut = "LITIGE"
        # Le livre est là : la durée du litige ne compte pas comme un retard du lecteur.
        pret.rapporte_le = _instant_du_retour(pret, rendu_le, instant)
        pret.etat_retour = etat
        exemplaire.etat = etat
        _noter(pret, commentaire)
        await journaliser(
            db, organisation_id=organisation_id, user_id=user.id, action="pret.litige", target_type="pret",
            target_id=pret.id, details={"code": exemplaire.code_inventaire, "etat": etat},
        )
        return Retour("LITIGE", exemplaire.id, pret.id)

    exemplaire.etat = etat
    exemplaire.statut = "EN_REPARATION" if suite == "REPARATION" else "EN_SERVICE"
    if pret is not None:
        pret.rendu_le = (
            pret.rapporte_le if rendu_le is None and pret.rapporte_le else _instant_du_retour(pret, rendu_le, instant)
        )
        pret.statut = "RENDU"
        pret.etat_retour = etat
        pret.rendu_par = user.id
        _noter(pret, commentaire)
        if retrouve:
            dossier = await db.scalar(
                select(BiblioDossierPerte).where(
                    BiblioDossierPerte.organisation_id == organisation_id, BiblioDossierPerte.pret_id == pret.id
                )
            )
            if dossier is not None and dossier.clos_le is None:
                dossier.clos_le = instant
    await db.flush()
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id,
        action="exemplaire.retrouver" if retrouve else "pret.rendre",
        target_type="pret" if pret else "exemplaire", target_id=pret.id if pret else exemplaire.id,
        details={
            "code": exemplaire.code_inventaire, "etat": etat, "statut": exemplaire.statut,
            **({"rendu_le": pret.rendu_le, "date_saisie": rendu_le is not None} if pret else {}),
        },
    )
    servies = await reservations.servir_file(db, organisation_id, exemplaire.ouvrage_id)
    return Retour("RETROUVE" if retrouve else "RENDU", exemplaire.id, pret.id if pret else None, servies)


async def rendre(
    db: AsyncSession, organisation_id: int, user: User, exemplaire_id: int, **options
) -> Retour:
    exemplaire = await trouver_exemplaire(db, organisation_id, exemplaire_id, verrouiller=True)
    retour = await rendre_exemplaire(db, organisation_id, user, exemplaire, **options)
    await db.commit()
    return retour


# --- Prolonger ----------------------------------------------------------------


def evaluer_prolongation(
    *, retard: bool, suspendu: bool, reserve: bool, nb_prolongations: int, maximum: int
) -> list[Situation]:
    """Pure, comme `evaluer_pret`."""
    cas = (
        (nb_prolongations >= maximum, "PROLONGATIONS_EPUISEES",
         "Ce prêt ne se prolonge pas." if maximum == 0 else f"Déjà prolongé {nb_prolongations} fois."),
        (reserve, "RESERVE_AUTRE_LECTEUR", "Un autre lecteur attend cet ouvrage."),
        (retard, "PRET_EN_RETARD", "Ce prêt est en retard."),
        (suspendu, "LECTEUR_SUSPENDU", "Ce lecteur est suspendu."),
    )
    return [Situation(code, DEROGEABLE, message) for vrai, code, message in cas if vrai]


async def _verrouiller_pret(db: AsyncSession, organisation_id: int, pret_id: int) -> tuple[BiblioPret, BiblioExemplaire]:
    """L'exemplaire d'abord, comme pour un prêt ou un retour."""
    exemplaire_id = await db.scalar(
        select(BiblioPret.exemplaire_id).where(BiblioPret.id == pret_id, BiblioPret.organisation_id == organisation_id)
    )
    if exemplaire_id is None:
        raise introuvable("Prêt")
    exemplaire = await trouver_exemplaire(db, organisation_id, exemplaire_id, verrouiller=True)
    return await lire(db, organisation_id, pret_id), exemplaire


async def prolonger(
    db: AsyncSession, organisation_id: int, user: User, pret_id: int, derogation_motif: str | None = None
) -> BiblioPret:
    regles = await lire_regles(db, organisation_id)
    ouverture = await calendrier.lire(db, organisation_id)
    pret, exemplaire = await _verrouiller_pret(db, organisation_id, pret_id)
    if pret.statut != "EN_COURS":
        raise conflit("PRET_NON_EN_COURS", "Seul un prêt en cours se prolonge.")
    regle = regle_applicable(regles, pret.lecteur.profil, pret.exemplaire.ouvrage.type_ouvrage)
    instant = calendrier.maintenant()
    situations = evaluer_prolongation(
        retard=en_retard(pret, instant),
        suspendu=bool(pret.lecteur.suspendu_jusqu_au and pret.lecteur.suspendu_jusqu_au > instant),
        reserve=await reservations.attendue_par_un_autre(db, organisation_id, exemplaire.ouvrage_id, pret.lecteur_id),
        nb_prolongations=pret.nb_prolongations,
        maximum=regle.max_prolongations,
    )
    motif = await _exiger(
        db, user, situations, derogation_motif, code="PROLONGATION_REFUSEE", refus="Prolongation refusée."
    )
    ancienne = pret.echeance
    pret.echeance = ouverture.echeance(ancienne, regle.duree_jours)
    pret.nb_prolongations += 1
    if motif:
        pret.derogation_motif = motif
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="pret.prolonger", target_type="pret",
        target_id=pret_id,
        details={
            "bon": pret.numero_bon, "de": ancienne, "a": pret.echeance,
            **({"derogation": [s.code for s in situations]} if motif else {}),
        },
    )
    await db.commit()
    return await lire(db, organisation_id, pret_id)


# --- Litige et perte ----------------------------------------------------------


async def _perdre(db: AsyncSession, organisation_id: int, user: User, pret: BiblioPret, exemplaire: BiblioExemplaire) -> None:
    pret.statut = "PERDU"
    exemplaire.statut = "PERDU"
    db.add(
        BiblioDossierPerte(
            organisation_id=organisation_id, pret_id=pret.id, montant=exemplaire.prix, devise=exemplaire.devise
        )
    )
    await db.flush()
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="pret.perte", target_type="pret",
        target_id=pret.id, details={"bon": pret.numero_bon, "code": exemplaire.code_inventaire},
    )


async def litige(
    db: AsyncSession, organisation_id: int, user: User, pret_id: int, action: str, commentaire: str | None
) -> tuple[BiblioPret, list[int]]:
    """« Je l'ai déjà rendu » : ouvrir, puis clore par « retrouvé » ou « perdu »."""
    pret, exemplaire = await _verrouiller_pret(db, organisation_id, pret_id)
    servies: list[int] = []
    if action == "OUVRIR":
        if pret.statut != "EN_COURS":
            raise conflit("PRET_NON_EN_COURS", "Seul un prêt en cours passe en litige.")
        pret.statut = "LITIGE"
        _noter(pret, commentaire)
        await journaliser(
            db, organisation_id=organisation_id, user_id=user.id, action="pret.litige", target_type="pret",
            target_id=pret_id, details={"bon": pret.numero_bon, "code": exemplaire.code_inventaire},
        )
    elif pret.statut != "LITIGE":
        raise conflit("SANS_LITIGE", "Ce prêt n'est pas en litige.")
    elif action == "PERDU":
        _noter(pret, commentaire)
        await _perdre(db, organisation_id, user, pret, exemplaire)
    else:
        servies = (await rendre_exemplaire(db, organisation_id, user, exemplaire, commentaire=commentaire)).servies
    await db.commit()
    return await lire(db, organisation_id, pret_id), servies


async def perte(db: AsyncSession, organisation_id: int, user: User, pret_id: int, reglement: dict) -> BiblioPret:
    """Ouvre le dossier au premier appel ; le règle quand un mode de règlement est donné."""
    pret, exemplaire = await _verrouiller_pret(db, organisation_id, pret_id)
    mode = reglement.get("mode_reglement")
    if pret.statut in PRET_OUVERT:
        await _perdre(db, organisation_id, user, pret, exemplaire)
    elif pret.statut != "PERDU":
        raise conflit("PRET_RENDU", "Ce livre a été rendu : il n'y a pas de perte à déclarer.")
    elif mode is None:
        raise conflit("DEJA_PERDU", "Le dossier de perte est déjà ouvert.")
    if mode is not None:
        dossier = (
            await db.execute(
                select(BiblioDossierPerte).where(
                    BiblioDossierPerte.organisation_id == organisation_id, BiblioDossierPerte.pret_id == pret_id
                )
            )
        ).scalar_one()
        if dossier.clos_le is not None:
            raise conflit("DOSSIER_CLOS", "Ce dossier de perte est déjà réglé.")
        dossier.mode_reglement = mode
        if mode == "REMBOURSEMENT":
            dossier.montant = reglement.get("montant") if reglement.get("montant") is not None else dossier.montant
            dossier.devise = reglement.get("devise") or dossier.devise
            dossier.reference_recu = reglement.get("reference_recu")
            if not dossier.montant or not dossier.reference_recu:
                raise invalide("REGLEMENT_INCOMPLET", "Indiquez le montant et la référence du reçu de la caisse.")
        else:
            dossier.montant = None
        dossier.clos_le = calendrier.maintenant()
        await journaliser(
            db, organisation_id=organisation_id, user_id=user.id, action="pret.regler_perte", target_type="pret",
            target_id=pret_id,
            details={"mode": mode, "montant": dossier.montant, "devise": dossier.devise, "bon": pret.numero_bon},
        )
    await db.commit()
    return await lire(db, organisation_id, pret_id)

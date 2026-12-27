"""Récolement : comparer les rayons et la base, sans jamais corriger d'office."""

from __future__ import annotations

from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.user import User

from ..audit import journaliser
from ..erreurs import conflit, introuvable, invalide
from ..models import (
    PRET_OUVERT, BiblioEmplacement, BiblioExemplaire, BiblioOuvrage, BiblioPret, BiblioRecolement,
    BiblioRecolementLigne,
)
from . import calendrier, codes, reservations
from .catalogue import trouver_exemplaire
from .documents import Document, identite, jour
from .prets import rendre_exemplaire
from .reglages import trouver_domaine, trouver_emplacement

#: Ce qu'il reste à faire pour chaque résultat, dans l'ordre où l'écran le propose.
DECISIONS: dict[str, tuple[str, ...]] = {
    "PRESENT": (),
    "MAL_RANGE": ("DEPLACER", "CORRIGER_EMPLACEMENT"),
    "PRETE_PRESENT": ("ENREGISTRER_RETOUR",),
    "RETROUVE": ("REMETTRE_EN_SERVICE",),
    "HORS_PERIMETRE": ("VERIFIER", "CORRIGER_EMPLACEMENT"),
    "EN_PRET": (),
    "MANQUANT": ("RECHERCHER", "DECLARER_PERDU"),
    "CODE_INCONNU": ("REETIQUETER", "CATALOGUER"),
}
LIBELLES_RESULTAT = {
    "PRESENT": "Présents", "MAL_RANGE": "Mal rangés", "PRETE_PRESENT": "Prêtés mais en rayon", "RETROUVE": "Retrouvés",
    "HORS_PERIMETRE": "Hors périmètre", "EN_PRET": "En prêt", "MANQUANT": "Manquants", "CODE_INCONNU": "Codes inconnus",
}
LIBELLES_DECISION = {
    "DEPLACER": "Remis à sa place", "CORRIGER_EMPLACEMENT": "Emplacement corrigé", "ENREGISTRER_RETOUR": "Retour enregistré",
    "REMETTRE_EN_SERVICE": "Remis en service", "VERIFIER": "Vérifié", "RECHERCHER": "À rechercher",
    "DECLARER_PERDU": "Déclaré perdu", "REETIQUETER": "À réétiqueter", "CATALOGUER": "À cataloguer",
}


def classer_scan(
    *, statut: str, pret_ouvert: bool, attendu: bool, prevu: tuple[str, str] | None, trouve: tuple[str, str] | None
) -> str:
    """Résultat d'un livre tenu en main. `prevu` et `trouve` : (armoire, étagère)."""
    if statut in ("PERDU", "RETIRE"):
        return "RETROUVE"
    if pret_ouvert:
        return "PRETE_PRESENT"
    if not attendu:
        return "HORS_PERIMETRE"
    # Sans étagère indiquée, on ne peut pas dire que le livre est ailleurs.
    if trouve is not None and prevu != trouve:
        return "MAL_RANGE"
    return "PRESENT"


def classer_absent(*, pret_ouvert: bool) -> str:
    return "EN_PRET" if pret_ouvert else "MANQUANT"


def _place(emplacement: BiblioEmplacement | None) -> tuple[str, str] | None:
    return (emplacement.armoire.lower(), emplacement.etagere.lower()) if emplacement else None


# --- Campagnes ----------------------------------------------------------------


async def trouver(db: AsyncSession, organisation_id: int, recolement_id: int, *, verrou: str | None = None) -> BiblioRecolement:
    requete = select(BiblioRecolement).where(
        BiblioRecolement.id == recolement_id, BiblioRecolement.organisation_id == organisation_id
    ).execution_options(populate_existing=True)
    if verrou:
        # Partagé pour les scans et décisions, exclusif pour la clôture.
        requete = requete.with_for_update(read=verrou == "partage")
    campagne = await db.scalar(requete)
    if campagne is None:
        raise introuvable("Récolement")
    return campagne


async def _ouverte(db: AsyncSession, organisation_id: int, recolement_id: int, verrou: str) -> BiblioRecolement:
    campagne = await trouver(db, organisation_id, recolement_id, verrou=verrou)
    if campagne.statut != "OUVERT":
        raise conflit("RECOLEMENT_CLOS", "Cette campagne est close : elle n'est plus modifiable.")
    return campagne


async def lister(db: AsyncSession, organisation_id: int, limit: int, offset: int) -> tuple[list[BiblioRecolement], int]:
    condition = BiblioRecolement.organisation_id == organisation_id
    total = await db.scalar(select(func.count(BiblioRecolement.id)).where(condition))
    lignes = await db.scalars(
        select(BiblioRecolement).where(condition)
        .order_by(BiblioRecolement.statut != "OUVERT", BiblioRecolement.id.desc()).limit(limit).offset(offset)
    )
    return list(lignes), int(total or 0)


async def ouvrir(
    db: AsyncSession, organisation_id: int, user: User, *, type_: str, armoire: str | None, domaine_id: int | None,
    libelle: str | None,
) -> BiblioRecolement:
    """Ouvre la campagne et fige la liste attendue : les livres en service, papier, du périmètre."""
    conditions = [
        BiblioExemplaire.organisation_id == organisation_id, BiblioExemplaire.statut == "EN_SERVICE",
        BiblioOuvrage.format == "PAPIER",
    ]
    if type_ == "ARMOIRE":
        if not armoire:
            raise invalide("ARMOIRE_MANQUANTE", "Choisissez une armoire.")
        conditions.append(func.lower(BiblioEmplacement.armoire) == armoire.lower())
        perimetre, cle, nom = {"type": type_, "armoire": armoire}, f"ARMOIRE:{armoire.lower()}", f"Armoire {armoire}"
    elif type_ == "DOMAINE":
        if domaine_id is None:
            raise invalide("DOMAINE_MANQUANT", "Choisissez un domaine.")
        domaine = await trouver_domaine(db, organisation_id, domaine_id)
        conditions.append(BiblioOuvrage.domaine_id == domaine_id)
        perimetre = {"type": type_, "domaine_id": domaine_id, "domaine": domaine.libelle}
        cle, nom = f"DOMAINE:{domaine_id}", domaine.libelle
    else:
        perimetre, cle, nom = {"type": "TOUT"}, "TOUT", "Toute la bibliothèque"
    attendus = (
        await db.execute(
            select(BiblioExemplaire.id, BiblioExemplaire.emplacement_id)
            .join(BiblioOuvrage, BiblioOuvrage.id == BiblioExemplaire.ouvrage_id)
            .outerjoin(BiblioEmplacement, BiblioEmplacement.id == BiblioExemplaire.emplacement_id)
            .where(*conditions)
            .order_by(BiblioExemplaire.id)
        )
    ).all()
    if not attendus:
        raise conflit("PERIMETRE_VIDE", "Aucun livre à contrôler dans ce périmètre.")
    instant = calendrier.maintenant()
    campagne = BiblioRecolement(
        organisation_id=organisation_id, libelle=libelle or f"{nom}, {jour(instant)}", perimetre=perimetre,
        perimetre_cle=cle, ouvert_le=instant, ouvert_par=user.id,
    )
    db.add(campagne)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if "uq_biblio_recolement_ouvert" in str(exc.orig):
            raise conflit("RECOLEMENT_DEJA_OUVERT", "Une campagne est déjà ouverte sur ce périmètre.") from exc
        raise
    db.add_all(
        BiblioRecolementLigne(
            organisation_id=organisation_id, recolement_id=campagne.id, exemplaire_id=exemplaire_id, attendu=True,
            emplacement_attendu_id=emplacement_id,
        )
        for exemplaire_id, emplacement_id in attendus
    )
    campagne_id = campagne.id
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="recolement.ouvrir", target_type="recolement",
        target_id=campagne_id, details={"perimetre": perimetre, "attendus": len(attendus)},
    )
    await db.commit()
    return await trouver(db, organisation_id, campagne_id)


# --- Lignes -------------------------------------------------------------------

_CHARGEMENTS = (
    selectinload(BiblioRecolementLigne.exemplaire).selectinload(BiblioExemplaire.ouvrage),
    selectinload(BiblioRecolementLigne.emplacement_attendu),
    selectinload(BiblioRecolementLigne.emplacement_scanne),
)


async def _prets_ouverts(db: AsyncSession, organisation_id: int) -> set[int]:
    return set(
        await db.scalars(
            select(BiblioPret.exemplaire_id).where(
                BiblioPret.organisation_id == organisation_id, BiblioPret.statut.in_(PRET_OUVERT)
            )
        )
    )


def resultat_de(ligne: BiblioRecolementLigne, ouverts: set[int]) -> str:
    """Résultat enregistré, ou calculé pour un livre attendu et pas encore scanné."""
    return ligne.resultat or classer_absent(pret_ouvert=ligne.exemplaire_id in ouverts)


async def compter(db: AsyncSession, organisation_id: int, recolement_id: int) -> dict[str, int]:
    ouverts = await _prets_ouverts(db, organisation_id)
    lignes = (
        await db.execute(
            select(BiblioRecolementLigne.resultat, BiblioRecolementLigne.exemplaire_id).where(
                BiblioRecolementLigne.organisation_id == organisation_id,
                BiblioRecolementLigne.recolement_id == recolement_id,
            )
        )
    ).all()
    compte = Counter(resultat or classer_absent(pret_ouvert=e in ouverts) for resultat, e in lignes)
    return {resultat: compte.get(resultat, 0) for resultat in DECISIONS}


async def lire_lignes(
    db: AsyncSession, organisation_id: int, recolement_id: int, *, resultat: str | None = None
) -> list[tuple[BiblioRecolementLigne, str]]:
    ouverts = await _prets_ouverts(db, organisation_id)
    lignes = await db.scalars(
        select(BiblioRecolementLigne)
        .where(
            BiblioRecolementLigne.organisation_id == organisation_id, BiblioRecolementLigne.recolement_id == recolement_id
        )
        .options(*_CHARGEMENTS)
        .order_by(BiblioRecolementLigne.scanne_le.desc().nulls_last(), BiblioRecolementLigne.id)
        .execution_options(populate_existing=True)
    )
    classees = [(ligne, resultat_de(ligne, ouverts)) for ligne in lignes]
    return [c for c in classees if resultat is None or c[1] == resultat]


async def scanner(
    db: AsyncSession, organisation_id: int, user: User, recolement_id: int, code: str, emplacement_id: int | None
) -> tuple[int, str, bool]:
    """Enregistre un scan aussitôt. Rend la ligne, son résultat et « déjà scanné »."""
    await _ouverte(db, organisation_id, recolement_id, "partage")
    endroit = await trouver_emplacement(db, organisation_id, emplacement_id) if emplacement_id is not None else None
    instant = calendrier.maintenant()
    lecture = codes.lire_code(code)
    exemplaire_id = None
    if lecture is not None:
        colonne = BiblioExemplaire.jeton if lecture[0] == "jeton" else BiblioExemplaire.code_inventaire
        exemplaire_id = await db.scalar(
            select(BiblioExemplaire.id).where(BiblioExemplaire.organisation_id == organisation_id, colonne == lecture[1])
        )
    base = (BiblioRecolementLigne.organisation_id == organisation_id, BiblioRecolementLigne.recolement_id == recolement_id)
    if exemplaire_id is None:
        propre = " ".join(code.split())[:300]
        ligne = await db.scalar(
            select(BiblioRecolementLigne).where(
                *base, BiblioRecolementLigne.exemplaire_id.is_(None), BiblioRecolementLigne.code_scanne == propre
            )
        )
        resultat = "CODE_INCONNU"
    else:
        exemplaire = await trouver_exemplaire(db, organisation_id, exemplaire_id, verrouiller=True)
        propre = exemplaire.code_inventaire
        ligne = await db.scalar(
            select(BiblioRecolementLigne).where(*base, BiblioRecolementLigne.exemplaire_id == exemplaire_id)
            .options(selectinload(BiblioRecolementLigne.emplacement_attendu))
        )
        pret_ouvert = await db.scalar(
            select(BiblioPret.id).where(
                BiblioPret.organisation_id == organisation_id, BiblioPret.exemplaire_id == exemplaire_id,
                BiblioPret.statut.in_(PRET_OUVERT),
            )
        ) is not None
        resultat = classer_scan(
            statut=exemplaire.statut, pret_ouvert=pret_ouvert, attendu=ligne is not None and ligne.attendu,
            prevu=_place(ligne.emplacement_attendu) if ligne is not None else None, trouve=_place(endroit),
        )
        exemplaire.vu_le = instant
    deja = ligne is not None and ligne.scanne_le is not None
    if ligne is None:
        ligne = BiblioRecolementLigne(
            organisation_id=organisation_id, recolement_id=recolement_id, exemplaire_id=exemplaire_id, attendu=False
        )
        db.add(ligne)
    if deja and ligne.decision in ("ENREGISTRER_RETOUR", "REMETTRE_EN_SERVICE") or (
        deja and ligne.decision == "CORRIGER_EMPLACEMENT" and emplacement_id in (None, ligne.emplacement_scanne_id)
    ):
        # L'écart est déjà traité, et c'est ce traitement qui a changé le livre : le procès-verbal doit le garder.
        resultat, emplacement_id = ligne.resultat, ligne.emplacement_scanne_id
    elif ligne.resultat != resultat:
        ligne.decision = None  # La décision portait sur un autre constat.
    ligne.code_scanne, ligne.emplacement_scanne_id = propre, emplacement_id
    ligne.resultat, ligne.scanne_le = resultat, instant
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise conflit("SCAN_SIMULTANE", "Ce livre vient d'être scanné sur un autre appareil.") from exc
    ligne_id = ligne.id
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="recolement.scanner", target_type="recolement",
        target_id=recolement_id, details={"code": propre, "resultat": resultat},
    )
    await db.commit()
    return ligne_id, resultat, deja


async def lire_ligne(db: AsyncSession, organisation_id: int, ligne_id: int) -> BiblioRecolementLigne:
    return (
        await db.execute(
            select(BiblioRecolementLigne)
            .where(BiblioRecolementLigne.id == ligne_id, BiblioRecolementLigne.organisation_id == organisation_id)
            .options(*_CHARGEMENTS)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


# --- Décisions ----------------------------------------------------------------


async def _appliquer(
    db: AsyncSession, organisation_id: int, user: User, ligne: BiblioRecolementLigne, decision: str, pret_ouvert: bool
) -> list[int]:
    """Effet de la décision sur le catalogue. Rend les réservations servies."""
    if decision not in ("CORRIGER_EMPLACEMENT", "ENREGISTRER_RETOUR", "REMETTRE_EN_SERVICE", "DECLARER_PERDU"):
        return []  # Une consigne au personnel : rien à changer en base.
    exemplaire = await trouver_exemplaire(db, organisation_id, ligne.exemplaire_id, verrouiller=True)
    if decision == "CORRIGER_EMPLACEMENT":
        if ligne.emplacement_scanne_id is None:
            raise conflit("EMPLACEMENT_INCONNU", "Le livre a été scanné sans indiquer d'étagère.")
        exemplaire.emplacement_id = ligne.emplacement_scanne_id
        return []
    if decision == "ENREGISTRER_RETOUR":
        return (await rendre_exemplaire(db, organisation_id, user, exemplaire)).servies
    if decision == "REMETTRE_EN_SERVICE":
        if exemplaire.statut == "PERDU":
            return (await rendre_exemplaire(db, organisation_id, user, exemplaire)).servies
        if exemplaire.statut == "RETIRE":
            exemplaire.statut = "EN_SERVICE"
            exemplaire.motif_retrait = exemplaire.retire_le = None
            await db.flush()
            return await reservations.servir_file(db, organisation_id, exemplaire.ouvrage_id)
        return []
    if pret_ouvert:
        raise conflit("EXEMPLAIRE_DEJA_PRETE", "Ce livre vient d'être prêté : il n'est plus manquant.")
    if exemplaire.statut == "EN_SERVICE":
        exemplaire.statut = "PERDU"
        await db.flush()
        await reservations.remettre_en_attente(db, organisation_id, exemplaire.id)
        return await reservations.servir_file(db, organisation_id, exemplaire.ouvrage_id)
    return []


async def decider(
    db: AsyncSession, organisation_id: int, user: User, recolement_id: int, ligne_ids: list[int], decision: str
) -> list[int]:
    """Une décision, sur une ligne ou un lot. Tout ou rien."""
    await _ouverte(db, organisation_id, recolement_id, "partage")
    ouverts = await _prets_ouverts(db, organisation_id)
    lignes = list(
        await db.scalars(
            select(BiblioRecolementLigne)
            .where(
                BiblioRecolementLigne.organisation_id == organisation_id,
                BiblioRecolementLigne.recolement_id == recolement_id, BiblioRecolementLigne.id.in_(ligne_ids),
            )
            # L'ordre des exemplaires est celui des verrous des prêts.
            .order_by(BiblioRecolementLigne.exemplaire_id, BiblioRecolementLigne.id)
            .with_for_update()
        )
    )
    if len(lignes) != len(set(ligne_ids)):
        raise introuvable("Ligne")
    servies: list[int] = []
    for ligne in lignes:
        resultat = resultat_de(ligne, ouverts)
        if decision not in DECISIONS[resultat]:
            raise conflit(
                "DECISION_IMPOSSIBLE",
                f"« {LIBELLES_DECISION[decision]} » ne convient pas à une ligne « {LIBELLES_RESULTAT[resultat]} ».",
            )
        if ligne.decision == decision:
            continue
        servies += await _appliquer(db, organisation_id, user, ligne, decision, ligne.exemplaire_id in ouverts)
        ligne.resultat = resultat
        ligne.decision = decision
    await db.flush()
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="recolement.decider", target_type="recolement",
        target_id=recolement_id, details={"decision": decision, "lignes": sorted(set(ligne_ids))},
    )
    await db.commit()
    return servies


async def clore(db: AsyncSession, organisation_id: int, user: User, recolement_id: int) -> BiblioRecolement:
    """Fige chaque résultat. Ensuite, plus rien ne change dans la campagne."""
    campagne = await _ouverte(db, organisation_id, recolement_id, "exclusif")
    ouverts = await _prets_ouverts(db, organisation_id)
    for ligne in await db.scalars(
        select(BiblioRecolementLigne).where(
            BiblioRecolementLigne.organisation_id == organisation_id,
            BiblioRecolementLigne.recolement_id == recolement_id, BiblioRecolementLigne.resultat.is_(None),
        )
    ):
        ligne.resultat = resultat_de(ligne, ouverts)
    campagne.statut = "CLOS"
    campagne.clos_le = calendrier.maintenant()
    campagne.clos_par = user.id
    await db.flush()
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="recolement.clore", target_type="recolement",
        target_id=recolement_id, details=await compter(db, organisation_id, recolement_id),
    )
    await db.commit()
    return await trouver(db, organisation_id, recolement_id)


# --- Procès-verbal ------------------------------------------------------------


async def proces_verbal(db: AsyncSession, organisation_id: int, recolement_id: int) -> Document:
    campagne = await trouver(db, organisation_id, recolement_id)
    if campagne.statut != "CLOS":
        raise conflit("RECOLEMENT_OUVERT", "Le procès-verbal se produit à la clôture de la campagne.")
    lignes = await lire_lignes(db, organisation_id, recolement_id)
    noms = {
        i: " ".join(p for p in (prenom, nom) if p)
        for i, prenom, nom in (
            await db.execute(select(User.id, User.prenom, User.nom).where(User.id.in_([campagne.ouvert_par, campagne.clos_par])))
        ).all()
    }
    document = Document(
        "Procès-verbal de récolement",
        f"{campagne.libelle}\nOuvert le {jour(campagne.ouvert_le, heure=True)} par {noms.get(campagne.ouvert_par, '')}, "
        f"clos le {jour(campagne.clos_le, heure=True)} par {noms.get(campagne.clos_par, '')}",
        await identite(db, organisation_id),
    )
    compte = Counter(resultat for _, resultat in lignes)
    attendus = sum(ligne.attendu for ligne, _ in lignes)
    document.intertitre("Totaux")
    document.tableau(
        (("Constat", 3), ("Nombre", 1)),
        [("Livres attendus", attendus), *((LIBELLES_RESULTAT[r], compte.get(r, 0)) for r in DECISIONS)],
    )
    for resultat, possibles in DECISIONS.items():
        concernees = [ligne for ligne, r in lignes if r == resultat]
        if not possibles or not concernees:
            continue
        document.intertitre(f"{LIBELLES_RESULTAT[resultat]} ({len(concernees)})")
        document.tableau(
            (("Code", 1.1), ("Titre", 3.4), ("Prévu", 1.9), ("Trouvé", 1.9), ("Décision", 1.6)),
            [
                (
                    ligne.exemplaire.code_inventaire if ligne.exemplaire else ligne.code_scanne,
                    ligne.exemplaire.ouvrage.titre if ligne.exemplaire else "",
                    ligne.emplacement_attendu.libelle if ligne.emplacement_attendu else "",
                    ligne.emplacement_scanne.libelle if ligne.emplacement_scanne else "",
                    LIBELLES_DECISION.get(ligne.decision or "", "Sans décision"),
                )
                for ligne in concernees
            ],
        )
    document.signatures("Le gestionnaire de la bibliothèque", "Le responsable")
    return document

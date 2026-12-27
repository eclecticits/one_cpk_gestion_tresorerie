"""Ouvrages et exemplaires : création, modification, recherche, retrait."""

from __future__ import annotations

from datetime import datetime, timezone

from rapidfuzz import fuzz
from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.requisition import Requisition
from app.models.user import User

from ..audit import journaliser
from ..erreurs import conflit, introuvable, invalide
from ..models import (
    PRET_OUVERT, RESERVATION_ACTIVE, BiblioDomaine, BiblioExemplaire, BiblioOuvrage, BiblioPret, BiblioReservation, BiblioVisite,
)
from . import calendrier, codes, couvertures
from .reglages import initialiser, reserver_numeros, trouver_domaine, trouver_emplacement

SEUIL_TITRE_PROCHE = 88
#: De la plus utile au lecteur à la moins utile : résume plusieurs exemplaires en un mot.
ORDRE_DISPONIBILITE = ("DISPONIBLE", "SUR_PLACE", "RESERVE", "PRETE", "EN_REPARATION", "PERDU", "RETIRE")


# --- Disponibilité ------------------------------------------------------------


def disponibilite(exemplaire: BiblioExemplaire, ouvrage: BiblioOuvrage) -> str:
    """Calculée, jamais stockée. `prete` et `reserve` sont posés à la lecture par `_situer`."""
    if exemplaire.statut != "EN_SERVICE":
        return exemplaire.statut
    if exemplaire.prete:
        return "PRETE"
    if exemplaire.reserve:
        return "RESERVE"
    if not exemplaire.pret_autorise or ouvrage.type_ouvrage == "REFERENCE" or ouvrage.format == "ELECTRONIQUE":
        return "SUR_PLACE"
    return "DISPONIBLE"


def meilleur_exemplaire(ouvrage: BiblioOuvrage) -> BiblioExemplaire | None:
    """L'exemplaire à indiquer au lecteur : le plus accessible, puis le plus ancien."""
    presents = [e for e in ouvrage.exemplaires if e.statut != "RETIRE"]
    return min(presents, key=lambda e: ORDRE_DISPONIBILITE.index(disponibilite(e, ouvrage)), default=None)


def disponibilite_ouvrage(ouvrage: BiblioOuvrage) -> str:
    exemplaire = meilleur_exemplaire(ouvrage)
    if exemplaire is not None:
        return disponibilite(exemplaire, ouvrage)
    # Un livre électronique se lit sur le poste de la salle, même sans exemplaire.
    return "SUR_PLACE" if ouvrage.format == "ELECTRONIQUE" else "RETIRE"


def _existe_exemplaire(*conditions):
    return (
        select(BiblioExemplaire.id)
        .where(BiblioExemplaire.ouvrage_id == BiblioOuvrage.id, *conditions)
        .correlate(BiblioOuvrage)
        .exists()
    )


def clause_disponible():
    """Version SQL de « au moins un exemplaire DISPONIBLE »."""
    return (
        (BiblioOuvrage.type_ouvrage != "REFERENCE")
        & (BiblioOuvrage.format != "ELECTRONIQUE")
        & _existe_exemplaire(
            BiblioExemplaire.statut == "EN_SERVICE",
            BiblioExemplaire.pret_autorise.is_(True),
            BiblioExemplaire.id.not_in(select(BiblioPret.exemplaire_id).where(BiblioPret.statut.in_(PRET_OUVERT))),
            BiblioExemplaire.id.not_in(
                select(BiblioReservation.exemplaire_id).where(BiblioReservation.exemplaire_id.is_not(None))
            ),
        )
    )


def clause_au_catalogue():
    """Ce que voit le public : au moins un exemplaire non retiré, ou un livre électronique."""
    return or_(BiblioOuvrage.format == "ELECTRONIQUE", _existe_exemplaire(BiblioExemplaire.statut != "RETIRE"))


# --- Lecture ------------------------------------------------------------------

_CHARGEMENTS = (
    selectinload(BiblioOuvrage.domaine),
    selectinload(BiblioOuvrage.exemplaires).selectinload(BiblioExemplaire.emplacement),
)


def _isbn_ou_none(valeur: str) -> str | None:
    try:
        return codes.normaliser_isbn(valeur)
    except ValueError:
        return None


async def _situer(db: AsyncSession, organisation_id: int, ouvrages: list[BiblioOuvrage]) -> None:
    """Pose sur chaque exemplaire s'il est prêté ou mis de côté en ce moment."""
    exemplaires = {e.id: e for o in ouvrages for e in o.exemplaires}
    if not exemplaires:
        return
    prets = set(
        await db.scalars(
            select(BiblioPret.exemplaire_id).where(
                BiblioPret.organisation_id == organisation_id,
                BiblioPret.exemplaire_id.in_(exemplaires),
                BiblioPret.statut.in_(PRET_OUVERT),
            )
        )
    )
    de_cote = set(
        await db.scalars(
            select(BiblioReservation.exemplaire_id).where(
                BiblioReservation.organisation_id == organisation_id, BiblioReservation.exemplaire_id.in_(exemplaires)
            )
        )
    )
    for identifiant, exemplaire in exemplaires.items():
        exemplaire.prete = identifiant in prets
        exemplaire.reserve = identifiant in de_cote


async def chercher_ouvrages(
    db: AsyncSession,
    organisation_id: int,
    *,
    q: str | None = None,
    domaine_id: int | None = None,
    type_ouvrage: str | None = None,
    format: str | None = None,
    disponible: bool | None = None,
    public: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[BiblioOuvrage], int]:
    """Mots dans n'importe quel ordre, sans accents ; les titres qui commencent ainsi d'abord."""
    conditions = [BiblioOuvrage.organisation_id == organisation_id]
    ordre = [BiblioOuvrage.titre, BiblioOuvrage.id]
    recherche = (q or "").strip()
    if recherche:
        cherches = codes.mots(recherche)
        par_mots = [BiblioOuvrage.recherche.ilike(f"%{mot}%") for mot in cherches]
        alternatives = []
        if par_mots:
            condition = par_mots[0]
            for suivante in par_mots[1:]:
                condition = condition & suivante
            alternatives.append(condition)
            ordre.insert(0, case((BiblioOuvrage.recherche.ilike(" ".join(cherches) + "%"), 0), else_=1))
        isbn = _isbn_ou_none(recherche)
        if isbn:
            alternatives.append(BiblioOuvrage.isbn13 == isbn)
        if not public:
            lecture = codes.lire_code(recherche)
            if lecture and lecture[0] == "code":
                alternatives.append(_existe_exemplaire(BiblioExemplaire.code_inventaire == lecture[1]))
            alternatives.append(
                _existe_exemplaire(func.upper(BiblioExemplaire.cote) == " ".join(recherche.upper().split()))
            )
        if not alternatives:
            return [], 0
        conditions.append(or_(*alternatives))
    if domaine_id is not None:
        conditions.append(BiblioOuvrage.domaine_id == domaine_id)
    if type_ouvrage:
        conditions.append(BiblioOuvrage.type_ouvrage == type_ouvrage)
    if format:
        conditions.append(BiblioOuvrage.format == format)
    if disponible is not None:
        conditions.append(clause_disponible() if disponible else ~clause_disponible())
    if public:
        conditions.append(clause_au_catalogue())
    total = await db.scalar(select(func.count(BiblioOuvrage.id)).where(*conditions))
    ouvrages = list(
        await db.scalars(
            select(BiblioOuvrage).where(*conditions).options(*_CHARGEMENTS).order_by(*ordre).limit(limit).offset(offset)
        )
    )
    await _situer(db, organisation_id, ouvrages)
    return ouvrages, int(total or 0)


async def trouver_ouvrage(
    db: AsyncSession, organisation_id: int, ouvrage_id: int, *, public: bool = False
) -> BiblioOuvrage:
    conditions = [BiblioOuvrage.id == ouvrage_id, BiblioOuvrage.organisation_id == organisation_id]
    if public:
        conditions.append(clause_au_catalogue())
    ouvrage = await db.scalar(
        select(BiblioOuvrage).where(*conditions).options(*_CHARGEMENTS).execution_options(populate_existing=True)
    )
    if ouvrage is None:
        raise introuvable("Ouvrage")
    await _situer(db, organisation_id, [ouvrage])
    return ouvrage


async def trouver_exemplaire(
    db: AsyncSession, organisation_id: int, exemplaire_id: int, *, verrouiller: bool = False
) -> BiblioExemplaire:
    requete = select(BiblioExemplaire).where(
        BiblioExemplaire.id == exemplaire_id, BiblioExemplaire.organisation_id == organisation_id
    )
    if verrouiller:
        requete = requete.with_for_update().execution_options(populate_existing=True)
    exemplaire = await db.scalar(requete)
    if exemplaire is None:
        raise introuvable("Exemplaire")
    return exemplaire


async def resoudre_code(db: AsyncSession, organisation_id: int, valeur: str) -> BiblioExemplaire:
    """Exemplaire désigné par une lecture : adresse du QR code, jeton seul ou code d'inventaire."""
    lecture = codes.lire_code(valeur)
    if lecture is None:
        raise introuvable("Code")
    genre, code = lecture
    colonne = BiblioExemplaire.jeton if genre == "jeton" else BiblioExemplaire.code_inventaire
    exemplaire = await db.scalar(
        select(BiblioExemplaire).where(BiblioExemplaire.organisation_id == organisation_id, colonne == code)
    )
    if exemplaire is None:
        raise introuvable("Code")
    return exemplaire


async def verifier(
    db: AsyncSession, organisation_id: int, *, isbn: str | None, titre: str | None
) -> tuple[str | None, BiblioOuvrage | None, list[BiblioOuvrage]]:
    """Avant de cataloguer : l'ISBN normalisé, l'ouvrage qui le porte déjà, et les titres très proches."""
    try:
        isbn13 = codes.normaliser_isbn(isbn)
    except ValueError as exc:
        raise invalide("ISBN_INVALIDE", str(exc)) from exc
    existant = None
    if isbn13:
        existant = await db.scalar(
            select(BiblioOuvrage).where(
                BiblioOuvrage.organisation_id == organisation_id, BiblioOuvrage.isbn13 == isbn13
            )
        )
    proches: list[tuple[float, int]] = []
    cherche = " ".join(codes.mots(titre))
    if existant is None and len(cherche) >= 4:
        lignes = await db.execute(
            select(BiblioOuvrage.id, BiblioOuvrage.titre).where(BiblioOuvrage.organisation_id == organisation_id)
        )
        for identifiant, autre in lignes.all():
            score = fuzz.token_sort_ratio(cherche, " ".join(codes.mots(autre)))
            if score >= SEUIL_TITRE_PROCHE:
                proches.append((-score, identifiant))
    identifiants = [i for _, i in sorted(proches)[:5]]
    trouves = {
        o.id: o
        for o in await db.scalars(
            select(BiblioOuvrage).where(
                BiblioOuvrage.organisation_id == organisation_id, BiblioOuvrage.id.in_(identifiants)
            )
        )
    } if identifiants else {}
    return isbn13, existant, [trouves[i] for i in identifiants if i in trouves]


async def statistiques(db: AsyncSession, organisation_id: int) -> dict:
    ouvrages = await db.scalar(
        select(func.count(BiblioOuvrage.id)).where(BiblioOuvrage.organisation_id == organisation_id)
    )
    par_statut = dict(
        (
            await db.execute(
                select(BiblioExemplaire.statut, func.count(BiblioExemplaire.id))
                .where(BiblioExemplaire.organisation_id == organisation_id)
                .group_by(BiblioExemplaire.statut)
            )
        ).all()
    )
    sans_emplacement = await db.scalar(
        select(func.count(BiblioExemplaire.id)).where(
            BiblioExemplaire.organisation_id == organisation_id,
            BiblioExemplaire.emplacement_id.is_(None),
            BiblioExemplaire.statut != "RETIRE",
        )
    )
    par_domaine = await db.execute(
        select(BiblioDomaine.id, BiblioDomaine.code, BiblioDomaine.libelle, func.count(BiblioOuvrage.id))
        .outerjoin(BiblioOuvrage, BiblioOuvrage.domaine_id == BiblioDomaine.id)
        .where(BiblioDomaine.organisation_id == organisation_id)
        .group_by(BiblioDomaine.id)
        .order_by(BiblioDomaine.ordre, BiblioDomaine.code)
    )
    instant = calendrier.maintenant()
    jour = calendrier.jour_local(instant)
    sortis, retards = (
        await db.execute(
            select(
                func.count(BiblioPret.id),
                func.count(BiblioPret.id).filter(BiblioPret.statut == "EN_COURS", BiblioPret.echeance < instant),
            ).where(BiblioPret.organisation_id == organisation_id, BiblioPret.statut.in_(PRET_OUVERT))
        )
    ).one()
    a_servir = await db.scalar(
        select(func.count(BiblioReservation.id)).where(
            BiblioReservation.organisation_id == organisation_id, BiblioReservation.statut == "DISPONIBLE"
        )
    )
    du_jour, a_verifier = (
        await db.execute(
            select(func.count(BiblioVisite.id), func.count(BiblioVisite.id).filter(BiblioVisite.a_verifier)).where(
                BiblioVisite.organisation_id == organisation_id,
                BiblioVisite.visite_le.between(calendrier.debut_de_journee(jour), calendrier.fin_de_journee(jour)),
            )
        )
    ).one()
    return {
        "livres_sortis": sortis,
        "en_retard": retards,
        "reservations_a_servir": int(a_servir or 0),
        "visites_du_jour": du_jour,
        "visites_a_verifier": a_verifier,
        "ouvrages": int(ouvrages or 0),
        "exemplaires": sum(n for statut, n in par_statut.items() if statut != "RETIRE"),
        "en_service": par_statut.get("EN_SERVICE", 0),
        "en_reparation": par_statut.get("EN_REPARATION", 0),
        "perdus": par_statut.get("PERDU", 0),
        "retires": par_statut.get("RETIRE", 0),
        "sans_emplacement": int(sans_emplacement or 0),
        "domaines": [
            {"id": i, "code": code, "libelle": libelle, "ouvrages": nombre}
            for i, code, libelle, nombre in par_domaine.all()
        ],
    }


# --- Écriture -----------------------------------------------------------------


def _isbn_deja_pris(exc: IntegrityError) -> bool:
    return "uq_biblio_isbn" in str(exc.orig)


async def _conflit_isbn(db: AsyncSession, organisation_id: int, isbn13: str | None):
    autre = await db.scalar(
        select(BiblioOuvrage).where(BiblioOuvrage.organisation_id == organisation_id, BiblioOuvrage.isbn13 == isbn13)
    )
    return conflit(
        "OUVRAGE_EXISTANT",
        f"Cet ISBN est déjà au catalogue : « {autre.titre} ». Ajoutez-lui un exemplaire." if autre
        else "Cet ISBN est déjà au catalogue.",
        ouvrage_id=autre.id if autre else None,
    )


def _actualiser_recherche(ouvrage: BiblioOuvrage) -> None:
    ouvrage.recherche = codes.texte_recherche(
        ouvrage.titre, ouvrage.sous_titre, *(ouvrage.auteurs or []), ouvrage.editeur, *(ouvrage.mots_cles or [])
    )


async def _domaine_utilisable(db: AsyncSession, organisation_id: int, domaine_id: int) -> BiblioDomaine:
    domaine = await trouver_domaine(db, organisation_id, domaine_id)
    if not domaine.actif:
        raise invalide("DOMAINE_INACTIF", f"Le domaine {domaine.code} n'est plus utilisé.")
    return domaine


async def _verifier_rattachements(db: AsyncSession, organisation_id: int, valeurs: dict) -> None:
    if valeurs.get("emplacement_id") is not None:
        await trouver_emplacement(db, organisation_id, valeurs["emplacement_id"])
    if valeurs.get("requisition_id") is not None:
        existe = await db.scalar(
            select(Requisition.id).where(
                Requisition.id == valeurs["requisition_id"], Requisition.organisation_id == organisation_id
            )
        )
        if existe is None:
            raise introuvable("Réquisition")


async def _ajouter_exemplaires(
    db: AsyncSession, organisation_id: int, user: User, ouvrage: BiblioOuvrage, domaine_code: str,
    nombre: int, valeurs: dict,
) -> list[BiblioExemplaire]:
    await _verifier_rattachements(db, organisation_id, valeurs)
    cote = valeurs.pop("cote", None) or codes.proposer_cote(domaine_code, ouvrage.auteurs, ouvrage.titre, ouvrage.annee)
    premier = await reserver_numeros(db, organisation_id, nombre)
    exemplaires = [
        BiblioExemplaire(
            organisation_id=organisation_id,
            ouvrage_id=ouvrage.id,
            code_inventaire=codes.code_inventaire(premier + rang),
            jeton=codes.nouveau_jeton(),
            cote=cote,
            **valeurs,
        )
        for rang in range(nombre)
    ]
    db.add_all(exemplaires)
    await db.flush()
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="exemplaire.creer",
        target_type="ouvrage", target_id=ouvrage.id,
        details={"codes": [e.code_inventaire for e in exemplaires], "cote": cote},
    )
    return exemplaires


async def creer_ouvrage(
    db: AsyncSession, organisation_id: int, user: User, valeurs: dict, *, nombre: int = 0, exemplaire: dict | None = None
) -> BiblioOuvrage:
    """Fiche et exemplaires dans une seule transaction."""
    await initialiser(db, organisation_id)
    domaine = await _domaine_utilisable(db, organisation_id, valeurs["domaine_id"])
    domaine_code = domaine.code
    ouvrage = BiblioOuvrage(organisation_id=organisation_id, **valeurs)
    _actualiser_recherche(ouvrage)
    db.add(ouvrage)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if _isbn_deja_pris(exc):
            raise await _conflit_isbn(db, organisation_id, valeurs.get("isbn13")) from exc
        raise
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="ouvrage.creer",
        target_type="ouvrage", target_id=ouvrage.id, details={"titre": ouvrage.titre, "isbn13": ouvrage.isbn13},
    )
    if nombre:
        await _ajouter_exemplaires(db, organisation_id, user, ouvrage, domaine_code, nombre, dict(exemplaire or {}))
    await db.commit()
    return await trouver_ouvrage(db, organisation_id, ouvrage.id)


async def modifier_ouvrage(
    db: AsyncSession, organisation_id: int, user: User, ouvrage_id: int, changements: dict
) -> BiblioOuvrage:
    ouvrage = await trouver_ouvrage(db, organisation_id, ouvrage_id)
    if "domaine_id" in changements and changements["domaine_id"] != ouvrage.domaine_id:
        await _domaine_utilisable(db, organisation_id, changements["domaine_id"])
    modifies = {cle: valeur for cle, valeur in changements.items() if getattr(ouvrage, cle) != valeur}
    if not modifies:
        return ouvrage
    if modifies.get("type_ouvrage") == "REFERENCE" or modifies.get("format") == "ELECTRONIQUE":
        from .reservations import verrouiller_ouvrages

        await verrouiller_ouvrages(db, organisation_id, {ouvrage_id})
        attendu = await db.scalar(
            select(BiblioReservation.id).where(
                BiblioReservation.organisation_id == organisation_id, BiblioReservation.ouvrage_id == ouvrage_id,
                BiblioReservation.statut.in_(RESERVATION_ACTIVE),
            ).limit(1)
        )
        if attendu is not None:
            raise conflit(
                "RESERVATIONS_ACTIVES", "Des lecteurs ont réservé cet ouvrage : annulez d'abord leurs réservations."
            )
    for cle, valeur in modifies.items():
        setattr(ouvrage, cle, valeur)
    _actualiser_recherche(ouvrage)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if _isbn_deja_pris(exc):
            raise await _conflit_isbn(db, organisation_id, changements.get("isbn13")) from exc
        raise
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="ouvrage.modifier",
        target_type="ouvrage", target_id=ouvrage_id, details=modifies,
    )
    await db.commit()
    return await trouver_ouvrage(db, organisation_id, ouvrage_id)


async def _servir_et_relire(db: AsyncSession, organisation_id: int, ouvrage_id: int) -> tuple[BiblioOuvrage, list[int]]:
    """Un exemplaire a pu se libérer : la file est servie avant de valider."""
    from .reservations import servir_file

    servies = await servir_file(db, organisation_id, ouvrage_id)
    await db.commit()
    return await trouver_ouvrage(db, organisation_id, ouvrage_id), servies


async def ajouter_exemplaires(
    db: AsyncSession, organisation_id: int, user: User, ouvrage_id: int, nombre: int, valeurs: dict
) -> tuple[BiblioOuvrage, list[int]]:
    ouvrage = await trouver_ouvrage(db, organisation_id, ouvrage_id)
    await _ajouter_exemplaires(db, organisation_id, user, ouvrage, ouvrage.domaine.code, nombre, dict(valeurs))
    return await _servir_et_relire(db, organisation_id, ouvrage_id)


async def _refuser_si_prete(db: AsyncSession, organisation_id: int, exemplaire_id: int) -> None:
    ouvert = await db.scalar(
        select(BiblioPret.id).where(
            BiblioPret.organisation_id == organisation_id, BiblioPret.exemplaire_id == exemplaire_id,
            BiblioPret.statut.in_(PRET_OUVERT),
        )
    )
    if ouvert is not None:
        raise conflit(
            "EXEMPLAIRE_DEJA_PRETE",
            "Ce livre est prêté : enregistrez son retour, ou ouvrez un dossier de perte depuis le prêt.",
        )


async def modifier_exemplaire(
    db: AsyncSession, organisation_id: int, user: User, exemplaire_id: int, changements: dict
) -> tuple[BiblioOuvrage, list[int]]:
    from .reservations import remettre_en_attente

    exemplaire = await trouver_exemplaire(db, organisation_id, exemplaire_id, verrouiller=True)
    if exemplaire.statut == "RETIRE":
        raise conflit("EXEMPLAIRE_RETIRE", "Cet exemplaire est retiré : sa fiche n'est plus modifiable.")
    await _verifier_rattachements(db, organisation_id, changements)
    modifies = {cle: valeur for cle, valeur in changements.items() if getattr(exemplaire, cle) != valeur}
    if "statut" in modifies:
        if exemplaire.statut == "PERDU":
            raise conflit("EXEMPLAIRE_PERDU", "Livre retrouvé ? Enregistrez-le dans l'onglet Rendre du comptoir.")
        await _refuser_si_prete(db, organisation_id, exemplaire_id)
    if modifies:
        for cle, valeur in modifies.items():
            setattr(exemplaire, cle, valeur)
        await journaliser(
            db, organisation_id=organisation_id, user_id=user.id, action="exemplaire.modifier",
            target_type="exemplaire", target_id=exemplaire_id,
            details={"code": exemplaire.code_inventaire, **modifies},
        )
        if exemplaire.statut != "EN_SERVICE" or not exemplaire.pret_autorise:
            await remettre_en_attente(db, organisation_id, exemplaire_id)
    return await _servir_et_relire(db, organisation_id, exemplaire.ouvrage_id)


async def retirer_exemplaire(
    db: AsyncSession, organisation_id: int, user: User, exemplaire_id: int, motif: str
) -> tuple[BiblioOuvrage, list[int]]:
    """L'exemplaire sort du fonds mais reste en base, avec son historique."""
    from .reservations import remettre_en_attente

    exemplaire = await trouver_exemplaire(db, organisation_id, exemplaire_id, verrouiller=True)
    if exemplaire.statut == "RETIRE":
        raise conflit("EXEMPLAIRE_RETIRE", "Cet exemplaire est déjà retiré.")
    await _refuser_si_prete(db, organisation_id, exemplaire_id)
    ancien = exemplaire.statut
    exemplaire.statut = "RETIRE"
    exemplaire.motif_retrait = motif
    exemplaire.retire_le = datetime.now(timezone.utc)
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="exemplaire.retirer",
        target_type="exemplaire", target_id=exemplaire_id,
        details={"code": exemplaire.code_inventaire, "motif": motif, "ancien_statut": ancien},
    )
    await remettre_en_attente(db, organisation_id, exemplaire_id)
    return await _servir_et_relire(db, organisation_id, exemplaire.ouvrage_id)


async def changer_couverture(
    db: AsyncSession, organisation_id: int, user: User, ouvrage_id: int, contenu: bytes
) -> BiblioOuvrage:
    from fastapi.concurrency import run_in_threadpool

    ouvrage = await trouver_ouvrage(db, organisation_id, ouvrage_id)
    image = await run_in_threadpool(couvertures.preparer, contenu)
    ancienne = ouvrage.couverture_chemin
    nouvelle = await run_in_threadpool(couvertures.ecrire, organisation_id, ouvrage_id, image)
    try:
        ouvrage.couverture_chemin = nouvelle
        await journaliser(
            db, organisation_id=organisation_id, user_id=user.id, action="ouvrage.couverture",
            target_type="ouvrage", target_id=ouvrage_id,
        )
        await db.commit()
    except Exception:
        couvertures.supprimer(nouvelle)
        raise
    couvertures.supprimer(ancienne)
    return await trouver_ouvrage(db, organisation_id, ouvrage_id)

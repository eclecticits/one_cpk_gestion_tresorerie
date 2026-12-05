"""Où va l'argent d'une note à plusieurs lignes : la ventilation par ligne.

Une note de deux lignes, 100 sur un poste et 400 sur un autre, reçoit 310 : la
personne a payé 50 sur la première et 260 sur la seconde. La note ne retient
que 310. Chaque versement retient donc, en plus, sa part sur chaque ligne
(`EncaissementArticleReglement`), et tout ce qui lit « payé par ligne » — le
budget, le reçu, l'export, la Situation des membres — passe par ici. Une seule
règle, au lieu d'une par écran.

La règle :
  - un versement dont la caisse a dit où il allait (SAISIE) porte ces parts ;
  - sinon, il paie la ligne la plus ancienne d'abord (exercice, puis ordre de
    la note) — l'ordre de la Situation des membres et de l'annulation du reste
    dû (AUTO) ;
  - l'argent que rien ne ventile (avance reportée d'une autre note, versement
    dont la ligne a été remplacée par un réimport) suit la même règle, après
    les parts connues.

Montants dans l'unité de la note : des dollars, même payés en francs.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.encaissement import Encaissement, EncaissementArticle, EncaissementArticleReglement
from app.models.payment_history import PaymentHistory

CENTIME = Decimal("0.01")
ZERO = Decimal("0.00")
#: Écart d'arrondi toléré entre la somme des parts saisies et le versement.
TOLERANCE = Decimal("0.01")

ORIGINE_SAISIE = "SAISIE"
ORIGINE_AUTO = "AUTO"
VERSEMENT_ACTIF = "ACTIF"


def _argent(valeur) -> Decimal:
    return Decimal(str(valeur or 0)).quantize(CENTIME)


@dataclass(frozen=True)
class Ligne:
    id: uuid.UUID
    montant: Decimal
    budget_poste_id: int | None
    exercice: int
    sort_order: int


def lignes_de_la_note(articles: Iterable[EncaissementArticle], exercice_note: int) -> list[Ligne]:
    """Les lignes qui se paient, dans l'ordre où la règle par défaut les règle.

    Une ligne à zéro ne reçoit rien. Le tri est stable : à exercice égal,
    l'ordre de la note.
    """
    lignes = [
        Ligne(
            id=a.id,
            montant=_argent(a.montant),
            budget_poste_id=a.budget_poste_id,
            exercice=int(a.exercice or exercice_note or 0),
            sort_order=int(a.sort_order or 0),
        )
        for a in articles
        if _argent(a.montant) > 0
    ]
    return sorted(lignes, key=lambda ligne: (ligne.exercice, ligne.sort_order))


def exercice_de(note: Encaissement) -> int:
    return int(note.exercice or (note.date_encaissement.year if note.date_encaissement else 0) or 0)


def _remplir_dans_l_ordre(
    lignes: list[Ligne], paye: dict[uuid.UUID, Decimal], montant: Decimal
) -> tuple[dict[uuid.UUID, Decimal], Decimal]:
    """Place `montant` sur les restes des lignes, la plus ancienne d'abord.

    Rend les parts et ce qui n'a trouvé aucune place (note payée au-delà de
    ses lignes).
    """
    parts: dict[uuid.UUID, Decimal] = {}
    a_placer = montant
    for ligne in lignes:
        if a_placer <= 0:
            break
        reste = ligne.montant - paye.get(ligne.id, ZERO)
        if reste <= 0:
            continue
        part = min(reste, a_placer)
        parts[ligne.id] = part
        a_placer -= part
    return parts, a_placer


def paye_par_ligne(
    lignes: list[Ligne],
    montant_paye_note: Decimal,
    versements: Iterable[Mapping[uuid.UUID, Decimal]],
) -> dict[uuid.UUID, Decimal]:
    """Le payé de chaque ligne.

    `versements` : les parts connues de chaque versement actif, du plus ancien
    au plus récent, déjà ramenées au montant actuel du versement. Ce qui reste
    du payé de la note après elles suit la règle par défaut. Une part qui
    dépasserait le reste de sa ligne n'y entre que jusqu'au reste : l'excédent
    rejoint l'argent non ventilé.
    """
    paye: dict[uuid.UUID, Decimal] = {ligne.id: ZERO for ligne in lignes}
    montant_ligne = {ligne.id: ligne.montant for ligne in lignes}
    total_paye = max(_argent(montant_paye_note), ZERO)
    place = ZERO
    for parts in versements:
        for article_id, montant in parts.items():
            if article_id not in paye or place >= total_paye:
                continue
            entre = min(_argent(montant), montant_ligne[article_id] - paye[article_id], total_paye - place)
            if entre <= 0:
                continue
            paye[article_id] += entre
            place += entre
    complement, _excedent = _remplir_dans_l_ordre(lignes, paye, total_paye - place)
    for article_id, part in complement.items():
        paye[article_id] += part
    return paye


def ventiler(
    lignes: list[Ligne],
    deja_paye: Mapping[uuid.UUID, Decimal],
    montant: Decimal,
    saisie: Mapping[uuid.UUID, Decimal] | None = None,
) -> dict[uuid.UUID, Decimal]:
    """Les parts d'un nouveau versement de `montant` sur les lignes.

    Sans saisie : la ligne la plus ancienne d'abord. Avec : les parts saisies,
    contrôlées — chaque ligne de la note, jamais au-delà de son reste, et leur
    somme égale au versement.
    """
    montant = _argent(montant)
    if not saisie:
        parts, _ = _remplir_dans_l_ordre(lignes, dict(deja_paye), montant)
        return parts

    par_id = {ligne.id: ligne for ligne in lignes}
    parts: dict[uuid.UUID, Decimal] = {}
    for article_id, valeur in saisie.items():
        part = _argent(valeur)
        if part < 0:
            raise HTTPException(status_code=400, detail="Une part par ligne ne peut pas être négative.")
        if part == 0:
            continue
        ligne = par_id.get(article_id)
        if ligne is None:
            raise HTTPException(status_code=400, detail="Une part désigne une ligne qui n'est pas sur cette note.")
        reste = ligne.montant - _argent(deja_paye.get(article_id, ZERO))
        if part - reste > TOLERANCE:
            raise HTTPException(
                status_code=400,
                detail=f"La part de {part} dépasse le reste de la ligne ({max(reste, ZERO)}).",
            )
        parts[article_id] = part
    somme = sum(parts.values(), ZERO)
    if abs(somme - montant) > TOLERANCE:
        raise HTTPException(
            status_code=400,
            detail=f"Les parts par ligne totalisent {somme} pour un versement de {montant}.",
        )
    return parts


def postes_des_parts(
    lignes: list[Ligne],
    parts: Mapping[uuid.UUID, Decimal],
    montant: Decimal,
    poste_par_defaut: int | None,
) -> list[tuple[int, Decimal]]:
    """Le versement par poste, à partir de ses parts par ligne.

    Aucun prorata, donc aucun arrondi : chaque part va entière au poste de sa
    ligne. Ce que les lignes n'ont pas absorbé (note payée au-delà de ses
    lignes) va au poste de l'en-tête, à défaut au poste qui reçoit le plus. La
    somme vaut toujours le versement.
    """
    par_id = {ligne.id: ligne for ligne in lignes}
    cumul: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for article_id, part in parts.items():
        ligne = par_id.get(article_id)
        poste = (ligne.budget_poste_id if ligne else None) or poste_par_defaut
        if poste is not None and part > 0:
            cumul[poste] += part
    hors_lignes = _argent(montant) - sum(parts.values(), ZERO)
    if hors_lignes > 0:
        cible = poste_par_defaut if poste_par_defaut is not None else (
            max(cumul, key=lambda p: cumul[p]) if cumul else None
        )
        if cible is not None:
            cumul[cible] += hors_lignes
    return [(poste, montant) for poste, montant in sorted(cumul.items()) if montant > 0]


# ---------------------------------------------------------------------------
# Lecture en base
# ---------------------------------------------------------------------------


def montant_note_du_versement(note: Encaissement, versement_montant: Decimal) -> Decimal:
    """Le versement dans l'unité de la note (cf. `facteur_devise`)."""
    from app.services.encaissement_payments import facteur_devise

    facteur = facteur_devise(note)
    montant = _argent(versement_montant)
    return _argent(montant / facteur) if facteur != 1 else montant


async def parts_des_versements(
    db: AsyncSession, versement_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, dict[uuid.UUID, Decimal]]:
    """Les parts enregistrées de chaque versement : {versement: {ligne: montant}}."""
    ids = list(versement_ids)
    if not ids:
        return {}
    res = await db.execute(
        select(
            EncaissementArticleReglement.payment_history_id,
            EncaissementArticleReglement.article_id,
            EncaissementArticleReglement.montant,
        ).where(EncaissementArticleReglement.payment_history_id.in_(ids))
    )
    parts: dict[uuid.UUID, dict[uuid.UUID, Decimal]] = defaultdict(dict)
    for versement_id, article_id, montant in res.all():
        parts[versement_id][article_id] = _argent(montant)
    return dict(parts)


def _ramener(parts: Mapping[uuid.UUID, Decimal], plafond: Decimal) -> dict[uuid.UUID, Decimal]:
    """Les parts d'un versement réduit depuis (avance reportée) : à proportion."""
    somme = sum(parts.values(), ZERO)
    if somme <= plafond or somme <= 0:
        return dict(parts)
    ramenees = {k: _argent(v * plafond / somme) for k, v in parts.items()}
    ecart = plafond - sum(ramenees.values(), ZERO)
    if ecart and ramenees:
        plus_grosse = max(ramenees, key=lambda k: ramenees[k])
        ramenees[plus_grosse] += ecart
    return ramenees


async def payes_par_article(
    db: AsyncSession, note_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, Decimal]:
    """Le payé de chaque ligne des notes données : {ligne: montant}.

    Lecture groupée : trois requêtes, quel que soit le nombre de notes.
    """
    ids = list(dict.fromkeys(note_ids))
    if not ids:
        return {}
    notes = {
        note.id: note
        for note in (await db.execute(select(Encaissement).where(Encaissement.id.in_(ids)))).scalars().all()
    }
    articles_par_note: dict[uuid.UUID, list[EncaissementArticle]] = defaultdict(list)
    for article in (
        await db.execute(select(EncaissementArticle).where(EncaissementArticle.encaissement_id.in_(ids)))
    ).scalars().all():
        articles_par_note[article.encaissement_id].append(article)
    versements_par_note: dict[uuid.UUID, list[PaymentHistory]] = defaultdict(list)
    for versement in (
        await db.execute(
            select(PaymentHistory)
            .where(PaymentHistory.encaissement_id.in_(ids), PaymentHistory.statut == VERSEMENT_ACTIF)
            .order_by(PaymentHistory.date_paiement, PaymentHistory.created_at, PaymentHistory.id)
        )
    ).scalars().all():
        versements_par_note[versement.encaissement_id].append(versement)
    parts = await parts_des_versements(
        db, [v.id for versements in versements_par_note.values() for v in versements]
    )

    resultat: dict[uuid.UUID, Decimal] = {}
    for note_id, note in notes.items():
        lignes = lignes_de_la_note(articles_par_note.get(note_id, []), exercice_de(note))
        connues = [
            _ramener(parts[v.id], montant_note_du_versement(note, v.montant))
            for v in versements_par_note.get(note_id, [])
            if v.id in parts
        ]
        resultat.update(paye_par_ligne(lignes, _argent(note.montant_paye), connues))
    return resultat


async def restes_par_poste(
    db: AsyncSession, *, note: Encaissement, poste_par_defaut: int | None
) -> list[tuple[int, Decimal]] | None:
    """Le reste dû de la note, poste par poste : le reste réel de chaque ligne.

    `None` si les lignes ne rendent pas compte de la note (leur reste ne vaut
    pas celui de la note) : l'appelant garde alors la proportion des montants.
    """
    articles = (
        await db.execute(select(EncaissementArticle).where(EncaissementArticle.encaissement_id == note.id))
    ).scalars().all()
    lignes = lignes_de_la_note(articles, exercice_de(note))
    if len(lignes) < 2:
        return None
    payes = await payes_par_article(db, [note.id])
    cumul: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for ligne in lignes:
        poste = ligne.budget_poste_id or poste_par_defaut
        reste = ligne.montant - payes.get(ligne.id, ZERO)
        if poste is None or reste <= 0:
            continue
        cumul[poste] += reste
    reste_note = _argent(note.montant_total) - _argent(note.montant_paye)
    if abs(sum(cumul.values(), ZERO) - reste_note) > TOLERANCE:
        return None
    return [(poste, montant) for poste, montant in sorted(cumul.items()) if montant > 0]


async def preparer_ventilation(
    db: AsyncSession,
    *,
    note: Encaissement,
    montant: Decimal,
    saisie: Mapping[uuid.UUID, Decimal] | None = None,
) -> tuple[list[Ligne], dict[uuid.UUID, Decimal]]:
    """Les lignes de la note et les parts d'un nouveau versement de `montant`.

    À appeler AVANT d'ajouter le versement : le déjà-payé est lu en base.
    """
    articles = (
        await db.execute(
            select(EncaissementArticle).where(
                EncaissementArticle.encaissement_id == note.id,
                EncaissementArticle.organisation_id == note.organisation_id,
            )
        )
    ).scalars().all()
    lignes = lignes_de_la_note(articles, exercice_de(note))
    if saisie and len(lignes) < 1:
        raise HTTPException(status_code=400, detail="Cette note n'a pas de ligne à ventiler.")
    deja = await payes_par_article(db, [note.id]) if lignes else {}
    return lignes, ventiler(lignes, deja, montant, saisie)


def enregistrer_parts(
    db: AsyncSession,
    *,
    organisation_id: int,
    versement_id: uuid.UUID,
    lignes: list[Ligne],
    parts: Mapping[uuid.UUID, Decimal],
    saisie: bool,
) -> None:
    """Garde les parts d'un versement. Une note d'une seule ligne n'en a pas
    besoin : tout son argent y va, il n'y a rien à retenir."""
    if len(lignes) < 2:
        return
    origine = ORIGINE_SAISIE if saisie else ORIGINE_AUTO
    for article_id, montant in parts.items():
        if montant > 0:
            db.add(
                EncaissementArticleReglement(
                    organisation_id=organisation_id,
                    payment_history_id=versement_id,
                    article_id=article_id,
                    montant=montant,
                    origine=origine,
                )
            )

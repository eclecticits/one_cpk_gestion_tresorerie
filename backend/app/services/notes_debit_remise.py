"""Annuler le reste dû d'une note après réclamation.

Un membre conteste une partie de sa note, ou la caisse a mal saisi : la note est
partiellement payée et ce qui reste ne doit plus être réclamé. Annuler toute la
note effacerait aussi les versements ; annuler le reste ramène seulement la note
à ce qui a été payé.

Chaque ligne de la note est ramenée à ce qui a été payé SUR ELLE
(`encaissement_ventilation`) : si la caisse a réparti un versement à la main,
c'est son reste à elle qu'on retire, pas celui de la dernière ligne. La
Situation et le Tableau voient ainsi chaque nature soldée.

Ce que l'annulation entraîne :
  - la note est soldée : statut « complet » ;
  - ses reports en arriérés s'éteignent, comme pour une note annulée ;
  - l'écriture de créance suit le nouveau total (`synchroniser_creance_note`) ;
  - un réimport ne l'actualise plus, pour ne pas faire renaître la dette.

Aucun mouvement de caisse ni de banque : il n'y a pas d'argent en jeu. Annuler
ensuite un versement de la note fait réapparaître un reste dû de ce montant.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.encaissement import Encaissement, EncaissementArticle
from app.modules.comptabilite.services.creances_service import synchroniser_creance_note
from app.services.audit_service import log_action
from app.services.encaissement_ventilation import payes_par_article
from app.services.report_creances import SEUIL_RESTE, annuler_reports_encaissement

CENT = Decimal("0.01")


def _argent(valeur) -> Decimal:
    return Decimal(str(valeur or 0)).quantize(CENT)


def _texte_montant(valeur: Decimal) -> str:
    return f"{valeur:,.2f}".replace(",", " ")


async def annuler_reste_du(
    db: AsyncSession,
    *,
    organisation_id: int,
    encaissement_id: uuid.UUID,
    motif: str,
    user_id: uuid.UUID | None,
    ip_address: str | None = None,
) -> Encaissement:
    texte_motif = " ".join((motif or "").split())
    if len(texte_motif) < 3:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Le motif est obligatoire.")
    note = (
        await db.execute(
            select(Encaissement)
            .where(
                Encaissement.id == encaissement_id,
                Encaissement.organisation_id == organisation_id,
                Encaissement.is_deleted.is_(False),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if note is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Encaissement non trouvé")
    if note.est_proforma:
        raise HTTPException(status_code=400, detail="Une pro forma ne porte pas de dette.")
    if (note.statut_operation or "ACTIVE").upper() == "ANNULEE":
        raise HTTPException(status_code=400, detail="Cette opération est annulée.")

    total = _argent(note.montant_total)
    paye = _argent(note.montant_paye)
    reste = total - paye
    if reste < SEUIL_RESTE:
        raise HTTPException(status_code=400, detail="Il ne reste rien à payer sur cette note.")
    if paye <= 0:
        raise HTTPException(
            status_code=400,
            detail="Rien n'a été payé sur cette note : annulez l'opération entière plutôt que son reste.",
        )

    articles = list(
        (
            await db.execute(
                select(EncaissementArticle)
                .where(
                    EncaissementArticle.encaissement_id == note.id,
                    EncaissementArticle.organisation_id == organisation_id,
                )
                .order_by(EncaissementArticle.sort_order, EncaissementArticle.created_at)
            )
        ).scalars().all()
    )
    exercice_note = note.exercice or (note.date_encaissement.year if note.date_encaissement else None) or 0
    # Même ordre que la Situation (stable par exercice) : on réduit en partant de la fin.
    ordre = sorted(articles, key=lambda a: int(a.exercice or exercice_note))
    avant = [
        {"id": str(a.id), "libelle": a.libelle, "categorie": a.categorie, "exercice": a.exercice, "montant": str(_argent(a.montant))}
        for a in ordre
    ]
    paye_lignes = await payes_par_article(db, [note.id])
    a_retirer = reste
    for article in reversed(ordre):
        if a_retirer <= 0:
            break
        montant = _argent(article.montant)
        retrait = min(max(montant - paye_lignes.get(article.id, Decimal("0")), Decimal("0")), a_retirer)
        if retrait <= 0:
            continue
        article.montant = montant - retrait
        quantite = Decimal(str(article.quantite or 1))
        article.prix_unitaire = (article.montant / quantite).quantize(CENT) if quantite > 0 else article.montant
        mention = f"Reste annulé : {_texte_montant(retrait)} ({texte_motif})"
        article.description = f"{article.description}\n{mention}" if article.description else mention
        a_retirer -= retrait

    note.montant = paye
    note.montant_total = paye
    note.statut_paiement = "complet"
    note.reste_annule_montant = _argent(note.reste_annule_montant) + reste
    note.reste_annule_le = datetime.now(timezone.utc)
    note.reste_annule_par_id = user_id
    note.reste_annule_motif = texte_motif[:2000]
    await db.flush()

    # Plus rien n'est dû : les arriérés reportés s'éteignent, comme pour une note annulée.
    await annuler_reports_encaissement(db, organisation_id=organisation_id, encaissement_id=note.id, user_id=user_id)
    await synchroniser_creance_note(db, organisation_id=organisation_id, encaissement_id=note.id, user_id=user_id)
    await log_action(
        db,
        user_id=user_id,
        action="NOTE_RESTE_DU_ANNULE",
        target_table="encaissements",
        target_id=str(note.id),
        old_value={"montant_total": str(total), "montant_paye": str(paye), "articles": avant},
        new_value={
            "montant_total": str(paye),
            "reste_annule": str(reste),
            "motif": texte_motif,
            "articles": [{"id": str(a.id), "montant": str(_argent(a.montant))} for a in ordre],
        },
        ip_address=ip_address,
    )
    await db.flush()
    return note

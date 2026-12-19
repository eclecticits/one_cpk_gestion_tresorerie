"""Retour au Tableau après une interruption.

Trois chemins mènent un membre « de retour » :
- reconnu d'office : un expert inactif (fichier des personnes physiques ou
  déclaration) qui a soldé sa cotisation de l'exercice (arriérés compris s'il en
  a, attestation comptable comprise) ; l'année de retour est celle de cet exercice ;
- une sortie (omis, démissionnaire, radié) qui reçoit une date de retour ;
- une réactivation (statut « Actif » déclaré) qui dit depuis quand le membre
  était inactif.

Pour une sortie ou une réactivation, l'interruption ne compte qu'à partir de
`retour_annees_min` années civiles complètes (janvier-décembre) ; le retour reconnu
d'office n'a que deux conditions, inactif et cotisation soldée. Elle compte alors pour la formation : l'ancienneté se
juge depuis l'année du retour (voir `TableauReglages.palier_formation`). Un
décès ou la cessation d'une société n'ont pas de retour.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import verdict as verdict_engine
from .models import TableauImport, TableauSortieMembre, TableauStatutActif

SITUATIONS_AVEC_RETOUR = ("OMIS", "DEMISSIONNAIRE", "RADIE")
#: Motif posé sur une déclaration de statut remplacée par la suivante (`statuts_actifs.declarer`).
MOTIF_REMPLACEE = "Remplacée par une nouvelle déclaration"


async def retours_du_conseil(db: AsyncSession, organisation_id: int, annees_min: int) -> dict[str, int]:
    """Année du retour, par N° d'ordre normalisé, des membres revenus après assez d'années."""
    retours: dict[str, int] = {}

    def retenir(numero: str, debut, fin) -> None:
        if verdict_engine.annees_completes(debut, fin) >= annees_min:
            retours[numero] = max(retours.get(numero, fin.year), fin.year)

    sorties = (await db.execute(
        select(TableauSortieMembre.numero_ordre, TableauSortieMembre.date_effet, TableauSortieMembre.date_retour)
        .where(
            TableauSortieMembre.organisation_id == organisation_id,
            TableauSortieMembre.situation.in_(SITUATIONS_AVEC_RETOUR),
            TableauSortieMembre.date_retour.is_not(None),
        )
    )).all()
    for numero, debut, fin in sorties:
        retenir(numero, debut, fin)

    # Une réactivation remplacée ensuite reste un retour ; une annulée à tort, non.
    reactivations = (await db.execute(
        select(TableauStatutActif.numero_ordre, TableauStatutActif.inactif_depuis, TableauStatutActif.date_effet)
        .where(
            TableauStatutActif.organisation_id == organisation_id,
            TableauStatutActif.actif.is_(True),
            TableauStatutActif.inactif_depuis.is_not(None),
            or_(TableauStatutActif.annule_le.is_(None), TableauStatutActif.motif_annulation == MOTIF_REMPLACEE),
        )
    )).all()
    for numero, debut, fin in reactivations:
        retenir(numero, debut, fin)

    for numero, annee in (await retours_reconnus(db, organisation_id)).items():
        retours[numero] = max(retours.get(numero, annee), annee)
    return retours


def _montant(valeur) -> Decimal:
    try:
        return Decimal(str(valeur or 0))
    except (InvalidOperation, ValueError):
        return Decimal(0)


def annees_d_arrieres(notes: dict) -> int:
    """Combien d'années de cotisation les arriérés représentent : leur montant
    rapporté à la cotisation de l'exercice (au moins une dès qu'il y en a)."""
    anterieur, annuel = _montant(notes.get("du_anterieur")), _montant(notes.get("du_n"))
    if anterieur <= 0:
        return 0
    if annuel <= 0:
        return 1
    return max(1, int((anterieur / annuel).to_integral_value()))


def est_retour_reconnu(actif: bool | None, notes: dict | None) -> bool:
    """Inactif, et cotisation de l'exercice soldée : arriérés compris s'il en a, ou couverte
    par une attestation comptable. Deux conditions seulement : aucun minimum d'arriérés."""
    return actif is False and bool(notes) and notes.get("etat") == "payee"


async def retours_reconnus(db: AsyncSession, organisation_id: int) -> dict[str, int]:
    """Les experts reconnus de retour d'office, par N° d'ordre normalisé : année de l'exercice où,
    inactifs, ils ont soldé leur cotisation. Seuls les exercices qui ont un fichier des
    personnes physiques comptent : c'est lui qui dit qui est inactif."""
    # Imports différés : le service importe ce module (par les sorties).
    from app.services.notes_debit_import import cle_numero_ordre

    from .repository import actifs_par_membre
    from .service import _cotisations_notes, _exercice_annee

    exercices = (await db.execute(
        select(TableauImport.exercice).where(
            TableauImport.organisation_id == organisation_id,
            TableauImport.source_type == "personnes_physiques",
        ).distinct()
    )).scalars().all()
    # Inactifs de chaque année : le fichier (ou la déclaration) de l'exercice.
    inactifs_par_annee: dict[int, set[str]] = {}
    for exercice in exercices:
        annee = _exercice_annee(exercice)
        if annee is None:
            continue
        inactifs_par_annee.setdefault(annee, set()).update(
            numero for (_org, numero), actif in (await actifs_par_membre(db, [organisation_id], exercice)).items()
            if actif is False
        )
    reconnus: dict[str, int] = {}
    for annee in sorted(inactifs_par_annee):
        # Inactif cette année-là, ou l'année d'avant si le fichier l'a déjà remis actif.
        inactifs = inactifs_par_annee[annee] | inactifs_par_annee.get(annee - 1, set())
        if not inactifs:
            continue
        notes = await _cotisations_notes(db, organisation_id, str(annee))
        for numero in inactifs:
            if est_retour_reconnu(False, notes.get(cle_numero_ordre(numero))):
                cle = "".join(str(numero).upper().split())
                reconnus[cle] = max(reconnus.get(cle, annee), annee)
    return reconnus

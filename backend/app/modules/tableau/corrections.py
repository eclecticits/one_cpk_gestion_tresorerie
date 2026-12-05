"""Corriger à la main les informations d'un membre de la Base : nom, contacts, catégorie…

Les membres viennent des fichiers des personnes physiques et morales. Corriger
la ligne du fichier serait perdu au réimport suivant : la correction est rangée
à part, par membre (conseil + n° d'ordre) et par champ, et s'applique à la
lecture (`repository._avec_corrections`). Elle vaut pour tous les exercices.

Un fichier dont la date de situation est postérieure à la correction la
remplace, sauf s'il laisse le champ vide. La correction reste dans l'historique.

Le n° d'ordre ne se corrige pas : il est la clé du membre. Les données qui
décident du verdict (NHV, assurance, chiffre d'affaires, cotisation, statut
Actif) non plus : elles ont leurs sources et leurs actions.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User

from .audit import record_tableau_audit
from .models import TableauCorrectionMembre
from .repository import COLONNES_CORRIGEABLES
from .retours import MOTIF_REMPLACEE
from .sorties import cle_numero, est_morale

#: Champs corrigeables selon la personne, dans l'ordre du formulaire.
CHAMPS: dict[str, tuple[str, ...]] = {
    "PP": ("nom", "categorie", "sexe", "email", "telephone", "province", "nif", "cabinet"),
    "PM": ("nom", "raison_sociale", "associe_gerant", "email", "telephone", "province", "nif"),
}
LIBELLES: dict[str, str] = {
    "nom": "Nom",
    "categorie": "Catégorie",
    "sexe": "Sexe",
    "email": "E-mail",
    "telephone": "Téléphone",
    "province": "Province",
    "nif": "NIF",
    "cabinet": "Cabinet / employeur",
    "raison_sociale": "Raison sociale",
    "associe_gerant": "Associé gérant",
}
CATEGORIES_PP = ("EC Cabinet", "EC Indépendant", "EC Salarié")
_TAILLES = {"nom": 300, "telephone": 100, "email": 500, "province": 100, "nif": 100}
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _refus(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=message)


def _texte(valeur: Any) -> str | None:
    if valeur is None:
        return None
    return " ".join(str(valeur).split()) or None


def normaliser(champ: str, valeur: Any) -> str | None:
    """La valeur telle qu'elle sera rangée ; None efface le champ."""
    texte = _texte(valeur)
    if texte is None:
        if champ == "nom":
            raise _refus("Le nom est obligatoire.")
        if champ == "categorie":
            raise _refus("La catégorie est obligatoire.")
        return None
    if len(texte) > _TAILLES.get(champ, 300):
        raise _refus(f"{LIBELLES[champ]} : {_TAILLES.get(champ, 300)} caractères au plus.")
    if champ == "categorie":
        if texte not in CATEGORIES_PP:
            raise _refus(f"Catégorie inconnue : choisissez parmi {', '.join(CATEGORIES_PP)}.")
    elif champ == "sexe":
        texte = texte.upper()[:1]
        if texte not in ("M", "F"):
            raise _refus("Sexe : M ou F.")
    elif champ == "province":
        texte = texte.upper()
    elif champ == "email":
        adresses = [a.strip() for a in re.split(r"[;,\s]+", texte) if a.strip()]
        invalides = [a for a in adresses if not _EMAIL.match(a)]
        if invalides:
            raise _refus(f"Adresse e-mail invalide : {', '.join(invalides)}.")
        texte = "; ".join(adresses)
    return texte


def _comparable(valeur: Any) -> str:
    return (_texte(valeur) or "").casefold()


def _date_correction(correction: TableauCorrectionMembre) -> date:
    moment = correction.created_at
    return (moment.astimezone(timezone.utc) if moment.tzinfo else moment).date()


def applicable(correction: TableauCorrectionMembre, date_situation: date | None, valeur_fichier: Any) -> bool:
    """Même règle que `repository.correction_applicable_sql`."""
    if not _comparable(valeur_fichier):
        return True
    return date_situation is None or _date_correction(correction) >= date_situation


def _nom_utilisateur(user: User | None) -> str | None:
    if user is None:
        return None
    return " ".join(x for x in (user.prenom, user.nom) if x) or user.email


async def en_vigueur_par_membre(
    db: AsyncSession, cles: set[tuple[int, str]],
) -> dict[tuple[int, str], list[tuple[TableauCorrectionMembre, str | None]]]:
    """(conseil, n° normalisé) → corrections en vigueur, avec le nom de leur auteur."""
    if not cles:
        return {}
    organisations = {org for org, _ in cles}
    numeros = {numero for _, numero in cles}
    lignes = (await db.execute(
        select(TableauCorrectionMembre, User)
        .outerjoin(User, User.id == TableauCorrectionMembre.created_by)
        .where(
            TableauCorrectionMembre.organisation_id.in_(organisations),
            TableauCorrectionMembre.numero_ordre.in_(numeros),
            TableauCorrectionMembre.annule_le.is_(None),
        )
    )).all()
    resultat: dict[tuple[int, str], list[tuple[TableauCorrectionMembre, str | None]]] = {}
    for correction, user in lignes:
        resultat.setdefault((correction.organisation_id, correction.numero_ordre), []).append(
            (correction, _nom_utilisateur(user)),
        )
    return resultat


def payload_corrections(
    ligne: Any, corrections: list[tuple[TableauCorrectionMembre, str | None]],
) -> dict[str, dict[str, Any]]:
    """Les corrections du membre, champ par champ, et si elles s'appliquent encore."""
    resultat: dict[str, dict[str, Any]] = {}
    for correction, auteur in corrections:
        colonne = COLONNES_CORRIGEABLES.get(correction.champ)
        if colonne is None:
            continue
        valeur_fichier = getattr(ligne, f"{colonne}_fichier", None)
        resultat[correction.champ] = {
            "id": correction.id,
            "valeur": correction.valeur,
            "valeur_fichier": valeur_fichier,
            "valeur_fichier_a_la_correction": correction.valeur_fichier,
            "motif": correction.motif,
            "par": auteur,
            "le": correction.created_at,
            "applique": applicable(correction, getattr(ligne, "date_situation", None), valeur_fichier),
        }
    return resultat


async def situation_du_membre(
    db: AsyncSession, organisation_id: int, exercice: str | None, numero_ordre: str,
) -> dict[str, Any]:
    """Le membre tel que la Base le voit, avec les valeurs de ses fichiers et ses corrections."""
    from .service import get_base_tableau

    cle = cle_numero(numero_ordre)
    if not cle:
        raise _refus("Un membre sans n° d'ordre ne peut pas être corrigé ici.")
    base = await get_base_tableau(db, [organisation_id], exercice=exercice, recherche=cle, situation="tous")
    for membre in base["membres_a_completer"]:
        if cle_numero(membre.get("numero_ordre")) != cle:
            continue
        personne = "PM" if est_morale(membre.get("categorie")) else "PP"
        corrections = membre.get("corrections") or {}
        valeurs = {champ: membre.get(champ) for champ in CHAMPS[personne]}
        fichier = {
            champ: corrections[champ]["valeur_fichier"] if champ in corrections else valeurs[champ]
            for champ in CHAMPS[personne]
        }
        return {
            "exercice": base["exercice"],
            "numero_ordre": cle,
            "personne": personne,
            "champs": [{"champ": c, "libelle": LIBELLES[c]} for c in CHAMPS[personne]],
            "categories": list(CATEGORIES_PP) if personne == "PP" else [],
            "valeurs": valeurs,
            "valeurs_fichier": fichier,
            "corrections": corrections,
            "date_situation": membre.get("date_situation"),
            "source_file_name": membre.get("source_file_name"),
        }
    if any(cle_numero(d.numero_ordre) == cle for d in base["dossiers"]):
        raise _refus("Ce membre a un dossier du classeur Tableau : utilisez « Corriger le dossier ».")
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Membre {cle} introuvable dans la Base de l'exercice.")


async def _en_vigueur(db: AsyncSession, organisation_id: int, cle: str) -> dict[str, TableauCorrectionMembre]:
    lignes = (await db.execute(
        select(TableauCorrectionMembre).where(
            TableauCorrectionMembre.organisation_id == organisation_id,
            TableauCorrectionMembre.numero_ordre == cle,
            TableauCorrectionMembre.annule_le.is_(None),
        ).with_for_update()
    )).scalars().all()
    return {c.champ: c for c in lignes}


async def corriger(
    db: AsyncSession,
    user: User,
    organisation_id: int,
    *,
    membre: dict[str, Any],
    changes: dict[str, Any],
    motif: str,
) -> dict[str, Any]:
    """Enregistre les champs modifiés ; revenir à la valeur du fichier annule la correction."""
    texte_motif = _texte(motif)
    if not texte_motif or len(texte_motif) < 3:
        raise _refus("Le motif est obligatoire (3 caractères au moins).")
    texte_motif = texte_motif[:2000]
    personne = membre["personne"]
    hors_champ = set(changes) - set(CHAMPS[personne])
    if "numero_ordre" in hors_champ:
        raise _refus("Le n° d'ordre ne se modifie pas.")
    if hors_champ:
        raise _refus(f"Champ(s) non modifiable(s) : {', '.join(sorted(hors_champ))}.")

    cle = membre["numero_ordre"]
    vigueur = await _en_vigueur(db, organisation_id, cle)
    maintenant = datetime.now(timezone.utc)
    modifies: dict[str, dict[str, Any]] = {}
    for champ, brut in changes.items():
        valeur = normaliser(champ, brut)
        if _comparable(valeur) == _comparable(membre["valeurs"].get(champ)):
            continue
        fichier = membre["valeurs_fichier"].get(champ)
        precedente = vigueur.get(champ)
        if precedente is not None:
            precedente.annule_le = maintenant
            precedente.annule_par = user.id
            precedente.motif_annulation = MOTIF_REMPLACEE
            await db.flush()
        if _comparable(valeur) == _comparable(fichier):
            # Retour à la valeur du fichier : plus rien à corriger.
            if precedente is not None:
                precedente.motif_annulation = texte_motif
            modifies[champ] = {"avant": membre["valeurs"].get(champ), "apres": fichier, "retour_fichier": True}
            continue
        db.add(TableauCorrectionMembre(
            organisation_id=organisation_id,
            numero_ordre=cle,
            personne=personne,
            champ=champ,
            valeur=valeur,
            valeur_fichier=None if fichier is None else str(fichier),
            motif=texte_motif,
            created_by=user.id,
            created_at=maintenant,
        ))
        modifies[champ] = {"avant": membre["valeurs"].get(champ), "apres": valeur}
    if not modifies:
        raise _refus("Aucune modification : les valeurs sont celles déjà retenues.")
    await db.flush()
    await record_tableau_audit(
        db,
        organisation_id=organisation_id,
        user_id=user.id,
        action="tableau.membre.corrige",
        target_type="membre",
        target_id=cle,
        metadata_json={"champs": modifies, "motif": texte_motif},
    )
    await db.commit()
    return {"numero_ordre": cle, "champs": sorted(modifies)}


async def annuler(db: AsyncSession, user: User, organisation_id: int, correction_id: int, motif: str) -> None:
    """Annule la correction : la valeur du fichier revient."""
    texte_motif = _texte(motif)
    if not texte_motif:
        raise _refus("Le motif de l'annulation est obligatoire.")
    correction = (await db.execute(
        select(TableauCorrectionMembre).where(
            TableauCorrectionMembre.id == correction_id,
            TableauCorrectionMembre.organisation_id == organisation_id,
        ).with_for_update()
    )).scalar_one_or_none()
    if correction is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Correction introuvable.")
    if correction.annule_le is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cette correction est déjà annulée.")
    correction.annule_le = datetime.now(timezone.utc)
    correction.annule_par = user.id
    correction.motif_annulation = texte_motif[:2000]
    await db.flush()
    await record_tableau_audit(
        db,
        organisation_id=organisation_id,
        user_id=user.id,
        action="tableau.membre.correction_annulee",
        target_type="membre",
        target_id=correction.numero_ordre,
        metadata_json={"champ": correction.champ, "valeur": correction.valeur, "motif": texte_motif},
    )
    await db.commit()


async def historique(db: AsyncSession, organisation_id: int, numero_ordre: str) -> list[dict[str, Any]]:
    """Toutes les corrections du membre, la plus récente d'abord."""
    cle = cle_numero(numero_ordre)
    if not cle:
        return []
    lignes = (await db.execute(
        select(TableauCorrectionMembre, User)
        .outerjoin(User, User.id == TableauCorrectionMembre.created_by)
        .where(TableauCorrectionMembre.organisation_id == organisation_id, TableauCorrectionMembre.numero_ordre == cle)
        .order_by(TableauCorrectionMembre.created_at.desc(), TableauCorrectionMembre.id.desc())
    )).all()
    return [
        {
            "id": c.id,
            "champ": c.champ,
            "libelle": LIBELLES.get(c.champ, c.champ),
            "valeur": c.valeur,
            "valeur_fichier": c.valeur_fichier,
            "motif": c.motif,
            "par": _nom_utilisateur(u),
            "le": c.created_at,
            "annule_le": c.annule_le,
            "motif_annulation": c.motif_annulation,
        }
        for c, u in lignes
    ]

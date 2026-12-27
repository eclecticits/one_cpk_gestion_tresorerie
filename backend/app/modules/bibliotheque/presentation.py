"""Passage des modèles aux réponses. La version publique est construite champ par champ."""

from __future__ import annotations

from .models import BiblioEmplacement, BiblioExemplaire, BiblioOuvrage
from .schemas import (
    EmplacementOut, ExemplaireOut, OuvrageCatalogue, OuvrageOut, OuvrageProche, OuvragePublic, OuvrageResume,
)
from .services import codes, couvertures
from .services.catalogue import disponibilite, disponibilite_ouvrage, meilleur_exemplaire


def emplacement_out(emplacement: BiblioEmplacement, exemplaires: int = 0) -> EmplacementOut:
    return EmplacementOut(
        id=emplacement.id, armoire=emplacement.armoire, etagere=emplacement.etagere, position=emplacement.position,
        description=emplacement.description, libelle=emplacement.libelle, exemplaires=exemplaires,
    )


def exemplaire_out(exemplaire: BiblioExemplaire, ouvrage: BiblioOuvrage) -> ExemplaireOut:
    calcules = {"emplacement", "disponibilite"}
    return ExemplaireOut(
        **{champ: getattr(exemplaire, champ) for champ in ExemplaireOut.model_fields if champ not in calcules},
        emplacement=exemplaire.emplacement.libelle if exemplaire.emplacement else None,
        disponibilite=disponibilite(exemplaire, ouvrage),
    )


def _resume(ouvrage: BiblioOuvrage, slug: str) -> dict:
    presents = [e for e in ouvrage.exemplaires if e.statut != "RETIRE"]
    meilleur = meilleur_exemplaire(ouvrage)
    return {
        "id": ouvrage.id,
        "titre": ouvrage.titre,
        "sous_titre": ouvrage.sous_titre,
        "auteurs": ouvrage.auteurs or [],
        "editeur": ouvrage.editeur,
        "annee": ouvrage.annee,
        "isbn13": ouvrage.isbn13,
        "domaine_id": ouvrage.domaine_id,
        "domaine": ouvrage.domaine.libelle,
        "type_ouvrage": ouvrage.type_ouvrage,
        "format": ouvrage.format,
        "couverture": couvertures.adresse(ouvrage, slug),
        "cote": meilleur.cote if meilleur else None,
        "emplacement": meilleur.emplacement.libelle if meilleur and meilleur.emplacement else None,
        "disponibilite": disponibilite_ouvrage(ouvrage),
        "nb_exemplaires": len(presents),
        "nb_disponibles": sum(disponibilite(e, ouvrage) == "DISPONIBLE" for e in presents),
    }


def ouvrage_resume(ouvrage: BiblioOuvrage, slug: str) -> OuvrageResume:
    return OuvrageResume(**_resume(ouvrage, slug))


def ouvrage_out(ouvrage: BiblioOuvrage, slug: str) -> OuvrageOut:
    return OuvrageOut(
        **_resume(ouvrage, slug),
        edition=ouvrage.edition,
        langue=ouvrage.langue,
        mots_cles=ouvrage.mots_cles or [],
        resume=ouvrage.resume,
        poste_lecture=ouvrage.poste_lecture,
        logiciel=ouvrage.logiciel,
        nb_licences=ouvrage.nb_licences,
        lien=ouvrage.lien,
        source_notice=ouvrage.source_notice,
        cote_proposee=codes.proposer_cote(ouvrage.domaine.code, ouvrage.auteurs, ouvrage.titre, ouvrage.annee),
        exemplaires=[exemplaire_out(e, ouvrage) for e in ouvrage.exemplaires],
    )


def ouvrage_proche(ouvrage: BiblioOuvrage) -> OuvrageProche:
    return OuvrageProche(id=ouvrage.id, titre=ouvrage.titre, auteurs=ouvrage.auteurs or [], annee=ouvrage.annee)


def _public(ouvrage: BiblioOuvrage, slug: str, exemplaire: BiblioExemplaire | None, etat: str) -> dict:
    return {
        "titre": ouvrage.titre,
        "auteurs": ouvrage.auteurs or [],
        "editeur": ouvrage.editeur,
        "annee": ouvrage.annee,
        "domaine": ouvrage.domaine.libelle,
        "resume": ouvrage.resume,
        "couverture": couvertures.adresse(ouvrage, slug),
        "cote": exemplaire.cote if exemplaire else None,
        "emplacement": exemplaire.emplacement.libelle if exemplaire and exemplaire.emplacement else None,
        "disponibilite": etat,
    }


def fiche_scannee(ouvrage: BiblioOuvrage, exemplaire: BiblioExemplaire, slug: str) -> OuvragePublic:
    """Le livre tenu en main : sa cote, sa place et sa disponibilité à lui."""
    return OuvragePublic(**_public(ouvrage, slug, exemplaire, disponibilite(exemplaire, ouvrage)))


def ouvrage_catalogue(ouvrage: BiblioOuvrage, slug: str) -> OuvrageCatalogue:
    return OuvrageCatalogue(
        id=ouvrage.id, **_public(ouvrage, slug, meilleur_exemplaire(ouvrage), disponibilite_ouvrage(ouvrage))
    )

"""Passage des lecteurs, prêts, réservations et visites aux réponses."""

from __future__ import annotations

from app.models.expert_comptable import ExpertComptable

from .models import BiblioLecteur, BiblioPret, BiblioReservation, BiblioVisite
from .schemas_circulation import DossierPerteOut, LecteurOut, PretOut, ReservationOut, SituationOut, VisiteOut
from .services import calendrier, lecteurs
from .services.prets import en_retard, jours_de_retard
from .services.regles import Situation


def lecteur_out(lecteur: BiblioLecteur, compte: tuple[int, int] = (0, 0)) -> LecteurOut:
    fin = lecteur.suspendu_jusqu_au
    return LecteurOut(
        id=lecteur.id,
        expert_id=lecteur.expert_id,
        profil=lecteurs.profil_expert(lecteur.expert) if lecteur.expert else lecteur.profil,
        nom=lecteurs.nom_de(lecteur),
        numero_ordre=lecteur.expert.numero_ordre if lecteur.expert else None,
        email=lecteurs.email_de(lecteur),
        telephone=lecteurs.telephone_de(lecteur),
        suspendu_jusqu_au=fin,
        motif_suspension=lecteur.motif_suspension,
        suspendu=bool(fin and fin > calendrier.maintenant()),
        anonyme=lecteur.anonymise_le is not None,
        prets_ouverts=compte[0],
        retards=compte[1],
    )


def candidat_out(candidat: BiblioLecteur | ExpertComptable, comptes: dict[int, tuple[int, int]]) -> LecteurOut:
    if isinstance(candidat, BiblioLecteur):
        return lecteur_out(candidat, comptes.get(candidat.id, (0, 0)))
    return LecteurOut(
        id=None, expert_id=candidat.id, profil=lecteurs.profil_expert(candidat), nom=candidat.nom_denomination,
        numero_ordre=candidat.numero_ordre, email=(candidat.email or "").strip() or None,
        telephone=(candidat.telephone or "").strip() or None, suspendu_jusqu_au=None, motif_suspension=None,
        suspendu=False, anonyme=False, prets_ouverts=0, retards=0,
    )


def situation_out(s: Situation) -> SituationOut:
    return SituationOut(code=s.code, effet=s.effet, message=s.message, exemplaire_id=s.exemplaire_id, pret_id=s.pret_id)


def pret_out(pret: BiblioPret) -> PretOut:
    exemplaire = pret.exemplaire
    dossier = pret.dossier_perte
    return PretOut(
        id=pret.id,
        numero_bon=pret.numero_bon,
        statut=pret.statut,
        exemplaire_id=exemplaire.id,
        ouvrage_id=exemplaire.ouvrage_id,
        code_inventaire=exemplaire.code_inventaire,
        titre=exemplaire.ouvrage.titre,
        cote=exemplaire.cote,
        emplacement=exemplaire.emplacement.libelle if exemplaire.emplacement else None,
        lecteur=lecteur_out(pret.lecteur),
        sorti_le=pret.sorti_le,
        echeance=pret.echeance,
        rendu_le=pret.rendu_le,
        en_retard=en_retard(pret),
        jours_de_retard=jours_de_retard(pret),
        etat_sortie=pret.etat_sortie,
        etat_retour=pret.etat_retour,
        observations=pret.observations,
        nb_prolongations=pret.nb_prolongations,
        derogation_motif=pret.derogation_motif,
        dossier_perte=DossierPerteOut(
            mode_reglement=dossier.mode_reglement, montant=dossier.montant, devise=dossier.devise,
            reference_recu=dossier.reference_recu, clos_le=dossier.clos_le,
        ) if dossier else None,
    )


def reservation_out(r: BiblioReservation, rang: int | None = None) -> ReservationOut:
    return ReservationOut(
        id=r.id, ouvrage_id=r.ouvrage_id, titre=r.ouvrage.titre, lecteur=lecteur_out(r.lecteur), statut=r.statut, rang=rang,
        code_inventaire=r.exemplaire.code_inventaire if r.exemplaire else None,
        emplacement=r.exemplaire.emplacement.libelle if r.exemplaire and r.exemplaire.emplacement else None,
        disponible_le=r.disponible_le, expire_le=r.expire_le, created_at=r.created_at,
    )


def visite_out(v: BiblioVisite) -> VisiteOut:
    return VisiteOut(
        id=v.id, lecteur=lecteur_out(v.lecteur) if v.lecteur else None, identifiant_saisi=v.identifiant_saisi,
        motif=v.motif, source=v.source, visite_le=v.visite_le, a_verifier=v.a_verifier,
    )

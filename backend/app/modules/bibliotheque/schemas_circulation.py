"""Entrées et sorties : lecteurs, prêts, réservations, visites, calendrier."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from .schemas import Devise, Etat, TypeOuvrage, _Entree, _Modification

Profil = Literal["EXPERT", "STAGIAIRE", "IMPETRANT"]
StatutPret = Literal["EN_COURS", "RENDU", "LITIGE", "PERDU"]
StatutReservation = Literal["EN_ATTENTE", "DISPONIBLE", "HONOREE", "EXPIREE", "ANNULEE"]
MotifVisite = Literal["LECTURE", "EMPRUNT", "RETOUR", "ORDINATEUR", "AUTRE"]


# --- Lecteurs -----------------------------------------------------------------


class LecteurOut(BaseModel):
    # Vide pour un membre qui n'a encore jamais utilisé la bibliothèque.
    id: int | None
    expert_id: UUID | None
    profil: Profil
    nom: str
    numero_ordre: str | None
    email: str | None
    telephone: str | None
    suspendu_jusqu_au: datetime | None
    motif_suspension: str | None
    suspendu: bool
    anonyme: bool
    prets_ouverts: int
    retards: int


class LecteursPage(BaseModel):
    items: list[LecteurOut]
    total: int


def _email(valeur: str | None) -> str | None:
    if not valeur:
        return None
    from email_validator import EmailNotValidError, validate_email

    try:
        return validate_email(valeur, check_deliverability=False).normalized
    except EmailNotValidError as exc:
        raise ValueError("Adresse e-mail invalide.") from exc


class LecteurIn(_Entree):
    """Un impétrant (nom, e-mail, téléphone) ou un membre (`expert_id` seul)."""

    expert_id: UUID | None = None
    nom: str | None = Field(default=None, min_length=2, max_length=200)
    email: str | None = Field(default=None, max_length=200)
    telephone: str | None = Field(default=None, max_length=50)

    _verifier_email = field_validator("email")(_email)

    @model_validator(mode="after")
    def _identite(self):
        if self.expert_id is None and not self.nom:
            raise ValueError("Indiquez le nom du lecteur.")
        if self.expert_id is not None and (self.nom or self.email or self.telephone):
            raise ValueError("Le nom et le contact d'un membre se lisent dans sa fiche.")
        if self.expert_id is None and not (self.email and self.telephone):
            raise ValueError("Indiquez l'e-mail et le téléphone de l'impétrant.")
        return self


class LecteurModif(_Modification):
    _obligatoires = ("nom",)

    nom: str | None = Field(default=None, min_length=2, max_length=200)
    email: str | None = Field(default=None, max_length=200)
    telephone: str | None = Field(default=None, max_length=50)

    _verifier_email = field_validator("email")(_email)

    @field_validator("telephone")
    @classmethod
    def _vide(cls, valeur):
        return valeur or None


class RattachementIn(_Entree):
    expert_id: UUID


class SuspensionIn(_Entree):
    """Sans date : la suspension est levée."""

    jusqu_au: date | None = None
    motif: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _motif(self):
        if self.jusqu_au is not None and len(self.motif or "") < 3:
            raise ValueError("Indiquez le motif de la suspension.")
        return self


class _Emprunteur(_Entree):
    lecteur_id: int | None = None
    expert_id: UUID | None = None

    @model_validator(mode="after")
    def _un_lecteur(self):
        if (self.lecteur_id is None) == (self.expert_id is None):
            raise ValueError("Choisissez un lecteur.")
        return self


# --- Prêts --------------------------------------------------------------------


class SituationOut(BaseModel):
    code: str
    effet: Literal["DEFINITIF", "A_RETROUVER", "DEROGEABLE", "AVERTISSEMENT"]
    message: str
    exemplaire_id: int | None
    pret_id: int | None


Exemplaires = Annotated[list[int], Field(min_length=1, max_length=20)]


class EvaluationIn(_Emprunteur):
    exemplaire_ids: Annotated[list[int], Field(max_length=20)] = Field(default_factory=list)


class LivreEvalue(BaseModel):
    exemplaire_id: int
    code_inventaire: str
    titre: str
    cote: str
    etat: str
    echeance: datetime


class EvaluationOut(BaseModel):
    lecteur: LecteurOut
    livres: list[LivreEvalue]
    situations: list[SituationOut]
    #: Vrai si le prêt passerait tel quel.
    accorde: bool
    derogation_possible: bool


class PretIn(_Emprunteur):
    exemplaire_ids: Exemplaires
    derogation_motif: str | None = Field(default=None, max_length=500)
    observations: str | None = Field(default=None, max_length=1000)


class DossierPerteOut(BaseModel):
    mode_reglement: str | None
    montant: Decimal | None
    devise: str
    reference_recu: str | None
    clos_le: datetime | None


class PretOut(BaseModel):
    id: int
    numero_bon: str
    statut: StatutPret
    exemplaire_id: int
    ouvrage_id: int
    code_inventaire: str
    titre: str
    cote: str
    emplacement: str | None
    lecteur: LecteurOut
    sorti_le: datetime
    echeance: datetime
    rendu_le: datetime | None
    en_retard: bool
    jours_de_retard: int
    etat_sortie: str
    etat_retour: str | None
    observations: str | None
    nb_prolongations: int
    derogation_motif: str | None
    dossier_perte: DossierPerteOut | None


class PretsPage(BaseModel):
    items: list[PretOut]
    total: int


class BonOut(BaseModel):
    numero_bon: str
    prets: list[PretOut]


class RetourIn(_Entree):
    code: str = Field(min_length=1, max_length=300)
    etat: Etat | None = None
    suite: Literal["DISPONIBLE", "REPARATION", "LITIGE"] | None = None
    commentaire: str | None = Field(default=None, max_length=1000)
    # Livre déposé un jour de fermeture.
    rendu_le: date | None = None


class RetourOut(BaseModel):
    situation: Literal["RENDU", "LITIGE", "RETROUVE", "NON_PRETE", "RETIRE"]
    message: str
    exemplaire_id: int
    code_inventaire: str
    titre: str
    cote: str
    emplacement: str | None
    pret: PretOut | None
    #: Le livre est à mettre de côté pour cette personne.
    reserve_pour: str | None


class ProlongationIn(_Entree):
    derogation_motif: str | None = Field(default=None, max_length=500)


class LitigeIn(_Entree):
    action: Literal["OUVRIR", "RETROUVE", "PERDU"]
    commentaire: str | None = Field(default=None, max_length=1000)


class PerteIn(_Entree):
    """Sans mode : ouvre le dossier. Avec un mode : le règle."""

    mode_reglement: Literal["REMPLACEMENT", "REMBOURSEMENT"] | None = None
    montant: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    devise: Devise | None = None
    reference_recu: str | None = Field(default=None, max_length=100)


# --- Réservations -------------------------------------------------------------


class ReservationIn(_Emprunteur):
    ouvrage_id: int


class ReservationOut(BaseModel):
    id: int
    ouvrage_id: int
    titre: str
    lecteur: LecteurOut
    statut: StatutReservation
    rang: int | None
    code_inventaire: str | None
    emplacement: str | None
    disponible_le: datetime | None
    expire_le: datetime | None
    created_at: datetime


class ReservationsPage(BaseModel):
    items: list[ReservationOut]
    total: int


# --- Visites et consultations -------------------------------------------------


class VisiteIn(_Entree):
    identifiant: str | None = Field(default=None, max_length=200)
    lecteur_id: int | None = None
    expert_id: UUID | None = None
    motif: MotifVisite = "LECTURE"
    visite_le: datetime | None = None

    @field_validator("visite_le")
    @classmethod
    def _fuseau(cls, valeur):
        if valeur is not None and valeur.tzinfo is None:
            from .services.calendrier import FUSEAU

            return valeur.replace(tzinfo=FUSEAU)
        return valeur


class VisiteModif(_Modification):
    _obligatoires = ("motif", "a_verifier")

    lecteur_id: int | None = None
    expert_id: UUID | None = None
    motif: MotifVisite | None = None
    a_verifier: bool | None = None


class VisiteOut(BaseModel):
    id: int
    lecteur: LecteurOut | None
    identifiant_saisi: str | None
    motif: MotifVisite
    source: str
    visite_le: datetime
    a_verifier: bool


class VisiteCreee(BaseModel):
    visite: VisiteOut
    nouvelle: bool


class VisitesPage(BaseModel):
    items: list[VisiteOut]
    total: int


class ConsultationIn(_Entree):
    code: str = Field(min_length=1, max_length=300)
    lecteur_id: int | None = None


class ConsultationOut(BaseModel):
    code_inventaire: str
    titre: str
    emplacement: str | None


class VisitePubliqueIn(_Entree):
    identifiant: str = Field(min_length=3, max_length=200)
    motif: MotifVisite


class MerciOut(BaseModel):
    message: str


class SalleOut(BaseModel):
    """Ce que la page de visite affiche avant toute saisie."""

    nom: str
    visites_ouvertes: bool
    conservation_mois: int
    contact: str | None


# --- Règles et fermetures -----------------------------------------------------


class ReglePret(_Entree):
    profil: Profil | None = None
    type_ouvrage: TypeOuvrage | None = None
    max_prets: int = Field(ge=0, le=100)
    duree_jours: int = Field(ge=1, le=365)
    max_prolongations: int = Field(ge=0, le=20)
    max_reservations: int = Field(ge=0, le=50)


class ReglesIn(_Entree):
    regles: list[ReglePret] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def _sans_doublon(self):
        cles = [(r.profil, r.type_ouvrage) for r in self.regles]
        if len(set(cles)) != len(cles):
            raise ValueError("Deux règles portent sur le même profil et le même type d'ouvrage.")
        return self


class FermetureIn(_Entree):
    du: date
    au: date
    motif: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _ordre(self):
        if self.au < self.du:
            raise ValueError("La fin de la fermeture précède son début.")
        if (self.au - self.du).days > 366:
            raise ValueError("Une fermeture dure un an au plus.")
        return self


class FermetureOut(BaseModel):
    id: int
    du: date
    au: date
    motif: str | None

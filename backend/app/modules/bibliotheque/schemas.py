from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from .services.codes import normaliser_isbn

TypeOuvrage = Literal["STANDARD", "REFERENCE", "REVUE"]
Format = Literal["PAPIER", "ELECTRONIQUE"]
Etat = Literal["NEUF", "BON", "USAGE", "ABIME"]
Origine = Literal["ACHAT", "DON", "AUTRE"]
MotifRetrait = Literal["ABIME", "OBSOLETE", "DOUBLE", "DON", "PERTE_CONFIRMEE"]

Libelle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Devise = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{3}$")]


_CONTROLE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class _Entree(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*", mode="before")
    @classmethod
    def _sans_controle(cls, valeur):
        """PostgreSQL refuse le caractère nul, Excel tous les caractères de contrôle."""
        return _CONTROLE.sub("", valeur) if isinstance(valeur, str) else valeur


class _Modification(_Entree):
    """Un champ absent ne change pas ; un champ obligatoire ne peut pas être vidé."""

    _obligatoires: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _refuser_les_vides(self):
        for champ in self._obligatoires:
            if champ in self.model_fields_set and getattr(self, champ) is None:
                raise ValueError(f"Le champ « {champ} » ne peut pas être vide.")
        return self


def _lien_web(valeur: str | None) -> str | None:
    if not valeur:
        return None
    adresse = urlsplit(valeur)
    if adresse.scheme not in {"http", "https"} or not adresse.netloc:
        raise ValueError("Adresse invalide : elle doit commencer par https:// ou http://.")
    return valeur


# --- Réglages -----------------------------------------------------------------


class ReglagesOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    # Pour composer les adresses publiques du catalogue et de la page de visite.
    slug: str = ""
    url_publique: str | None
    prochain_numero: int
    jours_ouverture: list[int]
    delai_reservation_jours: int
    rappels: dict[str, list[int]]
    conservation_mois: int
    visites_publiques: bool
    annees_sans_pret: int


class RappelsIn(_Entree):
    avant: list[Annotated[int, Field(ge=1, le=30)]] = Field(max_length=5)
    apres: list[Annotated[int, Field(ge=1, le=365)]] = Field(max_length=10)


class ReglagesIn(_Modification):
    _obligatoires = (
        "jours_ouverture", "delai_reservation_jours", "rappels", "conservation_mois", "visites_publiques", "annees_sans_pret",
    )

    url_publique: str | None = Field(default=None, max_length=255)
    jours_ouverture: list[Annotated[int, Field(ge=1, le=7)]] | None = Field(default=None, min_length=1, max_length=7)
    delai_reservation_jours: int | None = Field(default=None, ge=1, le=30)
    rappels: RappelsIn | None = None
    conservation_mois: int | None = Field(default=None, ge=1, le=120)
    visites_publiques: bool | None = None
    annees_sans_pret: int | None = Field(default=None, ge=1, le=50)

    @field_validator("url_publique")
    @classmethod
    def _url(cls, valeur: str | None) -> str | None:
        valeur = _lien_web(valeur)
        if valeur and (urlsplit(valeur).query or urlsplit(valeur).fragment):
            raise ValueError("Adresse invalide : sans « ? » ni « # ».")
        return valeur.rstrip("/") if valeur else None

    @field_validator("jours_ouverture")
    @classmethod
    def _jours(cls, valeur):
        return sorted(set(valeur)) if valeur is not None else None


class DomaineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    libelle: str
    dewey: str | None
    ordre: int
    actif: bool


def _code_domaine(valeur: str | None) -> str | None:
    if valeur is None:
        return None
    valeur = valeur.upper()
    if not re.fullmatch(r"[A-Z0-9]{2,10}", valeur):
        raise ValueError("Code invalide : 2 à 10 lettres ou chiffres, sans espace.")
    return valeur


class DomaineIn(_Entree):
    code: str
    libelle: str = Field(min_length=1, max_length=150)
    dewey: str | None = Field(default=None, max_length=60)
    ordre: int = Field(default=99, ge=0, le=999)
    actif: bool = True

    _code = field_validator("code")(_code_domaine)


class DomaineModif(_Modification):
    _obligatoires = ("code", "libelle", "ordre", "actif")

    code: str | None = None
    libelle: str | None = Field(default=None, min_length=1, max_length=150)
    dewey: str | None = Field(default=None, max_length=60)
    ordre: int | None = Field(default=None, ge=0, le=999)
    actif: bool | None = None

    _code = field_validator("code")(_code_domaine)


class EmplacementOut(BaseModel):
    id: int
    armoire: str
    etagere: str
    position: str
    description: str | None
    libelle: str
    exemplaires: int = 0


class EmplacementIn(_Entree):
    armoire: str = Field(min_length=1, max_length=50)
    etagere: str = Field(default="", max_length=50)
    position: str = Field(default="", max_length=50)
    description: str | None = Field(default=None, max_length=255)


class EmplacementModif(_Modification):
    _obligatoires = ("armoire", "etagere", "position")

    armoire: str | None = Field(default=None, min_length=1, max_length=50)
    etagere: str | None = Field(default=None, max_length=50)
    position: str | None = Field(default=None, max_length=50)
    description: str | None = Field(default=None, max_length=255)


# --- Exemplaires --------------------------------------------------------------


class _ChampsExemplaire(_Entree):
    cote: str | None = Field(default=None, max_length=60)
    emplacement_id: int | None = None
    etat: Etat = "BON"
    pret_autorise: bool = True
    origine: Origine = "ACHAT"
    date_acquisition: date | None = None
    prix: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    devise: Devise = "USD"
    requisition_id: UUID | None = None


class ExemplairesIn(_ChampsExemplaire):
    nombre: int = Field(default=1, ge=1, le=100)


class ExemplaireModif(_Modification):
    _obligatoires = ("cote", "etat", "pret_autorise", "origine", "devise", "statut")

    cote: str | None = Field(default=None, min_length=1, max_length=60)
    emplacement_id: int | None = None
    etat: Etat | None = None
    pret_autorise: bool | None = None
    origine: Origine | None = None
    date_acquisition: date | None = None
    prix: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    devise: Devise | None = None
    requisition_id: UUID | None = None
    # Le retrait a sa propre action, avec motif et droit distinct.
    statut: Literal["EN_SERVICE", "EN_REPARATION", "PERDU"] | None = None


class RetraitIn(_Entree):
    motif: MotifRetrait


class ExemplaireOut(BaseModel):
    id: int
    ouvrage_id: int
    code_inventaire: str
    jeton: str
    cote: str
    emplacement_id: int | None
    emplacement: str | None
    statut: str
    disponibilite: str
    etat: str
    pret_autorise: bool
    origine: str
    date_acquisition: date | None
    prix: Decimal | None
    devise: str
    requisition_id: UUID | None
    vu_le: datetime | None
    motif_retrait: str | None
    retire_le: datetime | None


# --- Ouvrages -----------------------------------------------------------------


class _ValidationOuvrage(BaseModel):
    @field_validator("isbn13", mode="before", check_fields=False)
    @classmethod
    def _isbn(cls, valeur):
        return normaliser_isbn(valeur) if isinstance(valeur, str) else valeur

    @field_validator("lien", check_fields=False)
    @classmethod
    def _lien(cls, valeur):
        return _lien_web(valeur)

    @field_validator("sous_titre", "editeur", "edition", "resume", "poste_lecture", "logiciel", check_fields=False)
    @classmethod
    def _vide(cls, valeur):
        return valeur or None


class OuvrageIn(_ValidationOuvrage, _Entree):
    titre: str = Field(min_length=1, max_length=500)
    sous_titre: str | None = Field(default=None, max_length=500)
    auteurs: list[Libelle] = Field(default_factory=list, max_length=20)
    editeur: str | None = Field(default=None, max_length=200)
    annee: int | None = Field(default=None, ge=1400, le=2100)
    edition: str | None = Field(default=None, max_length=100)
    isbn13: str | None = None
    langue: str = Field(default="fr", min_length=2, max_length=30)
    domaine_id: int
    type_ouvrage: TypeOuvrage = "STANDARD"
    format: Format = "PAPIER"
    mots_cles: list[Libelle] = Field(default_factory=list, max_length=30)
    resume: str | None = Field(default=None, max_length=5000)
    poste_lecture: str | None = Field(default=None, max_length=150)
    logiciel: str | None = Field(default=None, max_length=150)
    nb_licences: int | None = Field(default=None, ge=0, le=10000)
    lien: str | None = Field(default=None, max_length=500)
    # D'où vient la fiche : saisie, ou notice en ligne relue par le gestionnaire.
    source_notice: Literal["MANUELLE", "BNF", "OPEN_LIBRARY"] = "MANUELLE"
    exemplaires: ExemplairesIn | None = None


class OuvrageModif(_ValidationOuvrage, _Modification):
    _obligatoires = ("titre", "auteurs", "langue", "domaine_id", "type_ouvrage", "format", "mots_cles")

    titre: str | None = Field(default=None, min_length=1, max_length=500)
    sous_titre: str | None = Field(default=None, max_length=500)
    auteurs: list[Libelle] | None = Field(default=None, max_length=20)
    editeur: str | None = Field(default=None, max_length=200)
    annee: int | None = Field(default=None, ge=1400, le=2100)
    edition: str | None = Field(default=None, max_length=100)
    isbn13: str | None = None
    langue: str | None = Field(default=None, min_length=2, max_length=30)
    domaine_id: int | None = None
    type_ouvrage: TypeOuvrage | None = None
    format: Format | None = None
    mots_cles: list[Libelle] | None = Field(default=None, max_length=30)
    resume: str | None = Field(default=None, max_length=5000)
    poste_lecture: str | None = Field(default=None, max_length=150)
    logiciel: str | None = Field(default=None, max_length=150)
    nb_licences: int | None = Field(default=None, ge=0, le=10000)
    lien: str | None = Field(default=None, max_length=500)


class OuvrageResume(BaseModel):
    """Ligne du catalogue de gestion."""

    id: int
    titre: str
    sous_titre: str | None
    auteurs: list[str]
    editeur: str | None
    annee: int | None
    isbn13: str | None
    domaine_id: int
    domaine: str
    type_ouvrage: str
    format: str
    couverture: str | None
    cote: str | None
    emplacement: str | None
    disponibilite: str
    nb_exemplaires: int
    nb_disponibles: int


class OuvrageOut(OuvrageResume):
    edition: str | None
    langue: str
    mots_cles: list[str]
    resume: str | None
    poste_lecture: str | None
    logiciel: str | None
    nb_licences: int | None
    lien: str | None
    source_notice: str
    cote_proposee: str
    exemplaires: list[ExemplaireOut]


class OuvragesPage(BaseModel):
    items: list[OuvrageResume]
    total: int


class OuvrageProche(BaseModel):
    id: int
    titre: str
    auteurs: list[str]
    annee: int | None


class VerificationOut(BaseModel):
    isbn13: str | None
    existant: OuvrageProche | None
    proches: list[OuvrageProche]


class ScanOut(BaseModel):
    ouvrage: OuvrageResume
    exemplaire: ExemplaireOut


class StatsDomaine(BaseModel):
    id: int
    code: str
    libelle: str
    ouvrages: int


class StatsOut(BaseModel):
    livres_sortis: int
    en_retard: int
    reservations_a_servir: int
    visites_du_jour: int
    visites_a_verifier: int
    ouvrages: int
    exemplaires: int
    en_service: int
    en_reparation: int
    perdus: int
    retires: int
    sans_emplacement: int
    domaines: list[StatsDomaine]


class JournalLigne(BaseModel):
    id: int
    action: str
    target_type: str | None
    target_id: str | None
    utilisateur: str | None
    details: dict[str, Any] | None
    created_at: datetime


class JournalPage(BaseModel):
    items: list[JournalLigne]
    total: int


# --- Public -------------------------------------------------------------------


class OuvragePublic(BaseModel):
    """Tout ce qu'un visiteur peut savoir d'un livre. Ne rien ajouter ici sans décision."""

    titre: str
    auteurs: list[str]
    editeur: str | None
    annee: int | None
    domaine: str
    resume: str | None
    couverture: str | None
    cote: str | None
    emplacement: str | None
    disponibilite: str


class OuvrageCatalogue(OuvragePublic):
    """`id` : nécessaire pour ouvrir la fiche depuis la liste publique."""

    id: int


class CataloguePage(BaseModel):
    items: list[OuvrageCatalogue]
    total: int

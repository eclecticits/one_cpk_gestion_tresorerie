"""Entrées et sorties : imports, étiquettes, notices, rapports, récolement."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from .schemas import ExemplaireOut, _Entree


class ImportLigne(BaseModel):
    ligne: int
    titre: str
    statut: Literal["NOUVEAU", "EXEMPLAIRE_AJOUTE", "DOUBLON", "ERREUR"]
    motif: str
    nb_exemplaires: int | None
    ouvrage_id: int | None


class ImportResume(BaseModel):
    id: int
    nom_fichier: str
    statut: Literal["APERCU", "CONFIRME", "ANNULE"]
    created_at: datetime
    confirme_le: datetime | None
    annule_le: datetime | None
    nouveaux: int
    ajoutes: int
    doublons: int
    erreurs: int
    exemplaires: int


class ImportOut(ImportResume):
    lignes: list[ImportLigne]


class ImportsPage(BaseModel):
    items: list[ImportResume]
    total: int


class ConfirmationIn(_Entree):
    exclure_erreurs: bool = False


class EtiquettesIn(_Entree):
    exemplaire_ids: Annotated[list[int], Field(min_length=1, max_length=1000)]
    colonnes: int = Field(default=3, ge=1, le=6)
    lignes: int = Field(default=8, ge=1, le=20)
    marge_haut: float = Field(default=10, ge=0, le=50)
    marge_gauche: float = Field(default=8, ge=0, le=50)
    ecart_horizontal: float = Field(default=2, ge=0, le=20)
    ecart_vertical: float = Field(default=0, ge=0, le=20)
    premiere_case: int = Field(default=1, ge=1, le=120)


class ExemplaireEtiquette(BaseModel):
    """Ligne de l'écran des étiquettes."""

    id: int
    code_inventaire: str
    cote: str
    titre: str
    emplacement: str | None
    created_at: datetime


class ExemplairesEtiquettesPage(BaseModel):
    items: list[ExemplaireEtiquette]
    total: int


class Notice(BaseModel):
    source: Literal["BNF", "OPEN_LIBRARY"]
    titre: str
    sous_titre: str | None
    auteurs: list[str]
    editeur: str | None
    annee: int | None
    edition: str | None
    langue: str
    mots_cles: list[str]
    resume: str | None


class NoticeOut(BaseModel):
    isbn13: str
    trouve: bool
    indisponible: bool
    notice: Notice | None


class Mois(BaseModel):
    mois: str
    prets: int
    visites: int


class OuvrageDemande(BaseModel):
    id: int
    titre: str
    demandes: int


class OuvrageJamaisUtilise(BaseModel):
    id: int
    titre: str
    annee: int | None


class IndicateursOut(BaseModel):
    du: date
    au: date
    par_mois: list[Mois]
    prets: int
    visites: int
    consultations: int
    lecteurs_actifs: int
    lecteurs_actifs_partiel: bool
    exemplaires_empruntables: int
    rotation: float | None
    part_fonds_sorti: float | None
    retours: int
    part_retours_en_retard: float | None
    plus_demandes: list[OuvrageDemande]
    jamais_utilises: list[OuvrageJamaisUtilise]
    nb_jamais_utilises: int


class ExemplaireARetirer(BaseModel):
    exemplaire: ExemplaireOut
    titre: str
    annee: int | None
    motifs: list[Literal["SANS_PRET", "ABIME", "EDITION_DEPASSEE"]]
    dernier_usage: datetime | None


Resultat = Literal[
    "PRESENT", "MAL_RANGE", "PRETE_PRESENT", "RETROUVE", "HORS_PERIMETRE", "EN_PRET", "MANQUANT", "CODE_INCONNU"
]
Decision = Literal[
    "DEPLACER", "CORRIGER_EMPLACEMENT", "ENREGISTRER_RETOUR", "REMETTRE_EN_SERVICE", "VERIFIER", "RECHERCHER",
    "DECLARER_PERDU", "REETIQUETER", "CATALOGUER",
]


class RecolementIn(_Entree):
    type: Literal["TOUT", "ARMOIRE", "DOMAINE"]
    armoire: str | None = Field(default=None, max_length=50)
    domaine_id: int | None = None
    libelle: str | None = Field(default=None, max_length=200)


class RecolementOut(BaseModel):
    id: int
    libelle: str
    perimetre: dict
    statut: Literal["OUVERT", "CLOS"]
    ouvert_le: datetime
    clos_le: datetime | None
    compte: dict[str, int]


class RecolementsPage(BaseModel):
    items: list[RecolementOut]
    total: int


class RecolementLigneOut(BaseModel):
    id: int
    exemplaire_id: int | None
    code: str
    titre: str | None
    attendu: bool
    emplacement_attendu: str | None
    emplacement_scanne: str | None
    resultat: Resultat
    decision: Decision | None
    decisions_possibles: list[Decision]
    scanne_le: datetime | None


class RecolementLignesPage(BaseModel):
    items: list[RecolementLigneOut]
    total: int


class RecolementScanIn(_Entree):
    code: str = Field(min_length=1, max_length=300)
    emplacement_id: int | None = None


class RecolementScanOut(BaseModel):
    ligne: RecolementLigneOut
    deja_scanne: bool


class DecisionIn(_Entree):
    ligne_ids: Annotated[list[int], Field(min_length=1, max_length=1000)]
    decision: Decision

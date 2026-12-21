from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import ConfigDict, Field, field_validator

from app.schemas.base import DecimalBaseModel
from app.schemas.requisition import UserInfo


ModePaiement = Literal["cash", "mobile_money", "virement", "card", "cheque"]
StatutPaiement = Literal["non_paye", "partiel", "complet", "avance"]
CanalPaiement = Literal["CAISSE", "BANQUE"]
PaymentHistoryStatut = Literal["ACTIF", "ANNULE", "TRANSFERE"]
PaymentAccountingStatut = Literal["NON_APPLICABLE", "EN_ATTENTE", "COMPTABILISE"]


class PaymentHistoryBase(DecimalBaseModel):
    montant: Decimal = Field(gt=0)
    mode_paiement: ModePaiement = "cash"
    reference: str | None = None
    notes: str | None = None


class VentilationLigne(DecimalBaseModel):
    """Part d'un versement sur une ligne de la note, dans l'unité de la note."""

    article_id: UUID
    montant: Decimal = Field(ge=0)


class PaymentHistoryCreate(PaymentHistoryBase):
    encaissement_id: UUID
    #: Destination de CE versement, indépendante de celle de la note : un
    #: acompte encaissé en caisse peut se solder par un virement. Vide = la
    #: destination de la note, comme avant le règlement mixte.
    canal: CanalPaiement | None = None
    compte_bancaire_id: int | None = None
    #: Caisse visée en canal CAISSE ; vide = la caisse par défaut.
    caisse_id: int | None = None
    #: L'argent reçu, dans la devise de la note (des francs pour une note en
    #: francs). Donné, il fait foi et `montant` en est déduit au taux de la note.
    montant_devise: Decimal | None = Field(default=None, gt=0)
    #: Où va ce versement, ligne par ligne. Vide = la ligne la plus ancienne
    #: d'abord. Donnée, la somme des parts doit valoir le versement.
    ventilation: list[VentilationLigne] | None = None


class PaymentHistoryResponse(PaymentHistoryBase):
    id: UUID
    encaissement_id: UUID
    devise: Literal["USD", "CDF"] = "USD"
    canal: CanalPaiement = "CAISSE"
    compte_bancaire_id: int | None = None
    #: Caisse visée en canal CAISSE ; vide = la caisse par défaut.
    caisse_id: int | None = None
    budget_poste_id: int | None = None
    taux_change_applique: Decimal = Decimal("1")
    date_paiement: datetime
    statut: PaymentHistoryStatut = "ACTIF"
    statut_comptabilisation: PaymentAccountingStatut = "NON_APPLICABLE"
    message_comptabilisation: str | None = None
    created_by: UUID | None = None
    created_at: datetime
    annule_le: datetime | None = None
    annule_par_id: UUID | None = None
    motif_annulation: str | None = None
    annulation_ip: str | None = None
    identification_source_id: UUID | None = None
    #: Part de ce versement sur chaque ligne de la note (notes à plusieurs lignes).
    ventilation: list[VentilationLigne] = []

    model_config = ConfigDict(from_attributes=True, json_encoders={Decimal: str})


class PaymentHistoryCancelPayload(DecimalBaseModel):
    motif_annulation: str = Field(min_length=3, max_length=2000)


class EncaissementArticleBase(DecimalBaseModel):
    libelle: str = Field(max_length=255)
    description: str | None = None
    quantite: Decimal = Field(gt=0, default=1)
    prix_unitaire: Decimal = Field(ge=0)
    montant: Decimal | None = Field(default=None, ge=0)
    #: Poste de recette de cette ligne. Vide = la ligne suit le poste de
    #: l'encaissement, comme avant les postes par article.
    budget_poste_id: int | None = None
    categorie: str | None = Field(default=None, max_length=40)
    exercice: int | None = Field(default=None, ge=1900, le=2100)
    reference_decision: str | None = Field(default=None, max_length=255)
    #: Alias API explicite du champ historique `description`.
    observation: str | None = None


class EncaissementArticleCreate(EncaissementArticleBase):
    #: Payé sur cette ligne à la création de la note. Donné sur une ligne au
    #: moins, il fait foi ; la somme des lignes doit valoir le montant payé.
    montant_paye: Decimal | None = Field(default=None, ge=0)


class EncaissementArticleResponse(EncaissementArticleBase):
    id: UUID
    encaissement_id: UUID
    montant: Decimal = Field(ge=0)
    sort_order: int = 0
    created_at: datetime
    #: Payé sur cette ligne, tous versements actifs confondus. Le reste de la
    #: ligne est `montant - montant_paye`.
    montant_paye: Decimal = Decimal("0")

    model_config = ConfigDict(from_attributes=True, json_encoders={Decimal: str})


class EncaissementBase(DecimalBaseModel):
    numero_recu: str | None = Field(default=None, max_length=50)
    numero_note_externe: str | None = Field(default=None, max_length=100)
    numero_proforma: str | None = Field(default=None, max_length=50)
    est_proforma: bool = False
    source_proforma_id: UUID | None = None
    type_client: str
    expert_comptable_id: UUID | None = None
    client_nom: str | None = None
    # Référentiel clients : id d'un client existant (anti-doublons) et
    # coordonnées pour créer/compléter la fiche client à la volée.
    client_id: UUID | None = None
    client_email: str | None = None
    client_telephone: str | None = None
    # Demandé à la saisie pour les personnes physiques et les clients externes.
    # Comme l'email et le téléphone, il ne se range pas sur l'encaissement mais
    # sur la fiche client, que `_resolve_or_create_client` crée ou complète.
    client_sexe: str | None = None
    libelle: str = Field(max_length=255)
    description: str | None = None
    exercice: int | None = Field(default=None, ge=1900, le=2100)
    date_echeance: date | None = None
    reference_decision: str | None = Field(default=None, max_length=255)
    montant: Decimal = Field(ge=0)
    montant_total: Decimal = Field(gt=0)
    mode_paiement: ModePaiement = "cash"
    reference: str | None = None
    canal: CanalPaiement = "CAISSE"
    compte_bancaire_id: int | None = None
    #: Caisse visée en canal CAISSE ; vide = la caisse par défaut.
    caisse_id: int | None = None
    piece_jointe: str | None = None
    montant_paye: Decimal = Field(ge=0, default=0)
    montant_percu: Decimal = Field(ge=0, default=0)
    devise_perception: Literal["USD", "CDF"] = "USD"
    taux_change_applique: Decimal = Field(ge=0, default=1)
    statut_paiement: StatutPaiement = "non_paye"
    nature_mouvement: Literal["BUDGETAIRE", "HORS_BUDGET_A_REGULARISER", "FONDS_DE_TIERS", "TRANSFERT_INTERNE", "A_IDENTIFIER"] = "BUDGETAIRE"
    impact_budgetaire: bool | None = None
    hors_budget_status: Literal[
        "A_REGULARISER", "PARTIELLEMENT_AFFECTE", "AFFECTE_BUDGET", "MAINTENU_HORS_BUDGET", "ANNULE",
        "A_IDENTIFIER", "PARTIELLEMENT_IDENTIFIE", "IDENTIFIE", "REMBOURSEE",
    ] | None = None
    fonds_tiers_display_name: str | None = None
    fonds_tiers_type: Literal["ORGANISATION", "EXTERNE", "LEGACY"] | None = None
    statut_operation: Literal["ACTIVE", "ANNULEE"] = "ACTIVE"
    motif_annulation: str | None = None
    annulee_le: datetime | None = None
    annulee_par_id: UUID | None = None
    annulation_ip: str | None = None
    ancien_statut_operation: str | None = None
    reste_annule_montant: Decimal | None = None
    reste_annule_le: datetime | None = None
    reste_annule_motif: str | None = None
    date_encaissement: datetime | None = None
    date_paiement: datetime | None = None
    budget_poste_id: int | None = None
    service_id: int | None = None
    project_activity_id: int | None = None
    articles: list[EncaissementArticleCreate] | None = None

    @field_validator("date_encaissement")
    @classmethod
    def validate_date_encaissement(cls, value: datetime | None):
        if value is None or value.tzinfo is not None:
            return value
        return value.replace(tzinfo=timezone.utc)

    @field_validator("client_email")
    @classmethod
    def validate_client_email(cls, value: str | None):
        # Tolère l'absence d'email mais valide le format si fourni (F3).
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        from email_validator import EmailNotValidError, validate_email

        try:
            return validate_email(cleaned, check_deliverability=False).normalized
        except EmailNotValidError as exc:
            raise ValueError(f"Adresse email client invalide : {exc}") from exc

    @field_validator("client_sexe")
    @classmethod
    def validate_client_sexe(cls, value: str | None):
        # Même normalisation que sur la fiche client : une seule règle, sinon
        # l'API des clients et celle des encaissements accepteraient des
        # valeurs différentes pour la même colonne.
        from app.schemas.client import normalize_optional_sexe

        return normalize_optional_sexe(value)


class FondsTiersCreate(DecimalBaseModel):
    tiers_organisation_id: int | None = None
    tiers_nom_libre: str | None = Field(default=None, max_length=255)
    payeur_origine: str | None = Field(default=None, max_length=255)
    motif: str | None = None
    reference: str | None = Field(default=None, max_length=100)
    piece_justificative: str | None = Field(default=None, max_length=200)


class EncaissementCreate(EncaissementBase):
    created_by: UUID | None = None
    notes_paiement: str | None = None
    #: Renseigné uniquement quand `nature_mouvement` vaut `FONDS_DE_TIERS` :
    #: décrit le tiers pour qui l'argent est encaissé.
    fonds_tiers: FondsTiersCreate | None = None
    #: Recette à identifier dont cet encaissement est tiré. Son versement
    #: initial n'entre pas en banque : il y est déjà, sur la recette d'origine,
    #: et en est seulement déplacé.
    identification_source_id: UUID | None = None
    #: Espace d'où l'opération est saisie (caisse ou compte précis) : le serveur
    #: refuse ce qui toucherait une autre poche. Vide hors espace.
    espace_canal: Literal["CAISSE", "BANQUE"] | None = None
    espace_compte_bancaire_id: int | None = None
    espace_caisse_id: int | None = None

    # Contrôle de saisie seulement. Placé sur la base, il s'appliquait aussi à
    # la réponse : une recette à identifier, datée à midi du jour de valeur,
    # était « dans le futur » jusqu'à midi et faisait échouer toute la liste.
    @field_validator("date_encaissement")
    @classmethod
    def refuser_date_future(cls, value: datetime | None):
        if value is not None and value > datetime.now(timezone.utc):
            raise ValueError("La date d'encaissement ne peut pas être dans le futur")
        return value


class BudgetAffectationLine(DecimalBaseModel):
    budget_poste_id: int
    montant: Decimal = Field(gt=0)


class AffecterBudgetPayload(DecimalBaseModel):
    lignes: list[BudgetAffectationLine] = Field(min_length=1)
    justification: str = Field(min_length=3)
    reference: str | None = Field(default=None, max_length=100)
    idempotency_key: str = Field(min_length=1, max_length=128)


class RequalifierFondsTiersPayload(AffecterBudgetPayload):
    # Une recette budgétaire nomme qui l'a payée, ce qu'un fonds de tiers ne
    # demandait pas. Omis : le payeur d'origine du fonds.
    client_nom: str | None = Field(default=None, max_length=300)


class ProformaConversion(DecimalBaseModel):
    montant_paye: Decimal | None = None
    mode_paiement: ModePaiement | None = None
    reference: str | None = None
    notes_paiement: str | None = None
    canal: CanalPaiement | None = None
    compte_bancaire_id: int | None = None
    #: Caisse visée en canal CAISSE ; vide = la caisse par défaut.
    caisse_id: int | None = None
    date_paiement: datetime | None = None


class EncaissementCancelPayload(DecimalBaseModel):
    motif_annulation: str = Field(min_length=3, max_length=2000)


class DestinationVersement(DecimalBaseModel):
    """Une destination des versements actifs d'une note mixte, dans l'unité de la note."""

    canal: str
    caisse_id: int | None = None
    compte_bancaire_id: int | None = None
    montant: Decimal


class LieuNote(DecimalBaseModel):
    canal: str
    caisse_id: int | None = None
    compte_bancaire_id: int | None = None


class EncaissementResponse(EncaissementBase):
    id: UUID
    #: Note mixte (versements sur plusieurs caisses ou comptes) : ce que chaque
    #: destination a reçu. Vide pour une note entrée par un seul endroit.
    versements_par_destination: list[DestinationVersement] = []
    #: Liste filtrée sur un espace (canal, caisse ou compte) et note mixte : la
    #: part reçue par cet espace. `None` : tout le payé de la note y est entré.
    paye_ici: Decimal | None = None
    #: Où la note est entrée : les destinations de ses versements actifs, ou
    #: celle de son en-tête tant qu'elle n'a rien reçu. Sert à dire, depuis un
    #: autre espace, dans quel espace elle se trouve.
    lieux: list[LieuNote] = []
    #: À la saisie, une note vaut plus que zéro ; à la lecture, zéro est un état
    #: légitime — une recette à identifier entièrement déplacée vers ses
    #: destinations reste lisible à 0,00. Le refuser ici faisait tomber toute la
    #: liste (erreur 500) dès qu'une telle ligne entrait dans la période.
    montant_total: Decimal = Field(ge=0)
    #: Recette à identifier : numéros des opérations qui ont reçu son argent.
    identifiee_vers: list[str] = []
    date_encaissement: datetime
    relance_count: int = 0
    derniere_relance_le: datetime | None = None
    created_by: UUID | None = None
    created_at: datetime
    budget_poste_code: str | None = None
    budget_poste_libelle: str | None = None
    project_activity_name: str | None = None
    #: Part de ce mouvement déjà imputée au budget par régularisation. Nulle pour
    #: un encaissement budgétaire, qui impute au fil des paiements.
    montant_affecte_budget: Decimal = Decimal("0")
    statut_comptabilisation: str = "NON_COMPTABILISEE"
    message_comptabilisation: str | None = None
    is_reconciled: bool = False
    reconciled_at: datetime | None = None
    reconciled_by_id: UUID | None = None
    bank_statement_ref: str | None = None
    articles: list[EncaissementArticleResponse] = []
    # Expert comptable associé (optionnel, pour affichage)
    expert_comptable: dict | None = None
    created_by_user: UserInfo | None = None
    annulee_par_user: UserInfo | None = None
    is_deleted: bool = False
    deleted_at: datetime | None = None
    deleted_by: UUID | None = None

    model_config = ConfigDict(from_attributes=True, json_encoders={Decimal: str})


class EncaissementWithPayments(EncaissementResponse):
    payment_history: list[PaymentHistoryResponse] = []


class EncaissementsListResponse(DecimalBaseModel):
    items: list[EncaissementResponse]
    total: int
    total_montant_facture: Decimal = Decimal("0")
    total_montant_paye: Decimal = Decimal("0")

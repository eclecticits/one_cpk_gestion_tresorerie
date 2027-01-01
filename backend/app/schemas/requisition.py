from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from pydantic import Field, field_validator, model_validator
from app.schemas.base import DecimalBaseModel
from app.services.reglement import MODE_PAIEMENT_MIXTE, MODES_PAIEMENT
from uuid import UUID


class FondsTiersLigneIn(DecimalBaseModel):
    """Un fonds de tiers que la réquisition fait reverser, et pour combien."""

    fonds_tiers_operation_id: UUID
    montant: Decimal = Field(gt=0)


class FondsTiersLigneOut(DecimalBaseModel):
    fonds_tiers_operation_id: UUID
    montant: Decimal
    tiers_display_name: str | None = None


class LigneRequisitionInline(DecimalBaseModel):
    """Ligne fournie à la création de la réquisition (pas encore d'identifiant
    de réquisition à référencer : les deux sont écrits dans la même
    transaction)."""

    budget_poste_id: int | None = None
    rubrique: str = Field(min_length=2)
    description: str = Field(min_length=3)
    quantite: int = 1
    montant_unitaire: Decimal = Field(gt=0)
    montant_total: Decimal = Field(gt=0)
    devise: str | None = "USD"
    # Intention de règlement. Absente, la ligne hérite du mode de la réquisition
    # — c'est le cas courant, mono-mode, où la saisie ne change pas.
    mode_paiement: str | None = None
    compte_bancaire_id: int | None = None
    # Part remboursée par l'autre instance (réquisition à valoir) : un montant
    # OU un pourcentage de la ligne. Ni l'un ni l'autre : la ligne entière.
    montant_a_valoir: Decimal | None = Field(default=None, ge=0)
    a_valoir_pourcentage: Decimal | None = Field(default=None, ge=0, le=100, decimal_places=2)

    @field_validator("mode_paiement")
    @classmethod
    def validate_ligne_mode_paiement(cls, value: str | None):
        if value is None:
            return value
        if value.lower() not in MODES_PAIEMENT:
            raise ValueError("mode_paiement invalide")
        return value.lower()


class VoletReglementOut(DecimalBaseModel):
    """Regroupement des lignes partageant le même couple (mode, compte). C'est
    l'unité autorisée puis payée indépendamment des autres."""

    mode_paiement: str
    canal: str
    compte_bancaire_id: int | None = None
    montant_total: Decimal
    lignes_ids: list[str] = []


class RequisitionCreate(DecimalBaseModel):
    numero_requisition: str | None = None
    objet: str = Field(min_length=3)
    mode_paiement: str
    type_requisition: str
    nature_requisition: Literal["BUDGETAIRE", "HORS_BUDGET", "FONDS_DE_TIERS", "RECETTE_A_IDENTIFIER"] = "BUDGETAIRE"
    montant_total: Decimal = Field(gt=0)
    # Date métier, antidatable. Absente -> le serveur prend l'instant courant.
    date_requisition: datetime | None = None
    devise: str | None = "USD"
    service_id: int | None = None
    compte_bancaire_id: int | None = None
    status: str | None = "EN_ATTENTE"
    statut: str | None = None
    created_by: UUID | None = None
    a_valoir: bool | None = False
    decaissement_progressif: bool | None = False
    #: Projet ou activité financé (facultatif).
    project_activity_id: int | None = None
    # Facultatif à la création : il peut être désigné ou complété plus tard.
    beneficiaire: str | None = Field(default=None, max_length=200)
    instance_beneficiaire: str | None = None
    #: Qui est le bénéficiaire (EXPERT, PERSONNEL, UTILISATEUR, EXTERNE) et comment le joindre :
    #: il est prévenu quand les fonds lui sont remis.
    beneficiaire_type: Literal["EXPERT", "PERSONNEL", "UTILISATEUR", "EXTERNE"] | None = None
    beneficiaire_ref_id: str | None = Field(default=None, max_length=64)
    beneficiaire_email: str | None = Field(default=None, max_length=200)
    beneficiaire_telephone: str | None = Field(default=None, max_length=50)
    tiers_organisation_id: int | None = None
    tiers_nom_libre: str | None = Field(default=None, max_length=255)
    # Fonds de tiers reversés par ce seul versement (FONDS_DE_TIERS). Absents :
    # réquisition historique, le fonds se choisit alors en caisse.
    fonds_tiers_lignes: list[FondsTiersLigneIn] | None = None
    # Recette reçue sans payeur connu que la réquisition fait rembourser
    # (RECETTE_A_IDENTIFIER). Son montant y est réservé dès la création.
    recette_a_identifier_id: UUID | None = None
    notes_a_valoir: str | None = None
    # Lignes créées avec la réquisition. Absentes = création nue (parcours
    # historiques : remboursement transport, imports).
    lignes: list[LigneRequisitionInline] | None = None

    @field_validator("mode_paiement")
    @classmethod
    def validate_mode_paiement(cls, value: str):
        # `mixte` est accepté ici : c'est le résumé d'une réquisition dont les
        # lignes divergent. Le serveur le recalcule de toute façon depuis les
        # lignes, il n'est jamais cru sur parole.
        if value.lower() not in MODES_PAIEMENT | {MODE_PAIEMENT_MIXTE}:
            raise ValueError("mode_paiement invalide")
        return value

    @field_validator("type_requisition")
    @classmethod
    def validate_type_requisition(cls, value: str):
        allowed = {"classique", "remboursement_transport"}
        if value.lower() not in allowed:
            raise ValueError("type_requisition invalide")
        return value

    @field_validator("nature_requisition", mode="before")
    @classmethod
    def normaliser_nature_requisition(cls, value):
        # `mode="before"` est indispensable : la validation du Literal rejette
        # « budgetaire » avant qu'un validateur `after` ne puisse le remonter en
        # capitales, ce qui rendait la normalisation inopérante.
        if value is None:
            return "BUDGETAIRE"
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @model_validator(mode="after")
    def validate_instance_beneficiaire(self):
        # Une avance « à valoir » est une créance : sans instance bénéficiaire,
        # personne n'est désigné pour la rembourser et la dette est orpheline.
        if self.a_valoir and not (self.instance_beneficiaire or "").strip():
            raise ValueError("instance_beneficiaire est requis pour une réquisition à valoir")
        if self.a_valoir and self.lignes and all(
            (l.a_valoir_pourcentage if l.a_valoir_pourcentage is not None else l.montant_a_valoir) == 0
            for l in self.lignes
        ):
            raise ValueError("Aucune part à valoir : indiquez-en une, ou décochez « À valoir »")
        if self.type_requisition == "remboursement_transport" and self.nature_requisition != "BUDGETAIRE":
            raise ValueError("remboursement_transport doit rester une réquisition BUDGETAIRE")
        if self.nature_requisition == "FONDS_DE_TIERS":
            tiers_nom = (self.tiers_nom_libre or "").strip() or None
            if self.tiers_organisation_id is not None and tiers_nom is not None:
                raise ValueError("tiers_organisation_id et tiers_nom_libre sont exclusifs")
            if self.tiers_organisation_id is None and tiers_nom is None:
                raise ValueError("tiers_organisation_id ou tiers_nom_libre requis pour FONDS_DE_TIERS")
            self.tiers_nom_libre = tiers_nom
        else:
            self.tiers_organisation_id = None
            self.tiers_nom_libre = None
            self.fonds_tiers_lignes = None
        if self.beneficiaire is not None:
            self.beneficiaire = self.beneficiaire.strip() or None
        # Rembourser une recette à identifier, c'est rendre l'argent à quelqu'un
        # de précis : la recette et le bénéficiaire sont la pièce elle-même.
        if self.nature_requisition == "RECETTE_A_IDENTIFIER":
            if self.recette_a_identifier_id is None:
                raise ValueError("recette_a_identifier_id requis pour rembourser une recette à identifier")
            if not self.beneficiaire:
                raise ValueError("beneficiaire est requis pour rembourser une recette à identifier")
        else:
            self.recette_a_identifier_id = None
        return self


class RequisitionUpdate(DecimalBaseModel):
    objet: str | None = None
    mode_paiement: str | None = None
    type_requisition: str | None = None
    nature_requisition: Literal["BUDGETAIRE", "HORS_BUDGET", "FONDS_DE_TIERS", "RECETTE_A_IDENTIFIER"] | None = None
    montant_total: Decimal | None = Field(default=None, gt=0)
    service_id: int | None = None
    compte_bancaire_id: int | None = None
    status: str | None = None
    statut: str | None = None
    created_by: UUID | None = None
    validee_par: UUID | None = None
    validee_le: datetime | None = None
    approuvee_par: UUID | None = None
    approuvee_le: datetime | None = None
    signed_by_id: UUID | None = None
    signed_at: datetime | None = None
    payee_par: UUID | None = None
    payee_le: datetime | None = None
    motif_rejet: str | None = None
    a_valoir: bool | None = None
    #: En passant à valoir : aucune ligne ne l'est tant qu'elle ne dit pas sa
    #: part. Absent, toutes le sont en entier.
    a_valoir_par_ligne: bool = False
    decaissement_progressif: bool | None = None
    #: Envoyé à null, retire le projet ; absent, ne change rien.
    project_activity_id: int | None = None
    beneficiaire: str | None = Field(default=None, max_length=200)
    instance_beneficiaire: str | None = None
    #: Qui est le bénéficiaire (EXPERT, PERSONNEL, UTILISATEUR, EXTERNE) et comment le joindre :
    #: il est prévenu quand les fonds lui sont remis.
    beneficiaire_type: Literal["EXPERT", "PERSONNEL", "UTILISATEUR", "EXTERNE"] | None = None
    beneficiaire_ref_id: str | None = Field(default=None, max_length=64)
    beneficiaire_email: str | None = Field(default=None, max_length=200)
    beneficiaire_telephone: str | None = Field(default=None, max_length=50)
    tiers_organisation_id: int | None = None
    tiers_nom_libre: str | None = Field(default=None, max_length=255)
    fonds_tiers_lignes: list[FondsTiersLigneIn] | None = None
    notes_a_valoir: str | None = None
    updated_at: datetime | None = None

    @field_validator("mode_paiement")
    @classmethod
    def validate_mode_paiement(cls, value: str | None):
        if value is None:
            return value
        if value.lower() not in MODES_PAIEMENT | {MODE_PAIEMENT_MIXTE}:
            raise ValueError("mode_paiement invalide")
        return value

    @field_validator("type_requisition")
    @classmethod
    def validate_type_requisition(cls, value: str | None):
        if value is None:
            return value
        allowed = {"classique", "remboursement_transport"}
        if value.lower() not in allowed:
            raise ValueError("type_requisition invalide")
        return value

    @field_validator("nature_requisition", mode="before")
    @classmethod
    def normaliser_nature_requisition(cls, value):
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @model_validator(mode="after")
    def validate_fonds_tiers_identity(self):
        if self.beneficiaire is not None:
            self.beneficiaire = self.beneficiaire.strip() or None
        if self.tiers_nom_libre is not None:
            self.tiers_nom_libre = self.tiers_nom_libre.strip() or None
        if self.tiers_organisation_id is not None and self.tiers_nom_libre is not None:
            raise ValueError("tiers_organisation_id et tiers_nom_libre sont exclusifs")
        return self

class RequisitionOut(DecimalBaseModel):
    id: UUID
    numero_requisition: str
    reference_numero: str | None = None
    objet: str
    mode_paiement: str
    type_requisition: str
    nature_requisition: Literal["BUDGETAIRE", "HORS_BUDGET", "FONDS_DE_TIERS", "RECETTE_A_IDENTIFIER"] = "BUDGETAIRE"
    montant_total: Decimal
    date_requisition: datetime | None = None
    devise: str | None = "USD"
    montant_deja_paye: Decimal | None = None
    lignes_count: int | None = None
    service_id: int | None = None
    compte_bancaire_id: int | None = None
    # Découpage du règlement, dérivé des lignes. Une seule entrée dans le cas
    # courant ; plusieurs dès que les lignes visent des modes ou des comptes
    # différents, chacune payable indépendamment des autres.
    volets_reglement: list[VoletReglementOut] | None = None
    status: str
    statut: str
    dossier_id: UUID | None = None
    examen_status: str | None = None
    examen_commentaire: str | None = None
    examen_par: UUID | None = None
    examen_le: datetime | None = None
    created_by: UUID | None = None
    validee_par: UUID | None = None
    validee_le: datetime | None = None
    approuvee_par: UUID | None = None
    approuvee_le: datetime | None = None
    signed_by_id: UUID | None = None
    signed_at: datetime | None = None
    payee_par: UUID | None = None
    payee_le: datetime | None = None
    motif_rejet: str | None = None
    a_valoir: bool | None = False
    #: Montant à valoir : le total, ou la somme des parts des lignes. Absent des
    #: réponses qui ne chargent pas les lignes.
    montant_a_valoir: Decimal | None = None
    decaissement_progressif: bool | None = False
    project_activity_id: int | None = None
    beneficiaire: str | None = None
    instance_beneficiaire: str | None = None
    beneficiaire_type: str | None = None
    beneficiaire_ref_id: str | None = None
    beneficiaire_email: str | None = None
    beneficiaire_telephone: str | None = None
    tiers_organisation_id: int | None = None
    tiers_nom_libre: str | None = None
    fonds_tiers_lignes: list[FondsTiersLigneOut] | None = None
    recette_a_identifier_id: UUID | None = None
    notes_a_valoir: str | None = None
    req_titre_officiel_hist: str | None = None
    req_label_gauche_hist: str | None = None
    req_nom_gauche_hist: str | None = None
    req_label_droite_hist: str | None = None
    req_nom_droite_hist: str | None = None
    signataire_g_label: str | None = None
    signataire_g_nom: str | None = None
    signataire_d_label: str | None = None
    signataire_d_nom: str | None = None
    print_settings_snapshot: dict[str, Any] | None = None
    organisation_snapshot: dict[str, Any] | None = None
    bank_account_snapshot: dict[str, Any] | None = None
    signatories_snapshot: dict[str, Any] | None = None
    historical_snapshot_status: str | None = None
    snapshot_created_at: datetime | None = None
    snapshot_version: int | None = None
    row_version: int | None = None
    exchange_rate_snapshot: Decimal | None = None
    exchange_rate_source: str | None = None
    exchange_rate_date: datetime | None = None
    base_amount_snapshot: Decimal | None = None
    converted_amount_snapshot: Decimal | None = None
    import_source: str | None = None
    annexe: "RequisitionAnnexeOut | None" = None
    remboursement_transport: dict[str, Any] | None = None
    lignes: "list[LigneRequisitionOut] | None" = None
    created_at: datetime
    updated_at: datetime


class RequisitionAnnexeOut(DecimalBaseModel):
    id: UUID
    requisition_id: UUID
    file_path: str
    filename: str
    file_type: str
    file_size: int
    upload_date: datetime
    document_kind: str | None = None
    document_version: int | None = None
    supersedes_id: UUID | None = None
    uploaded_by: UUID | None = None
    document_source: str | None = None
    content_sha256: str | None = None


class LigneRequisitionCreate(DecimalBaseModel):
    requisition_id: UUID
    budget_poste_id: int | None = None
    rubrique: str = Field(min_length=2)
    description: str = Field(min_length=3)
    quantite: int = 1
    montant_unitaire: Decimal = Field(gt=0)
    montant_total: Decimal = Field(gt=0)
    devise: str | None = "USD"
    mode_paiement: str | None = None
    compte_bancaire_id: int | None = None
    # Part remboursée par l'autre instance (réquisition à valoir) : un montant
    # OU un pourcentage de la ligne. Ni l'un ni l'autre : la ligne entière.
    montant_a_valoir: Decimal | None = Field(default=None, ge=0)
    a_valoir_pourcentage: Decimal | None = Field(default=None, ge=0, le=100, decimal_places=2)

    @field_validator("mode_paiement")
    @classmethod
    def validate_ligne_mode_paiement(cls, value: str | None):
        if value is None:
            return value
        if value.lower() not in MODES_PAIEMENT:
            raise ValueError("mode_paiement invalide")
        return value.lower()




class LigneRequisitionUpdate(DecimalBaseModel):
    """Correction d'une ligne existante.

    Mêmes champs que la création, sans `requisition_id` : une ligne ne change
    pas de réquisition. Tout est requis — la ligne est réécrite en entier et
    repasse par les mêmes contrôles budgétaires que sa création, plutôt que de
    se voir amender champ par champ sans revoir le disponible du poste.
    """

    budget_poste_id: int | None = None
    rubrique: str = Field(min_length=2)
    description: str = Field(min_length=3)
    quantite: int = 1
    montant_unitaire: Decimal = Field(gt=0)
    montant_total: Decimal = Field(gt=0)
    devise: str | None = "USD"
    mode_paiement: str | None = None
    compte_bancaire_id: int | None = None
    # Part remboursée par l'autre instance (réquisition à valoir) : un montant
    # OU un pourcentage de la ligne. Ni l'un ni l'autre : la ligne entière.
    montant_a_valoir: Decimal | None = Field(default=None, ge=0)
    a_valoir_pourcentage: Decimal | None = Field(default=None, ge=0, le=100, decimal_places=2)

    @field_validator("mode_paiement")
    @classmethod
    def validate_ligne_mode_paiement(cls, value: str | None):
        if value is None:
            return value
        if value.lower() not in MODES_PAIEMENT:
            raise ValueError("mode_paiement invalide")
        return value.lower()


class LigneRequisitionOut(DecimalBaseModel):
    id: UUID
    requisition_id: UUID
    budget_poste_id: int | None = None
    rubrique: str
    description: str
    quantite: int
    montant_unitaire: Decimal
    montant_total: Decimal
    devise: str | None = "USD"
    mode_paiement: str | None = None
    compte_bancaire_id: int | None = None
    montant_a_valoir: Decimal | None = None
    a_valoir_pourcentage: Decimal | None = None
    budget_poste_code_snapshot: str | None = None
    budget_poste_libelle_snapshot: str | None = None
    montant_alloue_snapshot: Decimal | None = None
    montant_disponible_snapshot: Decimal | None = None


class RequisitionListResponse(DecimalBaseModel):
    items: list[RequisitionOut]
    total: int | None = None


class UserInfo(DecimalBaseModel):
    id: UUID
    prenom: str | None = None
    nom: str | None = None
    email: str | None = None


class RequisitionWithUserOut(RequisitionOut):
    demandeur: UserInfo | None = None
    validateur: UserInfo | None = None
    approbateur: UserInfo | None = None
    examinateur: UserInfo | None = None
    caissier: UserInfo | None = None


RequisitionOut.model_rebuild()
RequisitionWithUserOut.model_rebuild()


class RequisitionExamenPayload(DecimalBaseModel):
    commentaire: str | None = None

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import ConfigDict, Field

from app.schemas.base import DecimalBaseModel
from app.schemas.requisition import RequisitionWithUserOut


class ParticipantTransportBase(DecimalBaseModel):
    nom: str
    titre_fonction: str
    montant: Decimal = Field(default=0)
    type_participant: Literal["principal", "assistant"]
    expert_comptable_id: UUID | None = None
    ordre: int | None = None


class ParticipantTransportCreate(ParticipantTransportBase):
    remboursement_id: UUID


class ParticipantTransportResponse(ParticipantTransportBase):
    id: UUID
    remboursement_id: UUID
    created_at: datetime

    model_config = ConfigDict(from_attributes=True, json_encoders={Decimal: str})


class ParticipantsTransportOrdre(DecimalBaseModel):
    # Identifiants des participants, dans l'ordre voulu à l'impression.
    participant_ids: list[UUID]


class RemboursementTransportBase(DecimalBaseModel):
    instance: str
    type_reunion: Literal["bureau", "commission", "commission_ad_hoc", "conseil", "atelier"]
    nature_reunion: str
    nature_travail: list[str] = Field(default_factory=list)
    lieu: str
    date_reunion: datetime
    heure_debut: str | None = None
    heure_fin: str | None = None
    montant_total: Decimal = Field(default=0)
    requisition_id: UUID | None = None


class RemboursementTransportCreate(RemboursementTransportBase):
    created_by: UUID | None = None
    #: REQUISITION_PROPRE : `requisition_id` est la réquisition créée pour la
    #: réunion (circuit historique). IMPUTATION : la réunion est proposée sur le
    #: reliquat de `financement_requisition_id`, sans réquisition propre.
    mode_financement: Literal["REQUISITION_PROPRE", "IMPUTATION"] = "REQUISITION_PROPRE"
    financement_requisition_id: UUID | None = None
    service_id: int | None = None
    budget_poste_id: int | None = None
    devise: Literal["USD", "CDF"] = "USD"


class ImputationReunionOut(DecimalBaseModel):
    id: UUID
    remboursement_id: UUID
    numero_remboursement: str | None = None
    date_reunion: datetime | None = None
    nature_reunion: str | None = None
    requisition_id: UUID
    numero_requisition: str | None = None
    objet_requisition: str | None = None
    demandeur_id: UUID | None = None
    demandeur_nom: str | None = None
    budget_poste_id: int
    budget_poste_code: str | None = None
    budget_poste_libelle: str | None = None
    montant: Decimal
    devise: str
    #: PROPOSEE, AUTORISEE, REFUSEE, RETIREE, ANNULEE.
    statut: str
    #: Statut de la tranche une fois autorisée : AUTORISE, PAYE, ANNULE.
    ordre_decaissement_id: UUID | None = None
    numero_ordre: str | None = None
    ordre_statut: str | None = None
    bascule_progressif: bool = False
    proposee_par_nom: str | None = None
    proposee_le: datetime
    decidee_par_nom: str | None = None
    decidee_le: datetime | None = None
    motif: str | None = None
    #: L'utilisateur courant peut-il autoriser ou refuser (demandeur ou admin) ?
    par_dotation: bool = False
    peut_decider: bool = False


class ImputationProposer(DecimalBaseModel):
    requisition_id: UUID


class ImputationAutoriser(DecimalBaseModel):
    mode_paiement: str | None = None
    compte_bancaire_id: int | None = None
    caisse_id: int | None = None


class ImputationMotif(DecimalBaseModel):
    motif: str | None = Field(default=None, max_length=2000)


class ImputationRefuser(DecimalBaseModel):
    motif: str = Field(min_length=3, max_length=2000)


class RequisitionFinancable(DecimalBaseModel):
    id: UUID
    numero_requisition: str
    objet: str
    status: str
    devise: str
    montant_total: Decimal
    disponible_poste: Decimal
    decaissement_progressif: bool
    service_id: int | None = None
    service_libelle: str | None = None
    demandeur_nom: str | None = None
    date_requisition: datetime | None = None
    #: Restant de la dotation de l'unité sur ce poste ; une réunion qui y tient
    #: est autorisée d'office. None : l'unité n'est pas dotée ici.
    dotation_restante: Decimal | None = None


class ReliquatPosteOut(DecimalBaseModel):
    budget_poste_id: int | None = None
    budget_poste_code: str | None = None
    budget_poste_libelle: str | None = None
    enveloppe: Decimal
    paye: Decimal
    autorise: Decimal
    propose: Decimal
    reserve_dotations: Decimal = Decimal("0")
    disponible: Decimal


class DotationReunionOut(DecimalBaseModel):
    id: UUID
    service_id: int
    service_code: str | None = None
    service_libelle: str | None = None
    budget_poste_id: int
    budget_poste_code: str | None = None
    budget_poste_libelle: str | None = None
    montant: Decimal
    devise: str
    consomme: Decimal
    paye: Decimal
    restant: Decimal
    statut: str
    creee_par_nom: str | None = None
    creee_le: datetime
    motif: str | None = None


class DotationCreer(DecimalBaseModel):
    service_id: int
    budget_poste_id: int
    montant: Decimal = Field(gt=0)


class DotationModifier(DecimalBaseModel):
    montant: Decimal = Field(gt=0)


class ReliquatRequisitionOut(DecimalBaseModel):
    requisition_id: UUID
    numero_requisition: str | None = None
    devise: str
    montant_total: Decimal
    montant_avant_cloture: Decimal | None = None
    paye: Decimal
    autorise: Decimal
    propose: Decimal
    reserve_dotations: Decimal = Decimal("0")
    disponible: Decimal
    decaissement_progressif: bool
    reliquat_cloture_le: datetime | None = None
    peut_cloturer: bool = False
    peut_doter: bool = False
    postes: list[ReliquatPosteOut]
    imputations: list[ImputationReunionOut]
    dotations: list[DotationReunionOut] = []


class ClotureReliquatOut(DecimalBaseModel):
    requisition_id: UUID
    numero_requisition: str | None = None
    montant_avant: Decimal
    montant_apres: Decimal
    montant_rendu: Decimal
    status: str


class ClotureExerciceOut(DecimalBaseModel):
    cloturees: list[ClotureReliquatOut]
    ignorees: list[dict]


class RemboursementTransportResponse(RemboursementTransportBase):
    id: UUID
    numero_remboursement: str
    reference_numero: str | None = None
    pdf_path: str | None = None
    service_id: int | None = None
    service_code: str | None = None
    service_libelle: str | None = None
    created_at: datetime
    created_by: UUID | None = None
    trans_titre_officiel_hist: str | None = None
    trans_label_gauche_hist: str | None = None
    trans_nom_gauche_hist: str | None = None
    trans_label_droite_hist: str | None = None
    trans_nom_droite_hist: str | None = None
    signataire_g_label: str | None = None
    signataire_g_nom: str | None = None
    signataire_d_label: str | None = None
    signataire_d_nom: str | None = None
    participants: list[ParticipantTransportResponse] | None = None
    requisition: RequisitionWithUserOut | None = None
    mode_financement: str = "REQUISITION_PROPRE"
    budget_poste_id: int | None = None
    devise: str = "USD"
    #: Imputation en cours (ou la dernière) d'une réunion financée sur une autre réquisition.
    imputation: ImputationReunionOut | None = None

    model_config = ConfigDict(from_attributes=True, json_encoders={Decimal: str})


class RemboursementTransportBrouillonSave(DecimalBaseModel):
    service_id: int
    # Contenu du formulaire (réunion, participants, présences) : libre, le
    # brouillon n'engage rien. La validation a lieu à la finalisation.
    contenu: dict = Field(default_factory=dict)


class RemboursementTransportBrouillonResponse(DecimalBaseModel):
    id: UUID
    service_id: int
    service_code: str | None = None
    service_libelle: str | None = None
    contenu: dict
    created_by: UUID | None = None
    created_by_nom: str | None = None
    updated_by_nom: str | None = None
    created_at: datetime
    updated_at: datetime


# ----------------------------------------------------------------------
# Convocation d'une réunion en préparation (brouillon)
# ----------------------------------------------------------------------


class ConvocationDestinataire(DecimalBaseModel):
    nom: str = ""
    titre_fonction: str = ""
    # Adresse proposée : celle de la dernière convocation, sinon celle de
    # l'expert-comptable ou du membre du service portant ce nom.
    email: str | None = None
    source: Literal["convocation", "expert", "membre"] | None = None


class ConvocationEnvoi(DecimalBaseModel):
    destinataires: list[ConvocationDestinataire] = Field(min_length=1, max_length=200)
    message: str = Field(default="", max_length=4000)


class ConvocationEchec(DecimalBaseModel):
    email: str
    raison: str


class ConvocationResultat(DecimalBaseModel):
    envoyes: int
    echecs: list[ConvocationEchec]
    contenu: dict


class PiecesReunionAnnexer(DecimalBaseModel):
    requisition_id: UUID
    #: Réunion imputée : ses pièces vont à la réquisition qui la finance,
    #: rattachées à elle seule.
    remboursement_id: UUID | None = None

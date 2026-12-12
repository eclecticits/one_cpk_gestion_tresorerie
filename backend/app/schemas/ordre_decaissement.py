from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from app.schemas.base import DecimalBaseModel
from app.schemas.requisition import UserInfo
from app.services.reglement import MODES_PAIEMENT


class OrdreDecaissementCreate(DecimalBaseModel):
    # None = ordre de sortie directe (sans réquisition), plafonné à 100 USD
    requisition_id: UUID | None = None
    beneficiaire: str = Field(min_length=2, max_length=200)
    #: Qui est le bénéficiaire (EXPERT, PERSONNEL, UTILISATEUR, EXTERNE) et comment le joindre :
    #: il est prévenu quand les fonds lui sont remis.
    beneficiaire_type: Literal["EXPERT", "PERSONNEL", "UTILISATEUR", "EXTERNE"] | None = None
    beneficiaire_ref_id: str | None = Field(default=None, max_length=64)
    beneficiaire_email: str | None = Field(default=None, max_length=200)
    beneficiaire_telephone: str | None = Field(default=None, max_length=50)
    #: Pour une collation, le total est DÉRIVÉ du nombre de participants et du
    #: prix par tête : ce qui est envoyé ici sert l'affichage, le serveur
    #: recalcule. Entre ce qu'il contrôle et ce qu'il paie, un écart n'aurait
    #: aucune raison d'exister.
    montant: Decimal = Field(gt=0)
    #: 'SIMPLE' = sortie directe ordinaire, bornée par un plafond de montant.
    #: 'COLLATION' = collation de réunion, bornée PAR TÊTE. Le type ne dispense
    #: d'aucun contrôle : il change l'unité de ce qui est mesuré.
    type_sortie: Literal["SIMPLE", "COLLATION"] = "SIMPLE"
    reunion_intitule: str | None = Field(default=None, max_length=200)
    reunion_date: date | None = None
    participants: int | None = Field(default=None, gt=0)
    montant_par_personne: Decimal | None = Field(default=None, gt=0)
    devise: Literal["USD", "CDF"] = "USD"
    motif: str | None = None
    # Définition « en amont » (sorties directes programmées type réquisition).
    service_id: int | None = None
    # Répartition de la tranche par poste budgétaire. Chaque entrée :
    # {budget_poste_id, montant (ou montant_total), libelle?}. Somme = montant.
    lignes: list[dict[str, Any]] | None = None
    # Projet ou activité financé (facultatif, sorties directes seulement).
    project_activity_id: int | None = None
    # Volet de règlement de la tranche. Absent, l'ordre hérite du mode de la
    # réquisition — comportement historique. Le canal est toujours déduit du
    # mode, jamais reçu du client.
    mode_paiement: str | None = None
    compte_bancaire_id: int | None = None
    #: Caisse qui paiera un volet en espèces. Absente : la caisse choisie au
    #: guichet (la caisse par défaut d'abord). Ignorée pour un volet bancaire.
    caisse_id: int | None = None
    #: Avance « à valoir » (sorties directes seulement) : dépense faite pour
    #: une autre instance, qui la rembourse.
    a_valoir: bool = False
    instance_beneficiaire: str | None = Field(default=None, max_length=200)
    notes_a_valoir: str | None = None

    @model_validator(mode="after")
    def validate_instance_beneficiaire(self):
        # Même règle que la réquisition : sans instance qui rembourse, la
        # créance est orpheline.
        if self.a_valoir and not (self.instance_beneficiaire or "").strip():
            raise ValueError("instance_beneficiaire est requis pour une sortie à valoir")
        return self

    @field_validator("mode_paiement")
    @classmethod
    def validate_mode_paiement(cls, value: str | None):
        if value is None:
            return value
        if value.lower() not in MODES_PAIEMENT:
            raise ValueError("mode_paiement invalide")
        return value.lower()


class OrdreDecaissementCancel(DecimalBaseModel):
    motif_annulation: str = Field(min_length=3)


class OrdreDecaissementOut(DecimalBaseModel):
    id: UUID
    organisation_id: int
    requisition_id: UUID | None = None
    numero_ordre: str
    beneficiaire: str
    beneficiaire_type: str | None = None
    beneficiaire_ref_id: str | None = None
    beneficiaire_email: str | None = None
    beneficiaire_telephone: str | None = None
    montant: Decimal
    montant_usd_snapshot: Decimal | None = None
    devise: str
    motif: str | None = None
    type_sortie: str = "SIMPLE"
    reunion_intitule: str | None = None
    reunion_date: date | None = None
    participants: int | None = None
    montant_par_personne: Decimal | None = None
    #: Frais bancaires : ce qui identifie le débit sur le relevé.
    frais_nature: str | None = None
    frais_reference: str | None = None
    frais_date_valeur: date | None = None
    #: Rendu au constat seulement : le débit dépasse-t-il le seuil d'alerte ?
    #: Le seuil n'interdit rien, la banque a déjà prélevé.
    au_dela_du_seuil: bool | None = None
    seuil_alerte_usd: Decimal | None = None
    service_id: int | None = None
    lignes: list[dict[str, Any]] | None = None
    project_activity_id: int | None = None
    a_valoir: bool = False
    instance_beneficiaire: str | None = None
    notes_a_valoir: str | None = None
    mode_paiement: str | None = None
    canal: str | None = None
    compte_bancaire_id: int | None = None
    caisse_id: int | None = None
    statut: str
    autorise_par: UUID | None = None
    autorise_le: datetime | None = None
    autorise_par_user: UserInfo | None = None
    paye_par: UUID | None = None
    paye_le: datetime | None = None
    paye_par_user: UserInfo | None = None
    sortie_fonds_id: UUID | None = None
    sortie_reference_numero: str | None = None
    annule_par: UUID | None = None
    annule_le: datetime | None = None
    motif_annulation: str | None = None
    created_at: datetime
    requisition_numero: str | None = None
    requisition_objet: str | None = None
    requisition_montant_total: Decimal | None = None
    requisition_status: str | None = None


class OrdreDecaissementListResponse(DecimalBaseModel):
    items: list[OrdreDecaissementOut]
    total: int
    montant_total_requisition: Decimal | None = None
    total_paye: Decimal = Decimal("0")
    total_autorise_non_paye: Decimal = Decimal("0")
    reliquat: Decimal | None = None

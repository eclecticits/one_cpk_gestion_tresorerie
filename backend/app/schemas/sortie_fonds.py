from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field

from app.schemas.base import DecimalBaseModel
from app.schemas.requisition import RequisitionOut, RequisitionWithUserOut, UserInfo
from uuid import UUID


class SortieFondsCreate(DecimalBaseModel):
    type_sortie: str
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    requisition_id: UUID | None = None
    ordre_decaissement_id: UUID | None = None
    rubrique_code: str | None = None
    budget_poste_id: int | None = None
    nature_mouvement: Literal["BUDGETAIRE", "HORS_BUDGET_A_REGULARISER", "FONDS_DE_TIERS", "TRANSFERT_INTERNE", "A_IDENTIFIER"] = "BUDGETAIRE"
    hors_budget_status: Literal["A_REGULARISER", "PARTIELLEMENT_AFFECTE", "AFFECTE_BUDGET", "MAINTENU_HORS_BUDGET", "ANNULE"] | None = None
    fonds_tiers_operation_id: UUID | None = None
    service_id: int | None = None
    montant_paye: Decimal = Field(gt=0)
    date_paiement: datetime | str | None = None
    mode_paiement: str
    reference: str | None = None
    devise: Literal["USD", "CDF"] = "USD"
    canal: Literal["CAISSE", "BANQUE"] = "CAISSE"
    compte_bancaire_id: int | None = None
    #: Caisse débitée (canal CAISSE) ou approvisionnée ; vide = caisse par défaut.
    caisse_id: int | None = None
    statut: str | None = None
    motif: str | None = None
    beneficiaire: str | None = None
    #: Qui est le bénéficiaire : EXPERT, PERSONNEL, UTILISATEUR ou EXTERNE. Vide pour une
    #: sortie dont la caisse ne précise rien (le nom seul est alors retenu).
    beneficiaire_type: Literal["EXPERT", "PERSONNEL", "UTILISATEUR", "EXTERNE"] | None = None
    #: Identifiant de la fiche choisie ; vide pour un nouvel externe.
    beneficiaire_ref_id: str | None = Field(default=None, max_length=64)
    beneficiaire_email: str | None = Field(default=None, max_length=200)
    beneficiaire_telephone: str | None = Field(default=None, max_length=50)
    #: Décision du caissier ; None = la règle des postes budgétaires s'applique.
    justificatif_requis: bool | None = None
    piece_justificative: str | None = None
    commentaire: str | None = None
    created_by: UUID | None = None
    #: Projet d'une sortie directe (facultatif). Ignoré quand la sortie paie
    #: une réquisition : c'est le projet de la réquisition qui compte.
    project_activity_id: int | None = None
    #: Espace d'où l'opération est saisie (caisse ou compte précis) : le serveur
    #: refuse ce qui toucherait une autre poche. Vide hors espace.
    espace_canal: Literal["CAISSE", "BANQUE"] | None = None
    espace_compte_bancaire_id: int | None = None
    espace_caisse_id: int | None = None


class SortieFondsDraftCreate(DecimalBaseModel):
    type_sortie: str = "requisition"
    requisition_id: UUID | None = None
    ordre_decaissement_id: UUID | None = None
    rubrique_code: str | None = None
    budget_poste_id: int | None = None
    service_id: int | None = None
    montant_paye: Decimal = Field(default=Decimal("0"), ge=0)
    date_paiement: datetime | str | None = None
    mode_paiement: str = "cash"
    reference: str | None = None
    devise: Literal["USD", "CDF"] = "USD"
    canal: Literal["CAISSE", "BANQUE"] = "CAISSE"
    compte_bancaire_id: int | None = None
    #: Caisse débitée (canal CAISSE) ou approvisionnée ; vide = caisse par défaut.
    caisse_id: int | None = None
    motif: str | None = None
    beneficiaire: str | None = None
    piece_justificative: str | None = None
    commentaire: str | None = None
    #: Espace d'où l'opération est saisie (caisse ou compte précis) : le serveur
    #: refuse ce qui toucherait une autre poche. Vide hors espace.
    espace_canal: Literal["CAISSE", "BANQUE"] | None = None
    espace_compte_bancaire_id: int | None = None
    espace_caisse_id: int | None = None


class TrancheDecaissementOut(DecimalBaseModel):
    """Place d'une sortie dans une réquisition payée en plusieurs fois."""

    numero: int
    nombre: int
    cumul_paye: Decimal
    montant_total: Decimal
    reste: Decimal
    devise: str
    #: Motif de l'ordre de décaissement : ce que cette tranche paie.
    objet: str | None = None


class SortieFondsOut(DecimalBaseModel):
    id: UUID
    type_sortie: str
    requisition_id: UUID | None = None
    rubrique_code: str | None = None
    budget_poste_id: int | None = None
    budget_poste_code: str | None = None
    budget_poste_libelle: str | None = None
    service_id: int | None = None
    montant_paye: Decimal
    date_paiement: datetime | None = None
    mode_paiement: str
    reference: str | None = None
    devise: Literal["USD", "CDF"] = "USD"
    canal: Literal["CAISSE", "BANQUE"] = "CAISSE"
    compte_bancaire_id: int | None = None
    #: Caisse débitée (canal CAISSE) ou approvisionnée ; vide = caisse par défaut.
    caisse_id: int | None = None
    reference_numero: str | None = None
    idempotency_key: str | None = None
    nature_mouvement: Literal["BUDGETAIRE", "HORS_BUDGET_A_REGULARISER", "FONDS_DE_TIERS", "TRANSFERT_INTERNE", "A_IDENTIFIER"] = "BUDGETAIRE"
    impact_budgetaire: bool | None = None
    hors_budget_status: Literal["A_REGULARISER", "PARTIELLEMENT_AFFECTE", "AFFECTE_BUDGET", "MAINTENU_HORS_BUDGET", "ANNULE"] | None = None
    fonds_tiers_operation_id: UUID | None = None
    recette_a_identifier_id: UUID | None = None
    #: Part déjà imputée au budget par régularisation (0 hors de ce cas).
    montant_affecte_budget: Decimal = Decimal("0")
    pdf_path: str | None = None
    #: Table d'où vient la ligne : `legacy` (`sorties_fonds`) ou
    #: `transfert_interne` (moteur dédié). Même vocabulaire que les lignes
    #: d'entrées internes. L'écran en a besoin pour savoir que « annuler » veut
    #: dire « contre-passer » de ce côté-là, et qu'aucune fenêtre de 30 minutes
    #: ne s'y applique — l'opération n'y réécrit jamais le passé.
    origine: Literal["legacy", "transfert_interne"] = "legacy"
    statut: str
    statut_comptabilisation: str = "NON_COMPTABILISEE"
    message_comptabilisation: str | None = None
    motif_annulation: str | None = None
    annulee_le: datetime | None = None
    annulee_par_id: UUID | None = None
    annulation_ip: str | None = None
    ancien_statut: str | None = None
    exchange_rate_snapshot: Decimal | None = None
    motif: str
    beneficiaire: str
    beneficiaire_type: str | None = None
    beneficiaire_email: str | None = None
    beneficiaire_telephone: str | None = None
    #: NON_REQUIS | ATTENDU | EN_RETARD | RECU | DISPENSE (EN_RETARD est lu de l'échéance).
    justificatif_statut: str = "NON_REQUIS"
    justificatif_echeance: datetime | None = None
    justificatif_relance_le: datetime | None = None
    justificatif_derniere_relance_le: datetime | None = None
    justificatif_nb_relances: int = 0
    justificatif_relance_prevue_le: datetime | None = None
    justificatif_recu_le: datetime | None = None
    justificatif_pieces: list[str] | None = None
    justificatif_motif_dispense: str | None = None
    piece_justificative: str | None = None
    commentaire: str | None = None
    annexes: list[str] | None = None
    created_by: UUID | None = None
    created_by_user: UserInfo | None = None
    programme_par_id: UUID | None = None
    programme_par_user: UserInfo | None = None
    annulee_par_user: UserInfo | None = None
    created_at: datetime
    requisition: RequisitionWithUserOut | RequisitionOut | None = None
    #: Renseignée seulement pour une réquisition payée en plusieurs fois.
    tranche: TrancheDecaissementOut | None = None
    is_reconciled: bool = False
    #: Projet effectif : celui de la sortie, sinon celui de sa réquisition.
    project_activity_id: int | None = None
    reconciled_at: datetime | None = None
    reconciled_by_id: UUID | None = None
    bank_statement_ref: str | None = None


class SortiesFondsListResponse(DecimalBaseModel):
    items: list[SortieFondsOut]
    total: int
    total_montant_paye: Decimal = Decimal("0")
    # Détail du total : vraies dépenses vs transferts internes caisse <-> banque.
    total_depenses_reelles: Decimal = Decimal("0")
    #: VOLUME des transferts internes : les deux sens additionnés. Un aller et
    #: un retour sont deux mouvements, et n'en compter qu'un masquerait une
    #: opération réelle.
    total_transferts_internes: Decimal = Decimal("0")
    #: NET signé des mêmes lignes, positif quand l'argent est allé de la caisse
    #: vers la banque. Un versement contre-passé donne un volume de deux fois le
    #: montant et un net nul : sans ce champ, l'écran affiche le double sans
    #: rien qui dise que la trésorerie n'a pas bougé.
    total_transferts_internes_net: Decimal = Decimal("0")
    # Retours en caisse de la période (reliquats rendus) et dépense nette qui en
    # découle : total_depenses_nettes = total_depenses_reelles - total_retours_caisse.
    # Attention : l'export Excel des sorties, lui, déduit les retours du total
    # GÉNÉRAL (transferts internes compris), son pied de colonne vaut donc
    # total_montant_paye - total_retours_caisse, et non total_depenses_nettes.
    total_retours_caisse: Decimal = Decimal("0")
    total_depenses_nettes: Decimal = Decimal("0")


class SortieFondsStatusUpdate(DecimalBaseModel):
    statut: str
    motif_annulation: str | None = None


class SortieFondsPaymentRejectPayload(DecimalBaseModel):
    motif_rejet: str


class JustificatifDecision(DecimalBaseModel):
    """Décision du caissier sur le justificatif d'une sortie déjà payée."""

    action: Literal["exiger", "ne_pas_exiger", "dispenser"]
    motif: str | None = Field(default=None, max_length=1000)

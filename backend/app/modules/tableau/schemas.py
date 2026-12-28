from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class TableauImportOut(BaseModel):
    id: int
    exercice: str
    date_situation: date
    source_type: str = "tableau"
    bilan_mode: int | None = None
    file_name: str
    file_sha256: str | None = None
    file_size: int | None = None
    status: str
    total_rows: int
    imported_rows: int
    accepted_rows: int = 0
    rejected_rows: int = 0
    error_count: int = 0
    error_message: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class TableauSortieOut(BaseModel):
    """Sortie du Tableau d'un membre : décès, démission, radiation, omission, cessation, transfert."""
    id: int
    situation: Literal["DECEDE", "DEMISSIONNAIRE", "RADIE", "OMIS", "CESSE", "TRANSFERE"]
    libelle: str
    date_effet: date
    lieu_deces: str | None = None
    motif_cessation: str | None = None
    societe_absorbante: str | None = None
    reference_decision: str | None = None
    #: Retour au Tableau : la sortie cesse de valoir à partir de cette année.
    date_retour: date | None = None
    reference_retour: str | None = None
    #: Années civiles complètes entre la sortie et le retour.
    annees_interruption: int | None = None
    observation: str | None = None
    piece_path: str | None = None
    piece_nom: str | None = None
    # Sortie posée par un transfert validé.
    transfert_id: int | None = None
    conseil_destination: str | None = None


class TableauRetourIn(BaseModel):
    """Retour au Tableau d'un membre sorti ; sans date, le retour est retiré."""
    date_retour: date | None = None
    reference_retour: str | None = Field(default=None, max_length=200)


class TableauStatutActifOut(BaseModel):
    """Statut « Actif » déclaré à la main : il prime sur le fichier des personnes physiques."""
    id: int
    actif: bool
    actif_fichier: bool | None = None
    date_effet: date
    inactif_depuis: date | None = None
    #: Années civiles complètes d'inactivité avant la reprise.
    annees_interruption: int | None = None
    motif: str
    libelle: str
    reference: str | None = None
    observation: str | None = None
    piece_path: str | None = None
    piece_nom: str | None = None
    created_at: datetime | None = None
    annule_le: datetime | None = None
    motif_annulation: str | None = None


class TableauDeliberationOut(BaseModel):
    """Délibération de la commission en vigueur : elle fixe la conclusion du membre."""
    id: int
    conclusion: Literal["INSCRIT", "NON INSCRIT", "À DÉLIBÉRER"]
    #: Ce que disait le calcul au moment de délibérer, puis ce qu'il dit aujourd'hui.
    conclusion_automatique: str | None = None
    verdict_automatique: str | None = None
    #: Les données ont changé depuis et le calcul conclurait autrement : à revoir.
    diverge: bool = False
    criteres: list[str] = Field(default_factory=list)
    #: Mise en règle : « justifiee » (critères remplis hors fichiers) ou « derogation » (à remplir).
    portee: Literal["justifiee", "derogation"] | None = None
    delai_regularisation: date | None = None
    motif: str
    libelle: str
    reference_seance: str | None = None
    observation: str | None = None
    piece_path: str | None = None
    piece_nom: str | None = None
    created_at: datetime | None = None
    revoquee_le: datetime | None = None
    motif_revocation: str | None = None


class TableauDossierOut(BaseModel):
    id: int
    import_id: int
    organisation_id: int | None = None
    exercice: str
    numero_ordre: str | None
    nom: str
    prenom: str | None
    categorie: str
    statut_membre: str | None
    cotisation_montant: float | None
    cotisation_payee: bool | None
    heures_forco: float | None
    assurance: bool | None
    chiffre_affaires: bool | None = None
    sexe: str | None = None
    date_naissance: date | None = None
    age: int | None = None
    nif: str | None = None
    anciennete: str | None = None
    annee_inscription: int | None = None
    anciennete_annees: int | None = None
    conclusion: str | None = None
    conclusion_motif: str | None = None
    email: str | None
    telephone: str | None
    cabinet: str | None
    statut_dossier: str
    anomalie_detectee: bool
    created_at: datetime
    date_situation: date | None = None
    source_file_name: str | None = None
    organisation_nom: str | None = None
    province: str | None = None
    actif: bool | None = None
    anciennete_libelle: str | None = None
    # Sociétés : lus dans raw_data, où l'import du classeur les range.
    raison_sociale: str | None = None
    associe_gerant: str | None = None
    # {etat, nom, numero_ordre, libelle} ; absent quand la condition n'est pas exigée.
    gerant_situation: dict[str, Any] | None = None
    # Stagiaires : de même, lus dans raw_data.
    maitre_stage: str | None = None
    date_debut_stage: date | None = None
    # Cotisation selon les notes de débit (situation des membres), si le membre
    # en a : elle fait foi sur `cotisation_payee`, qui est ce que disait l'import.
    cotisation_notes: dict[str, Any] | None = None
    # Assurance selon la période de validité définie pour la catégorie (affichage).
    assurance_valide: bool | None = None
    # atteint / insuffisant / non_requis / inconnu, selon le minimum de la catégorie.
    formation_etat: str | None = None
    # Minimum d'heures opposable au membre (palier d'ancienneté compris) et conclusion
    # de la tranche « de … à … heures » où tombe son NHV : pour colorer le NHV.
    formation_minimum: float | None = None
    formation_tranche: str | None = None
    # De retour au Tableau après une interruption : l'année du retour (formation jugée depuis).
    annee_retour: int | None = None
    # Sortie du Tableau qui vaut pour l'exercice : le membre n'est alors plus jugé.
    sortie: TableauSortieOut | None = None
    deliberation: TableauDeliberationOut | None = None
    # Mise en règle par une règle des réglages (tranche NHV, âge), sans décision de la commission :
    # {"type", "critere", "libelle"}.
    regle_deliberation: dict[str, Any] | None = None
    statut_actif: TableauStatutActifOut | None = None

    model_config = {"from_attributes": True}


class TableauAnalyseOut(BaseModel):
    id: int
    import_id: int
    exercice: str
    scope: Literal["import", "base"] = "import"
    status: str
    total_dossiers: int
    dossiers_complets: int
    dossiers_incomplets: int
    anomalies_count: int
    doublons_count: int
    cotisations_non_payees: int
    heures_forco_insuffisantes: int
    assurances_manquantes: int
    observations_ia: str | None
    stats_json: dict | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class TableauAnomalieOut(BaseModel):
    id: int
    # Absent pour un membre des fichiers PP/PM : `numero_ordre` et `membre_nom` le désignent.
    dossier_id: int | None = None
    numero_ordre: str | None = None
    membre_nom: str | None = None
    analyse_id: int | None = None
    type_anomalie: str
    gravite: str
    description: str
    champ_concerne: str | None
    valeur_trouvee: str | None
    valeur_attendue: str | None
    status: str
    created_at: datetime

    model_config = {"from_attributes": True}


class TableauDecisionOut(BaseModel):
    id: int
    dossier_id: int
    type_decision: str
    decision: str
    motif: str | None
    observations: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class TableauDecisionCreate(BaseModel):
    dossier_id: int
    type_decision: str
    decision: str
    motif: str | None = None
    observations: str | None = None


class TableauReportOut(BaseModel):
    id: int
    exercice: str
    type_rapport: str
    titre: str
    contenu: str | None
    format_sortie: str
    status: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class TableauReportCreate(BaseModel):
    import_id: int
    exercice: str
    scope: Literal["import", "base"] = "import"
    type_rapport: str = Field(default="analyse")
    titre: str
    instructions: str | None = None


class TableauStatsOut(BaseModel):
    dossiers_importes: int
    dossiers_analyses: int
    # null tant qu'aucune analyse de base à jour ne l'a établi : le compteur est
    # inconnu, pas nul.
    dossiers_incomplets: int | None = None
    anomalies_detectees: int
    decisions_a_valider: int
    imports_count: int
    last_exercice: str | None
    analyse_base_status: Literal["completed", "stale"] | None = None
    # Lus dans la base consolidée (dossiers et membres des fichiers sources).
    membres_base: int = 0
    en_regle: int = 0
    non_en_regle: int = 0
    a_deliberer: int = 0
    sans_conclusion: int = 0
    membres_signales: int = 0
    membres_sortis: int = 0
    # Pour les graphiques du tableau de bord.
    par_categorie: list[dict[str, Any]] = Field(default_factory=list)
    # {"cotisation": {"ok", "ko", "inconnu"}, ...} : seulement les catégories soumises au critère.
    criteres: dict[str, dict[str, int]] = Field(default_factory=dict)
    provinces: list[dict[str, Any]] = Field(default_factory=list)
    # Personnes physiques : sexe, actif ; tous : ancienneté selon le N° d'ordre.
    profil: dict[str, dict[str, int]] = Field(default_factory=dict)
    # Filtres appliqués aux chiffres ci-dessus, la base entière, et les membres
    # sans statut « Actif » que le filtre écarte.
    filtre: dict[str, str] = Field(default_factory=dict)
    membres_total: int = 0
    hors_filtre_actif_inconnu: int = 0


class TableauActualisationListItem(BaseModel):
    id: int
    date_situation: date
    revision_number: int
    actualized_at: datetime
    status: str
    reference_snapshot_id: int
    imports_count: int
    total_rows: int
    is_current: bool


class TableauActualisationListOut(BaseModel):
    items: list[TableauActualisationListItem]
    total: int


class TableauActualisationOut(TableauActualisationListItem):
    ruleset_version: str
    knowledge_cutoff_at: datetime | None = None
    metadata_json: dict | None = None


class TableauActualisationRowOut(BaseModel):
    id: int
    actualisation_id: int
    identity_id: int
    official_expert_id: uuid.UUID | None
    numero_ordre: str
    reference_status: str
    proposal_status: str
    official_values: dict
    proposed_values: dict
    field_provenance: dict
    differences: list[dict]
    difference_codes: list[str]
    anomalies: list[dict]
    anomaly_codes: list[str]


class TableauActualisationRowsOut(BaseModel):
    items: list[TableauActualisationRowOut]
    total: int
    limit: int
    offset: int


class TableauActualisationStatsOut(BaseModel):
    total: int
    proposal_status: dict[str, int]
    anomaly_rows: int
    reference_status: dict[str, int]


class TableauActualisationDetailOut(TableauActualisationRowOut):
    source_imports: list[dict] = []
    ca_declarations: list[dict] = []
    insurance_declarations: list[dict] = []


class TableauComparisonOut(BaseModel):
    exercice_a: str
    exercice_b: str
    dossiers_en_commun: int
    nouveaux_dans_b: int
    absents_de_b: int
    changements_categorie: int
    details: list[dict[str, Any]]


class TableauAnalyseRequest(BaseModel):
    import_id: int


class TableauComparisonRequest(BaseModel):
    exercice_a: str
    exercice_b: str


class TableauPVCreate(BaseModel):
    import_id: int
    exercice: str
    scope: Literal["import", "base"] = "import"
    instructions: str | None = None


class TableauCorrectionChampOut(BaseModel):
    """Correction à la main d'un champ ; `applique` est faux quand un fichier plus récent l'a remplacée."""
    id: int
    valeur: str | None = None
    valeur_fichier: Any = None
    valeur_fichier_a_la_correction: str | None = None
    motif: str
    par: str | None = None
    le: datetime
    applique: bool


class TableauMembreACompleterOut(BaseModel):
    """Membre connu par un fichier personnes physiques ou morales, encore sans dossier."""
    id: str
    import_id: int | None = None  # aucun pour un membre arrivé par transfert
    organisation_id: int
    organisation_nom: str | None = None
    numero_ordre: str | None = None
    nom: str
    categorie: str
    nif: str | None = None
    cabinet: str | None = None
    raison_sociale: str | None = None
    associe_gerant: str | None = None
    # {etat, nom, numero_ordre, libelle} ; absent quand la condition n'est pas exigée.
    gerant_situation: dict[str, Any] | None = None
    # Stagiaires : le cabinet de stage est dans `cabinet`.
    maitre_stage: str | None = None
    date_debut_stage: date | None = None
    cotisation_notes: dict[str, Any] | None = None
    assurance_valide: bool | None = None
    # Conclusion des règles de délibération, calculée à la lecture (rien n'est enregistré).
    conclusion: str | None = None
    conclusion_motif: str | None = None
    chiffre_affaires: bool | None = None
    formation_etat: str | None = None
    formation_minimum: float | None = None
    formation_tranche: str | None = None
    # De retour au Tableau après une interruption : l'année du retour (formation jugée depuis).
    annee_retour: int | None = None
    email: str | None = None
    telephone: str | None = None
    assurance: bool | None = None
    sexe: str | None = None
    nhv: float | None = None
    actif: bool | None = None
    province: str | None = None
    annee_inscription: int | None = None
    anciennete_libelle: str | None = None
    date_situation: date | None = None
    source_file_name: str | None = None
    signalements: list[str] = Field(default_factory=list)
    sortie: TableauSortieOut | None = None
    deliberation: TableauDeliberationOut | None = None
    # Mise en règle par une règle des réglages (tranche NHV, âge), sans décision de la commission :
    # {"type", "critere", "libelle"}.
    regle_deliberation: dict[str, Any] | None = None
    statut_actif: TableauStatutActifOut | None = None
    # Heures retenues par la règle, année par année, années écartées (voir `releves.detail_formation`).
    formation_detail: dict[str, Any] | None = None
    #: Champ → correction à la main en vigueur (voir `corrections.payload_corrections`).
    corrections: dict[str, TableauCorrectionChampOut] = Field(default_factory=dict)


class TableauBaseOut(BaseModel):
    """Base du Tableau : une situation par membre, tous imports de l'exercice confondus."""
    exercice: str
    national: bool = False
    organisations: list[int] = Field(default_factory=list)
    total_membres: int = 0
    total_dossiers: int = 0
    total_a_completer: int = 0
    membres_a_completer: list[TableauMembreACompleterOut] = Field(default_factory=list)
    province_options: list[str] = Field(default_factory=list)
    membres_sans_numero: int = 0
    imports_couverts: list[int] = Field(default_factory=list)
    analysis_import_id: int | None = None
    organisation_options: list[dict[str, Any]] = Field(default_factory=list)
    #: Effectif de chaque choix du filtre « Situation au Tableau » (clé = valeur du choix).
    #: Absent quand un filtre calculé par les règles (conclusion, cotisation…) est actif.
    effectifs_situation: dict[str, int] | None = None
    limit: int = 50
    offset: int = 0
    dossiers: list[TableauDossierOut] = Field(default_factory=list)


class TableauBaseAnalyseItem(BaseModel):
    """Sort d'un conseil dans une analyse nationale, qui n'est pas tout ou rien."""
    organisation_id: int
    organisation_nom: str | None = None
    status: Literal["ok", "erreur"]
    detail: str | None = None
    analyse: TableauAnalyseOut | None = None


class TableauBaseAnalyseResult(BaseModel):
    exercice: str
    national: bool = False
    analyses_count: int = 0
    erreurs_count: int = 0
    total_dossiers: int = 0
    analyses: list[TableauAnalyseOut] = Field(default_factory=list)
    resultats: list[TableauBaseAnalyseItem] = Field(default_factory=list)


class TableauDossierCorrection(BaseModel):
    changes: dict[str, Any] = Field(default_factory=dict)
    clear_fields: list[str] = Field(default_factory=list)
    motif: str = Field(min_length=3, max_length=500)


class TableauImportResult(BaseModel):
    """Réponse standardisée d'un import (aligné sur le procédé budget)."""
    success: bool
    import_id: int | None = None
    exercice: str
    date_situation: date
    source_type: str = "tableau"
    bilan_mode: int | None = None
    file_name: str
    status: str = "completed"
    duplicate_detected: bool = False
    file_sha256: str | None = None
    imported: int
    updated: int = 0
    skipped: int = 0
    total_lignes: int = 0
    accepted_rows: int = 0
    rejected_rows: int = 0
    error_count: int = 0
    reprises: int = 0
    decisions_reportees: int = 0
    nouveaux_membres: int = 0
    errors: list[dict] = Field(default_factory=list)
    message: str


class TableauReglagesIn(BaseModel):
    """Réglages de délibération, configurables dans l'application."""
    heures_formation_min: float | None = Field(default=None, ge=0, le=10_000)
    age_seuil: int | None = Field(default=None, ge=0, le=150)
    age_action: Literal["a_deliberer", "inscrit", "aucune"] | None = None
    age_conclusion_label: str | None = Field(default=None, min_length=1, max_length=50)
    nouveau_anciennete_ans: int | None = Field(default=None, ge=1, le=100)
    exempter_nouveaux: bool | None = None
    # Unité citée dans le relevé de situation ; 0 = par défaut (l'unité Conseil).
    unite_releve_service_id: int | None = Field(default=None, ge=0)
    # {"EC Salarié": {"formation": "a_deliberer"}} : bloquant, a_deliberer ou ignore.
    criteres_par_categorie: dict[str, dict[str, Literal["bloquant", "a_deliberer", "ignore"]]] | None = None
    # {"EC Cabinet": {"heures_formation_min": 60, "cotisation_arrieres": false,
    #                 "cotisation_penalites": false, "cotisation_partielle": "bloquant",
    #                 "formation_tranche_de": 80, "formation_tranche_a": 119,
    #                 "formation_tranche_action": "a_deliberer"}}
    definitions_par_categorie: dict[str, dict[str, Any]] | None = None
    # Formation par ancienneté : [{"anciennete": 3, "colonnes": ["Hv1", "Hv2", "Hv3"], "par_an_min": 20, "cumul": true}] ;
    # `total_min` (40) exige un total fixé de la ligne quand `cumul` est faux.
    # `par_an_sur` ("declarees" ou "retenues") : heures du minimum annuel ; absent = validées.
    # Une liste vide revient à l'exemption « nouveau membre » et au minimum général.
    formation_paliers: list[dict[str, Any]] | None = Field(default=None, max_length=20)
    # Ligne « De retour » : {"colonnes": ["Hv1", "Hv2", "Hv3"], "par_an_min": null, "cumul": false, "total_min": 40}.
    formation_retour: dict[str, Any] | None = None
    # Interruption minimale, en années civiles complètes, pour être « de retour ».
    retour_annees_min: int | None = Field(default=None, ge=1, le=20)
    # Postes de recette qui portent la cotisation, par exercice : {"2026": ["I.3.1", "I.3.5"]}.
    postes_cotisation: dict[str, list[str]] | None = Field(default=None, max_length=50)


class TableauAssistantIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_history: list[dict[str, Any]] | None = None


class TableauAssistantOut(BaseModel):
    response: str
    actions_taken: list[str] = Field(default_factory=list)
    tool_results: list[dict[str, Any]] = Field(default_factory=list)


class TableauAuditLogOut(BaseModel):
    id: int
    action: str
    target_type: str | None = None
    target_id: str | None = None
    status: str
    user_id: uuid.UUID | None = None
    metadata_json: dict[str, Any] | None = None
    created_at: datetime

    model_config = {"from_attributes": True}

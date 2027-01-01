export type UserRole = string
export type SystemRole = 'admin' | 'caissier' | 'reporting_viewer'
export type Money = string | number

export interface User {
  id: string
  email: string
  nom: string
  prenom: string
  /** Numéro normalisé (E.164 sans « + »), facultatif. */
  telephone?: string | null
  /** Numéro lisible : +243 810 123 456. */
  telephone_display?: string | null
  /** « M » ou « F » ; absent sur les comptes antérieurs au champ. */
  sexe?: 'M' | 'F' | null
  role: UserRole
  role_id?: number | null
  service_id?: number | null
  service_ids?: number[]
  /** Module où arriver à la connexion (clé de module) ; null : ordre de l'organisation. */
  module_accueil?: string | null
  active: boolean
  must_change_password: boolean
  is_email_verified: boolean
  is_first_login: boolean
  created_at: string
  organisation_id?: number | null
  organisation_uuid?: string | null
  organisation_slug?: string | null
  organisation_name?: string | null
  plan_status?: string | null
  plan_type?: string | null
  plan_expires_at?: string | null
  user_limit?: number | null
}

export interface UserRoleAssignment {
  id: string
  user_id: string
  role: SystemRole
  created_at: string
  created_by: string
}

export type CategoriePersonne = 'Personne Physique' | 'Personne Morale'
export type StatutProfessionnel = 'En Cabinet' | 'Indépendant' | 'Salarié' | 'Cabinet' | 'Stagiaire'

export interface ExpertComptable {
  id: string
  numero_ordre: string
  nom_denomination: string
  type_ec: string
  email?: string
  telephone?: string
  province_attache?: string
  sexe?: string
  nif?: string
  categorie_personne?: CategoriePersonne
  statut_professionnel?: StatutProfessionnel
  cabinet_attache?: string
  nom_employeur?: string
  raison_sociale?: string
  associe_gerant?: string
  maitre_stage?: string | null
  cabinet_stage?: string | null
  // AAAA-MM-JJ
  date_debut_stage?: string | null
  import_id?: string
  active?: boolean
  created_at: string
}

export type ModePaiement = 'cash' | 'mobile_money' | 'virement' | 'card' | 'cheque'

export type TypeClient =
  | 'expert_comptable'
  | 'sec'
  | 'personne_physique'
  | 'personne_morale'
  | 'partenaire'
  | 'autre'

export type StatutPaiement = 'non_paye' | 'partiel' | 'complet' | 'avance'

export interface PaymentHistory {
  id: string
  encaissement_id: string
  montant: Money
  mode_paiement: ModePaiement
  reference?: string
  notes?: string
  created_at: string
  created_by: string
}

/**
 * Nature d'un mouvement financier. Elle décide d'une seule chose, mais la
 * décide entièrement : est-ce que ce mouvement consomme ou alimente le budget ?
 * `BUDGETAIRE` est le cas normal ; les trois autres touchent la trésorerie sans
 * toucher le budget, chacun pour une raison différente.
 */
export type NatureMouvement =
  | 'BUDGETAIRE'
  | 'HORS_BUDGET_A_REGULARISER'
  | 'FONDS_DE_TIERS'
  | 'TRANSFERT_INTERNE'
  /** Reçu en banque, payeur inconnu : en attente d'identification. */
  | 'A_IDENTIFIER'

/** Où en est un mouvement hors budget dans son parcours de régularisation. */
export type HorsBudgetStatus =
  | 'A_REGULARISER'
  | 'PARTIELLEMENT_AFFECTE'
  | 'AFFECTE_BUDGET'
  | 'MAINTENU_HORS_BUDGET'
  | 'ANNULE'
  | 'A_IDENTIFIER'
  | 'PARTIELLEMENT_IDENTIFIE'
  | 'IDENTIFIE'
  | 'REMBOURSEE'

export interface EncaissementArticle {
  id: string
  encaissement_id: string
  libelle: string
  description?: string | null
  observation?: string | null
  categorie?: string | null
  exercice?: number | null
  reference_decision?: string | null
  quantite: Money
  prix_unitaire: Money
  montant: Money
  /** Poste de recette de CETTE ligne ; nul = elle suit celui de l'encaissement. */
  budget_poste_id?: number | null
  sort_order: number
  created_at: string
  /** Payé sur cette ligne, tous versements actifs confondus (USD, unité de la note). */
  montant_paye?: Money
}

export interface Encaissement {
  id: string
  numero_recu?: string | null
  numero_note_externe?: string | null
  numero_proforma?: string | null
  est_proforma?: boolean
  source_proforma_id?: string | null
  type_client: TypeClient
  expert_comptable_id?: string
  expert_comptable?: ExpertComptable
  client_nom?: string
  libelle: string
  description: string
  exercice?: number | null
  date_echeance?: string | null
  reference_decision?: string | null
  montant: Money
  montant_total: Money
  montant_paye: Money
  /** Note mixte (versements à plusieurs endroits) : ce que chaque destination a reçu. */
  versements_par_destination?: { canal: 'CAISSE' | 'BANQUE'; caisse_id?: number | null; compte_bancaire_id?: number | null; montant: Money }[]
  /** Liste filtrée sur un espace et note mixte : la part reçue par cet espace. */
  paye_ici?: Money | null
  /** Où la note est entrée (ses versements, l'en-tête à défaut). */
  lieux?: { canal: 'CAISSE' | 'BANQUE'; caisse_id?: number | null; compte_bancaire_id?: number | null }[]
  montant_percu: Money
  devise_perception: 'USD' | 'CDF'
  taux_change_applique: Money
  canal?: 'CAISSE' | 'BANQUE'
  compte_bancaire_id?: number | null
  budget_poste_id?: number | null
  budget_poste_code?: string | null
  budget_poste_libelle?: string | null
  nature_mouvement?: NatureMouvement | null
  impact_budgetaire?: boolean | null
  hors_budget_status?: HorsBudgetStatus | null
  /** Recette à identifier : numéros des opérations qui ont reçu son argent. */
  identifiee_vers?: string[]
  fonds_tiers_display_name?: string | null
  fonds_tiers_type?: 'ORGANISATION' | 'EXTERNE' | 'LEGACY' | null
  /** Part déjà imputée au budget par régularisation ; le reste à affecter s'en déduit. */
  montant_affecte_budget?: Money | null
  service_id?: number | null
  statut_paiement: StatutPaiement
  statut_operation?: 'ACTIVE' | 'ANNULEE'
  motif_annulation?: string | null
  /** Reste dû annulé après réclamation (cumulé), avec la date et le motif de la dernière annulation. */
  reste_annule_montant?: Money | null
  reste_annule_le?: string | null
  reste_annule_motif?: string | null
  annulee_le?: string | null
  annulee_par_id?: string | null
  annulation_ip?: string | null
  ancien_statut_operation?: string | null
  mode_paiement: ModePaiement
  reference?: string
  date_encaissement: string
  date_paiement?: string | null
  created_by: string
  created_by_user?: { id: string; prenom?: string | null; nom?: string | null; email?: string | null } | null
  annulee_par_user?: { id: string; prenom?: string | null; nom?: string | null; email?: string | null } | null
  created_at: string
  is_deleted?: boolean
  deleted_at?: string | null
  deleted_by?: string | null
  payment_history?: PaymentHistory[]
  articles?: EncaissementArticle[]
}

export type StatutRequisition =
  | 'EN_ATTENTE_COMMISSION'
  | 'EN_ATTENTE'
  | 'SIGNEE_SERVICE'
  | 'AUTORISEE'
  | 'APPROUVEE'
  | 'PAYEE'
  | 'REJETEE'
  | 'PENDING_VALIDATION_IMPORT'

export type StatutExamenRequisition = 'NON_EXAMINE' | 'EN_EXAMEN' | 'EXAMINE' | 'REJETE'

export interface LigneRequisition {
  id: string
  requisition_id: string
  budget_poste_id?: number | null
  rubrique: string
  description: string
  quantite: number
  montant_unitaire: Money
  montant_total: Money
  /** Règlement propre à la ligne : c'est lui qui découpe la réquisition en volets. */
  mode_paiement?: ModePaiement | string | null
  compte_bancaire_id?: number | null
  /** Part remboursée par l'autre instance ; absente, la ligne entière l'est. */
  montant_a_valoir?: Money | null
  a_valoir_pourcentage?: Money | null
  budget_poste_code_snapshot?: string | null
  budget_poste_libelle_snapshot?: string | null
  montant_alloue_snapshot?: Money | null
  montant_disponible_snapshot?: Money | null
}

export interface RequisitionAnnexe {
  id: string
  requisition_id: string
  file_path: string
  filename: string
  file_type: string
  upload_date: string
}

/**
 * Volet de règlement : lignes d'une réquisition partageant le même couple
 * (mode de paiement, compte bancaire). C'est l'enveloppe autorisée puis payée
 * indépendamment des autres — plusieurs volets = plusieurs paiements.
 */
export interface VoletReglement {
  mode_paiement: ModePaiement | string
  canal: 'CAISSE' | 'BANQUE' | string
  compte_bancaire_id?: number | null
  montant_total: Money
  lignes_ids?: string[]
}

export interface OrdreDecaissement {
  id: string
  organisation_id: number
  /** null = ordre de sortie directe (sans réquisition) */
  requisition_id?: string | null
  numero_ordre: string
  beneficiaire: string
  montant: Money
  montant_usd_snapshot?: Money | null
  devise: 'USD' | 'CDF' | string
  motif?: string | null
  /** 'SIMPLE' = sortie directe ordinaire, bornée par un plafond de montant.
   *  'COLLATION' = collation de réunion, bornée PAR TÊTE : quarante
   *  participants à cinq dollars restent une collation, que le plafond de
   *  montant refuserait pourtant. */
  type_sortie?: 'SIMPLE' | 'COLLATION' | 'FRAIS_BANCAIRES' | string
  /** Frais bancaires : ce qui identifie le débit sur le relevé. */
  frais_nature?: string | null
  frais_reference?: string | null
  frais_date_valeur?: string | null
  reunion_intitule?: string | null
  reunion_date?: string | null
  /** Ce qui rend le total vérifiable : le nombre de têtes et le prix de chacune. */
  participants?: number | null
  montant_par_personne?: Money | null
  /** Répartition par poste budgétaire (décaissement progressif multi-postes). */
  lignes?: Array<{
    budget_poste_id?: number | null
    montant?: number | string
    montant_total?: number | string
    libelle?: string | null
  }> | null
  /** Projet ou activité financé (facultatif), repris par la sortie au paiement. */
  project_activity_id?: number | null
  /** Sortie directe « à valoir » : avancée pour une autre instance, qui la rembourse. */
  a_valoir?: boolean
  instance_beneficiaire?: string | null
  notes_a_valoir?: string | null
  /** Volet réglé par cet ordre : décision ferme, la caisse ne la rediscute pas. */
  mode_paiement?: ModePaiement | string | null
  canal?: 'CAISSE' | 'BANQUE' | string | null
  compte_bancaire_id?: number | null
  caisse_id?: number | null
  statut: 'AUTORISE' | 'PAYE' | 'ANNULE' | string
  autorise_par?: string | null
  autorise_le?: string | null
  autorise_par_user?: { id: string; prenom?: string | null; nom?: string | null; email?: string | null } | null
  paye_par?: string | null
  paye_le?: string | null
  paye_par_user?: { id: string; prenom?: string | null; nom?: string | null; email?: string | null } | null
  sortie_fonds_id?: string | null
  sortie_reference_numero?: string | null
  annule_par?: string | null
  annule_le?: string | null
  motif_annulation?: string | null
  created_at: string
  requisition_numero?: string | null
  requisition_objet?: string | null
  requisition_montant_total?: Money | null
  requisition_status?: string | null
}

export interface Requisition {
  id: string
  numero_requisition: string
  /** Projet ou activité que la dépense finance ; ses sorties en héritent. */
  project_activity_id?: number | null
  reference_numero?: string | null
  objet: string
  type_requisition?: string | null
  nature_requisition?: 'BUDGETAIRE' | 'HORS_BUDGET' | 'FONDS_DE_TIERS' | string | null
  status?: StatutRequisition | string
  statut: StatutRequisition
  mode_paiement: ModePaiement
  montant_total: Money
  devise?: string | null
  /** Date métier de la réquisition (antidatable). Repli sur created_at si absente. */
  date_requisition?: string | null
  montant_deja_paye?: Money
  lignes_count?: number | null
  service_id?: number | null
  compte_bancaire_id?: number | null
  /** Découpage du règlement dérivé des lignes (fourni par le détail serveur). */
  volets_reglement?: VoletReglement[] | null
  dossier_id?: string | null
  examen_status?: StatutExamenRequisition | string
  examen_commentaire?: string | null
  examen_par?: string | null
  examen_le?: string | null
  created_by: string
  validee_par?: string
  validee_le?: string
  approuvee_par?: string
  approuvee_le?: string
  signed_by_id?: string
  signed_at?: string
  payee_par?: string
  payee_le?: string
  motif_rejet?: string
  a_valoir?: boolean
  decaissement_progressif?: boolean
  beneficiaire?: string | null
  instance_beneficiaire?: string
  tiers_organisation_id?: number | null
  // Fonds de tiers reversés par cette réquisition (versement groupé), part par part.
  fonds_tiers_lignes?: Array<{
    fonds_tiers_operation_id: string
    montant: Money
    tiers_display_name?: string | null
  }> | null
  tiers_nom_libre?: string | null
  /** Montant à valoir : le total, ou la somme des parts des lignes. */
  montant_a_valoir?: Money | null
  notes_a_valoir?: string
  req_titre_officiel_hist?: string
  req_label_gauche_hist?: string
  req_nom_gauche_hist?: string
  req_label_droite_hist?: string
  req_nom_droite_hist?: string
  signataire_g_label?: string
  signataire_g_nom?: string
  signataire_d_label?: string
  signataire_d_nom?: string
  created_at: string
  updated_at: string
  lignes?: LigneRequisition[]
  annexe?: RequisitionAnnexe | null
  demandeur?: { id: string; prenom?: string | null; nom?: string | null; email?: string | null }
  validateur?: { id: string; prenom?: string | null; nom?: string | null; email?: string | null }
  approbateur?: { id: string; prenom?: string | null; nom?: string | null; email?: string | null }
  caissier?: { id: string; prenom?: string | null; nom?: string | null; email?: string | null }
}

export interface Service {
  id: number
  code: string
  libelle: string
  is_active: boolean
  responsable_id?: string | null
  responsable?: {
    id: string
    nom?: string | null
    prenom?: string | null
    email?: string | null
  } | null
}

export type CommissionRole = 'PRESIDENT' | 'DELEGUE' | 'MEMBRE' | 'ASSISTANT'

export interface ServiceMemberFunction {
  id: number
  service_id: number
  label: string
  sort_order: number
  is_default: boolean
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface CommissionMember {
  id: number
  service_id: number
  user_id?: string | null
  full_name: string
  email?: string | null
  matricule?: string | null
  function_id?: number | null
  function_label?: string | null
  function?: ServiceMemberFunction | null
  role_type: CommissionRole
  custom_title?: string | null
  is_signer: boolean
  created_at: string
  user?: {
    id: string
    nom?: string | null
    prenom?: string | null
    email?: string | null
  } | null
}

export interface ServiceConsumptionItem {
  budget_poste_id?: number | null
  code?: string | null
  libelle?: string | null
  total_paye: Money
}

export interface ServiceConsumption {
  service_id: number
  total_budget_prevu?: Money
  total_depenses: Money
  total_recettes: Money
  requisitions_en_attente: number
  detail_par_rubrique: ServiceConsumptionItem[]
}

export type TypeSortieFonds =
  | 'requisition'
  | 'remboursement'
  | 'versement_banque'
  | 'approvisionnement_caisse'
  | 'sortie_directe'
  /** Frais prélevés par la banque, constatés depuis la sortie directe. */
  | 'frais_bancaires'
  /** Reversement au tiers de fonds encaissés pour son compte : sort de la
   *  trésorerie sans consommer le budget, l'argent n'a jamais été à nous. */
  | 'remboursement_fonds_tiers'
  /** Dépense payée sans imputation décidée : à régulariser sur un poste. */
  | 'depense_hors_budget'
  /** Argent reçu en banque sans payeur connu, rendu à qui l'avait versé. */
  | 'remboursement_recette_a_identifier'

export interface TrancheDecaissement {
  numero: number
  nombre: number
  cumul_paye: number | string
  montant_total: number | string
  reste: number | string
  devise: string
  /** Motif de l'ordre de décaissement : ce que cette tranche paie. */
  objet?: string | null
}

export interface SortieFonds {
  id: string
  type_sortie: TypeSortieFonds
  requisition_id?: string
  requisition?: Requisition
  /** Renseignée seulement pour une réquisition payée en plusieurs fois. */
  tranche?: TrancheDecaissement | null
  montant_paye: Money
  date_paiement: string
  mode_paiement: ModePaiement
  reference: string
  reference_numero?: string | null
  /** Table qui a écrit la ligne. `transfert_interne` = moteur dédié : « annuler »
   *  y veut dire « contre-passer » (l'original reste, un inverse s'ajoute), et
   *  aucune fenêtre de 30 minutes ne s'y applique — rien n'y réécrit le passé. */
  origine?: 'legacy' | 'transfert_interne'
  statut?: string
  motif_annulation?: string | null
  annulee_le?: string | null
  annulee_par_id?: string | null
  annulation_ip?: string | null
  ancien_statut?: string | null
  motif: string
  rubrique_code?: string
  budget_poste_id?: number | null
  budget_poste_code?: string | null
  budget_poste_libelle?: string | null
  nature_mouvement?: NatureMouvement | null
  impact_budgetaire?: boolean | null
  hors_budget_status?: HorsBudgetStatus | null
  fonds_tiers_operation_id?: string | null
  /** Part déjà imputée au budget par régularisation ; le reste à affecter s'en déduit. */
  montant_affecte_budget?: Money | null
  exchange_rate_snapshot?: number | null
  beneficiaire: string
  /** Qui est le bénéficiaire ; absent pour les sorties antérieures. */
  beneficiaire_type?: 'EXPERT' | 'PERSONNEL' | 'UTILISATEUR' | 'EXTERNE' | null
  beneficiaire_email?: string | null
  beneficiaire_telephone?: string | null
  /** EN_RETARD se lit de l'échéance : le serveur le calcule. */
  justificatif_statut?: 'NON_REQUIS' | 'ATTENDU' | 'EN_RETARD' | 'RECU' | 'DISPENSE'
  justificatif_echeance?: string | null
  justificatif_relance_le?: string | null
  justificatif_derniere_relance_le?: string | null
  justificatif_nb_relances?: number
  justificatif_relance_prevue_le?: string | null
  justificatif_recu_le?: string | null
  justificatif_pieces?: string[] | null
  justificatif_motif_dispense?: string | null
  piece_justificative?: string
  commentaire?: string
  annexes?: string[] | null
  created_by: string
  created_by_user?: { id: string; prenom?: string | null; nom?: string | null; email?: string | null } | null
  annulee_par_user?: { id: string; prenom?: string | null; nom?: string | null; email?: string | null } | null
  created_at: string
}

export interface Rubrique {
  id: string
  code: string
  libelle: string
  description?: string
  active: boolean
}

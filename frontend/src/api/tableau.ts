import { apiRequest, API_BASE_URL, getAuthHeaders } from '../lib/apiClient'

const BASE = '/tableau'

export interface TableauActualisation {
  id: number; date_situation: string; revision_number: number; actualized_at: string
  status: string; reference_snapshot_id: number; imports_count: number; total_rows: number; is_current: boolean
}
export interface TableauActualisationRow {
  id: number; actualisation_id: number; identity_id: number; official_expert_id: string | null
  numero_ordre: string; reference_status: string; proposal_status: string
  official_values: Record<string, unknown>; proposed_values: Record<string, unknown>
  field_provenance: Record<string, unknown>; differences: Array<Record<string, unknown>>
  difference_codes: string[]; anomalies: Array<Record<string, unknown>>; anomaly_codes: string[]
}
export interface TableauActualisationStats { total: number; proposal_status: Record<string, number>; anomaly_rows: number; reference_status: Record<string, number> }
export const listTableauActualisations = (dateSituation?: string) => apiRequest<{items: TableauActualisation[]; total: number}>('GET', `${BASE}/actualisations${dateSituation ? `?date_situation=${encodeURIComponent(dateSituation)}` : ''}`)
export const listTableauActualisationRows = (id: number, params?: Record<string, string | number | boolean>) => {
  const qs = new URLSearchParams(Object.entries(params || {}).map(([k, v]) => [k, String(v)]))
  return apiRequest<{items: TableauActualisationRow[]; total: number; limit: number; offset: number}>('GET', `${BASE}/actualisations/${id}/lignes?${qs}`)
}
export const getTableauActualisationStats = (id: number) => apiRequest<TableauActualisationStats>('GET', `${BASE}/actualisations/${id}/stats`)
export const getTableauActualisationRow = (actualisationId: number, rowId: number) => apiRequest<TableauActualisationRow & { source_imports: unknown[]; ca_declarations: unknown[]; insurance_declarations: unknown[] }>('GET', `${BASE}/actualisations/${actualisationId}/lignes/${rowId}`)

export interface TableauReglages {
  heures_formation_min?: number
  age_seuil?: number
  age_action?: 'a_deliberer' | 'inscrit' | 'aucune'
  age_conclusion_label?: string
  nouveau_anciennete_ans?: number
  exempter_nouveaux?: boolean
  /** Unité citée dans le relevé de situation (« Trésorière du Conseil Provincial ») ; 0 = l'unité Conseil. */
  unite_releve_service_id?: number
  /** Unités opérationnelles actives du conseil, renvoyées avec les réglages. */
  unites_options?: Array<{ id: number; libelle: string }>
  /** Écarts au barème, par catégorie et par critère. */
  criteres_par_categorie?: Record<string, Partial<Record<CritereTableau, ModeCritere>>>
  /** Barème d'origine, renvoyé par le serveur (lecture seule). */
  /** Ce que veut dire chaque condition, par catégorie (écarts aux définitions par défaut). */
  definitions_par_categorie?: Record<string, DefinitionsCategorie>
  /** Formation exigée selon l'ancienneté ; liste vide = exemption « nouveau membre » seule. */
  formation_paliers?: PalierFormation[]
  /** Ligne « De retour » : l'exercice du retour au Tableau, qui prépare le Tableau suivant. */
  formation_retour?: ExigenceFormation
  /** Interruption minimale, en années civiles complètes, pour être « de retour ». */
  retour_annees_min?: number
  /** Codes des postes de recette qui portent la cotisation, par exercice budgétaire. */
  postes_cotisation?: Record<string, string[]>
  /** Postes de recette du budget de chaque exercice (lecture seule) ; `propose` : rangé sous une rubrique de cotisation. */
  postes_cotisation_options?: Record<string, Array<{ code: string; libelle: string; propose?: boolean }>>
  /** Seules les colonnes de situation de la catégorie y figurent. */
  bareme?: Record<string, Partial<Record<CritereTableau, ModeCritere>>>
}

/** Miroir de `HEURES_JUGEABLES` (verdict.py) : heures du bilan Forco que juge un minimum. */
export type HeuresJugees = 'validees' | 'declarees' | 'retenues'

export interface PalierFormation extends ExigenceFormation {
  /** Ancienneté en années (exercice − année du N° d'ordre) à partir de laquelle la ligne vaut. */
  anciennete: number
}

/** Ce qu'exige une ligne de formation : celle d'une ancienneté, ou la ligne « De retour ». */
export interface ExigenceFormation {
  /** Colonnes d'heures validées du bilan Forco jugées ; aucune = non applicable. */
  colonnes: string[]
  /** Minimum exigé de chacune des colonnes. */
  par_an_min: number | null
  /** Heures sur lesquelles se vérifie ce minimum ; absent = validées. */
  par_an_sur?: HeuresJugees
  /** Exiger de leur somme le minimum d'heures de formation. */
  cumul: boolean
  /** À défaut de `cumul`, total exigé de leur somme (40 h sur 2 ans) ; absent = aucun. */
  total_min?: number | null
}

/** Miroir de `TRANCHE_ACTIONS` (verdict.py) ; « inscrit » = délibérer en règle. */
export type TrancheFormationAction = 'a_deliberer' | 'inscrit' | 'non_inscrit' | 'aucune'

export interface DefinitionsCategorie {
  /** Minimum d'heures (NHV) ; absent = minimum général. */
  heures_formation_min?: number
  /** Les arriérés de cotisation doivent être soldés (défaut : oui). */
  cotisation_arrieres?: boolean
  /** Les pénalités dues doivent être soldées (défaut : oui). */
  cotisation_penalites?: boolean
  /** Cotisation commencée mais pas soldée (défaut : à délibérer). */
  cotisation_partielle?: 'a_deliberer' | 'bloquant'
  /** Tranche d'heures (NHV) sous le minimum : « de » ; absente = pas de tranche. */
  formation_tranche_de?: number
  /** Borne haute de la tranche, comprise ; absente = jusqu'au minimum. */
  formation_tranche_a?: number
  /** Conclusion de la tranche (défaut : à délibérer) ; « aucune » = le « sinon » décide. */
  formation_tranche_action?: TrancheFormationAction
  /** Date (AAAA-MM-JJ) jusqu'à laquelle l'assurance doit au moins couvrir ; absente = date de situation. */
  assurance_fin_min?: string
  /** Date (AAAA-MM-JJ) à partir de laquelle une déclaration de chiffre d'affaires compte ; absente = pas de condition de date. */
  ca_declaration_min?: string
}

/** « gerant » : l'associé gérant de la société est lui-même en règle (sociétés, facultatif). */
export type CritereTableau = 'cotisation' | 'formation' | 'assurance' | 'chiffre_affaires' | 'gerant'
export type EtatGerant = 'en_regle' | 'non_en_regle' | 'a_deliberer' | 'introuvable'
/** L'associé gérant retrouvé parmi les membres du conseil ; absent si la condition n'est pas exigée. */
export interface SituationGerant { etat: EtatGerant; nom: string | null; numero_ordre: string | null; libelle: string }
/** bloquant : un défaut donne Non en règle ; a_deliberer : À délibérer ; ignore : non exigé. */
export type ModeCritere = 'bloquant' | 'a_deliberer' | 'ignore'

export interface TableauImport {
  id: number
  exercice: string
  date_situation: string
  source_type: 'personnes_physiques' | 'personnes_morales' | 'chiffres_affaires' | 'assurances' | 'bilan_forco' | 'stagiaires' | 'tableau'
  /** BilanForco seulement. */
  bilan_mode?: BilanMode | null
  file_name: string
  file_sha256: string | null
  file_size: number | null
  status: string
  total_rows: number
  imported_rows: number
  accepted_rows: number
  rejected_rows: number
  error_count: number
  error_message: string | null
  created_at: string
}

/** Cotisation lue dans les notes de débit (situation des membres). Fait foi sur l'import. */
export interface TableauCotisationNotes {
  payee: boolean
  etat: 'payee' | 'partielle' | 'non_payee'
  du_n: string
  reste_n: string
  du_anterieur: string
  reste_anterieur: string
  nb_notes: number
}

/** TRANSFERE : posée par un transfert validé, jamais saisie à la main. */
export type SituationSortie = 'DECEDE' | 'DEMISSIONNAIRE' | 'RADIE' | 'OMIS' | 'CESSE' | 'TRANSFERE'

/** Sortie du Tableau d'un membre : il garde sa catégorie mais n'est plus jugé. */
export interface TableauSortie {
  id: number
  situation: SituationSortie
  libelle: string
  date_effet: string
  lieu_deces: string | null
  motif_cessation: 'DISSOLUTION' | 'FUSION' | 'RADIATION' | null
  societe_absorbante: string | null
  reference_decision: string | null
  /** Retour au Tableau : la sortie cesse de valoir à partir de cette année. */
  date_retour?: string | null
  reference_retour?: string | null
  /** Années civiles complètes entre la sortie et le retour. */
  annees_interruption?: number | null
  observation: string | null
  piece_path: string | null
  piece_nom: string | null
  transfert_id?: number | null
  conseil_destination?: string | null
}

/** Statut « Actif » déclaré à la main : il prime sur le fichier des personnes physiques. */
export interface TableauStatutActif {
  id: number
  actif: boolean
  /** Ce que disait le fichier des personnes physiques en déclarant (rien pour une société). */
  actif_fichier: boolean | null
  date_effet: string
  /** Réactivation : depuis quand le membre était inactif. */
  inactif_depuis?: string | null
  annees_interruption?: number | null
  motif: string
  libelle: string
  reference: string | null
  observation: string | null
  piece_path: string | null
  piece_nom: string | null
  created_at: string | null
  annule_le?: string | null
  motif_annulation?: string | null
}

export interface TableauSituationStatutActif {
  exercice: string
  numero_ordre: string
  nom: string
  categorie: string | null
  personne: 'PP' | 'PM'
  /** Statut retenu : la déclaration, sinon le fichier, sinon actif pour une société. */
  actif: boolean | null
  actif_fichier: boolean | null
  statut_actif: TableauStatutActif | null
  historique: TableauStatutActif[]
  motifs_suggeres: { actif: string[]; inactif: string[] }
}

export type ConclusionTableau = 'INSCRIT' | 'NON INSCRIT' | 'À DÉLIBÉRER'

/** Délibération de la commission en vigueur : elle fixe la conclusion du membre pour l'exercice. */
export interface TableauDeliberation {
  id: number
  conclusion: ConclusionTableau
  /** Ce que disait le calcul au moment de délibérer. */
  conclusion_automatique: string | null
  /** Ce que dit le calcul aujourd'hui, avec les données actuelles. */
  verdict_automatique: string | null
  /** Les données ont changé depuis, et le calcul conclurait autrement : à revoir. */
  diverge: boolean
  criteres: string[]
  /** Mise en règle : critères justifiés hors fichiers, ou dérogation (ils restent à remplir). */
  portee?: PorteeMiseEnRegle | null
  delai_regularisation?: string | null
  motif: string
  libelle: string
  reference_seance: string | null
  observation: string | null
  piece_path: string | null
  piece_nom: string | null
  created_at: string | null
  revoquee_le?: string | null
  motif_revocation?: string | null
}

export interface TableauSituationDeliberation {
  exercice: string
  numero_ordre: string
  nom: string
  categorie: string | null
  conclusion: string | null
  conclusion_automatique: string | null
  deliberation: TableauDeliberation | null
  historique: TableauDeliberation[]
  motifs_suggeres: { mise_en_regle: string[]; retrait: string[] }
}

export const LIBELLES_SITUATION_SORTIE: Record<SituationSortie, string> = {
  DECEDE: 'Décédé',
  DEMISSIONNAIRE: 'Démissionnaire',
  RADIE: 'Radié',
  OMIS: 'Omis',
  CESSE: "A cessé d'exister",
  TRANSFERE: 'Transféré',
}

export interface TableauDossier {
  id: number
  import_id: number
  organisation_id: number | null
  exercice: string
  numero_ordre: string | null
  nom: string
  prenom: string | null
  categorie: string
  statut_membre: string | null
  cotisation_montant: number | null
  cotisation_payee: boolean | null
  heures_forco: number | null
  /** atteint / insuffisant / non_requis / inconnu, palier d'ancienneté compris. */
  formation_etat?: string | null
  /** Minimum d'heures opposable au membre, palier d'ancienneté compris. */
  formation_minimum?: number | null
  /** De retour au Tableau après une interruption : l'année du retour. */
  annee_retour?: number | null
  /** Conclusion de la tranche « de … à … heures » où tombe le NHV, s'il y tombe. */
  formation_tranche?: TrancheFormationAction | null
  assurance: boolean | null
  chiffre_affaires: boolean | null
  sexe: string | null
  date_naissance: string | null
  age: number | null
  nif: string | null
  anciennete: string | null
  annee_inscription: number | null
  anciennete_annees: number | null
  conclusion: string | null
  conclusion_motif: string | null
  email: string | null
  telephone: string | null
  cabinet: string | null
  statut_dossier: string
  anomalie_detectee: boolean
  created_at: string
  date_situation?: string | null
  source_file_name?: string | null
  organisation_nom?: string | null
  province?: string | null
  actif?: boolean | null
  anciennete_libelle?: string | null
  raison_sociale?: string | null
  associe_gerant?: string | null
  gerant_situation?: SituationGerant | null
  /** Stagiaires : le cabinet de stage est dans `cabinet`. */
  maitre_stage?: string | null
  date_debut_stage?: string | null
  cotisation_notes?: TableauCotisationNotes | null
  /** Assurance selon la période de validité définie pour la catégorie. */
  assurance_valide?: boolean | null
  sortie?: TableauSortie | null
  deliberation?: TableauDeliberation | null
  /** Mis en règle par une règle des réglages (tranche NHV, âge), sans décision de la commission. */
  regle_deliberation?: { type: 'tranche' | 'age'; critere: CritereTableau; libelle: string } | null
  statut_actif?: TableauStatutActif | null
}

export interface TableauAnalyse {
  id: number
  import_id: number
  exercice: string
  scope: 'import' | 'base'
  status: string
  total_dossiers: number
  dossiers_complets: number
  dossiers_incomplets: number
  anomalies_count: number
  doublons_count: number
  cotisations_non_payees: number
  heures_forco_insuffisantes: number
  assurances_manquantes: number
  observations_ia: string | null
  stats_json: Record<string, unknown> | null
  created_at: string
  updated_at: string
}

export interface TableauAnomalie {
  id: number
  /** Absent pour un membre des fichiers PP/PM, désigné par `numero_ordre` et `membre_nom`. */
  dossier_id: number | null
  numero_ordre?: string | null
  membre_nom?: string | null
  analyse_id: number | null
  type_anomalie: string
  gravite: 'high' | 'medium' | 'low'
  description: string
  champ_concerne: string | null
  valeur_trouvee: string | null
  valeur_attendue: string | null
  status: string
  created_at: string
}

export interface TableauDecision {
  id: number
  dossier_id: number
  type_decision: string
  decision: string
  motif: string | null
  observations: string | null
  created_at: string
}

export interface TableauReport {
  id: number
  exercice: string
  type_rapport: string
  titre: string
  contenu: string | null
  format_sortie: string
  status: string
  created_at: string
  updated_at: string
}

export interface TableauStats {
  dossiers_importes: number
  dossiers_analyses: number
  /** null tant qu'aucune analyse de base à jour ne l'a établi : inconnu, pas nul. */
  dossiers_incomplets: number | null
  anomalies_detectees: number
  decisions_a_valider: number
  imports_count: number
  last_exercice: string | null
  analyse_base_status: 'completed' | 'stale' | null
  /** Lus dans la base consolidée : dossiers du classeur et membres des fichiers sources. */
  membres_base?: number
  en_regle?: number
  non_en_regle?: number
  a_deliberer?: number
  sans_conclusion?: number
  membres_signales?: number
  membres_sortis?: number
  par_categorie?: Array<{ categorie: string; en_regle: number; a_deliberer: number; non_en_regle: number; sans_conclusion: number; total: number }>
  /** Par critère : seulement les membres des catégories qui y sont soumises. */
  criteres?: Partial<Record<'cotisation' | 'formation' | 'assurance' | 'chiffre_affaires' | 'gerant', { ok: number; ko: number; inconnu: number }>>
  provinces?: Array<{ province: string; total: number }>
  profil?: Partial<Record<'sexe' | 'anciennete' | 'actif', Record<string, number>>>
  /** Filtres appliqués, la base entière, et les membres sans statut écartés par « Actifs ». */
  filtre?: { personne: StatsPersonne; actif: StatsActif }
  membres_total?: number
  hors_filtre_actif_inconnu?: number
}

export type StatsPersonne = 'toutes' | 'physique' | 'morale'
/**
 * Statut, le même au tableau de bord, dans la Base et au rapport : les membres de retour
 * au Tableau cette année (inactifs revenus en soldant leur cotisation) comptent en exercice.
 * oui_retour : en exercice et de retour ; oui : sans les retours ; retour : de retour seulement ;
 * non : inactifs non revenus.
 */
export type StatsActif = 'tous' | 'oui_retour' | 'oui' | 'retour' | 'non' | 'inconnu'
export type RapportActif = StatsActif
/** Par défaut, le tableau de bord porte sur les personnes physiques en exercice, retours compris, comme la Base. */
export const FILTRE_STATS_DEFAUT: { personne: StatsPersonne; actif: StatsActif } = { personne: 'physique', actif: 'oui_retour' }

export interface TableauComparison {
  exercice_a: string
  exercice_b: string
  dossiers_en_commun: number
  nouveaux_dans_b: number
  absents_de_b: number
  changements_categorie: number
  details: Array<Record<string, unknown>>
}

export const getTableauStats = (
  filtre: { personne: StatsPersonne; actif: StatsActif } = FILTRE_STATS_DEFAUT,
  exercice?: string,
) =>
  apiRequest<TableauStats>('GET', `${BASE}/stats?${new URLSearchParams(exercice ? { ...filtre, exercice } : filtre)}`)

export const listTableauImports = () =>
  apiRequest<TableauImport[]>('GET', `${BASE}/imports`)

export interface TableauImportResult {
  success: boolean
  import_id: number | null
  exercice: string
  date_situation?: string | null
  source_type?: string
  bilan_mode?: BilanMode | null
  status?: string
  duplicate_detected?: boolean
  file_sha256?: string | null
  file_name: string
  imported: number
  updated: number
  skipped: number
  total_lignes: number
  accepted_rows?: number
  rejected_rows?: number
  error_count?: number
  reprises?: number
  decisions_reportees?: number
  nouveaux_membres?: number
  errors: Array<{ feuille?: string; ligne?: number; champ?: string; message?: string }>
  message: string
}

export interface TableauBaseAnalyseItem {
  organisation_id: number
  organisation_nom: string | null
  status: 'ok' | 'erreur'
  detail: string | null
  analyse: TableauAnalyse | null
}

export interface TableauBaseAnalyseResult {
  exercice: string
  national: boolean
  analyses_count: number
  erreurs_count: number
  total_dossiers: number
  analyses: TableauAnalyse[]
  resultats: TableauBaseAnalyseItem[]
}

/** Analyse la situation consolidée de l'exercice, plutôt qu'un import isolé. */
export const runTableauAnalyseBase = (exercice: string, national = false) => {
  const qs = new URLSearchParams({ exercice })
  if (national) qs.set('national', 'true')
  return apiRequest<TableauBaseAnalyseResult>('POST', `${BASE}/analyses/base?${qs}`)
}

/** Membre d'un fichier personnes physiques ou morales, encore sans dossier ni conclusion. */
export interface TableauMembreACompleter {
  id: string
  /** Absent pour un membre arrivé par transfert. */
  import_id: number | null
  organisation_id: number
  organisation_nom: string | null
  numero_ordre: string | null
  nom: string
  categorie: string
  nif: string | null
  cabinet: string | null
  raison_sociale?: string | null
  associe_gerant?: string | null
  gerant_situation?: SituationGerant | null
  /** Stagiaires : le cabinet de stage est dans `cabinet`. */
  maitre_stage?: string | null
  date_debut_stage?: string | null
  cotisation_notes?: TableauCotisationNotes | null
  assurance_valide?: boolean | null
  /** Conclusion des règles de délibération, calculée à la lecture. */
  conclusion?: string | null
  conclusion_motif?: string | null
  chiffre_affaires?: boolean | null
  formation_etat?: string | null
  /** Minimum d'heures opposable au membre, palier d'ancienneté compris. */
  formation_minimum?: number | null
  /** De retour au Tableau après une interruption : l'année du retour. */
  annee_retour?: number | null
  /** Conclusion de la tranche « de … à … heures » où tombe le NHV, s'il y tombe. */
  formation_tranche?: TrancheFormationAction | null
  email: string | null
  telephone: string | null
  assurance: boolean | null
  sexe: string | null
  nhv: number | null
  actif: boolean | null
  province: string | null
  annee_inscription: number | null
  anciennete_libelle: string | null
  date_situation: string | null
  source_file_name: string | null
  signalements: string[]
  sortie?: TableauSortie | null
  deliberation?: TableauDeliberation | null
  /** Mis en règle par une règle des réglages (tranche NHV, âge), sans décision de la commission. */
  regle_deliberation?: { type: 'tranche' | 'age'; critere: CritereTableau; libelle: string } | null
  statut_actif?: TableauStatutActif | null
  /** Heures que la règle retient, année par année ; années du bilan écartées (nouveau membre, retour). */
  formation_detail?: TableauFormationDetail | null
  /** Champ → correction à la main en vigueur. */
  corrections?: Record<string, TableauCorrectionChamp>
}

/** Correction à la main d'un champ ; `applique` est faux quand un fichier plus récent l'a remplacée. */
export interface TableauCorrectionChamp {
  id: number
  valeur: string | null
  valeur_fichier: string | null
  valeur_fichier_a_la_correction: string | null
  motif: string
  par: string | null
  le: string
  applique: boolean
}

export interface TableauBase {
  exercice: string
  national: boolean
  organisations: number[]
  total_membres: number
  total_dossiers: number
  total_a_completer: number
  membres_a_completer: TableauMembreACompleter[]
  province_options: string[]
  membres_sans_numero: number
  imports_couverts: number[]
  /** Effectif de chaque choix de « Situation au Tableau » ; null si un filtre des règles est actif. */
  effectifs_situation?: Record<string, number> | null
  analysis_import_id: number | null
  organisation_options: Array<{ id: number; nom: string }>
  limit: number
  offset: number
  dossiers: TableauDossier[]
}

/** Base consolidée du Tableau : une situation par membre, tous imports de l'exercice confondus. */
export interface FiltresRegles {
  conclusion?: '' | 'INSCRIT' | 'NON INSCRIT' | 'À DÉLIBÉRER' | 'SANS'
  cotisation?: '' | 'payee' | 'partielle' | 'non_payee' | 'inconnue'
  assurance?: '' | 'oui' | 'non' | 'inconnu'
  chiffre_affaires?: '' | 'oui' | 'non' | 'inconnu'
  formation?: '' | 'atteint' | 'insuffisant' | 'non_requis' | 'inconnu'
  gerant?: '' | EtatGerant
  /** Membres délibérés par la commission, ou non. */
  deliberation?: '' | 'oui' | 'non'
}

export const getTableauBase = (params?: {
  exercice?: string
  anomalieOnly?: boolean
  national?: boolean
  q?: string
  categorie?: string
  organisationId?: number
  personne?: string
  province?: string
  sexe?: string
  anciennete?: string
  actif?: string
  /** en_exercice (défaut côté serveur), sortis, tous, ou un code de sortie. */
  situation?: string
  /** Filtres sur ce que calculent les règles de délibération. */
  regles?: FiltresRegles
  limit?: number
  offset?: number
}) => {
  const qs = new URLSearchParams()
  if (params?.exercice) qs.set('exercice', params.exercice)
  if (params?.anomalieOnly) qs.set('anomalie_only', 'true')
  if (params?.national) qs.set('national', 'true')
  if (params?.q) qs.set('q', params.q)
  if (params?.categorie) qs.set('categorie', params.categorie)
  if (params?.organisationId) qs.set('organisation_id', String(params.organisationId))
  if (params?.personne) qs.set('personne', params.personne)
  if (params?.province) qs.set('province', params.province)
  if (params?.sexe) qs.set('sexe', params.sexe)
  if (params?.anciennete) qs.set('anciennete', params.anciennete)
  if (params?.actif) qs.set('actif', params.actif)
  if (params?.situation) qs.set('situation', params.situation)
  for (const [cle, valeur] of Object.entries(params?.regles || {})) if (valeur) qs.set(cle, valeur)
  if (params?.limit) qs.set('limit', String(params.limit))
  if (params?.offset) qs.set('offset', String(params.offset))
  const suffix = qs.toString() ? `?${qs}` : ''
  return apiRequest<TableauBase>('GET', `${BASE}/base${suffix}`)
}

export interface SortieSaisie {
  numero_ordre: string
  nom: string
  categorie: string
  situation: SituationSortie
  date_effet: string
  lieu_deces?: string
  motif_cessation?: string
  societe_absorbante?: string
  reference_decision?: string
  observation?: string
  piece?: File | null
}

/** Déclare (ou modifie) la sortie du Tableau d'un membre. */
export const declarerSortieMembre = (saisie: SortieSaisie) => {
  const form = new FormData()
  for (const [cle, valeur] of Object.entries(saisie)) {
    if (cle === 'piece') continue
    if (valeur !== undefined && valeur !== null && String(valeur).trim() !== '') form.append(cle, String(valeur))
  }
  if (saisie.piece) form.append('piece', saisie.piece)
  return apiRequest<TableauSortie>('POST', `${BASE}/sorties`, form)
}

/** Retour au Tableau d'un membre omis, démissionnaire ou radié ; sans date, le retour est retiré. */
export const enregistrerRetourMembre = (sortieId: number, saisie: { date_retour: string | null; reference_retour?: string }) =>
  apiRequest<TableauSortie>('PUT', `${BASE}/sorties/${sortieId}/retour`, saisie)

/** Annule une sortie déclarée à tort : le membre est réintégré. */
export const annulerSortieMembre = (sortieId: number) =>
  apiRequest<void>('DELETE', `${BASE}/sorties/${sortieId}`)

export const getDeliberationMembre = (numeroOrdre: string, exercice?: string) => {
  const qs = new URLSearchParams({ numero_ordre: numeroOrdre })
  if (exercice) qs.set('exercice', exercice)
  return apiRequest<TableauSituationDeliberation>('GET', `${BASE}/deliberations?${qs}`)
}

export interface TableauFormationDetail {
  /** `heures` : validées ; `jugees` : celles que vérifie le minimum annuel. Déclarées et retenues : null si le bilan importé ne les donne pas. */
  annees: Array<{ annee: string; heures: number; jugees: number; declarees?: number | null; retenues?: number | null; minimum: number | null; conforme: boolean | null }>
  /** Heures retenues par la règle (Σ quand le palier juge plusieurs années). */
  total: number | null
  total_min: number | null
  total_conforme: boolean | null
  total_declarees?: number | null
  total_validees?: number | null
  /** Mode 2 seulement ; c'est lui que juge le total exigé quand plusieurs années comptent. */
  total_retenues?: number | null
  /** Heures sur lesquelles se vérifient le minimum annuel, puis le total. */
  minimum_sur: HeuresJugees
  total_sur: HeuresJugees
  /** Pourquoi des heures validées ne sont pas toutes retenues. */
  note_retenues?: string | null
  /** Années où la commission a retenu plus d'heures que le membre n'en a déclaré. */
  note_deliberees?: string | null
  somme_colonnes: number
  /** Mode de l'import du bilan : 2 = le total compte les heures retenues. */
  mode?: BilanMode
  ecart: boolean
  /** Années du bilan que le palier ne juge pas, avec leurs heures. */
  ecartees: Array<{ annee: string; heures: number; declarees?: number | null; retenues?: number | null }>
  /** « inscrit en 2025 », « de retour en 2024 ». */
  origine: string | null
  /** La phrase du relevé qui explique les années écartées. */
  note: string | null
}

export interface TableauExplication {
  exercice: string
  numero_ordre: string
  nom: string
  categorie: string | null
  conclusion: string | null
  conclusion_libelle: string
  en_regle: boolean
  motif_calcul: string | null
  criteres: Array<{ critere: CritereTableau; libelle: string; valeur: string; conforme: boolean | null; exigence: string }>
  formation_detail: TableauFormationDetail | null
  titre_motifs: string
  motifs: string[]
  consigne: string
  deliberation: TableauDeliberation | null
  regle_deliberation: TableauDossier['regle_deliberation']
  sortie: TableauSortie | null
  avertissements: string[]
}

/** Pourquoi un membre est, ou n'est pas, en règle : calculé avec le relevé, rien n'est envoyé. */
export const getExplicationMembre = (numeroOrdre: string, exercice?: string) => {
  const qs = new URLSearchParams({ numero_ordre: numeroOrdre })
  if (exercice) qs.set('exercice', exercice)
  return apiRequest<TableauExplication>('GET', `${BASE}/explication?${qs}`)
}

/** justifiee : la condition est remplie, justifiée hors des fichiers ; derogation : elle reste à remplir. */
export type PorteeMiseEnRegle = 'justifiee' | 'derogation'

export interface DeliberationSaisie {
  numero_ordre: string
  exercice?: string
  conclusion: ConclusionTableau
  motif: string
  criteres: string[]
  portee?: PorteeMiseEnRegle
  /** AAAA-MM-JJ, dérogation seulement. */
  delai_regularisation?: string
  reference_seance?: string
  observation?: string
  piece?: File | null
}

/** Délibère un membre : le mettre en règle, ou l'en retirer. Remplace la délibération en vigueur. */
export const delibererMembre = (saisie: DeliberationSaisie) => {
  const form = new FormData()
  for (const [cle, valeur] of Object.entries(saisie)) {
    if (cle === 'piece' || cle === 'criteres') continue
    if (valeur !== undefined && valeur !== null && String(valeur).trim() !== '') form.append(cle, String(valeur))
  }
  for (const critere of saisie.criteres) form.append('criteres', critere)
  if (saisie.piece) form.append('piece', saisie.piece)
  return apiRequest<TableauDeliberation>('POST', `${BASE}/deliberations`, form)
}

export interface DeliberationLotSaisie {
  exercice?: string
  /** Des n° d'ordre choisis ; sinon `filtres` désigne tous les membres du filtre. */
  numeros?: string[]
  filtres?: FiltresBaseReleve
  conclusion: ConclusionTableau
  motif: string
  criteres: string[]
  portee?: PorteeMiseEnRegle
  delai_regularisation?: string
  reference_seance?: string
  observation?: string
}

export interface TableauDeliberationLot {
  exercice: string
  deliberes: Array<{ numero_ordre: string | null; nom: string }>
  ecartes: Array<{ numero_ordre: string | null; nom: string; raison: string }>
}

/** Délibère toute une sélection : même décision, même motif ; chacun garde sa propre délibération. */
export const delibererSelection = (saisie: DeliberationLotSaisie) =>
  apiRequest<TableauDeliberationLot>('POST', `${BASE}/deliberations/lot`, saisie)

/** Motifs proposés ; une société a les siens en plus (adresse introuvable…). */
export const getMotifsDeliberation = (categorie?: string) =>
  apiRequest<{ mise_en_regle: string[]; retrait: string[] }>(
    'GET', `${BASE}/deliberations/motifs${categorie ? `?categorie=${encodeURIComponent(categorie)}` : ''}`,
  )

export const getStatutActifMembre = (numeroOrdre: string, exercice?: string) => {
  const qs = new URLSearchParams({ numero_ordre: numeroOrdre })
  if (exercice) qs.set('exercice', exercice)
  return apiRequest<TableauSituationStatutActif>('GET', `${BASE}/statuts-actifs?${qs}`)
}

export interface StatutActifSaisie {
  numero_ordre: string
  exercice?: string
  actif: boolean
  date_effet: string
  /** Réactivation : depuis quand le membre était inactif. */
  inactif_depuis?: string
  motif: string
  reference?: string
  observation?: string
  piece?: File | null
}

/** Déclare un membre actif ou inactif ; la déclaration prime sur le fichier. */
export const declarerStatutActif = (saisie: StatutActifSaisie) => {
  const form = new FormData()
  for (const [cle, valeur] of Object.entries(saisie)) {
    if (cle === 'piece') continue
    if (valeur !== undefined && valeur !== null && String(valeur).trim() !== '') form.append(cle, String(valeur))
  }
  if (saisie.piece) form.append('piece', saisie.piece)
  return apiRequest<TableauStatutActif>('POST', `${BASE}/statuts-actifs`, form)
}

/** Annule la déclaration : le fichier fait de nouveau foi (une société redevient active). */
export const annulerStatutActif = (declarationId: number, motif: string) =>
  apiRequest<void>('POST', `${BASE}/statuts-actifs/${declarationId}/annulation`, { motif })

/** Informations d'un membre : valeurs retenues, valeurs de ses fichiers, corrections. */
export interface TableauSituationCorrections {
  exercice: string
  numero_ordre: string
  personne: 'PP' | 'PM'
  champs: Array<{ champ: string; libelle: string }>
  categories: string[]
  valeurs: Record<string, string | null>
  valeurs_fichier: Record<string, string | null>
  corrections: Record<string, TableauCorrectionChamp>
  date_situation: string | null
  source_file_name: string | null
  historique: Array<{
    id: number
    champ: string
    libelle: string
    valeur: string | null
    valeur_fichier: string | null
    motif: string
    par: string | null
    le: string
    annule_le: string | null
    motif_annulation: string | null
  }>
}

export const getCorrectionsMembre = (numeroOrdre: string, exercice?: string) => {
  const qs = new URLSearchParams({ numero_ordre: numeroOrdre })
  if (exercice) qs.set('exercice', exercice)
  return apiRequest<TableauSituationCorrections>('GET', `${BASE}/membres/corrections?${qs}`)
}

/** Corrige les informations d'un membre (sauf le n° d'ordre) ; vaut pour tous les exercices. */
export const corrigerMembre = (saisie: {
  numero_ordre: string
  exercice?: string
  changes: Record<string, string | null>
  motif: string
}) => apiRequest<{ numero_ordre: string; champs: string[] }>('POST', `${BASE}/membres/corrections`, saisie)

/** Annule une correction : la valeur du fichier revient. */
export const annulerCorrectionMembre = (correctionId: number, motif: string) =>
  apiRequest<void>('POST', `${BASE}/membres/corrections/${correctionId}/annulation`, { motif })

/** Révoque une délibération : le calcul automatique reprend la main. */
export const revoquerDeliberation = (deliberationId: number, motif: string) =>
  apiRequest<void>('POST', `${BASE}/deliberations/${deliberationId}/revocation`, { motif })

export type CanalReleve = 'email' | 'whatsapp'
export const CANAUX_RELEVE: CanalReleve[] = ['email', 'whatsapp']
export const LIBELLES_CANAL_RELEVE: Record<CanalReleve, string> = { email: 'E-mail', whatsapp: 'WhatsApp' }

export type StatutEnvoiReleve = 'envoye' | 'echec' | 'deja_envoye' | 'ignore'

/** Relevé de situation d'un membre, tel qu'il partirait. */
export interface TableauReleveApercu {
  exercice: string
  numero_ordre: string
  nom: string
  categorie: string | null
  envoyable: boolean
  raison: string | null
  /** Pour qui envoie, jamais dans le message : incohérence des données importées. */
  avertissements?: string[]
  sujet: string
  corps: string
  /** Passages modifiables avant l'envoi ; le reste du relevé est calculé. */
  annonce: string
  consigne: string
  emails: string[]
  telephone: string | null
  /** « Trésorière du Conseil Provincial », « Membre du Conseil Provincial » ; absent s'il n'y siège pas. */
  qualite_conseil: string | null
  email_actif: boolean
  whatsapp_actif: boolean
  /** Canaux sur lesquels cette même situation est déjà partie, avec la date. */
  deja_envoye: Partial<Record<CanalReleve, string>>
  historique: Array<{ date: string; canal: CanalReleve; destinataire: string; statut: 'envoye' | 'echec'; conclusion: string; erreur: string | null }>
}

export interface TableauReleveResultat {
  numero_ordre: string
  resultats: Array<{ canal: CanalReleve; destinataire: string; statut: StatutEnvoiReleve; message: string | null }>
}

export const getTableauReleveApercu = (numeroOrdre: string, exercice?: string) => {
  const params = new URLSearchParams({ numero_ordre: numeroOrdre })
  if (exercice) params.set('exercice', exercice)
  return apiRequest<TableauReleveApercu>('GET', `${BASE}/releves/apercu?${params}`)
}

export const envoyerTableauReleve = (payload: {
  numero_ordre: string
  exercice?: string
  canaux: CanalReleve[]
  renvoyer?: boolean
  annonce?: string
  consigne?: string
}) =>
  apiRequest<TableauReleveResultat>('POST', `${BASE}/releves`, payload)

/** Les filtres de la Base, pour viser « tous les membres du filtre ». */
export interface FiltresBaseReleve {
  q?: string
  categorie?: string
  personne?: string
  province?: string
  sexe?: string
  anciennete?: string
  /** Statut « Actif » d'un inscrit ; « inconnu » : non renseigné. */
  actif?: boolean | 'inconnu' | 'retour' | 'sans_retour'
  situation?: string
  conclusion?: string
  cotisation?: string
  assurance?: string
  chiffre_affaires?: string
  formation?: string
  gerant?: string
  deliberation?: string
}

export interface SelectionReleves {
  exercice?: string
  /** Des n° d'ordre choisis ; sinon `filtres` désigne tous les membres du filtre. */
  numeros?: string[]
  filtres?: FiltresBaseReleve
  canaux: CanalReleve[]
  renvoyer?: boolean
}

export interface TableauRelevesPreparation {
  exercice: string
  total: number
  envoyables: number
  en_regle: number
  non_en_regle: number
  bloques: Array<{ code: string; libelle: string; nombre: number }>
  par_canal: Partial<Record<CanalReleve, { joignables: number; deja_envoye: number }>>
  email_actif: boolean
  whatsapp_actif: boolean
  max: number
  exemple: { nom: string; sujet: string; corps: string } | null
}

export interface TableauReleveLot {
  id: number
  exercice: string
  canaux: CanalReleve[]
  statut: 'en_cours' | 'termine' | 'interrompu'
  total: number
  traites: number
  envoyes: number
  echecs: number
  deja_envoyes: number
  ignores: number
  created_at: string
  termine_le: string | null
  erreurs: Array<{ numero_ordre: string; nom: string; canal: CanalReleve; destinataire: string; erreur: string | null }>
}

export const preparerTableauReleves = (selection: SelectionReleves) =>
  apiRequest<TableauRelevesPreparation>('POST', `${BASE}/releves/selection`, selection)

export const lancerTableauRelevesLot = (selection: SelectionReleves) =>
  apiRequest<TableauReleveLot>('POST', `${BASE}/releves/lots`, selection)

export const getTableauRelevesLot = (lotId: number) =>
  apiRequest<TableauReleveLot>('GET', `${BASE}/releves/lots/${lotId}`)

export const reprendreTableauRelevesLot = (lotId: number) =>
  apiRequest<TableauReleveLot>('POST', `${BASE}/releves/lots/${lotId}/reprendre`)

export interface TableauDernierReleve {
  date: string
  canaux: CanalReleve[]
}

/** Dernier relevé parti pour chaque N° d'ordre de l'exercice. */
export const getTableauDerniersReleves = (exercice: string) =>
  apiRequest<Record<string, TableauDernierReleve>>('GET', `${BASE}/releves/derniers?exercice=${encodeURIComponent(exercice)}`)

/** BilanForco : 1 = heures déclarées et validées ; 2 = heures retenues en plus. */
export type BilanMode = 1 | 2

/** Ce que donnerait l'import d'un BilanForco ; rien n'est enregistré. */
export interface BilanForcoApercu {
  mode_propose: BilanMode
  mode: BilanMode
  /** Non vide : le fichier ne peut pas être importé dans ce mode. */
  refus: string[]
  avertissements: string[]
  annees: Array<number | null>
  colonnes_presentes: Record<string, boolean>
  lignes: number
  ecarts_sigma: number
  deja_importe: boolean
  deviennent_en_regle: Array<{ numero_ordre: string; nom: string }>
  ne_sont_plus_en_regle: Array<{ numero_ordre: string; nom: string }>
  autres_changements: number
  membres_autre_mode: number
}

export const apercuBilanForco = (exercice: string, file: File, dateSituation: string, mode: BilanMode | null) => {
  const form = new FormData()
  form.append('exercice', exercice)
  form.append('date_situation', dateSituation)
  if (mode) form.append('bilan_mode', String(mode))
  form.append('file', file)
  return apiRequest<BilanForcoApercu>('POST', `${BASE}/imports/bilan-forco/apercu`, form)
}

/** Lignes d'un import, colonnes du fichier Excel dans leur ordre. */
export interface TableauImportLignes {
  import_id: number
  source_type: TableauImport['source_type']
  bilan_mode?: BilanMode | null
  /** BilanForco : l'année de chacun des trois rangs, si le fichier la donne. */
  annees?: Array<number | null> | null
  feuilles: Array<{ nom: string; lignes: number }>
  feuille: string | null
  colonnes: string[]
  total: number
  total_signalees: number
  limit: number
  offset: number
  lignes: Array<{ id: number; ligne: number; valeurs: Array<string | null>; signalements: string[]; province_reprise?: boolean }>
}

export const getTableauImportLignes = (importId: number, params: {
  feuille?: string | null
  q?: string
  signalees?: boolean
  limit?: number
  offset?: number
} = {}) => {
  const qs = new URLSearchParams()
  if (params.feuille) qs.set('feuille', params.feuille)
  if (params.q) qs.set('q', params.q)
  if (params.signalees) qs.set('signalees', 'true')
  if (params.limit) qs.set('limit', String(params.limit))
  if (params.offset) qs.set('offset', String(params.offset))
  const suffix = qs.toString() ? `?${qs}` : ''
  return apiRequest<TableauImportLignes>('GET', `${BASE}/imports/${importId}/lignes${suffix}`)
}

export const uploadTableauExcel = (exercice: string, file: File, dateSituation: string, sourceType = 'tableau', bilanMode?: BilanMode | null) => {
  const form = new FormData()
  form.append('exercice', exercice)
  form.append('date_situation', dateSituation)
  form.append('source_type', sourceType)
  if (bilanMode) form.append('bilan_mode', String(bilanMode))
  form.append('file', file)
  return apiRequest<TableauImportResult>('POST', `${BASE}/imports`, form)
}

export const listTableauDossiers = (params: {
  import_id?: number
  exercice?: string
  anomalie_only?: boolean
}) => {
  const q = new URLSearchParams()
  if (params.import_id !== undefined) q.set('import_id', String(params.import_id))
  if (params.exercice) q.set('exercice', params.exercice)
  if (params.anomalie_only) q.set('anomalie_only', 'true')
  const qs = q.toString()
  return apiRequest<TableauDossier[]>('GET', `${BASE}/dossiers${qs ? '?' + qs : ''}`)
}

/** Catégories que le barème de délibération sait juger (miroir de CATEGORIE_CRITERES). */
export const TABLEAU_CATEGORIES = ['Société', 'EC Cabinet', 'EC Indépendant', 'EC Salarié', 'Stagiaire'] as const

/** Analyse enregistrée pour un import et un périmètre — null si aucune. */
export const getTableauAnalyse = (import_id: number, scope: 'import' | 'base' = 'import') =>
  apiRequest<TableauAnalyse | null>('GET', `${BASE}/analyses?import_id=${import_id}&scope=${scope}`)

export const runTableauAnalyse = (import_id: number) =>
  apiRequest<TableauAnalyse>('POST', `${BASE}/analyse?import_id=${import_id}`, {})

export const listTableauAnomalies = (params: { import_id?: number; gravite?: string; scope?: 'import' | 'base' } = {}) => {
  const q = new URLSearchParams()
  if (params.import_id !== undefined) q.set('import_id', String(params.import_id))
  if (params.gravite) q.set('gravite', params.gravite)
  if (params.scope) q.set('scope', params.scope)
  const qs = q.toString()
  return apiRequest<TableauAnomalie[]>('GET', `${BASE}/anomalies${qs ? '?' + qs : ''}`)
}

export const compareTableauExercices = (exercice_a: string, exercice_b: string) =>
  apiRequest<TableauComparison>('POST', `${BASE}/compare`, { exercice_a, exercice_b })

export const listTableauReports = () =>
  apiRequest<TableauReport[]>('GET', `${BASE}/reports`)

export const generateTableauReport = (payload: {
  import_id: number
  exercice: string
  titre: string
  type_rapport?: string
  scope?: 'import' | 'base'
  instructions?: string
}) => apiRequest<TableauReport>('POST', `${BASE}/reports`, payload)

export const generateTableauPV = (payload: {
  import_id: number
  exercice: string
  scope?: 'import' | 'base'
  instructions?: string
}) => apiRequest<TableauReport>('POST', `${BASE}/pv`, payload)

/** Règles de délibération en vigueur pour l'exercice de cet import. */
export const getTableauReglages = (import_id: number) =>
  apiRequest<TableauReglages>('GET', `${BASE}/reglages/${import_id}`)

export const updateTableauReglages = (import_id: number, reglages: TableauReglages) =>
  apiRequest<TableauReglages>('PUT', `${BASE}/reglages/${import_id}`, reglages)

export type TableauImageSignature = 'signature' | 'sceau'

export interface TableauSignatureEtat {
  commission: string
  /** Ce que dit la composition de la Commission Tableau. */
  nom_calcule: string | null
  qualite_calculee: string
  /** Saisis ici ; vides, les valeurs calculées s'appliquent. */
  signataire_nom: string | null
  signataire_qualite: string | null
  a_signature: boolean
  /** « tableau » : sceau propre au Tableau ; « institution » : cachet des Paramètres. */
  sceau_source: 'tableau' | 'institution' | null
  /** Centre (mm, depuis le coin haut gauche de la zone) et largeur (mm) de chaque image. */
  disposition: TableauDispositionSignature
  disposition_personnalisee: boolean
  zone: { largeur: number; hauteur: number }
  largeurs: Record<TableauImageSignature, { min: number; max: number }>
  updated_at: string | null
}

export interface TableauPlacementImage {
  x: number
  y: number
  largeur: number
}

export interface TableauDispositionSignature {
  signature: TableauPlacementImage
  sceau: TableauPlacementImage
  /** Le sceau passe par-dessus la signature ; sinon l'inverse. */
  sceau_dessus: boolean
}

export const getTableauSignature = () => apiRequest<TableauSignatureEtat>('GET', `${BASE}/signature`)

export const updateTableauSignature = (saisie: { signataire_nom: string | null; signataire_qualite: string | null }) =>
  apiRequest<TableauSignatureEtat>('PUT', `${BASE}/signature`, saisie)

/** Sans disposition : retour à la disposition par défaut. */
export const updateTableauSignatureDisposition = (disposition: TableauDispositionSignature | null) =>
  apiRequest<TableauSignatureEtat>('PUT', `${BASE}/signature/disposition`, disposition ?? undefined)

export const envoyerTableauImageSignature = (genre: TableauImageSignature, fichier: File) => {
  const form = new FormData()
  form.append('file', fichier)
  return apiRequest<TableauSignatureEtat>('POST', `${BASE}/signature/image/${genre}`, form)
}

export const retirerTableauImageSignature = (genre: TableauImageSignature) =>
  apiRequest<TableauSignatureEtat>('DELETE', `${BASE}/signature/image/${genre}`)

/** L'image en vigueur, en URL locale (à révoquer) ; null s'il n'y en a pas. */
export const lireTableauImageSignature = async (genre: TableauImageSignature): Promise<string | null> => {
  const path = `${BASE}/signature/image/${genre}`
  const res = await fetch(`${API_BASE_URL}${path}`, { method: 'GET', headers: getAuthHeaders(path), credentials: 'include' })
  if (res.status === 404) return null
  if (!res.ok) throw new Error(`Lecture de l'image échouée (${res.status})`)
  return URL.createObjectURL(await res.blob())
}

/** Télécharge le PV ou le rapport d'analyse en PDF, à l'en-tête du conseil. */
export const downloadTableauReportPdf = async (report: { id: number; titre: string }): Promise<void> => {
  const path = `${BASE}/reports/${report.id}/pdf`
  const res = await fetch(`${API_BASE_URL}${path}`, { method: 'GET', headers: getAuthHeaders(path), credentials: 'include' })
  if (!res.ok) {
    const corps = await res.json().catch(() => null) as { detail?: unknown } | null
    throw new Error(typeof corps?.detail === 'string' ? corps.detail : `Génération du PDF échouée (${res.status})`)
  }
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  const nomServeur = res.headers.get('content-disposition')?.match(/filename="([^"]+)"/i)?.[1]
  a.href = url
  a.download = nomServeur || `${report.titre.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').replace(/[^0-9A-Za-z]+/g, '_')}.pdf`
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

/** Télécharge le tableau provincial de sortie (.xlsx) avec les conclusions. */
export const downloadTableauExport = async (import_id: number, scope: 'import' | 'base' = 'import'): Promise<void> => {
  const path = `${BASE}/export/${import_id}?scope=${scope}`
  const res = await fetch(`${API_BASE_URL}${path}`, {
    method: 'GET',
    headers: getAuthHeaders(path),
    credentials: 'include',
  })
  if (!res.ok) throw new Error(`Export échoué (${res.status})`)
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `Tableau_${scope === 'base' ? 'base_' : ''}${import_id}.xlsx`
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

/** Même nom que le serveur (`rapport_complet.nom_fichier`), si son en-tête n'est pas lisible. */
const nomRapportComplet = (
  options: { format: 'pdf' | 'xlsx'; scope: 'import' | 'base'; exercice: string; categorie?: string; personne?: StatsPersonne; actif?: RapportActif; definitif?: boolean; detailsForco?: boolean },
  import_id: number,
): string => {
  const annee = options.exercice.match(/(?:19|20)\d{2}/)?.[0]
  const categories: Record<string, string> = {
    'EC Cabinet': 'EC_Cabinet', 'EC Indépendant': 'EC_Independant', 'EC Salarié': 'EC_Salarie', 'Société': 'Societes',
  }
  const personnes: Record<string, string> = { physique: 'Personnes_physiques', morale: 'Personnes_morales' }
  const statuts: Record<string, string> = { oui: 'En_exercice', non: 'Inactifs', inconnu: 'Exercice_non_renseigne' }
  const morceaux = [
    options.definitif ? '' : 'Projet',
    'Rapport_Tableau',
    annee ? String(Number(annee) + 1) : options.exercice,
    options.categorie ? (categories[options.categorie] ?? options.categorie) : (personnes[options.personne ?? ''] ?? 'Complet'),
    statuts[options.actif ?? ''] ?? '',
    options.detailsForco ? 'Details_Forco' : '',
    options.scope === 'base' ? 'Base' : `Fichier_${import_id}`,
  ]
  const nom = morceaux.filter(Boolean).join('_').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').replace(/[^0-9A-Za-z_-]+/g, '_').replace(/_+/g, '_')
  return `${nom}.${options.format}`
}

/** Télécharge le rapport complet (PDF ou Excel), pour toutes les catégories ou pour une seule. */
export const downloadTableauRapportComplet = async (
  import_id: number,
  options: { format: 'pdf' | 'xlsx'; scope: 'import' | 'base'; exercice: string; categorie?: string; formation?: 'heures' | 'oui_non'; personne?: StatsPersonne; actif?: RapportActif; definitif?: boolean; detailsForco?: boolean },
): Promise<void> => {
  const qs = new URLSearchParams({ format: options.format, scope: options.scope })
  if (options.definitif) qs.set('definitif', 'true')
  if (options.detailsForco) qs.set('details_forco', 'true')
  if (options.categorie) qs.set('categorie', options.categorie)
  if (options.formation) qs.set('formation', options.formation)
  if (options.personne) qs.set('personne', options.personne)
  if (options.actif) qs.set('actif', options.actif)
  const path = `${BASE}/rapport-complet/${import_id}?${qs}`
  const res = await fetch(`${API_BASE_URL}${path}`, {
    method: 'GET',
    headers: getAuthHeaders(path),
    credentials: 'include',
  })
  if (!res.ok) {
    const corps = await res.json().catch(() => null) as { detail?: unknown } | null
    throw new Error(typeof corps?.detail === 'string' ? corps.detail : `Génération du rapport échouée (${res.status})`)
  }
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  const disposition = res.headers.get('content-disposition')
  const nomServeur = disposition?.match(/filename="([^"]+)"/i)?.[1]
  a.href = url
  a.download = nomServeur || nomRapportComplet(options, import_id)
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

/** Télécharge le fichier importé, lignes à compléter en rouge. */
export const downloadTableauImportAnnote = async (import_id: number, file_name?: string | null): Promise<void> => {
  const path = `${BASE}/imports/${import_id}/fichier-annote`
  const res = await fetch(`${API_BASE_URL}${path}`, {
    method: 'GET',
    headers: getAuthHeaders(path),
    credentials: 'include',
  })
  if (!res.ok) throw new Error(`Téléchargement échoué (${res.status})`)
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${(file_name || `import_${import_id}`).replace(/\.xlsx?$/i, '')}_annote.xlsx`
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

export const createTableauDecision = (payload: {
  dossier_id: number
  type_decision: string
  decision: string
  motif?: string
  observations?: string
}) => apiRequest<TableauDecision>('POST', `${BASE}/decisions`, payload)

export const correctTableauDossier = (
  dossierId: number,
  payload: { changes: Record<string, unknown>; clear_fields: string[]; motif: string },
) => apiRequest<TableauDossier>('PATCH', `${BASE}/dossiers/${dossierId}`, payload)

// ── Assistant et journal du module ───────────────────────────────────────────

export interface TableauAssistantMessage {
  role: 'user' | 'assistant'
  content: string
}

export interface TableauAssistantResponse {
  response: string
  actions_taken: string[]
  tool_results: Array<Record<string, unknown>>
}

/** Questions sur la base, les anomalies et les règles. L'assistant ne modifie rien. */
export const tableauAssistantChat = (input: {
  message: string
  conversation_history?: TableauAssistantMessage[]
}) => apiRequest<TableauAssistantResponse>('POST', `${BASE}/assistant/chat`, input)

export interface TableauAuditEntry {
  id: number
  action: string
  target_type: string | null
  target_id: string | null
  status: string
  user_id: string | null
  metadata_json: Record<string, unknown> | null
  created_at: string
}

export const listTableauAudit = (params: { limit?: number; offset?: number; action?: string } = {}) => {
  const q = new URLSearchParams()
  if (params.limit) q.set('limit', String(params.limit))
  if (params.offset) q.set('offset', String(params.offset))
  if (params.action) q.set('action', params.action)
  const qs = q.toString()
  return apiRequest<TableauAuditEntry[]>('GET', `${BASE}/audit${qs ? '?' + qs : ''}`)
}

// ── Transferts de membres entre conseils ─────────────────────────────────────

export type StatutTransfert = 'EN_COURS' | 'VALIDE' | 'REFUSE' | 'ANNULE'

export interface TableauTransfert {
  id: number
  numero_ordre: string
  nom: string
  personne: 'PP' | 'PM'
  categorie: string | null
  /** Ce que le transfert apporte du membre : conseil d'origine, sinon registre national. */
  fiche: {
    source?: 'conseil' | 'registre'
    sexe?: string
    email?: string
    telephone?: string
    province?: string
    cabinet?: string
    [champ: string]: string | undefined
  }
  origine_id: number | null
  origine_libelle: string
  /** Le conseil n'utilise pas ONEC Smart : seul son nom est connu. */
  origine_externe: boolean
  destination_id: number | null
  destination_libelle: string
  destination_externe: boolean
  initie_par_id: number
  date_effet: string
  reference: string | null
  observation: string | null
  piece_nom: string | null
  a_piece: boolean
  accord_origine_le: string | null
  accord_destination_le: string | null
  statut: StatutTransfert
  statut_libelle: string
  motif_cloture: string | null
  clos_le: string | null
  valide_seul: boolean
  mon_role: 'origine' | 'destination' | null
  accord_attendu_de: 'origine' | 'destination' | null
  peut_decider: boolean
  peut_annuler: boolean
  created_at: string
}

export interface TransfertMembreTrouve {
  numero_ordre: string
  nom: string
  categorie: string | null
  province?: string | null
  /** « tableau » : connu de ce conseil ; « registre » : registre national. */
  source: 'tableau' | 'registre'
  dans_ce_conseil: boolean
}

export interface TransfertSaisie {
  numero_ordre: string
  nom: string
  categorie?: string
  sens: 'depart' | 'arrivee'
  autre_conseil_id?: number
  autre_conseil_libelle?: string
  date_effet: string
  reference?: string
  observation?: string
  valider_seul: boolean
  piece?: File | null
}

export const listTableauTransferts = () => apiRequest<TableauTransfert[]>('GET', `${BASE}/transferts`)

export const listConseilsTransfert = () => apiRequest<{ id: number; nom: string }[]>('GET', `${BASE}/transferts/conseils`)

export const rechercherMembreTransfert = (numero: string) =>
  apiRequest<TransfertMembreTrouve | null>('GET', `${BASE}/transferts/membre?numero=${encodeURIComponent(numero)}`)

export const creerTableauTransfert = (saisie: TransfertSaisie) => {
  const form = new FormData()
  for (const [cle, valeur] of Object.entries(saisie)) {
    if (cle === 'piece' || valeur === undefined || valeur === null) continue
    if (typeof valeur === 'string' && valeur.trim() === '') continue
    form.append(cle, String(valeur))
  }
  if (saisie.piece) form.append('piece', saisie.piece)
  return apiRequest<TableauTransfert>('POST', `${BASE}/transferts`, form)
}

export const deciderTableauTransfert = (id: number, accord: boolean, motif?: string) =>
  apiRequest<TableauTransfert>('POST', `${BASE}/transferts/${id}/decision`, { accord, motif: motif || null })

export const annulerTableauTransfert = (id: number, motif: string) =>
  apiRequest<TableauTransfert>('POST', `${BASE}/transferts/${id}/annulation`, { motif })

/** Ouvre la pièce jointe dans un nouvel onglet (lue avec la session, jamais en lien public). */
export const ouvrirPieceTransfert = async (id: number): Promise<void> => {
  const path = `${BASE}/transferts/${id}/piece`
  const res = await fetch(`${API_BASE_URL}${path}`, { method: 'GET', headers: getAuthHeaders(path), credentials: 'include' })
  if (!res.ok) throw new Error(`Pièce introuvable (${res.status})`)
  const url = URL.createObjectURL(await res.blob())
  window.open(url, '_blank', 'noopener')
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

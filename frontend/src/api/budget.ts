import { apiRequest } from '../lib/apiClient'
import type { BudgetExercisesResponse, BudgetPostesResponse, BudgetPostesTreeResponse, BudgetPosteSummary } from '../types/budget'

export async function getBudgetPostes(params?: { annee?: number; type?: string; active?: boolean; service_id?: number | null }): Promise<BudgetPostesResponse> {
  return apiRequest<BudgetPostesResponse>('GET', '/budget/postes', { params })
}

export async function getBudgetPostesTree(params?: { annee?: number; type?: string; active?: boolean; service_id?: number | null }): Promise<BudgetPostesTreeResponse> {
  return apiRequest<BudgetPostesTreeResponse>('GET', '/budget/postes/tree', { params })
}

export async function getBudgetExercises(): Promise<BudgetExercisesResponse> {
  return apiRequest<BudgetExercisesResponse>('GET', '/budget/exercices')
}

export async function createBudgetExercise(input: { annee: number }): Promise<{ annee: number; statut?: string | null }> {
  return apiRequest('POST', '/budget/exercices', input)
}

export async function createBudgetPoste(input: {
  annee: number
  code: string
  libelle: string
  parent_code?: string | null
  parent_id?: number | null
  type: string
  active?: boolean
  /** Ligne comptée dans les totaux et la synthèse. Défaut : oui. */
  inclure_dans_calculs?: boolean
  montant_prevu: string | number
}): Promise<BudgetPosteSummary> {
  return apiRequest<BudgetPosteSummary>('POST', '/budget/postes', input)
}

export async function updateBudgetPoste(
  id: number,
  input: Partial<{
    code: string
    libelle: string
    parent_code?: string | null
    parent_id?: number | null
    type: string
    active?: boolean
    inclure_dans_calculs?: boolean
    montant_prevu: string | number
  }>
): Promise<BudgetPosteSummary> {
  return apiRequest<BudgetPosteSummary>('PUT', `/budget/postes/${id}`, input)
}

export async function deleteBudgetPoste(id: number): Promise<void> {
  return apiRequest('DELETE', `/budget/postes/${id}`)
}

export async function importBudgetPostes(input: {
  annee: number
  type: string
  filename?: string
  conflict_mode?: 'add_only' | 'update_existing' | 'replace_exercise'
  replace_confirmation?: string | null
  rows: Array<{
    code: string
    libelle: string
    plafond: number
    parent_code?: string | null
    parent_id?: number | null
    commentaire?: string | null
  }>
}): Promise<{
  success: boolean
  imported: number
  created?: number
  updated?: number
  skipped?: number
  commentaires?: number
  error_count?: number
  total_lignes?: number
  backup_path?: string | null
  errors?: { ligne: number; champ: string; message: string }[]
  message: string
}> {
  return apiRequest('POST', '/budget/postes/import', input)
}

/** Ce qu'une clôture a reporté en arriérés sur l'exercice suivant. */
export interface ReportCreancesResult {
  notes_reportees: number
  montant_reporte: string
  exercice_cible?: number
  postes: { poste_id: number; code: string; libelle: string; montant: string }[]
}

/** Refus de clôture : des notes impayées n'ont nulle part où être reportées. */
export interface ReportCreancesRefus {
  code: 'POSTE_ARRIERES_MANQUANT' | 'EXERCICE_SUIVANT_ABSENT'
  message: string
  postes: { poste_id: number; code: string; libelle: string; code_poste_arrieres: string | null; reste_du: string; raison: string }[]
}

/** Ce que la clôture ferait passer en arriérés. Rien n'est écrit. */
export interface ApercuCloture {
  annee: number
  exercice_cible: number
  etat_cible: 'ouvert' | 'absent' | 'cloture'
  notes: number
  montant: string
  postes: {
    poste_id: number
    code: string
    libelle: string
    reste_du: string
    notes: number
    code_poste_arrieres: string | null
  }[]
  /** Postes de recettes de l'exercice suivant qui peuvent recevoir des arriérés. */
  cibles: { code: string; libelle: string }[]
}

export async function getApercuCloture(annee: number): Promise<ApercuCloture> {
  return apiRequest('GET', `/budget/exercices/${annee}/apercu-cloture`)
}

/** `postesArrieres` : id du poste clôturé -> code du poste d'arriérés. Enregistrés avec la clôture, ou pas du tout. */
export async function closeBudgetExercise(
  annee: number,
  postesArrieres: Record<number, string> = {},
): Promise<{ ok: boolean; statut?: string; report?: ReportCreancesResult | null }> {
  return apiRequest('POST', `/budget/exercices/${annee}/cloture`, { postes_arrieres: postesArrieres })
}

export async function reopenBudgetExercise(
  annee: number,
): Promise<{ ok: boolean; statut?: string; reports_annules?: number }> {
  return apiRequest('POST', `/budget/exercices/${annee}/ouvrir`)
}

/** Rattrapage : reporte les notes impayées d'un exercice clôturé avant que le
 *  report n'existe. Se rejoue sans double report. */
export async function reporterCreancesExercice(annee: number): Promise<ReportCreancesResult> {
  return apiRequest('POST', `/budget/exercices/${annee}/reporter-creances`)
}

export interface ReportsCreancesPoste {
  poste_id: number
  code: string
  libelle: string
  montant: string
  notes: number
}

/** Par poste : ce que l'exercice a reporté en arriérés, et ce qu'il en a reçu. */
export async function getReportsCreances(
  annee: number,
): Promise<{ annee: number; reportes: ReportsCreancesPoste[]; recus: ReportsCreancesPoste[] }> {
  return apiRequest('GET', `/budget/exercices/${annee}/reports-creances`)
}

/** Désigne le poste de l'exercice suivant qui reprend ce qui reste dû sur ce poste. */
export async function setPosteArrieres(id: number, codePosteArrieres: string | null): Promise<BudgetPosteSummary> {
  return apiRequest('PUT', `/budget/postes/${id}/poste-arrieres`, { code_poste_arrieres: codePosteArrieres })
}

export async function getBudgetSummary(params?: { annee?: number; service_id?: number | null }): Promise<{
  annee: number | null
  recettes: { prevu: number; reel: number }
  depenses: { prevu: number; reel: number; engage?: number; paye?: number }
  service_id?: number | null
  total_recettes?: number
  total_depenses?: number
  solde?: number
}> {
  return apiRequest('GET', '/budget/summary', { params })
}

export async function initializeBudgetExercise(input: {
  annee_source: number
  annee_cible?: number
  coefficient?: number
  overwrite?: boolean
}): Promise<{ ok: boolean; annee_source?: number; annee_cible?: number }> {
  const params = {
    annee_cible: input.annee_cible,
    coefficient: input.coefficient,
    overwrite: input.overwrite,
  }
  return apiRequest('POST', `/budget/exercices/${input.annee_source}/initialiser`, { params })
}

/** Commentaire attaché à une ligne budgétaire. Fil en ajout seul. */
export type BudgetCommentaire = {
  id: number
  exercice_id: number
  /** Ancre métier : le code survit aux réimports, contrairement à l'id du poste. */
  code: string
  budget_poste_id?: number | null
  texte: string
  /** Statut du budget au moment de l'écriture, figé (Brouillon / Voté / Clôturé). */
  statut_budget?: string | null
  auteur_id?: string | null
  auteur_nom?: string | null
  created_at: string
  /** Renseigné seulement si le texte a été retouché. */
  updated_at?: string | null
  /** Calculé côté serveur : exercice au brouillon ET utilisateur auteur. */
  modifiable?: boolean
}

export async function getBudgetCommentaires(params: {
  annee: number
  code?: string
}): Promise<{ annee: number; commentaires: BudgetCommentaire[] }> {
  return apiRequest('GET', '/budget/commentaires', { params })
}

export async function createBudgetCommentaire(input: {
  annee: number
  code: string
  texte: string
}): Promise<BudgetCommentaire> {
  return apiRequest('POST', '/budget/commentaires', input)
}

export async function updateBudgetCommentaire(
  id: number,
  input: { texte: string }
): Promise<BudgetCommentaire> {
  return apiRequest('PUT', `/budget/commentaires/${id}`, input)
}

/** Commentaire général de l'exercice : un texte par vue, rendu sous le tableau
 *  dans tous les exports budgétaires. Les deux vues arrivent ensemble, l'écran
 *  bascule de l'une à l'autre sans recharger. */
export type BudgetCommentaireGeneral = {
  annee: number
  statut?: string | null
  depense?: string | null
  recette?: string | null
  /** Calculé côté serveur : faux dès que l'exercice est clôturé. */
  modifiable?: boolean
}

export async function getBudgetCommentaireGeneral(params: {
  annee: number
}): Promise<BudgetCommentaireGeneral> {
  return apiRequest('GET', '/budget/commentaire-general', { params })
}

export async function saveBudgetCommentaireGeneral(input: {
  annee: number
  vue: 'DEPENSE' | 'RECETTE'
  texte: string
}): Promise<BudgetCommentaireGeneral> {
  return apiRequest('PUT', '/budget/commentaire-general', input)
}

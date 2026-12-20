import { apiRequest } from '../lib/apiClient'

export async function uploadRemboursementTransportPdf(
  remboursementId: string,
  file: Blob,
  filename: string
): Promise<{ ok: boolean; pdf_path?: string }> {
  const form = new FormData()
  form.append('file', file, filename)
  return apiRequest('POST', `/remboursements-transport/${remboursementId}/pdf`, form)
}

// Brouillons : un remboursement se prépare avant la réunion (liste de présence)
// et se complète après. Il ne prend ni numéro ni réquisition avant d'être créé.
export type RemboursementTransportBrouillon = {
  id: string
  service_id: number
  service_code?: string | null
  service_libelle?: string | null
  contenu: Record<string, any>
  created_by?: string | null
  created_by_nom?: string | null
  updated_by_nom?: string | null
  created_at: string
  updated_at: string
}

export function listRemboursementTransportBrouillons(serviceId?: string | number | null) {
  return apiRequest<RemboursementTransportBrouillon[]>('GET', '/remboursements-transport/brouillons', {
    params: serviceId ? { service_id: serviceId } : undefined,
  })
}

export function saveRemboursementTransportBrouillon(
  id: string | null,
  serviceId: number,
  contenu: Record<string, any>,
) {
  const body = { service_id: serviceId, contenu }
  return id
    ? apiRequest<RemboursementTransportBrouillon>('PUT', `/remboursements-transport/brouillons/${id}`, { body })
    : apiRequest<RemboursementTransportBrouillon>('POST', '/remboursements-transport/brouillons', { body })
}

export function deleteRemboursementTransportBrouillon(id: string) {
  return apiRequest('DELETE', `/remboursements-transport/brouillons/${id}`)
}

// Convocation de la réunion préparée dans le brouillon : e-mail + invitation .ics.
export type ConvocationDestinataire = {
  nom: string
  titre_fonction?: string
  email?: string | null
  source?: 'convocation' | 'expert' | 'membre' | null
}

export type ConvocationResultat = {
  envoyes: number
  echecs: { email: string; raison: string }[]
  contenu: Record<string, any>
}

export function listDestinatairesConvocation(brouillonId: string) {
  return apiRequest<ConvocationDestinataire[]>(
    'GET',
    `/remboursements-transport/brouillons/${brouillonId}/destinataires`,
  )
}

export function envoyerConvocation(brouillonId: string, destinataires: ConvocationDestinataire[], message: string) {
  return apiRequest<ConvocationResultat>('POST', `/remboursements-transport/brouillons/${brouillonId}/convocation`, {
    body: { destinataires, message },
  })
}

// Pièces de la réunion, déposées sur le brouillon puis annexées à la
// réquisition à la création du remboursement.
export type PieceReunionKind = 'liste_presence' | 'pv'

export type PieceReunion = {
  file_path: string
  filename: string
  file_type: string
  file_size: number
  deposee_le: string
  deposee_par?: string | null
  annexee?: string
  version?: number | null
  supersedes_id?: string | null
  source?: string | null
  content_sha256?: string | null
}

export function pieceReunionPath(brouillonId: string, kind: PieceReunionKind) {
  return `/remboursements-transport/brouillons/${brouillonId}/pieces/${kind}`
}

export function deposerPieceReunion(brouillonId: string, kind: PieceReunionKind, file: Blob, filename: string) {
  const form = new FormData()
  form.append('file', file, filename)
  return apiRequest<RemboursementTransportBrouillon>('POST', pieceReunionPath(brouillonId, kind), form)
}

export function retirerPieceReunion(brouillonId: string, kind: PieceReunionKind) {
  return apiRequest<RemboursementTransportBrouillon>('DELETE', pieceReunionPath(brouillonId, kind))
}

// Pièces d'une réunion déjà passée en remboursement, même payé : elles vont
// directement en annexe de la réquisition. La plus récente de chaque sorte fait foi.
export type PiecesRemboursement = Record<PieceReunionKind, (PieceReunion & { annexe_id: string }) | null>

export function pieceRemboursementPath(remboursementId: string, kind: PieceReunionKind) {
  return `/remboursements-transport/${remboursementId}/pieces/${kind}`
}

export function listPiecesRemboursement(remboursementId: string) {
  return apiRequest<PiecesRemboursement>('GET', `/remboursements-transport/${remboursementId}/pieces`)
}

export function deposerPieceRemboursement(remboursementId: string, kind: PieceReunionKind, file: Blob, filename: string) {
  const form = new FormData()
  form.append('file', file, filename)
  return apiRequest<PiecesRemboursement>('POST', pieceRemboursementPath(remboursementId, kind), form)
}

export function annexerPiecesReunion(brouillonId: string, requisitionId: string, remboursementId?: string | null) {
  return apiRequest<unknown[]>('POST', `/remboursements-transport/brouillons/${brouillonId}/annexer`, {
    body: { requisition_id: requisitionId, remboursement_id: remboursementId || null },
  })
}

// ----------------------------------------------------------------------
// Réunion financée sur le reliquat d'une réquisition existante : le service
// propose, le demandeur de la réquisition autorise (la réunion devient une
// tranche) ou refuse. En fin d'exercice, le reliquat se clôture.
// ----------------------------------------------------------------------

export type ImputationReunionStatut = 'PROPOSEE' | 'AUTORISEE' | 'REFUSEE' | 'RETIREE' | 'ANNULEE'

export type ImputationReunion = {
  id: string
  remboursement_id: string
  numero_remboursement?: string | null
  date_reunion?: string | null
  nature_reunion?: string | null
  requisition_id: string
  numero_requisition?: string | null
  objet_requisition?: string | null
  demandeur_id?: string | null
  demandeur_nom?: string | null
  budget_poste_id: number
  budget_poste_code?: string | null
  budget_poste_libelle?: string | null
  montant: string | number
  devise: string
  statut: ImputationReunionStatut
  ordre_decaissement_id?: string | null
  numero_ordre?: string | null
  ordre_statut?: 'AUTORISE' | 'PAYE' | 'ANNULE' | null
  bascule_progressif: boolean
  proposee_par_nom?: string | null
  proposee_le: string
  decidee_par_nom?: string | null
  decidee_le?: string | null
  motif?: string | null
  // Autorisée d'office par la dotation de l'unité, sans décision du demandeur.
  par_dotation?: boolean
  peut_decider: boolean
}

export type RequisitionFinancable = {
  id: string
  numero_requisition: string
  objet: string
  status: string
  devise: string
  montant_total: string | number
  disponible_poste: string | number
  decaissement_progressif: boolean
  service_id?: number | null
  service_libelle?: string | null
  demandeur_nom?: string | null
  date_requisition?: string | null
  // Restant de la dotation de l'unité sur ce poste ; null : unité non dotée ici.
  dotation_restante?: string | number | null
}

export type ReliquatPoste = {
  budget_poste_id: number | null
  budget_poste_code?: string | null
  budget_poste_libelle?: string | null
  enveloppe: string | number
  paye: string | number
  autorise: string | number
  propose: string | number
  reserve_dotations?: string | number
  disponible: string | number
}

export type DotationStatut = 'ACTIVE' | 'RETIREE' | 'CLOTUREE'

export type DotationReunion = {
  id: string
  service_id: number
  service_code?: string | null
  service_libelle?: string | null
  budget_poste_id: number
  budget_poste_code?: string | null
  budget_poste_libelle?: string | null
  montant: string | number
  devise: string
  consomme: string | number
  paye: string | number
  restant: string | number
  statut: DotationStatut
  creee_par_nom?: string | null
  creee_le: string
  motif?: string | null
}

export type ReliquatRequisition = {
  requisition_id: string
  numero_requisition?: string | null
  devise: string
  montant_total: string | number
  montant_avant_cloture?: string | number | null
  paye: string | number
  autorise: string | number
  propose: string | number
  reserve_dotations?: string | number
  disponible: string | number
  decaissement_progressif: boolean
  reliquat_cloture_le?: string | null
  peut_cloturer: boolean
  peut_doter?: boolean
  postes: ReliquatPoste[]
  imputations: ImputationReunion[]
  dotations?: DotationReunion[]
}

/** Libellé et couleurs d'une imputation, statut de la tranche compris. */
export function etatImputation(imp: Pick<ImputationReunion, 'statut' | 'ordre_statut' | 'par_dotation'>): {
  libelle: string
  bg: string
  color: string
} {
  if (imp.statut === 'AUTORISEE' && imp.ordre_statut === 'PAYE') return { libelle: 'Payée', bg: '#dcfce7', color: '#15803d' }
  if (imp.statut === 'AUTORISEE' && imp.par_dotation) return { libelle: "Autorisée d'office", bg: '#dbeafe', color: '#1d4ed8' }
  if (imp.statut === 'AUTORISEE') return { libelle: 'Autorisée', bg: '#dbeafe', color: '#1d4ed8' }
  if (imp.statut === 'PROPOSEE') return { libelle: 'En attente du demandeur', bg: '#fef3c7', color: '#b45309' }
  if (imp.statut === 'REFUSEE') return { libelle: 'Refusée', bg: '#fee2e2', color: '#b91c1c' }
  if (imp.statut === 'ANNULEE') return { libelle: 'Tranche annulée', bg: '#fee2e2', color: '#b91c1c' }
  return { libelle: 'Retirée', bg: '#f3f4f6', color: '#374151' }
}

export function listRequisitionsFinancables(budgetPosteId: number | string, devise = 'USD', serviceId?: number | string | null) {
  return apiRequest<RequisitionFinancable[]>('GET', '/remboursements-transport/requisitions-financables', {
    params: { budget_poste_id: budgetPosteId, devise, service_id: serviceId || undefined },
  })
}

export function proposerImputation(remboursementId: string, requisitionId: string) {
  return apiRequest<ImputationReunion>('POST', `/remboursements-transport/${remboursementId}/imputation`, {
    body: { requisition_id: requisitionId },
  })
}

export function retirerImputation(imputationId: string, motif?: string) {
  return apiRequest<ImputationReunion>('POST', `/remboursements-transport/imputations/${imputationId}/retirer`, {
    body: { motif: motif || null },
  })
}

export function listImputationsADecider() {
  return apiRequest<ImputationReunion[]>('GET', '/financement-reunions/imputations', { params: { a_decider: true } })
}

export function autoriserImputation(imputationId: string) {
  return apiRequest<ImputationReunion>('POST', `/financement-reunions/imputations/${imputationId}/autoriser`, {
    body: {},
  })
}

export function refuserImputation(imputationId: string, motif: string) {
  return apiRequest<ImputationReunion>('POST', `/financement-reunions/imputations/${imputationId}/refuser`, {
    body: { motif },
  })
}

export function getReliquatRequisition(requisitionId: string) {
  return apiRequest<ReliquatRequisition>('GET', `/financement-reunions/requisitions/${requisitionId}/reliquat`)
}

export function creerDotation(requisitionId: string, body: { service_id: number; budget_poste_id: number; montant: number }) {
  return apiRequest<DotationReunion>('POST', `/financement-reunions/requisitions/${requisitionId}/dotations`, { body })
}

export function modifierDotation(dotationId: string, montant: number) {
  return apiRequest<DotationReunion>('PATCH', `/financement-reunions/dotations/${dotationId}`, { body: { montant } })
}

export function retirerDotation(dotationId: string, motif?: string) {
  return apiRequest<DotationReunion>('POST', `/financement-reunions/dotations/${dotationId}/retirer`, {
    body: { motif: motif || null },
  })
}

export function cloturerReliquat(requisitionId: string) {
  return apiRequest<{ montant_rendu: string | number; montant_apres: string | number; status: string }>(
    'POST',
    `/financement-reunions/requisitions/${requisitionId}/cloturer-reliquat`,
    { body: {} },
  )
}

// Remboursements de transport d'un dossier, avec leurs participants : de quoi
// dresser l'état récapitulatif sans toucher aux états de frais sources.
export async function loadDossierRemboursementsTransport(dossierId: string) {
  const dossier = await apiRequest<any>('GET', `/dossiers/${dossierId}`)
  const requisitionIds: string[] = (dossier?.requisitions || [])
    .filter((req: any) => String(req?.type_requisition || '').toLowerCase() === 'remboursement_transport')
    .map((req: any) => String(req.id))
  const resultats = await Promise.all(
    requisitionIds.map((requisitionId) =>
      apiRequest<any>('GET', '/remboursements-transport', {
        params: { requisition_id: requisitionId, include: 'participants', limit: 1 },
      }),
    ),
  )
  const remboursements = resultats
    .map((res) => (Array.isArray(res) ? res[0] : res?.items?.[0]))
    .filter(Boolean)
  return { dossier, remboursements }
}

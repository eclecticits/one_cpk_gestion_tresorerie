import { apiRequest } from '../lib/apiClient'
import { enCacheReferentiel } from '../lib/queryClient'

export interface CaisseStatusItem {
  id: number
  nom: string
  is_default: boolean
  est_ouverte: boolean
  ouverte_le: string | null
  solde_usd: string
  solde_cdf: string
}

export interface CaisseStatus {
  caisse_id?: number
  nom?: string
  est_ouverte: boolean
  ouverte_le: string | null
  solde_usd: string
  solde_cdf: string
  /** Toutes les caisses actives de l'organisation. */
  caisses?: CaisseStatusItem[]
}

export interface OuvertureInput {
  /** Caisse à ouvrir ; absente = la caisse par défaut. */
  caisse_id?: number | null
  solde_ouverture_usd: number
  solde_ouverture_cdf: number
  observation?: string | null
  // Le comptage ne remplace jamais le solde theorique : l'ecart n'est resorbe
  // que si la regularisation est demandee (encaissement si excedent, sortie si
  // deficit). Sinon la caisse s'ouvre quand meme et l'ecart reste ouvert.
  regulariser_ecart?: boolean
  motif_regularisation?: string
}

export interface OuvertureResult {
  reference_numero: string
  ecart_usd: string | number
  ecart_cdf: string | number
  regularisations?: { devise: string; sens: string; montant: string }[]
  regularisation_erreurs?: string[]
}

/** État de la caisse : partagé par le bandeau de session et le verrou, relu après chaque clôture ou ouverture. */
export async function getCaisseStatus(caisseId?: number | null): Promise<CaisseStatus> {
  return enCacheReferentiel('etatCaisse', caisseId ?? null, () => apiRequest<CaisseStatus>('GET', '/clotures/caisse-status', {
    params: caisseId ? { caisse_id: caisseId } : undefined,
  }))
}

export async function openCaisse(input: OuvertureInput): Promise<OuvertureResult> {
  return apiRequest('POST', '/clotures/ouverture', input)
}

export interface Ouverture {
  id: number
  caisse_id?: number | null
  reference_numero: string
  date_ouverture: string
  caissier_id: string | null
  solde_ouverture_usd: string | number
  solde_ouverture_cdf: string | number
  solde_attendu_usd: string | number
  solde_attendu_cdf: string | number
  ecart_usd: string | number
  ecart_cdf: string | number
  observation: string | null
  statut: string
}

export async function listOuvertures(limit = 50, caisseId?: number | null): Promise<Ouverture[]> {
  return apiRequest('GET', '/clotures/ouvertures', {
    params: caisseId ? { limit, caisse_id: caisseId } : { limit },
  })
}

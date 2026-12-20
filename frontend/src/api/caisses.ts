import { apiRequest } from '../lib/apiClient'
import { enCacheReferentiel } from '../lib/queryClient'
import type { TreasuryCaisseItem } from '../types/treasury'

export type Caisse = TreasuryCaisseItem

/** Caisses actives (la caisse par défaut en tête) ; `toutes` ajoute les retirées. */
export async function listCaisses(toutes = false): Promise<Caisse[]> {
  return apiRequest<Caisse[]>('GET', '/caisses', { params: toutes ? { toutes: true } : undefined })
}

export async function createCaisse(input: { nom: string; compte_comptable_id?: number | null }): Promise<Caisse> {
  return apiRequest<Caisse>('POST', '/caisses', input)
}

export async function updateCaisse(
  caisseId: number,
  input: { nom?: string; compte_comptable_id?: number | null; is_default?: boolean },
): Promise<Caisse> {
  return apiRequest<Caisse>('PATCH', `/caisses/${caisseId}`, input)
}

/** Retire une caisse vide ; on la vide d'abord par un transfert ou une sortie. */
export async function retirerCaisse(
  caisseId: number,
  input: { motif?: string | null },
): Promise<Caisse> {
  return apiRequest<Caisse>('POST', `/caisses/${caisseId}/retrait`, input)
}

export type JambeTransfert = 'CAISSE' | 'BANQUE'

export interface TransfertInput {
  source_type: JambeTransfert
  source_id: number | null
  destination_type: JambeTransfert
  destination_id: number | null
  montant: number
  devise: 'USD' | 'CDF'
  reference?: string | null
}

export async function createTransfertInterne(input: TransfertInput, idempotencyKey: string) {
  return apiRequest('POST', '/transferts-internes', { body: input, headers: { 'Idempotency-Key': idempotencyKey } })
}

/** Les caisses actives ; un appel partagé entre les composants qui la demandent ensemble. */
export function listCaissesEnCache(): Promise<Caisse[]> {
  return enCacheReferentiel('caisses', null, () => listCaisses())
}

import { apiRequest } from '../lib/apiClient'
import { ModePaiement, Money } from '../types'

export type CanalPaiement = 'CAISSE' | 'BANQUE'

export interface PaymentHistoryItem {
  id: string
  encaissement_id: string
  montant: Money
  mode_paiement: ModePaiement
  // Destination de CE versement : un acompte peut entrer en caisse et le solde
  // arriver par virement, la note ne les résume pas.
  canal?: CanalPaiement
  compte_bancaire_id?: number | null
  devise?: 'USD' | 'CDF'
  reference?: string
  notes?: string
  created_by?: string
  created_at: string
  /** ACTIF ou ANNULE : un versement annulé reste dans l'historique. */
  statut?: 'ACTIF' | 'ANNULE'
  annule_le?: string | null
  motif_annulation?: string | null
  /** Part de ce versement sur chaque ligne de la note (USD, unité de la note). */
  ventilation?: VentilationLigne[]
}

/** Part d'un versement sur une ligne de la note. */
export interface VentilationLigne {
  article_id: string
  montant: number | string
}

export interface CreatePaymentRequest {
  encaissement_id: string
  montant: number
  /** L'argent reçu dans la devise de la note (des francs pour une note en
   *  francs). Donné, il fait foi : le serveur en déduit `montant`. */
  montant_devise?: number
  mode_paiement: ModePaiement
  // Vides = la destination de la note, comme avant le règlement mixte.
  canal?: CanalPaiement
  compte_bancaire_id?: number
  /** Caisse visée en canal CAISSE ; absente = la caisse par défaut. */
  caisse_id?: number
  reference?: string
  notes?: string
  /** Où va ce versement, ligne par ligne. Absent : la ligne la plus ancienne d'abord. */
  ventilation?: VentilationLigne[]
}

// Liste des paiements pour un encaissement
export async function getPaymentHistory(encaissementId: string): Promise<PaymentHistoryItem[]> {
  return apiRequest<PaymentHistoryItem[]>('GET', `/payment-history?encaissement_id=${encaissementId}`)
}

// Ajouter un paiement
export async function createPayment(data: CreatePaymentRequest): Promise<PaymentHistoryItem> {
  return apiRequest<PaymentHistoryItem>('POST', '/payment-history', data)
}

/** Annule un seul versement : l'argent sort d'où il était entré, la note redevient due de ce montant. */
export async function cancelPayment(paymentId: string, motif: string): Promise<PaymentHistoryItem> {
  return apiRequest<PaymentHistoryItem>('POST', `/payment-history/${paymentId}/cancel`, { motif_annulation: motif })
}

/** Annule le reste dû d'une note partiellement payée (réclamation) : les versements restent. */
export async function annulerResteDu(encaissementId: string, motif: string) {
  return apiRequest('POST', `/encaissements/${encaissementId}/annuler-reste`, { motif_annulation: motif })
}

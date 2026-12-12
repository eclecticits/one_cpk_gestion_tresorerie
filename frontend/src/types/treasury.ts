import type { Money } from './index'

export interface TreasuryCaisse {
  solde_usd: Money
  solde_cdf: Money
  derniere_maj?: string | null
}

export interface TreasuryBanque {
  id: number
  nom: string
  code?: string | null
  is_active?: boolean
}

export interface TreasuryCompte {
  id: number
  banque_id: number | null
  intitule: string
  numero_compte?: string
  devise: 'USD' | 'CDF'
  solde_actuel: Money
  is_active?: boolean
  account_type?: 'BANK' | 'CASH'
  banque?: TreasuryBanque | null
}

/** Une caisse : ses deux soldes et l'état de sa session. */
export interface TreasuryCaisseItem {
  id: number
  nom: string
  is_default: boolean
  is_active: boolean
  est_ouverte: boolean
  solde_usd: Money
  solde_cdf: Money
  derniere_maj?: string | null
  compte_comptable_id?: number | null
}

export interface TreasuryOverviewData {
  /** Somme de toutes les caisses. */
  caisse: TreasuryCaisse
  /** Chaque caisse active, la caisse par défaut en tête. */
  caisses: TreasuryCaisseItem[]
  comptes: TreasuryCompte[]
}

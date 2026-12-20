import { apiRequest } from '../lib/apiClient'
import { enCacheReferentiel } from '../lib/queryClient'

export interface PrintSettings {
  id: string
  organization_name: string
  organization_subtitle: string
  header_text: string
  address: string
  phone: string
  email: string
  website: string
  bank_name: string
  bank_account: string
  mobile_money_name: string
  mobile_money_number: string
  pied_de_page_legal: string
  afficher_qr_code: boolean
  show_header_logo: boolean
  show_footer_signature: boolean
  logo_url: string
  stamp_url: string
  recu_label_signature: string
  recu_nom_signataire: string
  sortie_label_signature: string
  sortie_nom_signataire: string
  sortie_sig_label_1: string
  sortie_sig_label_2: string
  sortie_sig_label_3: string
  sortie_directe_label_autorite: string
  sortie_directe_nom_autorite: string
  sortie_directe_nom_interim: string
  sortie_directe_mention: string
  sortie_autorise_par: string
  sortie_req_autorisation: 'mention' | 'signature' | 'mention_et_signature'
  sortie_sig_hint: string
  show_sortie_qr: boolean
  sortie_qr_base_url: string
  show_sortie_watermark: boolean
  sortie_watermark_text: string
  sortie_watermark_opacity: number
  paper_format: string
  compact_header: boolean
  req_titre_officiel: string
  req_label_gauche: string
  req_nom_gauche: string
  req_label_droite: string
  req_nom_droite: string
  secretaire_executif_label: string
  secretaire_executif_nom: string
  trans_titre_officiel: string
  trans_label_gauche: string
  trans_nom_gauche: string
  trans_label_droite: string
  trans_nom_droite: string
  encaissement_libelle_presets: string
  default_currency: string
  secondary_currency: string
  exchange_rate: number
  exchange_rate_cdf: number
  exchange_rate_eur: number
  exchange_rate_xof: number
  fiscal_year: number
  budget_alert_threshold: number
  budget_block_overrun: boolean
  budget_force_roles: string
  updated_by?: string
  updated_at: string
}

export type PrintSettingsUpdate = Omit<PrintSettings, 'id' | 'updated_by' | 'updated_at'>

// Récupérer les paramètres d'impression
export async function getPrintSettings(): Promise<PrintSettings> {
  return apiRequest<PrintSettings>('GET', '/print-settings')
}

/** Les paramètres d'impression (taux de change compris), gardés une minute. */
export function getPrintSettingsEnCache(): Promise<PrintSettings> {
  return enCacheReferentiel('impression', null, () => getPrintSettings())
}

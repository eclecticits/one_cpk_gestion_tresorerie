import { apiRequest } from '../lib/apiClient'
import { Rubrique, User, UserRoleAssignment } from '../types'

export type UserListResponse = {
  items: User[]
  total: number
  page: number
  page_size: number
}

export async function adminListUsers(params?: { page?: number; page_size?: number; search?: string }): Promise<UserListResponse> {
  return apiRequest('GET', '/admin/users', { params })
}

export async function adminListUsersAll(search?: string): Promise<User[]> {
  const pageSize = 200
  let page = 1
  let items: User[] = []

  while (true) {
    const res = await adminListUsers({ page, page_size: pageSize, search })
    items = items.concat(res.items)
    if (items.length >= res.total || res.items.length === 0) break
    page += 1
  }

  return items
}

export async function adminCreateUser(input: { email: string; nom: string; prenom: string; telephone?: string | null; sexe: 'M' | 'F'; role: string; service_id?: number | null; service_ids?: number[] | null }): Promise<User> {
  return apiRequest('POST', '/admin/users', input)
}

export async function adminUpdateUser(userId: string, input: { email?: string; nom?: string; prenom?: string; telephone?: string | null; sexe?: 'M' | 'F' | null; role?: string; service_id?: number | null; service_ids?: number[] | null; module_accueil?: string | null }): Promise<User> {
  return apiRequest('PATCH', `/admin/users/${userId}`, input)
}

export async function adminToggleUserStatus(userId: string, currentStatus: boolean): Promise<{ ok: boolean; active: boolean }> {
  return apiRequest('POST', '/admin/users/toggle-status', {
    user_id: userId,
    current_status: currentStatus,
  })
}

export async function adminResetUserPassword(userId: string): Promise<{ ok: boolean }> {
  return apiRequest('POST', '/admin/users/reset-password', { user_id: userId })
}

export async function adminSetUserPassword(userId: string, password: string, forceChange = false): Promise<{ ok: boolean }> {
  return apiRequest('POST', '/admin/users/set-password', {
    user_id: userId,
    password,
    force_change: forceChange,
  })
}

export async function adminDeleteUser(userId: string): Promise<{ ok: boolean }> {
  return apiRequest('POST', '/admin/users/delete', { user_id: userId })
}

export async function adminListRubriques(): Promise<Rubrique[]> {
  return apiRequest('GET', '/admin/rubriques')
}

export async function adminCreateRubrique(input: { code: string; libelle: string; description?: string; active?: boolean }): Promise<Rubrique> {
  return apiRequest('POST', '/admin/rubriques', input)
}

export async function adminUpdateRubrique(rubriqueId: string, input: { code?: string; libelle?: string; description?: string; active?: boolean }): Promise<Rubrique> {
  return apiRequest('PATCH', `/admin/rubriques/${rubriqueId}`, input)
}

export type NotificationSettings = {
  id?: string
  email_expediteur: string
  email_president: string
  emails_bureau_cc: string
  email_tresorier: string
  emails_bureau_sortie_cc: string
  // Copie visible (CC) des accusés de réception et relances envoyés au payeur.
  emails_paiement_cc: string
  // Sorties de fonds : le bénéficiaire est prévenu, ces listes en copie.
  sortie_copie_emails?: string
  sortie_copie_whatsapp?: string
  justificatif_autorites_emails?: string
  justificatif_autorites_whatsapp?: string
  // Examen : les destinataires reçoivent chaque soumission et la relance ;
  // la copie ne reçoit que la relance unique (24 h ouvrées).
  examen_destinataire_emails?: string
  examen_destinataire_whatsapp?: string
  examen_relance_copie_emails?: string
  examen_relance_copie_whatsapp?: string
  // Codes des postes dont les sorties proposent la case « justificatif » cochée.
  justificatif_postes_codes?: string[]
  email_validation_1: string
  email_validation_final: string
  max_caisse_amount: number
  // Postes budgetaires imputes par les regularisations d'ecart de caisse.
  budget_poste_excedent_caisse_id: number | null
  budget_poste_deficit_caisse_id: number | null
  smtp_password: string
  smtp_host: string
  /** null hors super administrateur : le compte d'envoi lui est masqué. */
  smtp_port: number | null
  whatsapp_api_url: string
  whatsapp_api_key: string
  whatsapp_agents: string
  updated_by?: string | null
  updated_at?: string | null
}

export async function adminGetNotificationSettings(): Promise<{ data: NotificationSettings | null }> {
  return apiRequest('GET', '/admin/notification-settings')
}

export async function adminSaveNotificationSettings(input: Partial<NotificationSettings>): Promise<{ ok: boolean }> {
  return apiRequest('PUT', '/admin/notification-settings', input)
}

export async function adminTestEmailConnection(input: Partial<NotificationSettings>): Promise<{ status: string; message: string }> {
  return apiRequest('POST', '/admin/test-email-connection', input)
}

export type WeeklyReportStatus = {
  enabled: boolean
  // Processus qui porte l'ordonnanceur ; `running` ne vaut que pour l'API.
  host?: 'backend' | 'exports-worker'
  running: boolean
  timezone: string
  next_run: string | null
  last_sent_at: string | null
  last_status: string
  last_error: string
  last_success_at: string | null
  last_failure_at: string | null
  schedule: {
    day_of_week: string
    hour: number
    minute: number
  }
}

export async function adminGetWeeklyReportStatus(): Promise<WeeklyReportStatus> {
  return apiRequest('GET', '/admin/weekly-report-status')
}

export async function adminRunWeeklyReport(): Promise<{ status: string; message: string }> {
  return apiRequest('POST', '/admin/run-weekly-report')
}

// Rapport de trésorerie mensuel : mêmes champs que l'hebdo, planifié au jour du mois.
export type MonthlyReportStatus = Omit<WeeklyReportStatus, 'schedule'> & {
  schedule: {
    day_of_month: number
    hour: number
    minute: number
  }
}

export async function adminGetMonthlyReportStatus(): Promise<MonthlyReportStatus> {
  return apiRequest('GET', '/admin/monthly-report-status')
}

export async function adminRunMonthlyReport(): Promise<{ status: string; message: string }> {
  return apiRequest('POST', '/admin/run-monthly-report')
}

export type RoleInfo = {
  id: number
  code: string
  label?: string | null
  description?: string | null
  permissions?: string[]
}

export type PermissionInfo = {
  id: number
  code: string
  description?: string | null
}

export async function adminGetRoles(): Promise<RoleInfo[]> {
  return apiRequest('GET', '/admin/roles')
}

export async function adminGetPermissions(): Promise<PermissionInfo[]> {
  return apiRequest('GET', '/admin/permissions')
}

export async function adminUpdateRolePermissions(input: { roles: { role_id: number; permission_codes: string[] }[] }): Promise<{ ok: boolean }> {
  return apiRequest('PUT', '/admin/role-permissions', input)
}

export async function adminCreateRole(input: { code: string; label?: string; description?: string }): Promise<RoleInfo> {
  return apiRequest('POST', '/admin/roles', input)
}

export async function adminUpdateRole(roleId: number, input: { label?: string; description?: string }): Promise<RoleInfo> {
  return apiRequest('PATCH', `/admin/roles/${roleId}`, input)
}

export async function adminDeleteRole(roleId: number): Promise<{ ok: boolean }> {
  return apiRequest('DELETE', `/admin/roles/${roleId}`)
}

export type PrintSettings = {
  id?: string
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
  updated_at?: string | null
  updated_by?: string | null
}

export async function adminGetPrintSettings(): Promise<{ data: PrintSettings | null }> {
  return apiRequest('GET', '/admin/print-settings')
}

export async function adminSavePrintSettings(input: Partial<PrintSettings>): Promise<{ ok: boolean }> {
  return apiRequest('PUT', '/admin/print-settings', input)
}

export async function adminUploadAsset(kind: 'logo' | 'stamp', file: File): Promise<{ url: string }> {
  const form = new FormData()
  form.append('file', file)
  return apiRequest('POST', `/admin/uploads/${kind}`, form)
}

export async function adminListUserRoles(): Promise<UserRoleAssignment[]> {
  return apiRequest('GET', '/admin/user-roles')
}

export async function adminAssignUserRole(input: { user_id: string; role: string }): Promise<UserRoleAssignment> {
  return apiRequest('POST', '/admin/user-roles', input)
}

export async function adminRemoveUserRole(roleAssignmentId: string): Promise<{ ok: boolean }> {
  return apiRequest('DELETE', `/admin/user-roles/${roleAssignmentId}`)
}

export type RequisitionApprover = {
  id: string
  user_id: string
  active: boolean
  added_at: string
  notes?: string | null
  user?: { nom?: string | null; prenom?: string | null; email: string } | null
}

export async function adminListRequisitionApprovers(): Promise<RequisitionApprover[]> {
  return apiRequest('GET', '/admin/requisition-approvers')
}

export async function adminCreateRequisitionApprover(input: { user_id: string; active?: boolean; notes?: string | null }): Promise<RequisitionApprover> {
  return apiRequest('POST', '/admin/requisition-approvers', input)
}

export async function adminUpdateRequisitionApprover(approverId: string, input: { active?: boolean; notes?: string | null }): Promise<RequisitionApprover> {
  return apiRequest('PATCH', `/admin/requisition-approvers/${approverId}`, input)
}

export async function adminDeleteRequisitionApprover(approverId: string): Promise<{ ok: boolean }> {
  return apiRequest('DELETE', `/admin/requisition-approvers/${approverId}`)
}

import { useState, useEffect, useMemo, useRef, type FormEvent, type ReactNode } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import {
  Settings as SettingsIcon,
  Users,
  ChevronRight,
  ArrowLeft,
  Search,
  UserPlus,
  MoreHorizontal,
  Pencil,
  KeyRound,
  Power,
  Trash2,
  ShieldCheck,
  Building2,
  ListChecks,
  FileText,
  CircleDollarSign,
  Landmark,
  Send,
  FolderOpen,
  BookOpenCheck,
  Wallet,
  Mail,
  MessageCircle,
} from 'lucide-react'
import {
  adminCreateRequisitionApprover,
  adminCreateRole,
  adminCreateUser,
  adminDeleteRequisitionApprover,
  adminDeleteRole,
  adminDeleteUser,
  adminGetPermissions,
  adminGetRoles,
  adminGetNotificationSettings,
  adminGetPrintSettings,
  adminListRequisitionApprovers,
  adminListUsers,
  adminListUsersAll,
  adminSaveNotificationSettings,
  adminUploadAsset,
  adminResetUserPassword,
  adminUpdateRolePermissions,
  adminUpdateRole,
  adminSavePrintSettings,
  adminTestEmailConnection,
  adminGetWeeklyReportStatus,
  adminRunWeeklyReport,
  adminGetMonthlyReportStatus,
  adminRunMonthlyReport,
  adminSetUserPassword,
  adminToggleUserStatus,
  adminUpdateRequisitionApprover,
  adminUpdateUser,
} from '../api/admin'
import { getComptaMappings } from '../api/comptabilite'
import { getBudgetPostes } from '../api/budget'
import type { BudgetPosteSummary } from '../types/budget'
import { getOrganisationSettings, updateOrganisationSettings, type OrganisationSettings as TenantSettings } from '../api/organisation'
import type { MonthlyReportStatus, NotificationSettings, PermissionInfo, RoleInfo, WeeklyReportStatus } from '../api/admin'
import type { PrintSettings } from '../api/admin'
import type { RequisitionApprover } from '../api/admin'
import BankSettings from '../components/settings/BankSettings'
import ProjectActivitySettings from '../components/settings/ProjectActivitySettings'
import { useAuth } from '../contexts/AuthContext'
import { APP_DEFINITIONS } from '../contexts/AppContext'
import ModulesPrioriteSettings from '../components/settings/ModulesPrioriteSettings'
import { useNotification } from '../contexts/NotificationContext'
import { useConfirm, useConfirmWithInput } from '../contexts/ConfirmContext'
import { apiRequest } from '../lib/apiClient'
import { User, Service } from '../types'
import EncaissementTarifsSettings from '../components/settings/EncaissementTarifsSettings'
import styles from './Settings.module.css'
import { compareBudgetCodes } from '../utils/budgetCode'
import ConfirmModal from '../components/ConfirmModal'
import RolePermissionsEditor from '../components/admin/RolePermissionsEditor'
import ServiceAdminPanel from '../components/ServiceAdminPanel'
import { getBudgetExercises } from '../api/budget'
import { getServices, assignServiceResponsable } from '../api/services'
import BudgetTab from '../components/settings/BudgetTab'
import ServicesTab from '../components/settings/ServicesTab'
import ServiceMembersManager from '../components/settings/ServiceMembersManager'
import WhatsAppSettings from '../components/settings/WhatsAppSettings'
import ReportStatusCard from '../components/settings/ReportStatusCard'
// Billing moved to Organisation Settings.

type SettingsTab = 'general' | 'permissions' | 'services' | 'budget'
type GeneralSubTab = 'identite' | 'impression' | 'workflow' | 'notifications' | 'whatsapp' | 'alertes' | 'approbateurs' | 'logs' | 'encaissements' | 'devise' | 'banques' | 'projets' | 'comptabilite'
type ServicesSubTab = 'commissions' | 'membres' | 'admin' | 'budget'
type PermissionsSubTab = 'users' | 'permissions'
type BudgetSubTab = 'structure'

const SETTINGS_TABS = new Set<SettingsTab>(['general', 'permissions', 'services', 'budget'])
// La navigation des paramètres est assurée par la sidebar applicative seule : la page
// n'affiche que la section désignée par ?tab=&sub=. Ce libellé sert uniquement de
// repère de position (fil d'Ariane), les sections portant déjà leur propre titre.
const SECTION_LABELS: Record<string, string> = {
  'general/identite': 'Identité visuelle',
  'general/impression': 'Modèles de documents',
  'general/workflow': 'Workflow budgétaire',
  'general/notifications': 'Notifications email',
  'general/whatsapp': 'Notifications WhatsApp',
  'general/alertes': 'Alertes et rapports',
  'general/approbateurs': 'Approbateurs de réquisitions',
  'general/encaissements': 'Rubriques d’encaissement',
  'general/devise': 'Devise et taux de change',
  'general/banques': 'Banques et comptes bancaires',
  'general/projets': 'Projets et activités',
  'general/comptabilite': 'Comptabilité',
  'general/logs': 'Historique budgétaire',
  'permissions/users': 'Comptes utilisateurs',
  'permissions/permissions': 'Permissions par rôle',
  'services/commissions': 'Responsables de services',
  'services/membres': 'Membres des services',
  'services/admin': 'Administration des services',
  'services/budget': 'Postes budgétaires par unité',
  'budget/structure': 'Structure budgétaire',
}
const GENERAL_SUB_TABS = new Set<GeneralSubTab>(['identite', 'impression', 'workflow', 'notifications', 'whatsapp', 'alertes', 'approbateurs', 'logs', 'encaissements', 'devise', 'banques', 'projets', 'comptabilite'])
const SERVICES_SUB_TABS = new Set<ServicesSubTab>(['commissions', 'membres', 'admin', 'budget'])
const PERMISSIONS_SUB_TABS = new Set<PermissionsSubTab>(['users', 'permissions'])
const BUDGET_SUB_TABS = new Set<BudgetSubTab>(['structure'])

function readSettingsTarget(search: string) {
  const params = new URLSearchParams(search)
  const tabParam = params.get('tab') as SettingsTab | null
  const tab: SettingsTab = tabParam && SETTINGS_TABS.has(tabParam) ? tabParam : 'general'
  const sub = params.get('sub')
  return { tab, sub }
}

export default function Settings() {
  const location = useLocation()
  const navigate = useNavigate()
  const confirm = useConfirm()
  const confirmWithInput = useConfirmWithInput()
  const { user, loading: authLoading } = useAuth()
  const isSuperAdmin = user?.role === 'super_admin'
  // Les tarifs sont un réglage : qui peut régler le reste peut les régler.
  const canEditSettings = isSuperAdmin || ['admin', 'administrateur'].includes(String(user?.role || '').toLowerCase())
  const { showSuccess, showError, showWarning } = useNotification()
  const [users, setUsers] = useState<User[]>([])
  const [serviceUsers, setServiceUsers] = useState<User[]>([])
  const [usersTotal, setUsersTotal] = useState(0)
  const [usersLoading, setUsersLoading] = useState(false)
  const [userSearch, setUserSearch] = useState('')
  const [userPage, setUserPage] = useState(1)
  const [usersPerPage, setUsersPerPage] = useState(25)
  const [services, setServices] = useState<Service[]>([])
  const [activeServiceId, setActiveServiceId] = useState<number | null>(null)
  const [printSettings, setPrintSettings] = useState<PrintSettings | null>(null)
  const [tenantSettings, setTenantSettings] = useState<TenantSettings | null>(null)
  const [accountingMotif, setAccountingMotif] = useState('')
  const [accountingUnmappedCount, setAccountingUnmappedCount] = useState<number | null>(null)
  const [notificationSettings, setNotificationSettings] = useState<NotificationSettings | null>(null)
  // Postes proposés pour la régularisation des écarts de caisse : un excédent
  // s'impute sur une recette, un déficit sur une dépense.
  const [postesRecette, setPostesRecette] = useState<BudgetPosteSummary[]>([])
  const [postesDepense, setPostesDepense] = useState<BudgetPosteSummary[]>([])

  useEffect(() => {
    const loadPostes = async () => {
      try {
        const [rec, dep] = await Promise.all([
          getBudgetPostes({ type: 'RECETTE' }),
          getBudgetPostes({ type: 'DEPENSE' }),
        ])
        setPostesRecette(rec?.postes ?? [])
        setPostesDepense(dep?.postes ?? [])
      } catch {
        setPostesRecette([])
        setPostesDepense([])
      }
    }
    void loadPostes()
  }, [])
  const [loading, setLoading] = useState(true)
  const [showUserForm, setShowUserForm] = useState(false)
  const [savingPrintSettings, setSavingPrintSettings] = useState(false)
  const [savingTenantSettings, setSavingTenantSettings] = useState(false)
  // Les bornes d'une collation de réunion en sortie directe. Saisies à part du
  // reste : elles vivent sur les réglages de l'organisation, non sur ceux
  // d'impression avec lesquels la section partage son écran.
  const [collationParPersonne, setCollationParPersonne] = useState('')
  const [collationTotal, setCollationTotal] = useState('')
  const [collation24h, setCollation24h] = useState('')
  const [savingCollation, setSavingCollation] = useState(false)
  // Frais bancaires constatés en sortie directe : poste proposé d'office (par
  // son code, qui survit aux exercices) et seuil d'alerte, qui signale sans bloquer.
  const [fraisPosteCode, setFraisPosteCode] = useState('')
  const [fraisSeuil, setFraisSeuil] = useState('')
  const [savingFrais, setSavingFrais] = useState(false)
  const [savingNotificationSettings, setSavingNotificationSettings] = useState(false)
  const [testingNotificationSettings, setTestingNotificationSettings] = useState(false)
  const [weeklyStatus, setWeeklyStatus] = useState<WeeklyReportStatus | null>(null)
  const [weeklyStatusLoading, setWeeklyStatusLoading] = useState(false)
  const [weeklyReportRunning, setWeeklyReportRunning] = useState(false)
  const [monthlyStatus, setMonthlyStatus] = useState<MonthlyReportStatus | null>(null)
  const [monthlyStatusLoading, setMonthlyStatusLoading] = useState(false)
  const [monthlyReportRunning, setMonthlyReportRunning] = useState(false)
  const [approvers, setApprovers] = useState<RequisitionApprover[]>([])
  const [showApproverForm, setShowApproverForm] = useState(false)
  const [selectedApproverId, setSelectedApproverId] = useState('')
  const initialTarget = readSettingsTarget(typeof window !== 'undefined' ? window.location.search : '')
  const [activeTab, setActiveTab] = useState<SettingsTab>(initialTarget.tab)
  const [generalSubTab, setGeneralSubTab] = useState<GeneralSubTab>(
    initialTarget.tab === 'general' && initialTarget.sub && GENERAL_SUB_TABS.has(initialTarget.sub as GeneralSubTab)
      ? initialTarget.sub as GeneralSubTab
      : 'identite'
  )
  const [servicesSubTab, setServicesSubTab] = useState<ServicesSubTab>(
    initialTarget.tab === 'services' && initialTarget.sub && SERVICES_SUB_TABS.has(initialTarget.sub as ServicesSubTab)
      ? initialTarget.sub as ServicesSubTab
      : 'commissions'
  )
  const [permissionsSubTab, setPermissionsSubTab] = useState<PermissionsSubTab>(
    initialTarget.tab === 'permissions' && initialTarget.sub && PERMISSIONS_SUB_TABS.has(initialTarget.sub as PermissionsSubTab)
      ? initialTarget.sub as PermissionsSubTab
      : 'users'
  )
  const [budgetSubTab, setBudgetSubTab] = useState<BudgetSubTab>('structure')
  const [printTab, setPrintTab] = useState<'recus' | 'sorties' | 'requisitions' | 'transport' | 'general'>('recus')
  const [showEditForm, setShowEditForm] = useState(false)
  const editFormRef = useRef<HTMLDivElement>(null)
  // Compteur incremente a chaque clic sur « Modifier ». Se fier a showEditForm
  // ou a l'id edite ne suffit pas : enchainer deux utilisateurs sans fermer le
  // formulaire ne changerait ni l'un ni l'autre, et l'effet ne rejouerait pas.
  const [editFormOpenTick, setEditFormOpenTick] = useState(0)
  const [editPasswordTouched, setEditPasswordTouched] = useState(false)
  const [confirmResetPassword, setConfirmResetPassword] = useState<{ show: boolean; user: User | null }>({ show: false, user: null })
  const [openUserActionsFor, setOpenUserActionsFor] = useState<string | null>(null)

  const [userForm, setUserForm] = useState({
    email: '',
    nom: '',
    prenom: '',
    telephone: '',
    sexe: '' as '' | 'M' | 'F',
    role: 'reception',
    service_ids: [] as number[],
  })

  const [editUserForm, setEditUserForm] = useState({
    id: '',
    email: '',
    password: '',
    nom: '',
    prenom: '',
    telephone: '',
    sexe: '' as '' | 'M' | 'F',
    role: 'reception',
    service_ids: [] as number[],
    module_accueil: '',
  })

  const [roles, setRoles] = useState<RoleInfo[]>([])
  const [permissions, setPermissions] = useState<PermissionInfo[]>([])
  const [budgetLogs, setBudgetLogs] = useState<any[]>([])
  const [logsLoading, setLogsLoading] = useState(false)
  const [uploadingAsset, setUploadingAsset] = useState<'logo' | 'stamp' | null>(null)
  const [budgetExercises, setBudgetExercises] = useState<{ annee: number; statut?: string | null }[]>([])
  // Billing moved to Organisation Settings.

  const systemRoles = Array.from(
    new Set(
      ['admin', 'tresorerie', 'comptable', 'agent', 'reception', ...roles.map((r) => r.code), ...users.map((u) => u.role)]
        .filter(Boolean)
    )
  )

  const totalUserPages = Math.max(1, Math.ceil(usersTotal / usersPerPage))
  const safeUserPage = Math.min(userPage, totalUserPages)
  const userStartIndex = usersTotal === 0 ? 0 : (safeUserPage - 1) * usersPerPage

  const handleUploadAsset = async (kind: 'logo' | 'stamp', file: File) => {
    if (!printSettings) return
    try {
      setUploadingAsset(kind)
      const res = await adminUploadAsset(kind, file)
      const next = {
        ...printSettings,
        logo_url: kind === 'logo' ? res.url : printSettings.logo_url,
        stamp_url: kind === 'stamp' ? res.url : printSettings.stamp_url,
      }
      setPrintSettings(next)
      await saveSettingsSection('Identité', {
        logo_url: next.logo_url,
        stamp_url: next.stamp_url,
      })
    } catch (error: any) {
      console.error('Erreur upload:', error)
      showError('Upload impossible', error.message || 'Impossible de charger le fichier.')
    } finally {
      setUploadingAsset(null)
    }
  }

  // Enregistre UN rôle à la fois : ses permissions, puis son libellé s'il a
  // changé. `RolePermissionsEditor` attend une promesse qui REJETTE en cas
  // d'échec : il affiche lui-même son bandeau et conserve les modifications
  // en cours. On ne rattrape donc rien ici.
  const handleSaveRolePermissions = async (roleId: number, permissionCodes: string[], label: string) => {
    const role = roles.find((r) => r.id === roleId)
    // Le rôle admin passe aussi : le serveur n'y règle que les permissions à
    // attribution explicite et laisse le reste de ses droits intact.
    if (!role) return
    await adminUpdateRolePermissions({ roles: [{ role_id: roleId, permission_codes: permissionCodes }] })
    const trimmedLabel = label.trim()
    if (trimmedLabel && trimmedLabel !== (role.label || '')) {
      await adminUpdateRole(roleId, { label: trimmedLabel })
    }
    setRoles(await adminGetRoles())
  }

  const slugifyRole = (value: string) =>
    value
      .toLowerCase()
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .replace(/[^a-z0-9]+/g, '_')
      .replace(/^_+|_+$/g, '')

  const resolveRoleCode = (roleValue: string | undefined | null, roleId?: number | null) => {
    if (roleId != null) {
      const byId = roles.find((role) => role.id === roleId)
      if (byId) return byId.code
    }
    const normalized = slugifyRole(roleValue || '')
    const byCode = roles.find((role) => slugifyRole(role.code) === normalized)
    if (byCode) return byCode.code
    const byLabel = roles.find((role) => slugifyRole(role.label || '') === normalized)
    if (byLabel) return byLabel.code
    return roles[0]?.code || 'reception'
  }

  const isMaskedPasswordPlaceholder = (value: string) => /^[•●▪*]+$/.test(value.trim())

  const getEditPasswordToSubmit = () => {
    if (!editPasswordTouched) return ''
    if (!editUserForm.password) return ''
    if (isMaskedPasswordPlaceholder(editUserForm.password)) return ''
    return editUserForm.password
  }

  const getApiErrorMessage = (error: any, fallback: string) => {
    const detail = error?.payload?.detail
    if (typeof detail === 'string' && detail.trim()) return detail
    if (Array.isArray(detail) && detail.length > 0) {
      return detail
        .map((item) => {
          if (typeof item === 'string') return item
          if (item && typeof item === 'object') return item.msg || item.message || JSON.stringify(item)
          return String(item)
        })
        .join(' | ')
    }
    return error?.message || fallback
  }

  const toggleServiceId = (current: number[], serviceId: number) =>
    current.includes(serviceId) ? current.filter((id) => id !== serviceId) : [...current, serviceId]

  const handleAddRole = async () => {
    const promptRes = await confirmWithInput({
      title: 'Nouveau rôle',
      description: 'Saisissez le nom du nouveau rôle.',
      confirmText: 'Créer',
      cancelText: 'Annuler',
      inputLabel: 'Nom du rôle',
      inputPlaceholder: 'Ex: Comptable',
      inputRequired: true,
      inputMultiline: false,
    })
    if (!promptRes.confirmed) return
    const trimmedLabel = promptRes.value.trim()
    if (!trimmedLabel) {
      showWarning('Nom requis', 'Veuillez saisir un nom de rôle.')
      return
    }
    const code = slugifyRole(trimmedLabel)
    if (!code) {
      showWarning('Nom invalide', 'Utilisez des lettres ou chiffres (ex: Comptable).')
      return
    }
    try {
      await adminCreateRole({ code, label: trimmedLabel })
      const [rolesRes, permissionsRes] = await Promise.all([adminGetRoles(), adminGetPermissions()])
      setRoles(rolesRes)
      setPermissions(permissionsRes)
      showSuccess('Rôle ajouté', `Le rôle "${trimmedLabel}" a été créé.`)
    } catch (error: any) {
      const detail = error?.payload?.detail || error?.message
      showError('Erreur', detail || 'Impossible de créer le rôle.')
    }
  }

  const handleDeleteRole = async (roleId: number) => {
    const role = roles.find((r) => r.id === roleId)
    if (!role) return
    const ok = await confirm({
      title: 'Supprimer le rôle',
      description: 'Supprimer ce rôle ? Cette action est irréversible.',
      confirmText: 'Supprimer',
      cancelText: 'Annuler',
      variant: 'danger',
    })
    if (!ok) return
    try {
      await adminDeleteRole(roleId)
      const [rolesRes, permissionsRes] = await Promise.all([adminGetRoles(), adminGetPermissions()])
      setRoles(rolesRes)
      setPermissions(permissionsRes)
      showSuccess('Rôle supprimé', `Le rôle "${role.label || role.code}" a été supprimé.`)
    } catch (error: any) {
      showError('Erreur', error.message || 'Impossible de supprimer le rôle.')
    }
  }

  const roleLabelMap = roles.reduce<Record<string, string>>((acc, role) => {
    acc[role.code] = role.label || role.code
    return acc
  }, {})
  const serviceMap = services.reduce<Record<number, string>>((acc, service) => {
    acc[service.id] = `${service.code} - ${service.libelle}`
    return acc
  }, {})



  useEffect(() => {
    if (authLoading) return
    loadData()
  }, [authLoading])


  useEffect(() => {
    if (activeTab !== 'services') return
    const loadServiceUsers = async () => {
      try {
        const allUsers = await adminListUsersAll()
        setServiceUsers(allUsers)
      } catch (error) {
        console.error('Erreur chargement utilisateurs services:', error)
        setServiceUsers(users)
      }
    }
    loadServiceUsers()
  }, [activeTab, users])

  useEffect(() => {
    if (roles.length === 0) return
    if (!roles.find((r) => r.code === userForm.role)) {
      setUserForm((prev) => ({ ...prev, role: roles[0].code }))
    }
  }, [roles])

  useEffect(() => {
    const { tab, sub } = readSettingsTarget(location.search)
    setActiveTab(tab)
    if (tab === 'general' && sub && GENERAL_SUB_TABS.has(sub as GeneralSubTab)) setGeneralSubTab(sub as GeneralSubTab)
    if (tab === 'services' && sub && SERVICES_SUB_TABS.has(sub as ServicesSubTab)) setServicesSubTab(sub as ServicesSubTab)
    if (tab === 'permissions' && sub && PERMISSIONS_SUB_TABS.has(sub as PermissionsSubTab)) setPermissionsSubTab(sub as PermissionsSubTab)
    if (tab === 'permissions' && sub === 'roles') setPermissionsSubTab('users')
    if (tab === 'budget' && sub && BUDGET_SUB_TABS.has(sub as BudgetSubTab)) setBudgetSubTab(sub as BudgetSubTab)
  }, [location.search])

  useEffect(() => {
    const hasRequestedSubTab = new URLSearchParams(location.search).has('sub')
    if (hasRequestedSubTab) return
    if (activeTab === 'general') setGeneralSubTab('identite')
    if (activeTab === 'services') setServicesSubTab('commissions')
    if (activeTab === 'permissions') setPermissionsSubTab(isSuperAdmin ? 'permissions' : 'users')
    if (activeTab === 'budget') setBudgetSubTab('structure')
  }, [activeTab, isSuperAdmin, location.search])

  useEffect(() => {
    if (authLoading) return
    if (!isSuperAdmin && permissionsSubTab === 'permissions') {
      setPermissionsSubTab('users')
    }
  }, [authLoading, isSuperAdmin, permissionsSubTab])


  useEffect(() => {
    if (activeTab !== 'general') return
    const loadLogs = async () => {
      try {
        setLogsLoading(true)
        const params: any = {}
        if (printSettings?.fiscal_year) params.annee = printSettings.fiscal_year
        const res = await apiRequest<any>('GET', '/budget/audit-logs', { params })
        setBudgetLogs(Array.isArray(res) ? res : [])
      } catch (error) {
        console.error('Erreur chargement logs budget:', error)
        setBudgetLogs([])
      } finally {
        setLogsLoading(false)
      }
    }
    loadLogs()
  }, [activeTab, printSettings?.fiscal_year])

  const loadUsers = async (options?: { page?: number; pageSize?: number; search?: string }) => {
    const nextPage = options?.page ?? userPage
    const nextPageSize = options?.pageSize ?? usersPerPage
    const nextSearch = (options?.search ?? userSearch).trim()

    try {
      setUsersLoading(true)
      const params: any = {
        page: nextPage,
        page_size: nextPageSize,
      }
      if (nextSearch) params.search = nextSearch
      const res = await adminListUsers(params)
      setUsers(res.items)
      setUsersTotal(res.total)
      setUserPage(res.page)
      setUsersPerPage(res.page_size)

      const totalPages = Math.max(1, Math.ceil(res.total / res.page_size))
      if (res.total > 0 && res.items.length === 0 && nextPage > totalPages) {
        await loadUsers({ page: totalPages, pageSize: nextPageSize, search: nextSearch })
      }
    } catch (error: any) {
      console.error('Erreur chargement utilisateurs:', error)
      setUsers([])
      setUsersTotal(0)
    } finally {
      setUsersLoading(false)
    }
  }

  const loadData = async () => {
    try {
      setLoading(true)

      // Ces neuf appels ne dependent d'aucun resultat l'un de l'autre : les
      // enchainer en `await` successifs serialisait neuf allers-retours reseau
      // avant le premier affichage. On les lance ensemble.
      //
      // Les trois appels optionnels gardent leur repli individuel via
      // `.catch()` : un echec de l'un ne doit pas faire echouer les huit
      // autres, exactement comme leur `try/catch` d'origine.
      const [
        printSettingsRes,
        tenantSettingsRes,
        mappingsNonMappes,
        notificationSettingsRes,
        weeklyStatusRes,
        monthlyStatusRes,
        rolesRes,
        permissionsRes,
        approversData,
        exercisesRes,
        servicesRes,
      ] = await Promise.all([
        adminGetPrintSettings(),
        getOrganisationSettings(),
        getComptaMappings().then((m) => m.nb_non_mappes).catch(() => null as number | null),
        adminGetNotificationSettings().catch(
          () => ({ data: null }) as { data: NotificationSettings | null },
        ),
        adminGetWeeklyReportStatus().catch(() => null as WeeklyReportStatus | null),
        adminGetMonthlyReportStatus().catch(() => null as MonthlyReportStatus | null),
        adminGetRoles(),
        isSuperAdmin ? adminGetPermissions() : Promise.resolve([]),
        adminListRequisitionApprovers(),
        getBudgetExercises(),
        getServices(),
      ])

      setPrintSettings(printSettingsRes.data)
      setTenantSettings(tenantSettingsRes)
      if (tenantSettingsRes) {
        setCollationParPersonne(String(tenantSettingsRes.collation_plafond_par_personne_usd ?? ''))
        setCollationTotal(String(tenantSettingsRes.collation_plafond_total_usd ?? ''))
        setCollation24h(String(tenantSettingsRes.collation_plafond_24h_usd ?? ''))
        setFraisPosteCode(String(tenantSettingsRes.frais_bancaires_poste_code ?? ''))
        setFraisSeuil(String(tenantSettingsRes.frais_bancaires_seuil_alerte_usd ?? ''))
      }
      setAccountingUnmappedCount(mappingsNonMappes)
      setNotificationSettings(notificationSettingsRes.data)
      setWeeklyStatus(weeklyStatusRes)
      setMonthlyStatus(monthlyStatusRes)
      setRoles(rolesRes)
      setPermissions(permissionsRes)
      setApprovers(approversData)
      setBudgetExercises(exercisesRes.exercices || [])
      const nextServices = Array.isArray(servicesRes) ? servicesRes : []
      setServices(nextServices)
      setActiveServiceId((prev) => (prev == null && nextServices.length > 0 ? nextServices[0].id : prev))
      await loadUsers()
    } catch (error) {
      console.error('Error loading data:', error)
    } finally {
      setLoading(false)
    }
  }

  const loadWeeklyStatus = async () => {
    try {
      setWeeklyStatusLoading(true)
      const res = await adminGetWeeklyReportStatus()
      setWeeklyStatus(res)
    } catch (error: any) {
      setWeeklyStatus(null)
      showError('Rapport hebdo', error?.message || 'Impossible de charger le statut.')
    } finally {
      setWeeklyStatusLoading(false)
    }
  }

  const handleRunWeeklyReportNow = async () => {
    try {
      setWeeklyReportRunning(true)
      await adminRunWeeklyReport()
      showSuccess('Rapport hebdo', 'Rapport envoyé.')
    } catch (error: any) {
      showError('Rapport hebdo', error?.message || 'Impossible d’envoyer le rapport.')
    } finally {
      // Un échec est désormais inscrit dans le statut : le recharger dans les deux cas.
      await loadWeeklyStatus()
      setWeeklyReportRunning(false)
    }
  }

  const loadMonthlyStatus = async () => {
    try {
      setMonthlyStatusLoading(true)
      setMonthlyStatus(await adminGetMonthlyReportStatus())
    } catch (error: any) {
      setMonthlyStatus(null)
      showError('Rapport mensuel', error?.message || 'Impossible de charger le statut.')
    } finally {
      setMonthlyStatusLoading(false)
    }
  }

  const handleRunMonthlyReportNow = async () => {
    try {
      setMonthlyReportRunning(true)
      await adminRunMonthlyReport()
      showSuccess('Rapport mensuel', 'Rapport envoyé.')
    } catch (error: any) {
      showError('Rapport mensuel', error?.message || 'Impossible d’envoyer le rapport.')
    } finally {
      await loadMonthlyStatus()
      setMonthlyReportRunning(false)
    }
  }

  const handleCreateUser = async (e: FormEvent) => {
    e.preventDefault()

    try {
      await adminCreateUser({
        email: userForm.email,
        nom: userForm.nom,
        prenom: userForm.prenom,
        telephone: userForm.telephone.trim() || null,
        sexe: userForm.sexe as 'M' | 'F',
        role: userForm.role,
        service_ids: userForm.service_ids,
      })

      showSuccess(
        'Utilisateur créé avec succès',
        `${userForm.prenom} ${userForm.nom} a été ajouté au système. Mot de passe temporaire défini côté serveur (à changer à la première connexion).`
      )

      setShowUserForm(false)
      setUserForm({
        email: '',
        nom: '',
        prenom: '',
        telephone: '',
        sexe: '',
        role: 'reception',
        service_ids: [],
      })
      loadData()
    } catch (error: any) {
      console.error('Error creating user:', error)

      if (error?.status === 409) {
        showError(
          'Compte déjà existant',
          `L'adresse email "${userForm.email}" est déjà utilisée dans le système. Veuillez utiliser une autre adresse email.`
        )
        return
      }

      showError(
        'Erreur de création',
        error.message || 'Une erreur est survenue lors de la création de l\'utilisateur. Veuillez réessayer.'
      )
    }
  }

  const handleAddApprover = async (e: FormEvent) => {
    e.preventDefault()

    if (!selectedApproverId) {
      showWarning(
        'Utilisateur non sélectionné',
        'Veuillez sélectionner un utilisateur dans la liste.'
      )
      return
    }

    try {
      await adminCreateRequisitionApprover({
        user_id: selectedApproverId,
        active: true,
      })

      showSuccess(
        'Approbateur ajouté',
        'L\'utilisateur a été ajouté à la liste des approbateurs et pourra maintenant approuver les réquisitions.'
      )
      setShowApproverForm(false)
      setSelectedApproverId('')
      loadData()
    } catch (error: any) {
      console.error('Error adding approver:', error)
      if (error?.status === 409) {
        showWarning(
          'Déjà approbateur',
          'Cet utilisateur est déjà dans la liste des approbateurs.'
        )
        return
      }
      showError(
        'Erreur d\'ajout',
        error.message || 'Une erreur est survenue lors de l\'ajout de l\'approbateur.'
      )
    }
  }

  const toggleApprover = async (id: string, active: boolean) => {
    try {
      await adminUpdateRequisitionApprover(id, { active: !active })

      showSuccess(
        'Statut modifié',
        `L'approbateur a été ${!active ? 'activé' : 'désactivé'} avec succès.`
      )
      loadData()
    } catch (error: any) {
      console.error('Error toggling approver:', error)
      showError(
        'Erreur de mise à jour',
        error.message || 'Impossible de modifier le statut de l\'approbateur.'
      )
    }
  }

  const removeApprover = async (id: string) => {
    const confirmed = await confirm({
      title: 'Retirer cet approbateur ?',
      description: "Il ne pourra plus approuver de réquisitions.",
      confirmText: 'Retirer',
      variant: 'danger',
    })
    if (!confirmed) return

    try {
      await adminDeleteRequisitionApprover(id)

      showSuccess(
        'Approbateur retiré',
        'L\'utilisateur a été retiré de la liste des approbateurs.'
      )
      loadData()
    } catch (error: any) {
      console.error('Error removing approver:', error)
      showError(
        'Erreur de suppression',
        error.message || 'Impossible de retirer l\'approbateur.'
      )
    }
  }

  const availableUsersForApprover = useMemo(
    () => users.filter(u => !approvers.some(a => a.user_id === u.id)),
    [users, approvers]
  )

  const toggleUserStatus = async (userId: string, currentStatus: boolean) => {
    if (userId === user?.id) {
      showWarning(
        'Action non autorisée',
        'Vous ne pouvez pas désactiver votre propre compte.'
      )
      return
    }

    const targetUser = users.find(u => u.id === userId)
    const userName = targetUser ? `${targetUser.prenom} ${targetUser.nom}` : 'cet utilisateur'

    const confirmMessage = currentStatus
      ? `Êtes-vous sûr de vouloir désactiver le compte de ${userName} ?\n\nL'utilisateur ne pourra plus se connecter.`
      : `Êtes-vous sûr de vouloir réactiver le compte de ${userName} ?\n\nL'utilisateur pourra à nouveau se connecter et utiliser l'application.`

    const confirmed = await confirm({
      title: currentStatus ? 'Désactiver le compte ?' : 'Réactiver le compte ?',
      description: confirmMessage,
      confirmText: currentStatus ? 'Désactiver' : 'Réactiver',
      variant: currentStatus ? 'danger' : 'default',
    })
    if (!confirmed) return

    try {
      await adminToggleUserStatus(userId, currentStatus)

      showSuccess(
        currentStatus ? 'Compte désactivé' : 'Compte activé',
        currentStatus
          ? `Le compte de ${userName} a été désactivé. L'utilisateur ne peut plus se connecter.`
          : `Le compte de ${userName} a été réactivé. L'utilisateur peut maintenant se connecter.`
      )
      loadData()
    } catch (error: any) {
      console.error('Error toggling user status:', error)
      showError(
        'Erreur de modification',
        error.message || 'Impossible de modifier le statut de l\'utilisateur. Veuillez réessayer.'
      )
    }
  }

  const handleDeleteUser = async (userId: string) => {
    if (userId === user?.id) {
      showWarning(
        'Action non autorisée',
        'Vous ne pouvez pas supprimer votre propre compte.'
      )
      return
    }

    const targetUser = users.find(u => u.id === userId)
    const userName = targetUser ? `${targetUser.prenom} ${targetUser.nom}` : 'cet utilisateur'

    const confirmMessage = `Êtes-vous sûr de vouloir supprimer définitivement le compte de ${userName} ?\n\nCette action est irréversible.`

    const confirmed = await confirm({
      title: 'Supprimer définitivement ?',
      description: confirmMessage,
      confirmText: 'Supprimer',
      variant: 'danger',
    })
    if (!confirmed) return

    try {
      await adminDeleteUser(userId)

      showSuccess(
        'Utilisateur supprimé',
        `Le compte de ${userName} a été supprimé avec succès.`
      )
      loadData()
    } catch (error: any) {
      console.error('Error deleting user:', error)
      showError(
        'Erreur de suppression',
        error.message || 'Impossible de supprimer l\'utilisateur. Veuillez réessayer.'
      )
    }
  }

  // Le formulaire d'edition est un bloc inline rendu en haut du panneau, alors
  // que les boutons « Modifier » vivent dans la liste, bien plus bas. Sans ce
  // recentrage, le second clic ouvrait le formulaire hors du viewport et donnait
  // l'impression que le bouton ne repondait plus.
  useEffect(() => {
    if (!showEditForm || editFormOpenTick === 0) return
    editFormRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [showEditForm, editFormOpenTick])

  // Numéro sous l'e-mail ; à défaut, un raccourci vers la fiche pour l'ajouter
  // aux comptes créés avant que le champ existe.
  const renderUserPhone = (user: User) =>
    user.telephone ? (
      <a className={styles.userPhone} href={`tel:+${user.telephone}`}>
        {user.telephone_display || `+${user.telephone}`}
      </a>
    ) : (
      <button type="button" className={styles.userPhoneAdd} onClick={() => void handleEditUser(user)}>
        + Ajouter un numéro
      </button>
    )

  const handleEditUser = async (userToEdit: User) => {
    setEditUserForm({
      id: userToEdit.id,
      email: userToEdit.email,
      password: '',
      nom: userToEdit.nom,
      prenom: userToEdit.prenom,
      // Forme lisible (+243 810 …) : le serveur la renormalise à l'enregistrement.
      telephone: userToEdit.telephone_display || userToEdit.telephone || '',
      sexe: userToEdit.sexe || '',
      role: resolveRoleCode(userToEdit.role, userToEdit.role_id),
      service_ids: userToEdit.service_ids && userToEdit.service_ids.length > 0
        ? userToEdit.service_ids
        : userToEdit.service_id
          ? [userToEdit.service_id]
          : [],
      module_accueil: userToEdit.module_accueil || '',
    })
    setEditPasswordTouched(false)

    setShowEditForm(true)
    setEditFormOpenTick((tick) => tick + 1)
  }

  const handleResetPassword = async (userId: string) => {
    const targetUser = users.find(u => u.id === userId)
    if (!targetUser) return

    if (userId === user?.id) {
      showWarning(
        'Action non autorisée',
        'Vous ne pouvez pas réinitialiser votre propre mot de passe. Utilisez la fonction "Changer mon mot de passe".'
      )
      return
    }

    setConfirmResetPassword({ show: true, user: targetUser })
  }

  const executeResetPassword = async () => {
    const targetUser = confirmResetPassword.user
    if (!targetUser) return

    setConfirmResetPassword({ show: false, user: null })

    try {
      await adminResetUserPassword(targetUser.id)

      showSuccess(
        'Mot de passe réinitialisé',
        `Un code OTP a été envoyé à ${targetUser.email}. Le compte est réinitialisé et l'utilisateur devra définir un nouveau mot de passe.`
      )
      loadData()
    } catch (error: any) {
      console.error('Reset password error:', error)
      showError(
        'Erreur de réinitialisation',
        error.message || 'Impossible de réinitialiser le mot de passe. Veuillez réessayer.'
      )
    }
  }

  const handleUpdateUser = async (e: FormEvent) => {
    e.preventDefault()

    const normalizedCurrentRole = resolveRoleCode(user?.role, user?.role_id)
    const normalizedEditedRole = resolveRoleCode(editUserForm.role)
    const passwordToSubmit = getEditPasswordToSubmit()

    if (editUserForm.id === user?.id && normalizedEditedRole !== normalizedCurrentRole) {
      showWarning(
        'Action non autorisée',
        'Vous ne pouvez pas modifier votre propre rôle.'
      )
      return
    }

    if (passwordToSubmit && passwordToSubmit.length < 8) {
      showWarning(
        'Mot de passe trop court',
        'Le nouveau mot de passe doit contenir au moins 8 caractères.'
      )
      return
    }

    try {
      await adminUpdateUser(editUserForm.id, {
        email: editUserForm.email,
        nom: editUserForm.nom,
        prenom: editUserForm.prenom,
        // Chaîne vide : numéro retiré.
        telephone: editUserForm.telephone.trim(),
        // Pas de choix « vide » une fois renseigné : on n'envoie que si choisi.
        ...(editUserForm.sexe ? { sexe: editUserForm.sexe } : {}),
        role: normalizedEditedRole,
        service_ids: editUserForm.service_ids,
        // Chaîne vide : on suit l'ordre de l'organisation.
        module_accueil: editUserForm.module_accueil,
      })

      if (passwordToSubmit) {
        await adminSetUserPassword(editUserForm.id, passwordToSubmit, false)
      }

      showSuccess(
        'Utilisateur modifié',
        `Les informations de ${editUserForm.prenom} ${editUserForm.nom} ont été mises à jour avec succès.`
      )
      setShowEditForm(false)
      setEditUserForm({
        id: '',
        email: '',
        password: '',
        nom: '',
        prenom: '',
        telephone: '',
        sexe: '',
        role: 'reception',
        service_ids: [],
        module_accueil: '',
      })
      setEditPasswordTouched(false)
      loadData()
    } catch (error: any) {
      console.error('Error updating user:', error)
      showError(
        'Erreur de modification',
        getApiErrorMessage(error, 'Une erreur est survenue lors de la modification de l\'utilisateur. Veuillez réessayer.')
      )
    }
  }

  const handleSavePrintSettings = async (e: FormEvent) => {
    e.preventDefault()
    if (!printSettings) return

    setSavingPrintSettings(true)
    try {
      const { id, ...payload } = printSettings
      await adminSavePrintSettings(payload)

      showSuccess(
        'Paramètres sauvegardés',
        'Les paramètres d\'impression ont été enregistrés et seront appliqués lors de la prochaine impression.'
      )
      loadData()
    } catch (error: any) {
      console.error('Error saving print settings:', error)
      showError(
        'Erreur de sauvegarde',
        error.message || 'Impossible de sauvegarder les paramètres d\'impression. Veuillez réessayer.'
      )
    } finally {
      setSavingPrintSettings(false)
    }
  }

  const saveSettingsSection = async (section: string, payload: Partial<PrintSettings>) => {
    if (!printSettings) return
    setSavingPrintSettings(true)
    try {
      await adminSavePrintSettings(payload)
      showSuccess('Paramètres sauvegardés', `La section "${section}" a été mise à jour.`)
      loadData()
    } catch (error: any) {
      console.error('Error saving settings section:', error)
      showError('Erreur de sauvegarde', error.message || 'Impossible de sauvegarder la configuration.')
    } finally {
      setSavingPrintSettings(false)
    }
  }

  const saveAccountingIntegrationMode = async () => {
    if (!tenantSettings) return
    const nextMode = tenantSettings.accounting_integration_mode
    if (nextMode === 'automatic' && (accountingUnmappedCount || 0) > 0) {
      const ok = await confirm({
        title: 'Activer l’intégration automatique',
        description: `${accountingUnmappedCount} poste(s) ou élément(s) ne disposent pas encore de mapping comptable. L’activation du mode automatique pourrait bloquer certaines opérations.`,
        confirmText: 'Activer quand même',
        cancelText: 'Annuler',
        variant: 'danger',
      })
      if (!ok) return
    }
    setSavingTenantSettings(true)
    try {
      const updated = await updateOrganisationSettings({
        accounting_integration_mode: nextMode,
        accounting_integration_change_motif: accountingMotif.trim() || null,
      })
      setTenantSettings(updated)
      setAccountingMotif('')
      showSuccess('Mode comptable mis à jour', 'Les nouvelles opérations utiliseront ce mode.')
    } catch (error: any) {
      showError('Erreur de sauvegarde', error?.message || 'Impossible de mettre à jour le mode comptable.')
    } finally {
      setSavingTenantSettings(false)
    }
  }

  /** Les deux bornes d'une collation. Le prix par tête dit que c'en est bien
   *  une, le total dit qu'elle reste une sortie directe. Le serveur refuse un
   *  par-tête supérieur au total : la règle serait alors impossible à
   *  satisfaire, et le refus incompréhensible à la caisse. */
  const handleSaveCollation = async (e: React.FormEvent) => {
    e.preventDefault()
    const parPersonne = Number(collationParPersonne)
    const total = Number(collationTotal)
    const jour = Number(collation24h)
    if (!(parPersonne > 0) || !(total > 0) || !(jour > 0)) {
      showError('Plafond invalide', 'Les trois plafonds doivent être supérieurs à 0.')
      return
    }
    setSavingCollation(true)
    try {
      const updated = await updateOrganisationSettings({
        collation_plafond_par_personne_usd: parPersonne,
        collation_plafond_total_usd: total,
        collation_plafond_24h_usd: jour,
      })
      setTenantSettings(updated)
      showSuccess('Plafonds enregistrés', 'Ils s’appliqueront aux prochaines sorties directes.')
    } catch (error: any) {
      showError('Erreur de sauvegarde', error?.message || 'Impossible d’enregistrer les plafonds.')
    } finally {
      setSavingCollation(false)
    }
  }

  const handleSaveFrais = async (e: React.FormEvent) => {
    e.preventDefault()
    const seuil = Number(fraisSeuil)
    if (!(seuil > 0)) {
      showError('Seuil invalide', 'Le seuil d’alerte doit être supérieur à 0.')
      return
    }
    setSavingFrais(true)
    try {
      const updated = await updateOrganisationSettings({
        // Chaîne vide : plus de poste proposé d'office.
        frais_bancaires_poste_code: fraisPosteCode.trim(),
        frais_bancaires_seuil_alerte_usd: seuil,
      })
      setTenantSettings(updated)
      showSuccess('Réglages enregistrés', 'Ils s’appliqueront aux prochains constats de frais bancaires.')
    } catch (error: any) {
      showError('Erreur de sauvegarde', error?.message || 'Impossible d’enregistrer ces réglages.')
    } finally {
      setSavingFrais(false)
    }
  }

  const countCcEmails = (value: string) => {
    return value
      .split(/[,\n;]+/)
      .map((email) => email.trim())
      .filter((email) => email.length > 0).length
  }

  const normalizeEmailList = (value: string) => {
    const seen = new Set<string>()
    return value
      .split(/[,\n;]+/)
      .map((email) => email.trim())
      .filter((email) => email.length > 0)
      .filter((email) => {
        const key = email.toLowerCase()
        if (seen.has(key)) return false
        seen.add(key)
        return true
      })
      .join(', ')
  }

  const normalizeEmail = (value: string) => value.trim()
  const normalizePhoneList = (value: string) => {
    const seen = new Set<string>()
    return value
      .split(/[,\n;]+/)
      .map((phone) => phone.trim().replace(/\s+/g, ''))
      .map((phone) => (phone.startsWith('+') ? `+${phone.replace(/\D/g, '')}` : phone.replace(/\D/g, '')))
      .filter((phone) => phone.length > 0)
      .filter((phone) => {
        if (seen.has(phone)) return false
        seen.add(phone)
        return true
      })
      .join(', ')
  }

  const handleSaveNotificationSettings = async (e: FormEvent) => {
    e.preventDefault()
    if (!notificationSettings) return

    setSavingNotificationSettings(true)
    try {
      const { id, updated_by, updated_at, ...payload } = notificationSettings
      const normalizedPayload = {
        ...payload,
        email_expediteur: normalizeEmail(payload.email_expediteur || ''),
        email_president: normalizeEmail(payload.email_president || ''),
        email_tresorier: normalizeEmail(payload.email_tresorier || ''),
        email_validation_1: normalizeEmail(payload.email_validation_1 || ''),
        email_validation_final: normalizeEmail(payload.email_validation_final || ''),
        emails_bureau_cc: normalizeEmailList(payload.emails_bureau_cc || ''),
        emails_bureau_sortie_cc: normalizeEmailList(payload.emails_bureau_sortie_cc || ''),
        emails_paiement_cc: normalizeEmailList(payload.emails_paiement_cc || ''),
        sortie_copie_emails: normalizeEmailList(payload.sortie_copie_emails || ''),
        sortie_copie_whatsapp: normalizePhoneList(payload.sortie_copie_whatsapp || ''),
        justificatif_autorites_emails: normalizeEmailList(payload.justificatif_autorites_emails || ''),
        justificatif_autorites_whatsapp: normalizePhoneList(payload.justificatif_autorites_whatsapp || ''),
        examen_destinataire_emails: normalizeEmailList(payload.examen_destinataire_emails || ''),
        examen_destinataire_whatsapp: normalizePhoneList(payload.examen_destinataire_whatsapp || ''),
        examen_relance_copie_emails: normalizeEmailList(payload.examen_relance_copie_emails || ''),
        examen_relance_copie_whatsapp: normalizePhoneList(payload.examen_relance_copie_whatsapp || ''),
        justificatif_postes_codes: payload.justificatif_postes_codes || [],
        whatsapp_api_url: (payload.whatsapp_api_url || '').trim(),
        whatsapp_api_key: (payload.whatsapp_api_key || '').trim(),
        whatsapp_agents: normalizePhoneList(payload.whatsapp_agents || ''),
      }
      await adminSaveNotificationSettings(normalizedPayload)
      showSuccess('Paramètres sauvegardés', 'La configuration email a été mise à jour.')
      loadData()
    } catch (error: any) {
      console.error('Error saving notification settings:', error)
      showError('Erreur de sauvegarde', error.message || 'Impossible de sauvegarder la configuration email.')
    } finally {
      setSavingNotificationSettings(false)
    }
  }

  const handleTestNotificationSettings = async () => {
    if (!notificationSettings) return
    setTestingNotificationSettings(true)
    try {
      const { id, updated_by, updated_at, ...payload } = notificationSettings
      const res = await adminTestEmailConnection(payload)
      showSuccess('Connexion réussie', res.message || 'Vérifiez votre boîte mail.')
    } catch (error: any) {
      console.error('Error testing notification settings:', error)
      const rawMessage = String(error?.message || error?.detail || '')
      if (rawMessage.includes('5.7.8') || rawMessage.toLowerCase().includes('username and password not accepted')) {
        showError(
          'Identifiants SMTP refusés',
          "Google refuse les identifiants (erreur 535 « Username and Password not accepted »). " +
            "C'est le cas attendu quand la validation en 2 étapes est requise. " +
            "Activez la validation en 2 étapes, générez un mot de passe d'application (16 caractères), " +
            "collez-le dans « Mot de passe SMTP (Gmail) », puis relancez le test."
        )
      } else {
        showError('Test échoué', rawMessage || 'Impossible de tester la connexion SMTP.')
      }
    } finally {
      setTestingNotificationSettings(false)
    }
  }

  const currentSub =
    activeTab === 'general' ? generalSubTab
      : activeTab === 'services' ? servicesSubTab
        : activeTab === 'permissions' ? permissionsSubTab
          : budgetSubTab
  const currentSectionLabel = SECTION_LABELS[`${activeTab}/${currentSub}`] || 'Général'
  const serviceWorkspaceItems: Array<{
    key: ServicesSubTab
    label: string
    description: string
    icon: ReactNode
  }> = [
    {
      key: 'commissions',
      label: 'Responsables',
      description: 'Responsables attachés aux unités',
      icon: <ShieldCheck size={16} />,
    },
    {
      key: 'membres',
      label: 'Membres',
      description: 'Bureau, experts et signataires',
      icon: <Users size={16} />,
    },
    {
      key: 'admin',
      label: 'Unités',
      description: 'Création, libellés et statut',
      icon: <Building2 size={16} />,
    },
    {
      key: 'budget',
      label: 'Postes budgétaires',
      description: 'Rubriques autorisées par unité',
      icon: <ListChecks size={16} />,
    },
  ]

  const switchServicesSubTab = (next: ServicesSubTab) => {
    setServicesSubTab(next)
    navigate(`/settings?tab=services&sub=${next}`)
  }

  const switchGeneralSubTab = (next: GeneralSubTab) => {
    setActiveTab('general')
    setGeneralSubTab(next)
    navigate(`/settings?tab=general&sub=${next}`)
  }

  const switchPermissionsSubTab = (next: PermissionsSubTab) => {
    setActiveTab('permissions')
    setPermissionsSubTab(next)
    navigate(`/settings?tab=permissions&sub=${next}`)
  }

  const openBudgetStructure = () => {
    setActiveTab('budget')
    setBudgetSubTab('structure')
    navigate('/settings?tab=budget&sub=structure')
  }

  type DomainNavItem = {
    label: string
    description: string
    icon: ReactNode
    active: boolean
    onClick: () => void
  }

  const renderDomainNav = (
    eyebrow: string,
    title: string,
    description: string,
    items: DomainNavItem[],
    meta?: ReactNode,
  ) => (
    <>
      <div className={styles.serviceWorkspaceHeader}>
        <div>
          <div className={styles.serviceWorkspaceEyebrow}>{eyebrow}</div>
          <h1>{title}</h1>
          <p>{description}</p>
        </div>
        {meta && <div className={styles.serviceWorkspaceMeta}>{meta}</div>}
      </div>
      <nav className={styles.serviceWorkspaceNav} aria-label={`Navigation ${title}`}>
        {items.map((item) => (
          <button
            key={item.label}
            type="button"
            className={`${styles.serviceWorkspaceTab} ${item.active ? styles.serviceWorkspaceTabActive : ''}`}
            onClick={item.onClick}
          >
            <span className={styles.serviceWorkspaceTabIcon}>{item.icon}</span>
            <span>
              <strong>{item.label}</strong>
              <small>{item.description}</small>
            </span>
          </button>
        ))}
      </nav>
    </>
  )

  const permissionsDomainNav = renderDomainNav(
    'Administration',
    'Utilisateurs & accès',
    'Gérez les comptes applicatifs et les permissions par rôle.',
    [
      {
        label: 'Comptes utilisateurs',
        description: 'Création, statut, rôle et unités',
        icon: <Users size={16} />,
        active: permissionsSubTab === 'users',
        onClick: () => switchPermissionsSubTab('users'),
      },
      ...(isSuperAdmin
        ? [{
            label: 'Rôles et permissions',
            description: 'Matrice des droits par rôle',
            icon: <ShieldCheck size={16} />,
            active: permissionsSubTab === 'permissions',
            onClick: () => switchPermissionsSubTab('permissions'),
          }]
        : []),
    ],
    <>
      <ShieldCheck size={16} />
      <span>{roles.length} rôle{roles.length > 1 ? 's' : ''}</span>
    </>,
  )

  const organizationDomainNav = renderDomainNav(
    'Paramètres',
    'Organisation & documents',
    'Centralisez l’identité, les informations organisationnelles et les modèles imprimés.',
    [
      {
        label: 'Identité visuelle',
        description: 'Logo, cachet et nom officiel',
        icon: <Building2 size={16} />,
        active: activeTab === 'general' && generalSubTab === 'identite',
        onClick: () => switchGeneralSubTab('identite'),
      },
      {
        label: 'Organisation',
        description: 'Profil, thème et abonnement',
        icon: <SettingsIcon size={16} />,
        active: false,
        onClick: () => navigate('/organisation-settings'),
      },
      {
        label: 'Modèles de documents',
        description: 'Reçus, sorties et réquisitions',
        icon: <FileText size={16} />,
        active: activeTab === 'general' && generalSubTab === 'impression',
        onClick: () => switchGeneralSubTab('impression'),
      },
    ],
  )

  const financeDomainNav = renderDomainNav(
    'Paramètres',
    'Finances & budget',
    'Regroupez les paramètres qui structurent le budget et le comportement financier.',
    [
      {
        label: 'Budget',
        description: 'Structure principale',
        icon: <ListChecks size={16} />,
        active: activeTab === 'budget',
        onClick: openBudgetStructure,
      },
      {
        label: 'Taux & devises',
        description: 'Devise pivot et conversions',
        icon: <CircleDollarSign size={16} />,
        active: activeTab === 'general' && generalSubTab === 'devise',
        onClick: () => switchGeneralSubTab('devise'),
      },
      {
        label: 'Workflow budgétaire',
        description: 'Seuils et dépassements',
        icon: <ShieldCheck size={16} />,
        active: activeTab === 'general' && generalSubTab === 'workflow',
        onClick: () => switchGeneralSubTab('workflow'),
      },
      {
        label: 'Approbateurs',
        description: 'Validateurs de réquisitions',
        icon: <ShieldCheck size={16} />,
        active: activeTab === 'general' && generalSubTab === 'approbateurs',
        onClick: () => switchGeneralSubTab('approbateurs'),
      },
      {
        label: 'Postes par unité',
        description: 'Rubriques autorisées',
        icon: <ListChecks size={16} />,
        active: activeTab === 'services' && servicesSubTab === 'budget',
        onClick: () => switchServicesSubTab('budget'),
      },
    ],
  )

  const treasuryDomainNav = renderDomainNav(
    'Paramètres',
    'Trésorerie',
    'Paramètres opérationnels de caisse, banques et libellés financiers.',
    [
      {
        label: 'Banques',
        description: 'Banques et comptes bancaires',
        icon: <Landmark size={16} />,
        active: activeTab === 'general' && generalSubTab === 'banques',
        onClick: () => switchGeneralSubTab('banques'),
      },
      {
        label: 'Caisse',
        description: 'Caisses et billets',
        icon: <Wallet size={16} />,
        active: false,
        onClick: () => navigate('/denominations'),
      },
      {
        label: 'Encaissements',
        description: 'Libellés suggérés',
        icon: <CircleDollarSign size={16} />,
        active: activeTab === 'general' && generalSubTab === 'encaissements',
        onClick: () => switchGeneralSubTab('encaissements'),
      },
    ],
  )

  const notificationsDomainNav = renderDomainNav(
    'Paramètres',
    'Notifications',
    'Un onglet par canal d’envoi, et les alertes automatiques à part.',
    [
      {
        label: 'Email',
        description: 'SMTP et destinataires',
        icon: <Mail size={16} />,
        active: activeTab === 'general' && generalSubTab === 'notifications',
        onClick: () => switchGeneralSubTab('notifications'),
      },
      {
        label: 'WhatsApp',
        description: 'Canal instantané du Bureau',
        icon: <MessageCircle size={16} />,
        active: activeTab === 'general' && generalSubTab === 'whatsapp',
        onClick: () => switchGeneralSubTab('whatsapp'),
      },
      {
        label: 'Alertes et rapports',
        description: 'Plafond, écarts, rapports',
        icon: <Send size={16} />,
        active: activeTab === 'general' && generalSubTab === 'alertes',
        onClick: () => switchGeneralSubTab('alertes'),
      },
    ],
  )

  const referentialDomainNav = renderDomainNav(
    'Paramètres',
    'Référentiels',
    'Référentiels transverses utilisés par les opérations.',
    [
      {
        label: 'Projets et activités',
        description: 'Affectation analytique',
        icon: <FolderOpen size={16} />,
        active: activeTab === 'general' && generalSubTab === 'projets',
        onClick: () => switchGeneralSubTab('projets'),
      },
      {
        label: 'Historique budgétaire',
        description: 'Modifications récentes',
        icon: <ListChecks size={16} />,
        active: activeTab === 'general' && generalSubTab === 'logs',
        onClick: () => switchGeneralSubTab('logs'),
      },
    ],
  )

  const accountingDomainNav = renderDomainNav(
    'Paramètres',
    'Comptabilité',
    'Réglages de l’intégration comptable de cette organisation.',
    [
      {
        label: 'Intégration comptable',
        description: 'Mode manuel, désactivé ou automatique',
        icon: <BookOpenCheck size={16} />,
        active: activeTab === 'general' && generalSubTab === 'comptabilite',
        onClick: () => switchGeneralSubTab('comptabilite'),
      },
    ],
  )

  const currentGeneralDomainNav =
    generalSubTab === 'identite' || generalSubTab === 'impression'
      ? organizationDomainNav
      : generalSubTab === 'devise' || generalSubTab === 'workflow' || generalSubTab === 'approbateurs'
        ? financeDomainNav
        : generalSubTab === 'banques' || generalSubTab === 'encaissements'
          ? treasuryDomainNav
          : generalSubTab === 'notifications' || generalSubTab === 'whatsapp' || generalSubTab === 'alertes'
            ? notificationsDomainNav
            : generalSubTab === 'projets' || generalSubTab === 'logs'
              ? referentialDomainNav
              : generalSubTab === 'comptabilite'
                ? accountingDomainNav
                : null

  const handleBack = () => {
    if (window.history.length > 1) {
      navigate(-1)
      return
    }
    navigate('/dashboard')
  }

  if (authLoading || loading) {
    return <div className={styles.loading}>Chargement...</div>
  }

  return (
    <div className={styles.container}>
      <div className={styles.settingsLayout}>
        <div className={styles.settingsTopLine}>
          <button type="button" className={styles.backButton} onClick={handleBack}>
            <ArrowLeft size={15} />
            <span>Retour</span>
          </button>
          <nav className={styles.settingsCrumb} aria-label="Position">
            <SettingsIcon size={14} aria-hidden="true" />
            <span>Paramètres</span>
            <ChevronRight size={13} aria-hidden="true" />
            <strong>{currentSectionLabel}</strong>
          </nav>
        </div>

        <div className={styles.settingsContent}>
          {activeTab === 'budget' && (
            <div>
              {financeDomainNav}
              {/* Pas de sous-navigation ici : une seule section, la barre ne ferait que
                  consommer de la hauteur au détriment du tableau des postes. */}
              {budgetSubTab === 'structure' && (
                <BudgetTab
                  services={services}
                  activeServiceId={activeServiceId}
                  setActiveServiceId={(id) => setActiveServiceId(id)}
                />
              )}
            </div>
          )}
          {activeTab === 'services' && (
            <div className={styles.servicesLayout}>
              <div className={styles.serviceWorkspaceHeader}>
                <div>
                  <div className={styles.serviceWorkspaceEyebrow}>Administration</div>
                  <h1>Gestion des unités organisationnelles</h1>
                  <p>Unifiez les responsables, membres, unités et accès budgétaires dans un seul espace.</p>
                </div>
                <div className={styles.serviceWorkspaceMeta}>
                  <Building2 size={16} />
                  <span>{services.length} unité{services.length > 1 ? 's' : ''}</span>
                </div>
              </div>
              <nav className={styles.serviceWorkspaceNav} aria-label="Navigation des unités organisationnelles">
                {serviceWorkspaceItems.map((item) => (
                  <button
                    key={item.key}
                    type="button"
                    className={`${styles.serviceWorkspaceTab} ${servicesSubTab === item.key ? styles.serviceWorkspaceTabActive : ''}`}
                    onClick={() => switchServicesSubTab(item.key)}
                  >
                    <span className={styles.serviceWorkspaceTabIcon}>{item.icon}</span>
                    <span>
                      <strong>{item.label}</strong>
                      <small>{item.description}</small>
                    </span>
                  </button>
                ))}
              </nav>
              {servicesSubTab === 'commissions' && (
                <ServicesTab
                  services={services}
                  users={serviceUsers.length ? serviceUsers : users}
                  onAssign={async (serviceId, userId) => {
                    try {
                      await assignServiceResponsable(serviceId, userId)
                      await loadData()
                      showSuccess('Responsable mis à jour', 'Le responsable de la commission a été mis à jour.')
                    } catch (error: any) {
                      console.error('Erreur assignation responsable:', error)
                      showError('Erreur', error?.message || 'Impossible d’assigner le responsable.')
                    }
                  }}
                  onOpenService={(serviceId) => {
                    setActiveServiceId(serviceId)
                    // On passe par l'URL : c'est elle qui pilote la section affichée
                    // et qui garde l'entrée active de la sidebar cohérente.
                    navigate('/settings?tab=services&sub=membres')
                  }}
                />
              )}
              {servicesSubTab === 'membres' && (
                <ServiceMembersManager
                  services={services}
                  users={serviceUsers.length ? serviceUsers : users}
                  activeServiceId={activeServiceId}
                />
              )}
              {servicesSubTab === 'admin' && <ServiceAdminPanel onUpdated={loadData} />}
              {servicesSubTab === 'budget' && (
                <BudgetTab
                  services={services}
                  activeServiceId={activeServiceId}
                  setActiveServiceId={(id) => setActiveServiceId(id)}
                />
              )}
            </div>
          )}
          {activeTab === 'permissions' && (
            <div className={`${styles.servicesLayout} ${styles.permissionsPage}`}>
              {permissionsDomainNav}
              <div className={styles.accordion}>
              <div className={styles.accordionItem}>
                {permissionsSubTab === 'users' && (
                  <div className={styles.section}>
        <div className={styles.usersPanel}>
        <div className={styles.usersHero}>
          <div className={styles.usersHeroContent}>
            <div className={styles.usersHeroIcon}>
              <Users size={18} />
            </div>
            <div>
              <h2>Utilisateurs</h2>
              <p>Gérer les comptes, rôles, services et statuts des utilisateurs.</p>
            </div>
          </div>
          <button onClick={() => setShowUserForm(true)} className={styles.usersPrimaryBtn}>
            <UserPlus size={16} />
            <span>Nouvel utilisateur</span>
          </button>
        </div>

        {showEditForm && (
          <div ref={editFormRef} className={styles.formCard}>
            <h3>Modifier l'utilisateur</h3>
            <form onSubmit={handleUpdateUser} className={styles.form}>
              <div className={`${styles.fieldRow} ${styles.fieldRowIdentity}`}>
                <div className={styles.field}>
                  <label>Prénom *</label>
                  <input
                    type="text"
                    value={editUserForm.prenom}
                    onChange={(e) => setEditUserForm({ ...editUserForm, prenom: e.target.value })}
                    required
                  />
                </div>
                <div className={styles.field}>
                  <label>Nom *</label>
                  <input
                    type="text"
                    value={editUserForm.nom}
                    onChange={(e) => setEditUserForm({ ...editUserForm, nom: e.target.value })}
                    required
                  />
                </div>
                <div className={styles.field}>
                  <label>Sexe</label>
                  <select
                    value={editUserForm.sexe}
                    onChange={(e) => setEditUserForm({ ...editUserForm, sexe: e.target.value as '' | 'M' | 'F' })}
                  >
                    <option value="" disabled={editUserForm.sexe !== ''}>— Choisir —</option>
                    <option value="M">Masculin</option>
                    <option value="F">Féminin</option>
                  </select>
                </div>
              </div>

              <div className={styles.fieldRow}>
                <div className={styles.field}>
                  <label>Email *</label>
                  <input
                    type="email"
                    value={editUserForm.email}
                    onChange={(e) => setEditUserForm({ ...editUserForm, email: e.target.value })}
                    required
                  />
                </div>
                <div className={styles.field}>
                  <label>N° de téléphone</label>
                  <input
                    type="tel"
                    inputMode="tel"
                    autoComplete="tel"
                    value={editUserForm.telephone}
                    onChange={(e) => setEditUserForm({ ...editUserForm, telephone: e.target.value })}
                    placeholder="0810 123 456 ou +243 810 123 456"
                  />
                </div>
              </div>

              <div className={styles.fieldRow}>
                <div className={styles.field}>
                  <label>Nouveau mot de passe</label>
                  <input
                    type="password"
                    value={editUserForm.password}
                    onChange={(e) => {
                      setEditPasswordTouched(true)
                      setEditUserForm({ ...editUserForm, password: e.target.value })
                    }}
                    minLength={8}
                    autoComplete="new-password"
                    placeholder="Laisser vide pour ne pas modifier"
                  />
                  <small style={{color: '#6b7280', fontSize: '12px'}}>
                    Laisser vide si vous ne voulez pas changer le mot de passe. Minimum 8 caracteres. Les valeurs masquees ne sont jamais envoyees.
                  </small>
                </div>
                <div className={styles.field}>
                  <label>Rôle *</label>
                  <select
                    value={editUserForm.role}
                    onChange={(e) => setEditUserForm({ ...editUserForm, role: e.target.value })}
                    required
                  >
                    {roles.length === 0 && <option value="reception">reception</option>}
                    {roles.map((role) => (
                      <option key={role.code} value={role.code}>
                        {role.label || role.code}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className={styles.field}>
                <label>Module d'accueil</label>
                <select
                  value={editUserForm.module_accueil}
                  onChange={(e) => setEditUserForm({ ...editUserForm, module_accueil: e.target.value })}
                >
                  <option value="">Selon l'ordre de l'organisation</option>
                  {APP_DEFINITIONS.filter((app) => app.moduleKey).map((app) => (
                    <option key={app.id} value={app.moduleKey}>{app.label}</option>
                  ))}
                </select>
                <small style={{color: '#6b7280', fontSize: '12px'}}>
                  Le module où il arrive à la connexion. S'il n'y a pas accès, on suit l'ordre de l'organisation.
                </small>
              </div>

              <div className={styles.field}>
                <label>Services (optionnel)</label>
                <div className={styles.serviceActions}>
                  <button
                    type="button"
                    className={styles.serviceActionBtn}
                    onClick={() =>
                      setEditUserForm({
                        ...editUserForm,
                        service_ids: services.map((service) => service.id),
                      })
                    }
                  >
                    Tout sélectionner
                  </button>
                  <button
                    type="button"
                    className={styles.serviceActionBtn}
                    onClick={() =>
                      setEditUserForm({
                        ...editUserForm,
                        service_ids: [],
                      })
                    }
                  >
                    Tout retirer
                  </button>
                </div>
                <div className={styles.serviceGrid}>
                  {services.map((service) => (
                    <label key={service.id} className={styles.serviceOption}>
                      <input
                        type="checkbox"
                        className={styles.serviceCheckbox}
                        checked={editUserForm.service_ids.includes(service.id)}
                        onChange={() =>
                          setEditUserForm({
                            ...editUserForm,
                            service_ids: toggleServiceId(editUserForm.service_ids, service.id),
                          })
                        }
                      />
                      <span>{service.code} - {service.libelle}</span>
                    </label>
                  ))}
                  {services.length === 0 && (
                    <div className={styles.serviceEmpty}>Aucun service disponible.</div>
                  )}
                </div>
                <small style={{ color: '#6b7280', fontSize: '12px' }}>
                  Cochez un ou plusieurs services pour cet utilisateur.
                </small>
              </div>

              <div className={styles.formActions}>
                <button type="button" onClick={() => {
                  setShowEditForm(false)
                }} className={styles.secondaryBtn}>
                  Annuler
                </button>
                <button type="submit" className={styles.primaryBtn}>
                  Enregistrer les modifications
                </button>
              </div>
            </form>
          </div>
        )}

        {showUserForm && (
          <div className={styles.formCard}>
            <h3>Créer un utilisateur</h3>
            <form onSubmit={handleCreateUser} className={styles.form}>
              <div className={`${styles.fieldRow} ${styles.fieldRowIdentity}`}>
                <div className={styles.field}>
                  <label>Prénom *</label>
                  <input
                    type="text"
                    value={userForm.prenom}
                    onChange={(e) => setUserForm({ ...userForm, prenom: e.target.value })}
                    required
                  />
                </div>
                <div className={styles.field}>
                  <label>Nom *</label>
                  <input
                    type="text"
                    value={userForm.nom}
                    onChange={(e) => setUserForm({ ...userForm, nom: e.target.value })}
                    required
                  />
                </div>
                <div className={styles.field}>
                  <label>Sexe *</label>
                  <select
                    value={userForm.sexe}
                    onChange={(e) => setUserForm({ ...userForm, sexe: e.target.value as '' | 'M' | 'F' })}
                    required
                  >
                    <option value="" disabled>— Choisir —</option>
                    <option value="M">Masculin</option>
                    <option value="F">Féminin</option>
                  </select>
                </div>
              </div>

              <div className={styles.fieldRow}>
                <div className={styles.field}>
                  <label>Email *</label>
                  <input
                    type="email"
                    value={userForm.email}
                    onChange={(e) => setUserForm({ ...userForm, email: e.target.value })}
                    required
                  />
                </div>
                <div className={styles.field}>
                  <label>N° de téléphone</label>
                  <input
                    type="tel"
                    inputMode="tel"
                    autoComplete="tel"
                    value={userForm.telephone}
                    onChange={(e) => setUserForm({ ...userForm, telephone: e.target.value })}
                    placeholder="0810 123 456 ou +243 810 123 456"
                  />
                </div>
              </div>

              <div className={styles.field}>
                <label>Rôle *</label>
                <select
                  value={userForm.role}
                  onChange={(e) => setUserForm({ ...userForm, role: e.target.value })}
                  required
                >
                  {roles.length === 0 && <option value="reception">reception</option>}
                  {roles.map((role) => (
                    <option key={role.code} value={role.code}>
                      {role.label || role.code}
                    </option>
                  ))}
                </select>
              </div>

              <div className={styles.field}>
                <label>Services (optionnel)</label>
                <div className={styles.serviceActions}>
                  <button
                    type="button"
                    className={styles.serviceActionBtn}
                    onClick={() =>
                      setUserForm({
                        ...userForm,
                        service_ids: services.map((service) => service.id),
                      })
                    }
                  >
                    Tout sélectionner
                  </button>
                  <button
                    type="button"
                    className={styles.serviceActionBtn}
                    onClick={() =>
                      setUserForm({
                        ...userForm,
                        service_ids: [],
                      })
                    }
                  >
                    Tout retirer
                  </button>
                </div>
                <div className={styles.serviceGrid}>
                  {services.map((service) => (
                    <label key={service.id} className={styles.serviceOption}>
                      <input
                        type="checkbox"
                        className={styles.serviceCheckbox}
                        checked={userForm.service_ids.includes(service.id)}
                        onChange={() =>
                          setUserForm({
                            ...userForm,
                            service_ids: toggleServiceId(userForm.service_ids, service.id),
                          })
                        }
                      />
                      <span>{service.code} - {service.libelle}</span>
                    </label>
                  ))}
                  {services.length === 0 && (
                    <div className={styles.serviceEmpty}>Aucun service disponible.</div>
                  )}
                </div>
                <small style={{ color: '#6b7280', fontSize: '12px' }}>
                  Cochez un ou plusieurs services pour cet utilisateur.
                </small>
              </div>

              <div className={styles.infoBox} style={{marginBottom: '16px', padding: '12px', background: '#fef3c7', border: '1px solid #fbbf24', borderRadius: '8px'}}>
                <p style={{margin: 0, fontSize: '13px', color: '#78350f'}}>
                  <strong>Mot de passe temporaire :</strong> défini côté serveur - L'utilisateur devra le changer à la première connexion.
                </p>
              </div>

              <div className={styles.formActions}>
                <button type="button" onClick={() => {
                  setShowUserForm(false)
                }} className={styles.secondaryBtn}>
                  Annuler
                </button>
                <button type="submit" className={styles.primaryBtn}>
                  Créer
                </button>
              </div>
            </form>
          </div>
        )}

        <div className={styles.usersToolbar}>
          <div className={styles.usersToolbarLeft}>
            <div className={styles.usersToolbarStat}>
              <ShieldCheck size={16} />
              <span>
                {usersTotal === 0
                  ? 'Aucun utilisateur'
                  : `Affichage ${userStartIndex + 1}–${Math.min(userStartIndex + usersPerPage, usersTotal)} sur ${usersTotal}`}
              </span>
            </div>
            <label className={styles.usersSearchField}>
              <Search size={16} />
              <input
                type="search"
                className={styles.searchInput}
                placeholder="Rechercher un utilisateur..."
                value={userSearch}
                onChange={(e) => {
                  const next = e.target.value
                  setUserSearch(next)
                  loadUsers({ page: 1, pageSize: usersPerPage, search: next })
                }}
              />
            </label>
          </div>
          <div className={styles.usersToolbarRight}>
            <span className={styles.pageSizeLabel}>
              Par page
              <select
                className={styles.pageSizeSelect}
                value={usersPerPage}
                onChange={(e) => {
                  const nextSize = Number(e.target.value)
                  loadUsers({ page: 1, pageSize: nextSize })
                }}
              >
                {[10, 25, 50, 100].map((size) => (
                  <option key={size} value={size}>{size}</option>
                ))}
              </select>
            </span>
            <div className={styles.paginationControls}>
              <button
                type="button"
                className={styles.paginationButton}
                onClick={() => loadUsers({ page: Math.max(1, safeUserPage - 1) })}
                disabled={safeUserPage === 1}
                aria-label="Page précédente"
              >
                Précédent
              </button>
              <span className={styles.paginationInfo}>
                Page {safeUserPage} / {totalUserPages}
              </span>
              <button
                type="button"
                className={styles.paginationButton}
                onClick={() => loadUsers({ page: Math.min(totalUserPages, safeUserPage + 1) })}
                disabled={safeUserPage === totalUserPages}
                aria-label="Page suivante"
              >
                Suivant
              </button>
            </div>
          </div>
        </div>

        <div className={styles.usersTableWrap}>
          <div className={styles.usersTableDesktop}>
            <div className={styles.usersTableHeader}>
              <div>Nom</div>
              <div>Email</div>
              <div>Rôle</div>
              <div>Service</div>
              <div>Statut</div>
              <div>Actions</div>
            </div>
            <div className={styles.usersTableBody}>
              {usersLoading ? (
                <div className={styles.usersTableEmpty}>Chargement...</div>
              ) : users.length === 0 ? (
                <div className={styles.usersTableEmpty}>Aucun utilisateur trouvé.</div>
              ) : (
                users.map((user) => (
                  <div key={user.id} className={styles.usersRow}>
                    <div className={styles.userNameCell}>
                      <div className={styles.userName}>{user.prenom} {user.nom}</div>
                    </div>
                    <div className={styles.userEmail}>
                      {user.email}
                      {renderUserPhone(user)}
                    </div>
                    <div>
                      <span className={styles.rolePill}>{roleLabelMap[user.role] || user.role}</span>
                    </div>
                    <div className={styles.userServiceCell}>
                      {user.service_ids && user.service_ids.length > 0
                        ? user.service_ids.map((sid) => serviceMap[sid] || `#${sid}`).join(', ')
                        : user.service_id
                          ? serviceMap[user.service_id] || `#${user.service_id}`
                          : '—'}
                    </div>
                    <div>
                      <span className={user.active ? styles.activeStatus : styles.inactiveStatus}>
                        <span className={styles.statusDot} />
                        {user.active ? 'Actif' : 'Inactif'}
                      </span>
                    </div>
                    <div className={styles.userActionsCell}>
                      <button
                        onClick={() => handleEditUser(user)}
                        className={styles.userEditBtn}
                        title="Modifier l'utilisateur"
                      >
                        <Pencil size={15} />
                        <span>Modifier</span>
                      </button>
                      <div className={styles.userActionsMenuWrap}>
                        <button
                          type="button"
                          className={styles.userMenuBtn}
                          title="Autres actions"
                          aria-label="Autres actions"
                          onClick={() => setOpenUserActionsFor((prev) => (prev === user.id ? null : user.id))}
                        >
                          <MoreHorizontal size={16} />
                        </button>
                        {openUserActionsFor === user.id && (
                          <div className={styles.userActionsMenu}>
                            <button onClick={() => { setOpenUserActionsFor(null); handleResetPassword(user.id) }}>
                              <KeyRound size={15} />
                              <span>Réinitialiser MDP</span>
                            </button>
                            <button onClick={() => { setOpenUserActionsFor(null); toggleUserStatus(user.id, user.active) }}>
                              <Power size={15} />
                              <span>{user.active ? 'Désactiver' : 'Activer'}</span>
                            </button>
                            <button className={styles.userDangerAction} onClick={() => { setOpenUserActionsFor(null); handleDeleteUser(user.id) }}>
                              <Trash2 size={15} />
                              <span>Supprimer</span>
                            </button>
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>

          <div className={styles.usersMobileList}>
            {usersLoading ? (
              <div className={styles.usersTableEmpty}>Chargement...</div>
            ) : users.length === 0 ? (
              <div className={styles.usersTableEmpty}>Aucun utilisateur trouvé.</div>
            ) : (
              users.map((user) => (
                <div key={user.id} className={styles.userMobileCard}>
                  <div className={styles.userMobileTop}>
                    <div>
                      <div className={styles.userName}>{user.prenom} {user.nom}</div>
                      <div className={styles.userEmail}>{user.email}</div>
                      {renderUserPhone(user)}
                    </div>
                    <span className={user.active ? styles.activeStatus : styles.inactiveStatus}>
                      <span className={styles.statusDot} />
                      {user.active ? 'Actif' : 'Inactif'}
                    </span>
                  </div>
                  <div className={styles.userMobileMeta}>
                    <span className={styles.rolePill}>{roleLabelMap[user.role] || user.role}</span>
                    <span className={styles.userServiceInline}>
                      {user.service_ids && user.service_ids.length > 0
                        ? user.service_ids.map((sid) => serviceMap[sid] || `#${sid}`).join(', ')
                        : user.service_id
                          ? serviceMap[user.service_id] || `#${user.service_id}`
                          : '—'}
                    </span>
                  </div>
                  <div className={styles.userMobileActions}>
                    <button
                      onClick={() => handleEditUser(user)}
                      className={styles.userEditBtn}
                      title="Modifier l'utilisateur"
                    >
                      <Pencil size={15} />
                      <span>Modifier</span>
                    </button>
                    <div className={styles.userActionsMenuWrap}>
                      <button
                        type="button"
                        className={styles.userMenuBtn}
                        onClick={() => setOpenUserActionsFor((prev) => (prev === user.id ? null : user.id))}
                      >
                        <MoreHorizontal size={16} />
                        <span>Actions</span>
                      </button>
                      {openUserActionsFor === user.id && (
                        <div className={styles.userActionsMenu}>
                          <button onClick={() => { setOpenUserActionsFor(null); handleResetPassword(user.id) }}>
                            <KeyRound size={15} />
                            <span>Réinitialiser MDP</span>
                          </button>
                          <button onClick={() => { setOpenUserActionsFor(null); toggleUserStatus(user.id, user.active) }}>
                            <Power size={15} />
                            <span>{user.active ? 'Désactiver' : 'Activer'}</span>
                          </button>
                          <button className={styles.userDangerAction} onClick={() => { setOpenUserActionsFor(null); handleDeleteUser(user.id) }}>
                            <Trash2 size={15} />
                            <span>Supprimer</span>
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>

        <div className={styles.usersFooter}>
          <div className={styles.tableMeta}>
            {usersTotal === 0
              ? 'Aucun utilisateur'
              : `Affichage ${userStartIndex + 1}-${Math.min(userStartIndex + usersPerPage, usersTotal)} sur ${usersTotal}`}
          </div>
          <div className={styles.paginationControls}>
            <button
              type="button"
              className={styles.paginationButton}
              onClick={() => loadUsers({ page: Math.max(1, safeUserPage - 1) })}
              disabled={safeUserPage === 1}
              aria-label="Page précédente"
            >
              Précédent
            </button>
            <span className={styles.paginationInfo}>
              Page {safeUserPage} / {totalUserPages}
            </span>
            <button
              type="button"
              className={styles.paginationButton}
              onClick={() => loadUsers({ page: Math.min(totalUserPages, safeUserPage + 1) })}
              disabled={safeUserPage === totalUserPages}
              aria-label="Page suivante"
            >
              Suivant
            </button>
          </div>
        </div>
        </div>
      </div>
                  )}
                  {permissionsSubTab === 'permissions' && (
                    <div className={styles.section} style={{ marginTop: '24px' }}>
                      <div style={{ marginBottom: '24px' }}>
                        <ModulesPrioriteSettings />
                      </div>
                      <RolePermissionsEditor
                        roles={roles}
                        permissions={permissions}
                        onSaveRole={handleSaveRolePermissions}
                        onAddRole={handleAddRole}
                        onDeleteRole={handleDeleteRole}
                        loading={loading}
                      />
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}
      {activeTab === 'general' && currentGeneralDomainNav}
      {activeTab === 'general' && generalSubTab !== 'impression' && (
        <div className={styles.section}>
              {generalSubTab === 'workflow' && printSettings && (
                <div className={styles.section}>
                  <div className={styles.sectionHeader}>
                    <h2>Workflow budgétaire</h2>
                  </div>
                  <div className={styles.formCard}>
                    <form onSubmit={handleSavePrintSettings} className={styles.form}>
                      <div className={styles.fieldRow}>
                        <div className={styles.field}>
                          <label>Seuil d’alerte (%)</label>
                          <input
                            type="range"
                            min={0}
                            max={100}
                            value={printSettings.budget_alert_threshold || 80}
                            onChange={(e) =>
                              setPrintSettings({ ...printSettings, budget_alert_threshold: Number(e.target.value) })
                            }
                          />
                          <div className={styles.rangeValue}>{printSettings.budget_alert_threshold || 80}%</div>
                        </div>
                      </div>
                      <div className={styles.field}>
                        <label>Rôles autorisés à forcer</label>
                        <div className={styles.rolesGrid}>
                          {systemRoles.map((role) => {
                            const rolesSet = new Set(
                              (printSettings.budget_force_roles || '')
                                .split(',')
                                .map((r) => r.trim())
                                .filter(Boolean)
                            )
                            const checked = rolesSet.has(role)
                            return (
                              <label key={role} className={styles.permissionItem}>
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  onChange={() => {
                                    const next = new Set(rolesSet)
                                    if (checked) next.delete(role)
                                    else next.add(role)
                                    setPrintSettings({
                                      ...printSettings,
                                      budget_force_roles: Array.from(next).join(', '),
                                    })
                                  }}
                                />
                                <span>{role}</span>
                              </label>
                            )
                          })}
                        </div>
                      </div>
                      <div className={styles.checkboxField}>
                        <label>
                          <input
                            type="checkbox"
                            checked={printSettings.budget_block_overrun}
                            onChange={(e) =>
                              setPrintSettings({ ...printSettings, budget_block_overrun: e.target.checked })
                            }
                          />
                          Bloquer toute dépense au-delà du budget
                        </label>
                      </div>
                      <div className={styles.formActions}>
                        <button type="submit" className={styles.primaryBtn} disabled={savingPrintSettings}>
                          {savingPrintSettings ? 'Sauvegarde...' : 'Enregistrer le workflow'}
                        </button>
                      </div>
                    </form>
                  </div>

                  {/* Une collation de réunion ne se mesure pas au montant mais
                      au prix par tête : quarante participants à cinq dollars
                      restent une collation, que le plafond de la sortie directe
                      simple refuserait pourtant. */}
                  <div className={styles.formCard}>
                    <h3>Collation de réunion (sortie directe)</h3>
                    <p className={styles.mutedText}>
                      Le plafond de {' '}100 $ de la sortie directe simple ne s’applique pas à une collation :
                      c’est le prix par personne qui dit que c’en est bien une. Le plafond total borne l’ampleur —
                      au-delà, la dépense passe par une réquisition.
                    </p>
                    <form onSubmit={handleSaveCollation} className={styles.form}>
                      <div className={styles.fieldRow}>
                        <div className={styles.field}>
                          <label>Plafond par personne (USD)</label>
                          <input
                            type="number"
                            min="0.01"
                            step="0.01"
                            value={collationParPersonne}
                            onChange={(e) => setCollationParPersonne(e.target.value)}
                            disabled={!canEditSettings}
                          />
                        </div>
                        <div className={styles.field}>
                          <label>Plafond total par réunion (USD)</label>
                          <input
                            type="number"
                            min="0.01"
                            step="0.01"
                            value={collationTotal}
                            onChange={(e) => setCollationTotal(e.target.value)}
                            disabled={!canEditSettings}
                          />
                        </div>
                        <div className={styles.field}>
                          <label>Plafond sur 24 h (USD)</label>
                          <input
                            type="number"
                            min="0.01"
                            step="0.01"
                            value={collation24h}
                            onChange={(e) => setCollation24h(e.target.value)}
                            disabled={!canEditSettings}
                          />
                        </div>
                      </div>
                      {canEditSettings && (
                        <div className={styles.formActions}>
                          <button type="submit" className={styles.primaryBtn} disabled={savingCollation}>
                            {savingCollation ? 'Sauvegarde...' : 'Enregistrer les plafonds'}
                          </button>
                        </div>
                      )}
                    </form>
                  </div>

                  {/* Les frais bancaires ne se plafonnent pas : la banque a
                      déjà prélevé. Le seuil signale un débit inhabituel. */}
                  <div className={styles.formCard}>
                    <h3>Frais bancaires (sortie directe)</h3>
                    <p className={styles.mutedText}>
                      Les frais prélevés par la banque se constatent depuis la sortie directe, avis de débit à l’appui.
                      Aucun plafond ne s’y applique ; au-delà du seuil d’alerte, le constat passe mais il est signalé.
                    </p>
                    <form onSubmit={handleSaveFrais} className={styles.form}>
                      <div className={styles.fieldRow}>
                        <div className={styles.field}>
                          <label>Code du poste budgétaire proposé</label>
                          <input
                            type="text"
                            maxLength={50}
                            placeholder="Ex. : II.2.10.5"
                            value={fraisPosteCode}
                            onChange={(e) => setFraisPosteCode(e.target.value)}
                            disabled={!canEditSettings}
                          />
                        </div>
                        <div className={styles.field}>
                          <label>Seuil d’alerte par débit (USD)</label>
                          <input
                            type="number"
                            min="0.01"
                            step="0.01"
                            value={fraisSeuil}
                            onChange={(e) => setFraisSeuil(e.target.value)}
                            disabled={!canEditSettings}
                          />
                        </div>
                      </div>
                      {canEditSettings && (
                        <div className={styles.formActions}>
                          <button type="submit" className={styles.primaryBtn} disabled={savingFrais}>
                            {savingFrais ? 'Sauvegarde...' : 'Enregistrer'}
                          </button>
                        </div>
                      )}
                    </form>
                  </div>
                </div>
              )}

              {/* Notifications : un seul titre par sous-onglet. Le fil d'Ariane et l'onglet
                  nomment déjà la section ; l'ancien couple « h2 de section + h3 d'en-tête de
                  panneau » répétait deux fois le même libellé (~50 px de chrome en plus). */}
              {generalSubTab === 'notifications' && notificationSettings && (
                <div className={styles.section}>
                  <form
                    onSubmit={handleSaveNotificationSettings}
                    className={styles.notificationPage}
                    aria-labelledby="notif-email-title"
                  >
                    <header className={styles.notificationHeader}>
                      <span
                        className={`${styles.notificationChannelIcon} ${styles.notificationChannelIconMail}`}
                        aria-hidden="true"
                      >
                        <Mail size={16} />
                      </span>
                      <h2 id="notif-email-title">Notifications email</h2>
                      <p>Destinataires, circuit de validation, sorties de fonds et serveur d’envoi.</p>
                    </header>

                    <div className={styles.notificationPanel}>
                      <div className={styles.notificationGroups}>
                        <section className={styles.notificationGroup} aria-labelledby="notif-group-destinataires">
                          <div className={styles.notificationGroupHead}>
                            <h3 id="notif-group-destinataires">Destinataires</h3>
                            <p>Reçoivent les notifications générales.</p>
                          </div>
                          <div className={styles.field}>
                            <label htmlFor="notif-email-president">Email du président</label>
                            <input
                              id="notif-email-president"
                              type="email"
                              value={notificationSettings.email_president || ''}
                              onChange={(e) =>
                                setNotificationSettings({ ...notificationSettings, email_president: e.target.value })
                              }
                              placeholder="president@cpk.org"
                            />
                          </div>
                          <div className={styles.field}>
                            <label htmlFor="notif-emails-bureau-cc">Emails du bureau (CC)</label>
                            <textarea
                              id="notif-emails-bureau-cc"
                              rows={3}
                              value={notificationSettings.emails_bureau_cc || ''}
                              onChange={(e) =>
                                setNotificationSettings({ ...notificationSettings, emails_bureau_cc: e.target.value })
                              }
                              placeholder="membre1@cpk.org, membre2@cpk.org, ..."
                              aria-describedby="notif-emails-bureau-cc-count"
                            />
                            <div id="notif-emails-bureau-cc-count" className={styles.mutedText} aria-live="polite">
                              {countCcEmails(notificationSettings.emails_bureau_cc || '')} adresse(s) détectée(s)
                            </div>
                          </div>
                        </section>

                        <section className={styles.notificationGroup} aria-labelledby="notif-group-workflow">
                          <div className={styles.notificationGroupHead}>
                            <h3 id="notif-group-workflow">Workflow de validation</h3>
                            <p>Une adresse par étape de validation.</p>
                          </div>
                          <div className={styles.field}>
                            <label htmlFor="notif-email-validation-1">Email rapporteur (validation 1)</label>
                            <input
                              id="notif-email-validation-1"
                              type="email"
                              value={notificationSettings.email_validation_1 || ''}
                              onChange={(e) =>
                                setNotificationSettings({ ...notificationSettings, email_validation_1: e.target.value })
                              }
                              placeholder="rapporteur@cpk.org"
                            />
                          </div>
                          <div className={styles.field}>
                            <label htmlFor="notif-email-validation-final">Email président (validation finale)</label>
                            <input
                              id="notif-email-validation-final"
                              type="email"
                              value={notificationSettings.email_validation_final || ''}
                              onChange={(e) =>
                                setNotificationSettings({ ...notificationSettings, email_validation_final: e.target.value })
                              }
                              placeholder="president@cpk.org"
                            />
                          </div>
                        </section>

                        <section className={styles.notificationGroup} aria-labelledby="notif-group-sorties">
                          <div className={styles.notificationGroupHead}>
                            <h3 id="notif-group-sorties">Sorties de fonds</h3>
                            <p>Notifiés lors des sorties de fonds.</p>
                          </div>
                          <div className={styles.field}>
                            <label htmlFor="notif-email-tresorier">Email du trésorier</label>
                            <input
                              id="notif-email-tresorier"
                              type="email"
                              value={notificationSettings.email_tresorier || ''}
                              onChange={(e) =>
                                setNotificationSettings({ ...notificationSettings, email_tresorier: e.target.value })
                              }
                              placeholder="tresorier@cpk.org"
                            />
                          </div>
                          <div className={styles.field}>
                            <label htmlFor="notif-emails-sortie-cc">Emails du bureau (CC) pour les sorties</label>
                            <textarea
                              id="notif-emails-sortie-cc"
                              rows={3}
                              value={notificationSettings.emails_bureau_sortie_cc || ''}
                              onChange={(e) =>
                                setNotificationSettings({
                                  ...notificationSettings,
                                  emails_bureau_sortie_cc: e.target.value,
                                })
                              }
                              placeholder="membre1@cpk.org, membre2@cpk.org, ..."
                              aria-describedby="notif-emails-sortie-cc-count"
                            />
                            <div id="notif-emails-sortie-cc-count" className={styles.mutedText} aria-live="polite">
                              {countCcEmails(notificationSettings.emails_bureau_sortie_cc || '')} adresse(s) détectée(s)
                            </div>
                          </div>
                        </section>

                        <section className={styles.notificationGroup} aria-labelledby="notif-group-examen">
                          <div className={styles.notificationGroupHead}>
                            <h3 id="notif-group-examen">Examen des réquisitions</h3>
                            <p>
                              Chaque réquisition, remboursement de transport ou groupe de réquisitions soumis à
                              l'examen prévient les destinataires ci-dessous (e-mail et WhatsApp). Sans validation
                              ni rejet 24 heures ouvrées plus tard — le week-end ne compte pas —, une relance unique
                              leur est adressée, avec la copie en plus. Sans destinataire e-mail, l'adresse « Email
                              rapporteur (validation 1) » est utilisée.
                            </p>
                          </div>
                          {([
                            ['examen_destinataire_emails', "Destinataires de l'examen — e-mails", 'secretaire.executif@cpk.org, ...', 'email'],
                            ['examen_destinataire_whatsapp', "Destinataires de l'examen — numéros WhatsApp", '+243 810 000 000, ...', 'phone'],
                            ['examen_relance_copie_emails', 'Copie de la relance — e-mails', 'president@cpk.org, ...', 'email'],
                            ['examen_relance_copie_whatsapp', 'Copie de la relance — numéros WhatsApp', '+243 820 000 000, ...', 'phone'],
                          ] as const).map(([champ, libelle, exemple, genre]) => (
                            <div className={styles.field} key={champ}>
                              <label htmlFor={`notif-${champ}`}>{libelle}</label>
                              <textarea
                                id={`notif-${champ}`}
                                rows={2}
                                value={notificationSettings[champ] || ''}
                                onChange={(e) =>
                                  setNotificationSettings({ ...notificationSettings, [champ]: e.target.value })
                                }
                                placeholder={exemple}
                              />
                              {genre === 'email' && (
                                <div className={styles.mutedText} aria-live="polite">
                                  {countCcEmails(notificationSettings[champ] || '')} adresse(s) détectée(s)
                                </div>
                              )}
                            </div>
                          ))}
                        </section>

                        <section className={styles.notificationGroup} aria-labelledby="notif-group-beneficiaires">
                          <div className={styles.notificationGroupHead}>
                            <h3 id="notif-group-beneficiaires">Bénéficiaires des sorties</h3>
                            <p>
                              À chaque décaissement, le bénéficiaire reçoit un message (WhatsApp, e-mail), avec la
                              « Copie au paiement » en copie. Si le caissier a demandé une pièce justificative et
                              qu'elle n'est pas déposée 7 jours après, le message est renvoyé une fois, avec les
                              « Autorités en relance » en copie.
                            </p>
                          </div>
                          {([
                            ['sortie_copie_emails', 'Copie au paiement — e-mails', 'tresorier@cpk.org, ...', 'email'],
                            ['sortie_copie_whatsapp', 'Copie au paiement — numéros WhatsApp', '+243 810 000 000, ...', 'phone'],
                            ['justificatif_autorites_emails', 'Autorités en relance — e-mails', 'president@cpk.org, ...', 'email'],
                            ['justificatif_autorites_whatsapp', 'Autorités en relance — numéros WhatsApp', '+243 820 000 000, ...', 'phone'],
                          ] as const).map(([champ, libelle, exemple, genre]) => (
                            <div className={styles.field} key={champ}>
                              <label htmlFor={`notif-${champ}`}>{libelle}</label>
                              <textarea
                                id={`notif-${champ}`}
                                rows={2}
                                value={notificationSettings[champ] || ''}
                                onChange={(e) =>
                                  setNotificationSettings({ ...notificationSettings, [champ]: e.target.value })
                                }
                                placeholder={exemple}
                              />
                              {genre === 'email' && (
                                <div className={styles.mutedText} aria-live="polite">
                                  {countCcEmails(notificationSettings[champ] || '')} adresse(s) détectée(s)
                                </div>
                              )}
                            </div>
                          ))}
                          <div className={styles.field}>
                            <span className={styles.postesJustifTitre}>Postes dont la case « justificatif » est cochée d'avance</span>
                            <p className={styles.mutedText}>
                              Une proposition seulement : au paiement, le caissier coche ou décoche selon la sortie.
                              Un poste couvre ses sous-postes.
                            </p>
                            <div className={styles.postesJustifListe}>
                              {Array.from(new Map(postesDepense.map((p) => [p.code, p])).values())
                                .sort((a, b) => compareBudgetCodes(a.code, b.code))
                                .map((p) => {
                                  const codes = notificationSettings.justificatif_postes_codes || []
                                  const coche = codes.includes(p.code)
                                  return (
                                    <label key={p.code} className={styles.postesJustifItem}>
                                      <input
                                        type="checkbox"
                                        checked={coche}
                                        onChange={(e) =>
                                          setNotificationSettings({
                                            ...notificationSettings,
                                            justificatif_postes_codes: e.target.checked
                                              ? [...codes, p.code]
                                              : codes.filter((c) => c !== p.code),
                                          })
                                        }
                                      />
                                      <span><strong>{p.code}</strong> {p.libelle}</span>
                                    </label>
                                  )
                                })}
                              {postesDepense.length === 0 && (
                                <span className={styles.mutedText}>Aucun poste de dépense dans le budget en cours.</span>
                              )}
                            </div>
                          </div>
                        </section>

                        <section className={styles.notificationGroup} aria-labelledby="notif-group-paiements">
                          <div className={styles.notificationGroupHead}>
                            <h3 id="notif-group-paiements">Paiements reçus</h3>
                            <p>
                              Chaque paiement envoie un accusé de réception au payeur, relances de solde comprises.
                              Les personnes en copie (CC) sont visibles du payeur et reçoivent sa réponse « à tous ».
                            </p>
                          </div>
                          <div className={styles.field}>
                            <label htmlFor="notif-emails-paiement-cc">Emails en copie des paiements (CC)</label>
                            <textarea
                              id="notif-emails-paiement-cc"
                              rows={3}
                              value={notificationSettings.emails_paiement_cc || ''}
                              onChange={(e) =>
                                setNotificationSettings({
                                  ...notificationSettings,
                                  emails_paiement_cc: e.target.value,
                                })
                              }
                              placeholder="comptable@cpk.org, tresorier@cpk.org, ..."
                              aria-describedby="notif-emails-paiement-cc-count"
                            />
                            <div id="notif-emails-paiement-cc-count" className={styles.mutedText} aria-live="polite">
                              {countCcEmails(notificationSettings.emails_paiement_cc || '')} adresse(s) détectée(s)
                            </div>
                          </div>
                        </section>

                        {isSuperAdmin && (
                          <section className={styles.notificationGroup} aria-labelledby="notif-group-smtp">
                            <div className={styles.notificationGroupHead}>
                              <h3 id="notif-group-smtp">Expéditeur et serveur SMTP</h3>
                              <p>Compte qui envoie les emails. Réservé au super-administrateur.</p>
                            </div>
                            <div className={styles.field}>
                              <label htmlFor="notif-email-expediteur">Email expéditeur</label>
                              <input
                                id="notif-email-expediteur"
                                type="email"
                                value={notificationSettings.email_expediteur || ''}
                                onChange={(e) =>
                                  setNotificationSettings({ ...notificationSettings, email_expediteur: e.target.value })
                                }
                                placeholder="expediteur@gmail.com"
                              />
                            </div>
                            <div className={styles.field}>
                              <label htmlFor="notif-smtp-password">Mot de passe SMTP (Gmail)</label>
                              <input
                                id="notif-smtp-password"
                                type="password"
                                autoComplete="new-password"
                                value={notificationSettings.smtp_password || ''}
                                onChange={(e) =>
                                  setNotificationSettings({ ...notificationSettings, smtp_password: e.target.value })
                                }
                                placeholder="Saisissez votre mot de passe ici"
                                aria-describedby="notif-smtp-password-hint"
                              />
                              <div id="notif-smtp-password-hint" className={styles.mutedText}>
                                Si l’envoi échoue, activez la validation en deux étapes et utilisez le code à 16 caractères.
                              </div>
                            </div>
                            <div className={styles.notificationSmtpRow}>
                              <div className={styles.field}>
                                <label htmlFor="notif-smtp-host">SMTP host</label>
                                <input
                                  id="notif-smtp-host"
                                  type="text"
                                  value={notificationSettings.smtp_host || 'smtp.gmail.com'}
                                  onChange={(e) =>
                                    setNotificationSettings({ ...notificationSettings, smtp_host: e.target.value })
                                  }
                                />
                              </div>
                              <div className={styles.field}>
                                <label htmlFor="notif-smtp-port">SMTP port</label>
                                <input
                                  id="notif-smtp-port"
                                  type="number"
                                  value={notificationSettings.smtp_port || 465}
                                  onChange={(e) =>
                                    setNotificationSettings({
                                      ...notificationSettings,
                                      smtp_port: Number(e.target.value),
                                    })
                                  }
                                />
                              </div>
                            </div>
                          </section>
                        )}
                      </div>

                      <div className={`${styles.formActions} ${styles.notificationActions}`}>
                        {isSuperAdmin && (
                          <button type="button" className={styles.secondaryBtn} onClick={handleTestNotificationSettings} disabled={testingNotificationSettings}>
                            {testingNotificationSettings ? 'Test...' : 'Tester la connexion'}
                          </button>
                        )}
                        <button type="submit" className={styles.primaryBtn} disabled={savingNotificationSettings}>
                          {savingNotificationSettings ? 'Sauvegarde...' : 'Enregistrer'}
                        </button>
                      </div>
                    </div>
                  </form>
                </div>
              )}

              {generalSubTab === 'whatsapp' && (
                <div className={styles.section}>
                  {/* Plus de panneau englobant : WhatsAppSettings porte déjà ses propres
                      panneaux bordés, l'enveloppe ajoutait un cadre dans le cadre
                      (18 px de marge intérieure de chaque côté). */}
                  <div
                    className={`${styles.notificationPage} ${styles.notificationPageWide}`}
                    role="region"
                    aria-labelledby="notif-whatsapp-title"
                  >
                    <header className={styles.notificationHeader}>
                      <span
                        className={`${styles.notificationChannelIcon} ${styles.notificationChannelIconWhatsApp}`}
                        aria-hidden="true"
                      >
                        <MessageCircle size={16} />
                      </span>
                      <h2 id="notif-whatsapp-title">Notifications WhatsApp</h2>
                      <p>Canal instantané, destinataires du Bureau, gabarits et historique des envois.</p>
                    </header>
                    {/* Écran complet du canal WhatsApp : état du service, configuration,
                        destinataires du Bureau, gabarits et historique des envois.
                        Il consomme /api/v1/whatsapp et gère ses propres permissions
                        (treso.notifications.read | .update | .history | .test). */}
                    <WhatsAppSettings />
                  </div>
                </div>
              )}

              {generalSubTab === 'alertes' && notificationSettings && (
                <div className={styles.section}>
                  <div className={styles.notificationPage} role="region" aria-labelledby="notif-alertes-title">
                    <header className={styles.notificationHeader}>
                      <span className={styles.notificationChannelIcon} aria-hidden="true">
                        <Send size={16} />
                      </span>
                      <h2 id="notif-alertes-title">Alertes et rapports</h2>
                      <p>Seuil de caisse, régularisation des écarts et rapports envoyés automatiquement.</p>
                    </header>

                    {/* Le formulaire ne couvre que ce qu'« Enregistrer » sauvegarde : les cartes
                        de rapport, qui ont leurs propres boutons à effet immédiat, vivent dans
                        le panneau suivant pour ne pas laisser croire qu'elles en dépendent. */}
                    <form
                      onSubmit={handleSaveNotificationSettings}
                      className={styles.notificationPanel}
                      aria-label="Plafond et régularisation de caisse"
                    >
                      <div className={`${styles.notificationGroups} ${styles.notificationGroupsCaisse}`}>
                        <section className={styles.notificationGroup} aria-labelledby="notif-group-plafond">
                          <div className={styles.notificationGroupHead}>
                            <h3 id="notif-group-plafond">Plafond de caisse</h3>
                          </div>
                          <div className={styles.field}>
                            <label htmlFor="notif-max-caisse">Plafond caisse (alerte)</label>
                            <input
                              id="notif-max-caisse"
                              type="number"
                              min="0"
                              value={notificationSettings.max_caisse_amount || 0}
                              onChange={(e) =>
                                setNotificationSettings({
                                  ...notificationSettings,
                                  max_caisse_amount: Number(e.target.value),
                                })
                              }
                              placeholder="0"
                              aria-describedby="notif-max-caisse-hint"
                            />
                            <div id="notif-max-caisse-hint" className={styles.mutedText}>
                              Une alerte sera affichée si le solde actuel dépasse ce montant.
                            </div>
                          </div>
                        </section>

                        <section className={styles.notificationGroup} aria-labelledby="notif-group-ecarts">
                          <div className={styles.notificationGroupHead}>
                            <h3 id="notif-group-ecarts">Régularisation des écarts de caisse</h3>
                            <p id="notif-group-ecarts-desc">
                              Un comptage physique ne remplace jamais le solde du logiciel : l’écart
                              constaté donne lieu à une opération identifiable — un encaissement s’il y a
                              excédent, une sortie s’il y a déficit. Ces deux postes reçoivent
                              l’imputation budgétaire correspondante. Sans eux, un écart ne peut pas être
                              régularisé (l’ouverture et la clôture restent possibles).
                            </p>
                          </div>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label htmlFor="notif-poste-excedent">Poste d’excédent de caisse (recette)</label>
                              <select
                                id="notif-poste-excedent"
                                value={notificationSettings.budget_poste_excedent_caisse_id ?? ''}
                                onChange={(e) =>
                                  setNotificationSettings({
                                    ...notificationSettings,
                                    budget_poste_excedent_caisse_id: e.target.value ? Number(e.target.value) : null,
                                  })
                                }
                                aria-describedby="notif-group-ecarts-desc"
                              >
                                <option value="">— Non configuré —</option>
                                {postesRecette.map((p) => (
                                  <option key={p.id} value={p.id}>{p.code} — {p.libelle}</option>
                                ))}
                              </select>
                            </div>
                            <div className={styles.field}>
                              <label htmlFor="notif-poste-deficit">Poste de déficit de caisse (dépense)</label>
                              <select
                                id="notif-poste-deficit"
                                value={notificationSettings.budget_poste_deficit_caisse_id ?? ''}
                                onChange={(e) =>
                                  setNotificationSettings({
                                    ...notificationSettings,
                                    budget_poste_deficit_caisse_id: e.target.value ? Number(e.target.value) : null,
                                  })
                                }
                                aria-describedby="notif-group-ecarts-desc"
                              >
                                <option value="">— Non configuré —</option>
                                {postesDepense.map((p) => (
                                  <option key={p.id} value={p.id}>{p.code} — {p.libelle}</option>
                                ))}
                              </select>
                            </div>
                          </div>
                        </section>
                      </div>

                      <div className={`${styles.formActions} ${styles.notificationActions}`}>
                        <button type="submit" className={styles.primaryBtn} disabled={savingNotificationSettings}>
                          {savingNotificationSettings ? 'Sauvegarde...' : 'Enregistrer'}
                        </button>
                      </div>
                    </form>

                    <section className={styles.notificationPanel} aria-labelledby="notif-rapports-title">
                      <div className={styles.notificationGroupHead}>
                        <h3 id="notif-rapports-title">Rapports planifiés</h3>
                        <p>Leurs boutons agissent immédiatement ; « Enregistrer » ne les concerne pas.</p>
                      </div>
                      <div className={styles.notificationReports}>
                        <div className={styles.notificationReport}>
                          <h4>Rapport hebdomadaire (lundi matin)</h4>
                          <ReportStatusCard
                            status={weeklyStatus}
                            variableActivation="WEEKLY_REPORT_ENABLED"
                            loading={weeklyStatusLoading}
                            running={weeklyReportRunning}
                            onRefresh={loadWeeklyStatus}
                            onRun={handleRunWeeklyReportNow}
                            hint={<>
                              L’envoi utilise le serveur SMTP de l’onglet Notifications email. Destinataire : l’e-mail du président,
                              à défaut celui du trésorier (sauf si <code className={styles.inlineCode}>WEEKLY_REPORT_TO</code>{' '}
                              est défini sur le serveur).
                            </>}
                          />
                        </div>

                        <div className={styles.notificationReport}>
                          <h4>Rapport mensuel (1er du mois)</h4>
                          <ReportStatusCard
                            status={monthlyStatus}
                            variableActivation="MONTHLY_TREASURY_REPORT_ENABLED"
                            loading={monthlyStatusLoading}
                            running={monthlyReportRunning}
                            onRefresh={loadMonthlyStatus}
                            onRun={handleRunMonthlyReportNow}
                            hint={<>
                              Trésorerie du mois écoulé, mêmes destinataires que le rapport hebdomadaire.
                            </>}
                          />
                        </div>
                      </div>
                    </section>
                  </div>
                </div>
              )}

      {generalSubTab === 'approbateurs' && (
      <div className={styles.section}>
        <div className={styles.sectionHeader}>
          <h2>Approbateurs de réquisitions</h2>
          <button onClick={() => setShowApproverForm(true)} className={styles.primaryBtn}>
            + Ajouter un approbateur
          </button>
        </div>

        <div className={styles.infoBox} style={{marginBottom: '20px', padding: '15px', background: '#eff6ff', borderLeft: '4px solid #3b82f6', borderRadius: '4px'}}>
          <p style={{margin: 0, fontSize: '14px', color: '#1e40af'}}>
            <strong>Important:</strong> Les approbateurs peuvent valider les réquisitions. Un utilisateur ne peut pas approuver sa propre réquisition.
          </p>
        </div>

        {showApproverForm && (
          <div className={styles.formCard}>
            <h3>Ajouter un approbateur</h3>
            <form onSubmit={handleAddApprover} className={styles.form}>
              <div className={styles.field}>
                <label>Sélectionner un utilisateur *</label>
                <select
                  value={selectedApproverId}
                  onChange={(e) => setSelectedApproverId(e.target.value)}
                  required
                >
                  <option value="">Choisir...</option>
                  {availableUsersForApprover.map(u => (
                    <option key={u.id} value={u.id}>
                      {u.prenom} {u.nom} ({u.email}) - {u.role}
                    </option>
                  ))}
                </select>
              </div>

              <div className={styles.formActions}>
                <button type="button" onClick={() => {
                  setShowApproverForm(false)
                  setSelectedApproverId('')
                }} className={styles.secondaryBtn}>
                  Annuler
                </button>
                <button type="submit" className={styles.primaryBtn}>
                  Ajouter
                </button>
              </div>
            </form>
          </div>
        )}

        <div className={styles.tableContainer}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th>Nom</th>
                <th>Email</th>
                <th>Rôle</th>
                <th>Statut</th>
                <th>Ajouté le</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {approvers.length === 0 ? (
                <tr>
                  <td colSpan={6} style={{textAlign: 'center', padding: '30px', color: '#9ca3af'}}>
                    Aucun approbateur configuré
                  </td>
                </tr>
              ) : (
                approvers.map((approver) => (
                  <tr key={approver.id}>
                    <td><strong>{approver.user?.prenom} {approver.user?.nom}</strong></td>
                    <td>{approver.user?.email}</td>
                    <td>
                      <span className={styles.badge}>
                        {users.find(u => u.id === approver.user_id)?.role}
                      </span>
                    </td>
                    <td>
                      <span className={approver.active ? styles.activeStatus : styles.inactiveStatus}>
                        {approver.active ? 'Actif' : 'Inactif'}
                      </span>
                    </td>
                    <td>{new Date(approver.added_at).toLocaleDateString('fr-FR')}</td>
                    <td>
                      <div style={{display: 'flex', gap: '8px'}}>
                        <button
                          onClick={() => toggleApprover(approver.id, approver.active)}
                          className={styles.actionBtn}
                        >
                          {approver.active ? 'Désactiver' : 'Activer'}
                        </button>
                        <button
                          onClick={() => removeApprover(approver.id)}
                          className={styles.actionBtn}
                          style={{background: '#fee2e2', color: '#dc2626'}}
                        >
                          Retirer
                        </button>
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
      )}

      {generalSubTab === 'encaissements' && (
        <div className={styles.section}>
          <div className={styles.sectionHeader}>
            <h2>Encaissements</h2>
            <span className={styles.mutedText}>Tarifs : libellé, montant, poste</span>
          </div>
          <div className={`${styles.formCard} ${styles.wideCard}`}>
            <EncaissementTarifsSettings canEdit={canEditSettings} />
          </div>
        </div>
      )}

      {generalSubTab === 'devise' && printSettings && (
      <div className={styles.section}>
        <div className={styles.sectionHeader}>
          <h2>Devise</h2>
          <span className={styles.mutedText}>
            Mise à jour: {printSettings.updated_at ? new Date(printSettings.updated_at).toLocaleString('fr-FR') : '-'}
          </span>
        </div>
        <div className={styles.settingsCard}>
          <div className={styles.cardHeader}>
            <h2>Régie financière</h2>
            <span className={styles.mutedText}>
              Devise, taux et exercice actif
            </span>
          </div>
          <div className={styles.formGrid}>
            <div className={styles.field}>
              <label>Devise pivot</label>
              <select
                value={printSettings.default_currency || 'USD'}
                onChange={(e) => setPrintSettings({ ...printSettings, default_currency: e.target.value })}
              >
                <option value="USD">USD ($)</option>
                <option value="CDF">CDF (FC)</option>
                <option value="EUR">EUR (€)</option>
                <option value="XOF">XOF (CFA)</option>
              </select>
            </div>
            <div className={styles.field}>
              <label>Devise secondaire</label>
              <select
                value={printSettings.secondary_currency || 'CDF'}
                onChange={(e) => setPrintSettings({ ...printSettings, secondary_currency: e.target.value })}
              >
                <option value="CDF">CDF (FC)</option>
                <option value="USD">USD ($)</option>
                <option value="EUR">EUR (€)</option>
                <option value="XOF">XOF (CFA)</option>
              </select>
            </div>
            <div className={styles.field}>
              <label>Base USD (1 USD = X CDF)</label>
              <input
                type="number"
                step="0.01"
                value={printSettings.exchange_rate_cdf ?? printSettings.exchange_rate ?? 0}
                onChange={(e) =>
                  setPrintSettings({ ...printSettings, exchange_rate_cdf: Number(e.target.value) })
                }
              />
            </div>
            <div className={styles.field}>
              <label>Base USD (1 USD = X EUR)</label>
              <input
                type="number"
                step="0.0001"
                value={printSettings.exchange_rate_eur ?? 0}
                onChange={(e) =>
                  setPrintSettings({ ...printSettings, exchange_rate_eur: Number(e.target.value) })
                }
              />
            </div>
            <div className={styles.field}>
              <label>Base USD (1 USD = X CFA)</label>
              <input
                type="number"
                step="0.01"
                value={printSettings.exchange_rate_xof ?? 0}
                onChange={(e) =>
                  setPrintSettings({ ...printSettings, exchange_rate_xof: Number(e.target.value) })
                }
              />
            </div>
            <div className={styles.field}>
              <label>Exercice actif</label>
              <select
                value={printSettings.fiscal_year || 2026}
                onChange={(e) => setPrintSettings({ ...printSettings, fiscal_year: Number(e.target.value) })}
              >
                {budgetExercises.length === 0 && <option value={printSettings.fiscal_year || 2026}>Aucun exercice</option>}
                {budgetExercises.map((ex) => (
                  <option key={ex.annee} value={ex.annee}>
                    {ex.annee} {ex.statut ? `· ${ex.statut}` : ''}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div className={styles.formActions}>
            <button
              type="button"
              className={styles.primaryBtn}
              disabled={savingPrintSettings}
              onClick={() =>
                saveSettingsSection('Régie financière', {
                  default_currency: printSettings.default_currency,
                  secondary_currency: printSettings.secondary_currency,
                  exchange_rate: printSettings.exchange_rate_cdf ?? printSettings.exchange_rate,
                  exchange_rate_cdf: printSettings.exchange_rate_cdf ?? printSettings.exchange_rate,
                  exchange_rate_eur: printSettings.exchange_rate_eur,
                  exchange_rate_xof: printSettings.exchange_rate_xof,
                  fiscal_year: printSettings.fiscal_year,
                })
              }
            >
              {savingPrintSettings ? 'Sauvegarde...' : 'Enregistrer'}
            </button>
          </div>
        </div>
      </div>
      )}

      {generalSubTab === 'logs' && (
      <div className={styles.section}>
        <div className={styles.sectionHeader}>
          <h2>Historique des modifications budgétaires</h2>
        </div>
        {logsLoading ? (
          <div className={styles.loading}>Chargement des logs...</div>
        ) : budgetLogs.length === 0 ? (
          <div className={styles.emptyState}>Aucune modification récente.</div>
        ) : (
          <div className={styles.tableContainer}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Action</th>
                  <th>Champ</th>
                  <th>Ancien</th>
                  <th>Nouveau</th>
                  <th>Utilisateur</th>
                </tr>
              </thead>
              <tbody>
                {budgetLogs.slice(0, 50).map((log: any) => (
                  <tr key={log.id}>
                    <td>{log.created_at ? new Date(log.created_at).toLocaleString('fr-FR') : '-'}</td>
                    <td>{log.action}</td>
                    <td>{log.field_name}</td>
                    <td>{log.old_value ?? '-'}</td>
                    <td>{log.new_value ?? '-'}</td>
                    <td>{log.user_name ? `${log.user_name} (${log.user_role || '-'})` : log.user_id ?? '-'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      )}
        </div>
      )}
      {generalSubTab === 'banques' && (
        <div className={styles.section}>
          <BankSettings />
        </div>
      )}
      {generalSubTab === 'projets' && (
        <div className={styles.section}>
          <ProjectActivitySettings />
        </div>
      )}
      {generalSubTab === 'comptabilite' && tenantSettings && (
        <div className={styles.section}>
          <div className={styles.sectionHeader}>
            <h2>Mode d’intégration comptable</h2>
            <p>Ce réglage s’applique uniquement à cette organisation et aux nouvelles opérations.</p>
          </div>
          <div className={styles.formCard}>
            <div className={styles.settingsGrid}>
              {[
                {
                  value: 'disabled',
                  title: 'Désactivée',
                  desc: 'Les opérations financières sont enregistrées sans générer d’écriture comptable.',
                },
                {
                  value: 'manual',
                  title: 'Saisie manuelle',
                  desc: 'Les comptables enregistrent manuellement les écritures. Les mappings restent facultatifs.',
                },
                {
                  value: 'automatic',
                  title: 'Automatique',
                  desc: 'Les écritures sont générées automatiquement. Les mappings comptables deviennent obligatoires.',
                },
              ].map((option) => (
                <label key={option.value} className={styles.settingsCard}>
                  <div className={styles.fieldRow} style={{ alignItems: 'flex-start' }}>
                    <input
                      type="radio"
                      name="accounting_integration_mode"
                      value={option.value}
                      checked={tenantSettings.accounting_integration_mode === option.value}
                      onChange={() =>
                        setTenantSettings({
                          ...tenantSettings,
                          accounting_integration_mode: option.value as TenantSettings['accounting_integration_mode'],
                        })
                      }
                    />
                    <div>
                      <h3 style={{ marginTop: 0 }}>{option.title}</h3>
                      <p>{option.desc}</p>
                    </div>
                  </div>
                </label>
              ))}
            </div>
            {tenantSettings.accounting_integration_mode === 'automatic' && (accountingUnmappedCount || 0) > 0 && (
              <div className={styles.warningBox}>
                {accountingUnmappedCount} élément(s) ne disposent pas encore de mapping comptable. Le mode automatique peut bloquer les opérations qui les utilisent.
              </div>
            )}
            <div className={styles.field}>
              <label>Motif du changement (optionnel)</label>
              <textarea
                rows={2}
                value={accountingMotif}
                onChange={(e) => setAccountingMotif(e.target.value)}
                placeholder="Ex. validation du responsable comptable"
              />
            </div>
            <div className={styles.formActions}>
              <button
                type="button"
                className={styles.primaryBtn}
                onClick={saveAccountingIntegrationMode}
                disabled={savingTenantSettings}
              >
                {savingTenantSettings ? 'Sauvegarde...' : 'Enregistrer le mode comptable'}
              </button>
            </div>
          </div>
        </div>
      )}
      {activeTab === 'general' && generalSubTab === 'identite' && (
        <div className={styles.section}>
              {printSettings && (
                <div className={styles.settingsGrid}>
                  <div className={styles.settingsCard}>
                    <div className={styles.cardHeader}>
                      <h2>Identité visuelle</h2>
                      <span className={styles.mutedText}>Nom officiel + logo</span>
                    </div>
                    <div className={styles.formGrid}>
                      <div className={styles.field}>
                        <label>Nom de l'organisation</label>
                        <input
                          type="text"
                          value={printSettings.organization_name}
                          onChange={(e) => setPrintSettings({ ...printSettings, organization_name: e.target.value })}
                        />
                      </div>
                      <div className={styles.field}>
                        <label>Sous-titre</label>
                        <input
                          type="text"
                          value={printSettings.organization_subtitle}
                          onChange={(e) => setPrintSettings({ ...printSettings, organization_subtitle: e.target.value })}
                        />
                      </div>
                      <div className={styles.field}>
                        <label>Logo (URL)</label>
                        <input
                          type="text"
                          value={printSettings.logo_url || ''}
                          onChange={(e) => setPrintSettings({ ...printSettings, logo_url: e.target.value })}
                          placeholder="https://.../logo.png"
                        />
                      </div>
                      <div className={styles.field}>
                        <label>Upload logo</label>
                        <label className={styles.uploadBox}>
                          <input
                            type="file"
                            accept="image/png,image/jpeg,image/webp"
                            onChange={(e) => {
                              const file = e.target.files?.[0]
                              if (file) handleUploadAsset('logo', file)
                            }}
                            disabled={uploadingAsset === 'logo'}
                          />
                          <span>{uploadingAsset === 'logo' ? 'Envoi...' : 'Glisser-déposer ou choisir un fichier'}</span>
                        </label>
                      </div>
                      <div className={styles.field}>
                        <label>Afficher le logo</label>
                        <label className={styles.checkboxField}>
                          <input
                            type="checkbox"
                            checked={printSettings.show_header_logo}
                            onChange={(e) => setPrintSettings({ ...printSettings, show_header_logo: e.target.checked })}
                          />
                          Activer
                        </label>
                      </div>
                      <div className={styles.field}>
                        <label>Cachet (URL)</label>
                        <input
                          type="text"
                          value={printSettings.stamp_url || ''}
                          onChange={(e) => setPrintSettings({ ...printSettings, stamp_url: e.target.value })}
                          placeholder="https://.../cachet.png"
                        />
                      </div>
                      <div className={styles.field}>
                        <label>Upload cachet</label>
                        <label className={styles.uploadBox}>
                          <input
                            type="file"
                            accept="image/png,image/jpeg,image/webp"
                            onChange={(e) => {
                              const file = e.target.files?.[0]
                              if (file) handleUploadAsset('stamp', file)
                            }}
                            disabled={uploadingAsset === 'stamp'}
                          />
                          <span>{uploadingAsset === 'stamp' ? 'Envoi...' : 'Glisser-déposer ou choisir un fichier'}</span>
                        </label>
                      </div>
                    </div>
                    <div className={styles.formActions}>
                      <button
                        type="button"
                        className={styles.primaryBtn}
                        disabled={savingPrintSettings}
                        onClick={() =>
                          saveSettingsSection('Identité', {
                            organization_name: printSettings.organization_name,
                            organization_subtitle: printSettings.organization_subtitle,
                            logo_url: printSettings.logo_url,
                            show_header_logo: printSettings.show_header_logo,
                          })
                        }
                      >
                        {savingPrintSettings ? 'Sauvegarde...' : 'Enregistrer'}
                      </button>
                    </div>
                  </div>

                </div>
              )}
        </div>
      )}

      {activeTab === 'general' && generalSubTab === 'impression' && (
              <div className={styles.section}>
                <div className={styles.sectionHeader}>
                  <h2>Centre de paramétrage d'impression</h2>
                </div>

                {printSettings && (
                  <div className={styles.formCard}>
                    <div className={styles.printTabs}>
                      <button
                        type="button"
                        className={`${styles.printTab} ${printTab === 'recus' ? styles.printTabActive : ''}`}
                        onClick={() => setPrintTab('recus')}
                      >
                        Notes de débit
                      </button>
                      <button
                        type="button"
                        className={`${styles.printTab} ${printTab === 'requisitions' ? styles.printTabActive : ''}`}
                        onClick={() => setPrintTab('requisitions')}
                      >
                        Réquisitions
                      </button>
                      <button
                        type="button"
                        className={`${styles.printTab} ${printTab === 'sorties' ? styles.printTabActive : ''}`}
                        onClick={() => setPrintTab('sorties')}
                      >
                        Sorties de fonds
                      </button>
                      <button
                        type="button"
                        className={`${styles.printTab} ${printTab === 'transport' ? styles.printTabActive : ''}`}
                        onClick={() => setPrintTab('transport')}
                      >
                        Transport
                      </button>
                      <button
                        type="button"
                        className={`${styles.printTab} ${printTab === 'general' ? styles.printTabActive : ''}`}
                        onClick={() => setPrintTab('general')}
                      >
                        Général
                      </button>
                    </div>

                    <form onSubmit={handleSavePrintSettings} className={styles.form}>
                      {printTab === 'recus' && (
                        <div className={styles.tabPanel}>
                          <h3>Paramètres des notes de débit</h3>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Libellé signature</label>
                              <input
                                type="text"
                                value={printSettings.recu_label_signature || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, recu_label_signature: e.target.value })
                                }
                                placeholder="Ex: Cachet & Signature"
                              />
                            </div>
                            <div className={styles.field}>
                              <label>Nom du signataire</label>
                              <input
                                type="text"
                                value={printSettings.recu_nom_signataire || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, recu_nom_signataire: e.target.value })
                                }
                                placeholder="Ex: Esther BIMPE"
                              />
                            </div>
                          </div>
                          <div className={styles.checkboxField}>
                            <label>
                              <input
                                type="checkbox"
                                checked={printSettings.show_footer_signature}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, show_footer_signature: e.target.checked })
                                }
                              />
                              Afficher la zone de cachet
                            </label>
                          </div>
                        </div>
                      )}

                      {printTab === 'sorties' && (
                        <div className={styles.tabPanel}>
                          <h3>Paramètres des sorties de caisse</h3>
                          <div style={{ background: '#f0f9ff', border: '1px solid #bae6fd', borderRadius: '8px', padding: '10px 12px', marginBottom: '14px', fontSize: '13px', color: '#0c4a6e' }}>
                            <strong>Deux bons de sortie distincts</strong> :<br />
                            • <strong>Bon sur réquisition</strong> (réquisition, remboursement de transport, recette à identifier) : l'autorité a déjà validé en amont. Par défaut, le bon porte deux signatures, Bénéficiaire à gauche et Caissier à droite, et au-dessus un cadre <em>« Autorisé par le Bureau »</em> avec la mention « Bon découlant de la réquisition N° … du … » (les noms restent dans le circuit de validation). Vous pouvez choisir ci-dessous de faire signer aussi l'autorité (bloc 3).<br />
                            • <strong>Bon de sortie directe</strong> : sans réquisition, la signature de l'autorité <em>est</em> l'autorisation. Titre et cadre en orange, mention d'avertissement, cachet humide obligatoire. Réglages dans la section dédiée plus bas.
                          </div>
                          <h4 style={{ margin: '4px 0 8px', color: '#334155' }}>Bon sur réquisition — preuve de l'autorisation</h4>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Le bon porte…</label>
                              <select
                                value={printSettings.sortie_req_autorisation || 'mention'}
                                onChange={(e) =>
                                  setPrintSettings({
                                    ...printSettings,
                                    sortie_req_autorisation: e.target.value as PrintSettings['sortie_req_autorisation'],
                                  })
                                }
                              >
                                <option value="mention">La mention « Autorisé par » — 2 signatures (Bénéficiaire, Caissier)</option>
                                <option value="mention_et_signature">La mention et le visa de l'autorité — 3 signatures</option>
                                <option value="signature">La signature de l'autorité seule — 3 signatures</option>
                              </select>
                              <small style={{ fontSize: '12px', color: '#6b7280', display: 'block', marginTop: '4px' }}>
                                {(printSettings.sortie_req_autorisation || 'mention') === 'mention'
                                  ? "L'autorisation donnée en amont suffit : aucune signature de l'autorité sur le bon."
                                  : (printSettings.sortie_req_autorisation === 'signature'
                                    ? "L'autorité signe le bon (bloc 3 ci-dessous) ; pas de mention « Autorisé par »."
                                    : "La mention rappelle l'autorisation ; l'autorité appose en plus son visa et son cachet (bloc 3 ci-dessous).")}
                                {' '}Sans circuit de validation connu, l'autorité signe toujours.
                              </small>
                            </div>
                            <div className={styles.field}>
                              <label>Mention « Autorisé par »</label>
                              <input
                                type="text"
                                maxLength={200}
                                disabled={printSettings.sortie_req_autorisation === 'signature'}
                                value={printSettings.sortie_autorise_par ?? ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, sortie_autorise_par: e.target.value })
                                }
                                placeholder="LE BUREAU"
                              />
                              <small style={{ fontSize: '12px', color: '#6b7280', display: 'block', marginTop: '4px' }}>Instance qui a autorisé en amont. Vide = LE BUREAU.</small>
                            </div>
                          </div>
                          <h4 style={{ margin: '14px 0 8px', color: '#334155' }}>Libellés des cadres de signature</h4>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Bloc 1 · Bénéficiaire — libellé</label>
                              <input
                                type="text"
                                value={printSettings.sortie_sig_label_1 || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, sortie_sig_label_1: e.target.value })
                                }
                                placeholder="Ex: BÉNÉFICIAIRE"
                              />
                              <small style={{ fontSize: '12px', color: '#6b7280', display: 'block', marginTop: '4px' }}>Nom du bénéficiaire rempli automatiquement.</small>
                            </div>
                            <div className={styles.field}>
                              <label>Bloc 2 · Caissier — libellé</label>
                              <input
                                type="text"
                                value={printSettings.sortie_sig_label_2 || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, sortie_sig_label_2: e.target.value })
                                }
                                placeholder="Ex: CAISSIER"
                              />
                              <small style={{ fontSize: '12px', color: '#6b7280', display: 'block', marginTop: '4px' }}>Nom du caissier (exécutant) rempli automatiquement.</small>
                            </div>
                          </div>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Bloc 3 · Autorité — libellé (paramétrable)</label>
                              <input
                                type="text"
                                value={printSettings.sortie_sig_label_3 || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, sortie_sig_label_3: e.target.value })
                                }
                                placeholder="Ex: SECRÉTAIRE EXÉCUTIF"
                              />
                              <small style={{ fontSize: '12px', color: '#6b7280', display: 'block', marginTop: '4px' }}>Choisissez le rôle (Secrétaire Exécutif, Comptable…). Sur un bon sur réquisition, ce cadre n'apparaît que si l'autorité signe (voir le choix ci-dessus) ou si aucun circuit de validation n'est connu.</small>
                            </div>
                            <div className={styles.field}>
                              <label>Bloc 3 · Autorité — nom du signataire</label>
                              <input
                                type="text"
                                value={printSettings.sortie_nom_signataire || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, sortie_nom_signataire: e.target.value })
                                }
                                placeholder="Ex: Esther BIMPE"
                              />
                              <small style={{ fontSize: '12px', color: '#6b7280', display: 'block', marginTop: '4px' }}>Nom affiché sous le libellé du bloc 3.</small>
                            </div>
                          </div>
                          <h4 style={{ margin: '14px 0 8px', color: '#c2410c' }}>Bon de sortie directe — signature de l'autorité</h4>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Autorité — libellé du cadre</label>
                              <input
                                type="text"
                                value={printSettings.sortie_directe_label_autorite || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, sortie_directe_label_autorite: e.target.value })
                                }
                                placeholder="Ex: LE SECRÉTAIRE EXÉCUTIF"
                              />
                            </div>
                            <div className={styles.field}>
                              <label>Autorité — nom du titulaire</label>
                              <input
                                type="text"
                                value={printSettings.sortie_directe_nom_autorite || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, sortie_directe_nom_autorite: e.target.value })
                                }
                                placeholder="Vide = nom du Secrétaire exécutif"
                              />
                            </div>
                          </div>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Intérimaire (signe « P.O. »)</label>
                              <input
                                type="text"
                                value={printSettings.sortie_directe_nom_interim || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, sortie_directe_nom_interim: e.target.value })
                                }
                                placeholder="Laisser vide hors intérim"
                              />
                              <small style={{ fontSize: '12px', color: '#6b7280', display: 'block', marginTop: '4px' }}>Renseigné, il remplace le titulaire sur le bon. À vider au retour du titulaire.</small>
                            </div>
                            <div className={styles.field}>
                              <label>Mention d'avertissement</label>
                              <input
                                type="text"
                                maxLength={300}
                                value={printSettings.sortie_directe_mention || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, sortie_directe_mention: e.target.value })
                                }
                                placeholder="Sortie hors réquisition — valable uniquement revêtue de la signature et du cachet de l'Autorité."
                              />
                            </div>
                          </div>
                          <h4 style={{ margin: '14px 0 8px', color: '#334155' }}>Cachet / pied de page</h4>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Libellé cachet & signature (pied de page)</label>
                              <input
                                type="text"
                                value={printSettings.sortie_label_signature || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, sortie_label_signature: e.target.value })
                                }
                                placeholder="Ex: Cachet & signature"
                              />
                            </div>
                            <div className={styles.field}>
                              <label>Texte sous les cadres (sorties)</label>
                              <input
                                type="text"
                                value={printSettings.sortie_sig_hint || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, sortie_sig_hint: e.target.value })
                                }
                                placeholder="Ex: Signature & date"
                              />
                            </div>
                          </div>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>URL de validation QR (sorties)</label>
                              <input
                                type="text"
                                value={printSettings.sortie_qr_base_url || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, sortie_qr_base_url: e.target.value })
                                }
                                placeholder="Ex: https://audit.onec-cpk.cd/verify?ref="
                              />
                            </div>
                            <div className={styles.field}>
                              <label>Texte filigrane (sorties)</label>
                              <input
                                type="text"
                                value={printSettings.sortie_watermark_text || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, sortie_watermark_text: e.target.value })
                                }
                                placeholder="Ex: PAYÉ"
                              />
                            </div>
                          </div>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Opacité filigrane (0 à 1)</label>
                              <input
                                type="number"
                                min="0"
                                max="1"
                                step="0.05"
                                value={printSettings.sortie_watermark_opacity ?? 0.15}
                                onChange={(e) =>
                                  setPrintSettings({
                                    ...printSettings,
                                    sortie_watermark_opacity: Number(e.target.value)
                                  })
                                }
                              />
                            </div>
                            <div className={styles.field} />
                          </div>
                          <div className={styles.checkboxField}>
                            <label>
                              <input
                                type="checkbox"
                                checked={printSettings.show_sortie_qr}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, show_sortie_qr: e.target.checked })
                                }
                              />
                              Afficher le QR Code de validation
                            </label>
                          </div>
                          <div className={styles.checkboxField}>
                            <label>
                              <input
                                type="checkbox"
                                checked={printSettings.show_sortie_watermark}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, show_sortie_watermark: e.target.checked })
                                }
                              />
                              Afficher le filigrane de sécurité
                            </label>
                          </div>
                        </div>
                      )}

                      {printTab === 'requisitions' && (
                        <div className={styles.tabPanel}>
                          <h3>Paramètres des réquisitions</h3>
                          <div className={styles.field}>
                            <label>Titre officiel</label>
                            <input
                              type="text"
                              value={printSettings.req_titre_officiel || ''}
                              onChange={(e) =>
                                setPrintSettings({ ...printSettings, req_titre_officiel: e.target.value })
                              }
                              placeholder="Ex: RÉQUISITION DE FONDS"
                            />
                          </div>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Libellé gauche</label>
                              <input
                                type="text"
                                value={printSettings.req_label_gauche || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, req_label_gauche: e.target.value })
                                }
                                placeholder="Ex: Établi par"
                              />
                            </div>
                            <div className={styles.field}>
                              <label>Nom gauche</label>
                              <input
                                type="text"
                                value={printSettings.req_nom_gauche || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, req_nom_gauche: e.target.value })
                                }
                                placeholder="Nom / Fonction"
                              />
                            </div>
                          </div>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Libellé droite</label>
                              <input
                                type="text"
                                value={printSettings.req_label_droite || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, req_label_droite: e.target.value })
                                }
                                placeholder="Ex: Approuvé par"
                              />
                            </div>
                            <div className={styles.field}>
                              <label>Nom droite</label>
                              <input
                                type="text"
                                value={printSettings.req_nom_droite || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, req_nom_droite: e.target.value })
                                }
                                placeholder="Nom / Fonction"
                              />
                            </div>
                          </div>
                          <h4 className={styles.subsectionTitle}>Secrétaire exécutif</h4>
                          <p className={styles.fieldHint}>
                            Emplacement de signature réservé au Secrétaire exécutif, au-dessus des
                            signatures statutaires. Ce paramétrage vaut aussi pour l&apos;état de frais
                            de transport. Laissé vide, le bon imprime le nom de l&apos;examinateur de
                            la réquisition, sinon une ligne vierge à signer.
                          </p>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Libellé</label>
                              <input
                                type="text"
                                value={printSettings.secretaire_executif_label || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, secretaire_executif_label: e.target.value })
                                }
                                placeholder="Ex: Le Secrétaire exécutif"
                              />
                            </div>
                            <div className={styles.field}>
                              <label>Nom</label>
                              <input
                                type="text"
                                value={printSettings.secretaire_executif_nom || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, secretaire_executif_nom: e.target.value })
                                }
                                placeholder="Nom du titulaire en poste"
                              />
                            </div>
                          </div>
                        </div>
                      )}

                      {printTab === 'transport' && (
                        <div className={styles.tabPanel}>
                          <h3>Paramètres des transports</h3>
                          <div className={styles.field}>
                            <label>Titre officiel</label>
                            <input
                              type="text"
                              value={printSettings.trans_titre_officiel || ''}
                              onChange={(e) =>
                                setPrintSettings({ ...printSettings, trans_titre_officiel: e.target.value })
                              }
                              placeholder="Ex: ÉTAT DE FRAIS DE DÉPLACEMENT"
                            />
                          </div>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Libellé gauche</label>
                              <input
                                type="text"
                                value={printSettings.trans_label_gauche || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, trans_label_gauche: e.target.value })
                                }
                                placeholder="Ex: Vu par la Trésorière"
                              />
                            </div>
                            <div className={styles.field}>
                              <label>Nom gauche</label>
                              <input
                                type="text"
                                value={printSettings.trans_nom_gauche || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, trans_nom_gauche: e.target.value })
                                }
                                placeholder="Ex: Esther BIMPE"
                              />
                            </div>
                          </div>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Libellé droite</label>
                              <input
                                type="text"
                                value={printSettings.trans_label_droite || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, trans_label_droite: e.target.value })
                                }
                                placeholder="Ex: Approuvé par"
                              />
                            </div>
                            <div className={styles.field}>
                              <label>Nom droite</label>
                              <input
                                type="text"
                                value={printSettings.trans_nom_droite || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, trans_nom_droite: e.target.value })
                                }
                                placeholder="Nom / Fonction"
                              />
                            </div>
                          </div>
                        </div>
                      )}

                      {printTab === 'general' && (
                        <div className={styles.tabPanel}>
                          <h3>Paramètres généraux</h3>
                          <div className={styles.field}>
                            <label>Pied de page légal</label>
                            <textarea
                              value={printSettings.pied_de_page_legal || ''}
                              onChange={(e) =>
                                setPrintSettings({ ...printSettings, pied_de_page_legal: e.target.value })
                              }
                              rows={2}
                            />
                          </div>
                          <div className={styles.checkboxField}>
                            <label>
                              <input
                                type="checkbox"
                                checked={printSettings.afficher_qr_code}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, afficher_qr_code: e.target.checked })
                                }
                              />
                              Afficher le QR code sur les documents
                            </label>
                          </div>

                          <h3>Informations de contact</h3>
                          <div className={styles.field}>
                            <label>Adresse</label>
                            <input
                              type="text"
                              value={printSettings.address || ''}
                              onChange={(e) => setPrintSettings({ ...printSettings, address: e.target.value })}
                              placeholder="Adresse complète"
                            />
                          </div>

                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Téléphone</label>
                              <input
                                type="text"
                                value={printSettings.phone || ''}
                                onChange={(e) => setPrintSettings({ ...printSettings, phone: e.target.value })}
                                placeholder="+243 XX XXX XXXX"
                              />
                            </div>
                            <div className={styles.field}>
                              <label>Email</label>
                              <input
                                type="email"
                                value={printSettings.email || ''}
                                onChange={(e) => setPrintSettings({ ...printSettings, email: e.target.value })}
                                placeholder="contact@example.com"
                              />
                            </div>
                          </div>

                          <div className={styles.field}>
                            <label>Site web</label>
                            <input
                              type="text"
                              value={printSettings.website || ''}
                              onChange={(e) => setPrintSettings({ ...printSettings, website: e.target.value })}
                              placeholder="www.example.com"
                            />
                          </div>

                          <h3>Informations de paiement</h3>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Nom de la banque</label>
                              <input
                                type="text"
                                value={printSettings.bank_name || ''}
                                onChange={(e) => setPrintSettings({ ...printSettings, bank_name: e.target.value })}
                                placeholder="Ex: BCDC, Rawbank, etc."
                              />
                            </div>
                            <div className={styles.field}>
                              <label>Numéro de compte bancaire</label>
                              <input
                                type="text"
                                value={printSettings.bank_account || ''}
                                onChange={(e) => setPrintSettings({ ...printSettings, bank_account: e.target.value })}
                                placeholder="Numéro de compte"
                              />
                            </div>
                          </div>

                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Service Mobile Money</label>
                              <input
                                type="text"
                                value={printSettings.mobile_money_name || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, mobile_money_name: e.target.value })
                                }
                                placeholder="Ex: M-PESA, Orange Money, Airtel Money"
                              />
                            </div>
                            <div className={styles.field}>
                              <label>Numéro Mobile Money</label>
                              <input
                                type="text"
                                value={printSettings.mobile_money_number || ''}
                                onChange={(e) =>
                                  setPrintSettings({ ...printSettings, mobile_money_number: e.target.value })
                                }
                                placeholder="+243 XX XXX XXXX"
                              />
                            </div>
                          </div>

                          <h3>Format d'impression</h3>
                          <div className={styles.fieldRow}>
                            <div className={styles.field}>
                              <label>Format papier par défaut</label>
                              <select
                                value={printSettings.paper_format || 'A5'}
                                onChange={(e) => setPrintSettings({ ...printSettings, paper_format: e.target.value })}
                              >
                                <option value="A4">A4 (210 × 297 mm)</option>
                                <option value="A5">A5 (148 × 210 mm)</option>
                              </select>
                            </div>
                            <div className={styles.checkboxField}>
                              <label>
                                <input
                                  type="checkbox"
                                  checked={printSettings.compact_header}
                                  onChange={(e) =>
                                    setPrintSettings({ ...printSettings, compact_header: e.target.checked })
                                  }
                                />
                                En-tête compact (meilleur pour A5)
                              </label>
                            </div>
                          </div>
                        </div>
                      )}

                      <div className={styles.formActions}>
                        <button type="submit" className={styles.primaryBtn} disabled={savingPrintSettings}>
                          {savingPrintSettings ? 'Sauvegarde...' : 'Sauvegarder les paramètres'}
                        </button>
                      </div>
                    </form>
                  </div>
                )}
              </div>
          )}
        </div>
      </div>
      <ConfirmModal
        isOpen={confirmResetPassword.show}
        onConfirm={executeResetPassword}
        onCancel={() => setConfirmResetPassword({ show: false, user: null })}
        title="Réinitialiser le mot de passe"
        message={`Êtes-vous sûr de vouloir réinitialiser le mot de passe de ${confirmResetPassword.user?.prenom} ${confirmResetPassword.user?.nom} ?\n\nLe mot de passe sera réinitialisé (défini côté serveur).\n\nL'utilisateur devra le changer à la prochaine connexion.`}
        confirmText="OK"
        cancelText="Annuler"
        type="warning"
      />
    </div>
  )
}

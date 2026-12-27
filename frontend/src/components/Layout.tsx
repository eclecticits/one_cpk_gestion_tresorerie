import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { demarrerTempsReel } from '../lib/tempsReel'
import { Outlet, Link, useLocation, useNavigate } from 'react-router-dom'
import { getCashForecast, type CashForecast } from '../api/ai'
import { useAuth } from '../contexts/AuthContext'
import { usePermissions } from '../hooks/usePermissions'
import { useMobile } from '../hooks/useMobile'
import { useApp, detectAppFromPath } from '../contexts/AppContext'
import ChangePasswordModal from './ChangePasswordModal'
import OnecMind from './OnecMind'
import BillingAlert from './BillingAlert'
import MobileBottomNav from './MobileBottomNav'
import WaterFlow from './WaterFlow'
import { useAlerteAValider } from '../hooks/useAlerteAValider'
import { jouer, reglerSons, sonsActifs } from '../lib/sons'
import AppSwitcher from './AppSwitcher'
import {
  clearImpersonationReturnToken,
  getImpersonationReturnToken,
  setAccessToken,
} from '../lib/apiClient'
import { setTenantOverride, getPortalOrigin, isTenantSubdomainHost } from '../utils/tenant'
import { useOrganisationSettings } from '../contexts/OrganisationSettingsContext'
import styles from './Layout.module.css'
import {
  AlertTriangle,
  BookOpenCheck,
  Briefcase,
  Building2,
  Bot,
  Calendar,
  CalendarDays,
  ChevronDown,
  CircleDollarSign,
  Clock,
  Cog,
  Download,
  FileBarChart2,
  FileText,
  FolderKanban,
  FolderOpen,
  Inbox,
  GitCompare,
  Hourglass,
  Landmark,
  Link2,
  Layers,
  LayoutDashboard,
  LayoutList,
  LogOut,
  PanelLeft,
  PanelLeftClose,
  Receipt,
  Send,
  Settings2,
  Stamp,
  ArrowLeftRight,
  ShieldCheck,
  Scale,
  SlidersHorizontal,
  Upload,
  UserCog,
  Users,
  Wallet,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react'

interface NavItem {
  path?: string
  label: string
  permission: string | string[]
  icon: React.ReactNode
  subItems?: NavItem[]
  matchPathPrefixes?: string[]
  matchSearches?: string[]
  superAdminOnly?: boolean
}

const TREASURY_NAV: NavItem[] = [
  { path: '/', label: 'Tableau de bord', permission: 'dashboard', icon: <LayoutDashboard size={18} /> },
  {
    label: 'Trésorerie',
    permission: ['espace_caisse', 'espace_banque'],
    icon: <Wallet size={18} />,
    subItems: [
      { path: '/tresorerie/caisse', label: 'Caisse', permission: 'espace_caisse', icon: <Wallet size={16} />, matchPathPrefixes: ['/tresorerie/caisse'] },
      { path: '/tresorerie/banque', label: 'Banque', permission: 'espace_banque', icon: <Landmark size={16} />, matchPathPrefixes: ['/tresorerie/banque'] },
    ],
  },
  {
    label: 'Réquisitions',
    permission: 'requisitions',
    icon: <Receipt size={18} />,
    subItems: [
      { path: '/requisitions', label: 'Réquisitions classiques', permission: 'requisitions', icon: <Receipt size={16} /> },
      { path: '/requisitions/sortie-directe', label: 'Sortie directe programmée', permission: ['sorties_fonds', 'can_direct_disbursement'], icon: <Wallet size={16} /> },
      { path: '/remboursement-transport', label: 'Remboursement frais transport', permission: 'remboursement_transport', icon: <Wallet size={16} /> },
      { path: '/requisitions-ocr', label: 'Analyse PDF réquisitions', permission: 'requisitions_ocr', icon: <FileText size={16} /> },
    ],
  },
  {
    label: 'Validation',
    permission: 'validation',
    icon: <ShieldCheck size={18} />,
    subItems: [
      { path: '/validation', label: 'Validation', permission: 'validation', icon: <Send size={16} /> },
      { path: '/validation/examens', label: "Dossiers d'examen", permission: 'validation_examens', icon: <FileText size={16} /> },
    ],
  },
  { path: '/budget', label: 'Budget', permission: 'budget', icon: <FileBarChart2 size={18} /> },
  {
    label: 'Rapports',
    permission: 'rapports',
    icon: <FileBarChart2 size={18} />,
    subItems: [
      { path: '/rapports/synthese', label: "Vue d'ensemble", permission: 'rapports', icon: <LayoutDashboard size={16} /> },
      { path: '/rapports/journal', label: 'Journal de trésorerie', permission: 'rapports', icon: <LayoutList size={16} /> },
      { path: '/rapports/encaissements', label: 'Encaissements', permission: 'rapports', icon: <CircleDollarSign size={16} /> },
      { path: '/rapports/sorties', label: 'Sorties de fonds', permission: 'rapports', icon: <Wallet size={16} /> },
      { path: '/rapports/requisitions', label: 'Réquisitions', permission: 'rapports', icon: <Receipt size={16} /> },
      { path: '/rapports/annuel', label: 'Synthèse annuelle', permission: 'rapports', icon: <CalendarDays size={16} /> },
      { path: '/rapports/projets', label: 'Projets & activités', permission: 'rapports', icon: <FolderKanban size={16} /> },
    ],
  },
  {
    label: 'Experts-Comptables',
    permission: 'experts_comptables',
    icon: <UserCog size={18} />,
    subItems: [
      { path: '/experts-comptables', label: 'Liste des experts', permission: 'experts_comptables', icon: <UserCog size={16} /> },
      { path: '/experts-comptables/notes-debit', label: 'Notes de débit', permission: 'experts_comptables', icon: <Receipt size={16} /> },
      { path: '/experts-comptables/notes-debit/parametres', label: 'Paramètres notes de débit', permission: 'experts_comptables', icon: <Cog size={16} /> },
      { path: '/historique-imports', label: 'Historique des imports', permission: 'historique_imports', icon: <FileText size={16} /> },
    ],
  },
  {
    path: '/services',
    label: 'Unités opérationnelles',
    permission: 'services',
    icon: <Building2 size={18} />,
    matchPathPrefixes: ['/services', '/services/mon-espace'],
  },
  {
    label: 'Administration',
    permission: 'settings',
    icon: <Users size={18} />,
    subItems: [
      {
        path: '/settings?tab=permissions&sub=users',
        label: 'Utilisateurs & accès',
        permission: 'settings',
        icon: <ShieldCheck size={16} />,
        matchSearches: ['?tab=permissions&sub=users', '?tab=permissions&sub=permissions'],
      },
      {
        path: '/settings?tab=services&sub=commissions',
        label: 'Gestion des unités organisationnelles',
        permission: 'settings',
        icon: <Building2 size={16} />,
        matchSearches: [
          '?tab=services&sub=commissions',
          '?tab=services&sub=membres',
          '?tab=services&sub=admin',
          '?tab=services&sub=budget',
        ],
      },
      { path: '/audit-logs', label: 'Système', permission: 'audit_logs', icon: <ShieldCheck size={16} /> },
    ],
  },
  {
    label: 'Paramètres',
    permission: 'settings',
    icon: <Cog size={18} />,
    subItems: [
      {
        path: '/settings?tab=general&sub=identite',
        label: 'Organisation & documents',
        permission: ['settings', 'organisation_settings'],
        icon: <Building2 size={16} />,
        matchSearches: ['?tab=general&sub=identite', '?tab=general&sub=impression'],
      },
      {
        path: '/settings?tab=budget&sub=structure',
        label: 'Finances & budget',
        permission: 'settings',
        icon: <CircleDollarSign size={16} />,
        matchSearches: ['?tab=budget&sub=structure', '?tab=general&sub=devise', '?tab=general&sub=workflow', '?tab=general&sub=approbateurs'],
      },
      {
        path: '/settings?tab=general&sub=banques',
        label: 'Trésorerie',
        permission: ['settings', 'denominations'],
        icon: <Landmark size={16} />,
        matchSearches: ['?tab=general&sub=banques', '?tab=general&sub=encaissements'],
      },
      { path: '/settings?tab=general&sub=comptabilite', label: 'Comptabilité', permission: 'settings', icon: <BookOpenCheck size={16} /> },
      {
        path: '/settings?tab=general&sub=notifications',
        label: 'Notifications',
        permission: 'settings',
        icon: <Send size={16} />,
        matchSearches: ['?tab=general&sub=notifications', '?tab=general&sub=whatsapp', '?tab=general&sub=alertes'],
      },
      {
        path: '/settings?tab=general&sub=projets',
        label: 'Référentiels',
        permission: 'settings',
        icon: <FolderOpen size={16} />,
        matchSearches: ['?tab=general&sub=projets', '?tab=general&sub=logs'],
      },
    ],
  },
  {
    label: 'Réservé Super Admin',
    permission: 'super_admin',
    icon: <Cog size={18} />,
    superAdminOnly: true,
    subItems: [
      { path: '/super-admin', label: 'Console SaaS', permission: 'super_admin', icon: <Cog size={16} />, superAdminOnly: true },
      { path: '/ai-providers', label: 'Fournisseurs IA', permission: 'super_admin', icon: <Bot size={16} />, superAdminOnly: true },
    ],
  },
]

const HR_NAV: NavItem[] = [
  { path: '/rh/vue-ensemble', label: "Vue d'ensemble", permission: 'rh.dashboard.view', icon: <LayoutDashboard size={18} /> },
  { path: '/rh/employes', label: 'Employés', permission: 'rh.employees.view', icon: <Users size={18} /> },
  {
    label: 'Temps & présences',
    permission: 'rh.attendance.view',
    icon: <Calendar size={18} />,
    subItems: [
      { path: '/rh/presences', label: 'Présences', permission: 'rh.attendance.view', icon: <Clock size={16} /> },
      { path: '/rh/pointages', label: 'Journal des pointages', permission: 'rh.attendance.view', icon: <LayoutList size={16} /> },
      { path: '/rh/pointeuses', label: 'Pointeuses', permission: 'rh.attendance.view', icon: <Clock size={16} /> },
      { path: '/rh/conges', label: 'Congés', permission: 'rh.leave.view', icon: <CalendarDays size={16} /> },
    ],
  },
  { path: '/rh/contrats', label: 'Contrats', permission: 'rh.contracts.view', icon: <Briefcase size={18} /> },
  {
    label: 'Paie',
    permission: 'rh.payroll.view',
    icon: <Wallet size={18} />,
    subItems: [
      { path: '/rh/paie', label: 'Préparation de paie', permission: 'rh.payroll.view', icon: <Wallet size={16} /> },
      { path: '/rh/bulletins', label: 'Bulletins de paie', permission: 'rh.payslips.view', icon: <Receipt size={16} /> },
    ],
  },
  { path: '/rh/documents', label: 'Documents', permission: 'rh.documents.view', icon: <FolderOpen size={18} /> },
  {
    label: 'Évaluations & sanctions',
    permission: 'rh.evaluations.view',
    icon: <ShieldCheck size={18} />,
    subItems: [
      { path: '/rh/evaluations', label: 'Évaluations', permission: 'rh.evaluations.view', icon: <ShieldCheck size={16} /> },
      { path: '/rh/sanctions', label: 'Sanctions', permission: 'rh.sanctions.view', icon: <ShieldCheck size={16} /> },
    ],
  },
  { path: '/rh/rapports', label: 'Rapports', permission: 'rh.reports.view', icon: <FileBarChart2 size={18} /> },
  {
    label: 'Configuration',
    permission: 'rh.settings.manage',
    icon: <Settings2 size={18} />,
    subItems: [
      { path: '/rh/parametres/services', label: 'Services', permission: 'rh.settings.manage', icon: <Settings2 size={16} /> },
      { path: '/rh/parametres/fonctions', label: 'Fonctions', permission: 'rh.settings.manage', icon: <Settings2 size={16} /> },
      { path: '/rh/parametres/types-contrats', label: 'Types de contrats', permission: 'rh.settings.manage', icon: <Settings2 size={16} /> },
      { path: '/rh/parametres/types-absences', label: "Types d'absences", permission: 'rh.settings.manage', icon: <Settings2 size={16} /> },
      { path: '/rh/parametres/types-documents', label: 'Types de documents', permission: 'rh.settings.manage', icon: <Settings2 size={16} /> },
      { path: '/rh/parametres', label: 'Paramètres RH', permission: 'rh.settings.manage', icon: <Settings2 size={16} /> },
    ],
  },
]

const SECRETARIAT_NAV: NavItem[] = [
  { path: '/secretariat', label: 'Tableau de bord', permission: 'secretariat.view', icon: <LayoutDashboard size={18} /> },
  { path: '/secretariat/courrier', label: 'Agent Courrier', permission: 'secretariat.use_agent_courrier', icon: <Send size={18} /> },
  { path: '/secretariat/reunion', label: 'Agent Réunion', permission: 'secretariat.use_agent_reunion', icon: <Users size={18} /> },
  { path: '/secretariat/agenda', label: 'Agent Agenda', permission: 'secretariat.use_agent_agenda', icon: <CalendarDays size={18} /> },
  { path: '/secretariat/documents', label: 'Agent Documents', permission: 'secretariat.use_agent_documents', icon: <FolderOpen size={18} /> },
  { path: '/secretariat/manager', label: 'Agent Manager', permission: 'secretariat.use_agent_manager', icon: <Bot size={18} /> },
  { path: '/secretariat/validations', label: 'Validations', permission: 'secretariat.view_approvals', icon: <ShieldCheck size={18} /> },
  { path: '/secretariat/parametres-ia', label: 'Paramètres IA', permission: 'secretariat.manage_ai_settings', icon: <SlidersHorizontal size={18} /> },
]

const TABLEAU_NAV: NavItem[] = [
  { path: '/tableau', label: 'Tableau de bord', permission: 'tableau.view', icon: <LayoutDashboard size={18} /> },
  { path: '/tableau/base', label: 'Base Tableau', permission: 'tableau.view', icon: <Layers size={18} /> },
  { path: '/tableau/imports', label: 'Imports Excel', permission: 'tableau.import', icon: <Upload size={18} /> },
  { path: '/tableau/analyse', label: 'Analyse réglementaire', permission: 'tableau.view', icon: <Bot size={18} /> },
  { path: '/tableau/anomalies', label: 'Anomalies', permission: 'tableau.view', icon: <AlertTriangle size={18} /> },
  { path: '/tableau/comparaison', label: 'Comparaison', permission: 'tableau.compare', icon: <GitCompare size={18} /> },
  { path: '/tableau/rapports', label: 'Rapports & PV', permission: 'tableau.view', icon: <FileText size={18} /> },
  { path: '/tableau/reglages', label: 'Règles de délibération', permission: 'tableau.settings', icon: <Settings2 size={18} /> },
  { path: '/tableau/signature', label: 'Signature et sceau', permission: 'tableau.settings', icon: <Stamp size={18} /> },
  { path: '/tableau/transferts', label: 'Transferts', permission: 'tableau.view', icon: <ArrowLeftRight size={18} /> },
  { path: '/tableau/journal', label: 'Journal des actions', permission: 'tableau.view_audit_logs', icon: <ShieldCheck size={18} /> },
]

const COMPTA_ANY_PERMISSION = [
  'compta.lecture',
  'compta.saisie',
  'compta.validation',
  'compta.cloture',
  'compta.parametrage',
  'compta.export',
]

// Menu à plat, dans l'ordre du travail comptable : saisir, rattraper ce que
// l'automatisme n'a pas passé, consulter les états, clôturer, paramétrer.
// La Balance, le Grand Livre et le Journal ont chacun leur entrée : ils
// partagent l'onglet « Grand Livre » mais l'état affiché suit `etat` dans l'URL.
const COMPTA_ETATS_PERMISSION = ['compta.lecture', 'compta.validation', 'compta.cloture', 'compta.parametrage', 'compta.export']

const COMPTABILITE_NAV: NavItem[] = [
  {
    path: '/comptabilite?tab=ecritures',
    label: 'Écritures',
    permission: COMPTA_ANY_PERMISSION,
    icon: <BookOpenCheck size={18} />,
    matchSearches: ['', '?tab=ecritures'],
  },
  { path: '/comptabilite?tab=a-comptabiliser', label: 'À imputer', permission: COMPTA_ANY_PERMISSION, icon: <Inbox size={18} /> },
  { path: '/comptabilite?tab=banques', label: 'Banques', permission: COMPTA_ANY_PERMISSION, icon: <Landmark size={18} /> },
  { path: '/comptabilite?tab=lettrage', label: 'Lettrage', permission: COMPTA_ANY_PERMISSION, icon: <Link2 size={18} /> },
  { path: '/comptabilite?tab=balance-agee', label: 'Balance âgée', permission: COMPTA_ANY_PERMISSION, icon: <Hourglass size={18} /> },
  { path: '/comptabilite?tab=exports', label: 'Exports comptables', permission: 'compta.export', icon: <Download size={18} /> },
  {
    path: '/comptabilite?tab=etats&etat=balance',
    label: 'Balance générale',
    permission: COMPTA_ETATS_PERMISSION,
    icon: <Scale size={18} />,
    matchSearches: ['?tab=etats', '?tab=etats&etat=balance'],
  },
  { path: '/comptabilite?tab=etats&etat=grand-livre', label: 'Grand Livre', permission: COMPTA_ETATS_PERMISSION, icon: <FileBarChart2 size={18} /> },
  { path: '/comptabilite?tab=etats&etat=journal', label: 'Journal', permission: COMPTA_ETATS_PERMISSION, icon: <LayoutList size={18} /> },
  { path: '/comptabilite?tab=etats-financiers', label: 'États financiers', permission: ['compta.lecture', 'compta.cloture', 'compta.parametrage', 'compta.export'], icon: <FileText size={18} /> },
  { path: '/comptabilite?tab=parametrage', label: 'Paramétrage', permission: 'compta.parametrage', icon: <Settings2 size={18} /> },
]

// Dans l'ordre d'une journée au comptoir, puis les outils, puis l'administration.
const BIBLIOTHEQUE_NAV: NavItem[] = [
  { path: '/bibliotheque', label: 'Tableau de bord', permission: 'bibliotheque.view', icon: <LayoutDashboard size={18} /> },
  { path: '/bibliotheque/comptoir', label: 'Prêter / Rendre', permission: 'bibliotheque.prets', icon: <ArrowLeftRight size={18} /> },
  { path: '/bibliotheque/catalogue', label: 'Catalogue', permission: 'bibliotheque.view', icon: <Layers size={18} /> },
  { path: '/bibliotheque/lecteurs', label: 'Lecteurs', permission: 'bibliotheque.view', icon: <Users size={18} /> },
  { path: '/bibliotheque/prets', label: 'Registre des prêts', permission: 'bibliotheque.view', icon: <BookOpenCheck size={18} /> },
  { path: '/bibliotheque/reservations', label: 'Réservations', permission: 'bibliotheque.prets', icon: <Hourglass size={18} /> },
  { path: '/bibliotheque/visites', label: 'Visites', permission: 'bibliotheque.lecteurs', icon: <CalendarDays size={18} /> },
  { path: '/bibliotheque/recolement', label: 'Récolement', permission: 'bibliotheque.recolement', icon: <GitCompare size={18} /> },
  { path: '/bibliotheque/imports', label: 'Import Excel', permission: 'bibliotheque.import', icon: <Upload size={18} /> },
  { path: '/bibliotheque/etiquettes', label: 'Étiquettes', permission: 'bibliotheque.catalogue', icon: <LayoutList size={18} /> },
  { path: '/bibliotheque/rapports', label: 'Rapports', permission: 'bibliotheque.view', icon: <FileBarChart2 size={18} /> },
  { path: '/bibliotheque/reglages', label: 'Réglages', permission: 'bibliotheque.settings', icon: <Settings2 size={18} /> },
  { path: '/bibliotheque/journal', label: 'Journal des actions', permission: 'bibliotheque.view_audit_logs', icon: <ShieldCheck size={18} /> },
]

const NAV_BY_APP = {
  TREASURY: TREASURY_NAV,
  HR: HR_NAV,
  SECRETARIAT: SECRETARIAT_NAV,
  TABLEAU: TABLEAU_NAV,
  COMPTABILITE: COMPTABILITE_NAV,
  BIBLIOTHEQUE: BIBLIOTHEQUE_NAV,
}

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',')

// Les sous-menus repliés restent dans le DOM, masqués par `visibility: hidden`
// — le navigateur refuse de les focaliser. Les compter donnerait un dernier
// élément fantôme, et la boucle du piège à focus ne reviendrait jamais au
// premier. La visibilité étant héritée, un seul calcul de style par élément
// suffit à écarter la cellule comme son conteneur.
const getVisibleFocusableElements = (root: HTMLElement | null): HTMLElement[] => {
  if (!root) return []
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
    element =>
      element.offsetParent !== null &&
      element.getAttribute('aria-hidden') !== 'true' &&
      window.getComputedStyle(element).visibility !== 'hidden',
  )
}

const getSubmenuId = (key: string) =>
  `navigation-submenu-${key.normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-zA-Z0-9_-]/g, '-')}`

export default function Layout() {
  const { user, signOut } = useAuth()
  // Canal temps réel : ouvert tant qu'un utilisateur est connecté (voir lib/tempsReel).
  useEffect(() => {
    if (!user?.id) return
    return demarrerTempsReel()
  }, [user?.id])
  const { settings: orgSettings } = useOrganisationSettings()
  const location = useLocation()
  const navigate = useNavigate()
  const { hasPermission, loading } = usePermissions()
  const { activeApp, setActiveApp, activeAppDef } = useApp()

  const serviceIds =
    user?.service_ids && user.service_ids.length > 0
      ? user.service_ids
      : user?.service_id
        ? [user.service_id]
        : []
  const isServiceUser = serviceIds.length > 0
  const isAdminUser = user?.role === 'admin' || user?.role === 'super_admin'
  const isSuperAdmin = user?.role === 'super_admin'

  const [openSectionsByDepth, setOpenSectionsByDepth] = useState<Record<number, string | undefined>>({})
  // Dernier groupe déplié : sert à le recentrer dans la vue à l'ouverture.
  const [lastOpened, setLastOpened] = useState<string | null>(null)
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  // Repli du menu sur desktop (mémorisé). Sur mobile, c'est le hamburger qui gère.
  const [desktopCollapsed, setDesktopCollapsed] = useState<boolean>(
    () => typeof window !== 'undefined' && window.localStorage.getItem('sidebarCollapsed') === '1'
  )
  const [showChangePassword, setShowChangePassword] = useState(false)
  const [cashAlert, setCashAlert] = useState<CashForecast | null>(null)
  // Le rappel de trésorerie ne vaut qu'à l'ouverture de l'application : passé
  // une minute, il s'efface et ne revient qu'au prochain chargement.
  const [fenetreAlerteOuverte, setFenetreAlerteOuverte] = useState(true)
  const [paymentAlert, setPaymentAlert] = useState<string | null>(null)
  const [impersonationToken, setImpersonationToken] = useState<string | null>(null)
  const isMobile = useMobile()

  const navRef = useRef<HTMLElement>(null)
  const sidebarRef = useRef<HTMLElement>(null)
  const mobileMenuButtonRef = useRef<HTMLButtonElement>(null)
  const mainRef = useRef<HTMLElement>(null)
  const [navIndicator, setNavIndicator] = useState({ top: 0, height: 0, opacity: 0 })

  const userMenuRef = useRef<HTMLDivElement>(null)
  const userTriggerRef = useRef<HTMLButtonElement>(null)
  const [showUserMenu, setShowUserMenu] = useState(false)

  // Le tiroir masque le contenu principal : le focus reste dans ses contrôles
  // et revient au bouton d'ouverture quand l'utilisateur le ferme.
  useEffect(() => {
    if (!mobileMenuOpen) return

    const focusId = window.requestAnimationFrame(() => {
      getVisibleFocusableElements(sidebarRef.current)[0]?.focus()
    })

    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        setMobileMenuOpen(false)
        setShowUserMenu(false)
        window.requestAnimationFrame(() => mobileMenuButtonRef.current?.focus())
        return
      }

      if (event.key !== 'Tab') return
      const focusable = [
        mobileMenuButtonRef.current,
        ...getVisibleFocusableElements(sidebarRef.current),
      ].filter((element): element is HTMLElement => Boolean(element))
      if (focusable.length === 0) return

      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
    document.addEventListener('keydown', handleEscape)
    return () => {
      window.cancelAnimationFrame(focusId)
      document.removeEventListener('keydown', handleEscape)
    }
  }, [mobileMenuOpen])

  // Empêche le contenu sous l'overlay de rester atteignable par les technologies
  // d'assistance pendant que le tiroir est ouvert.
  useEffect(() => {
    const main = mainRef.current
    if (!main) return
    // `inert` retire à la fois le focus et la lecture ; là où il manque, seul
    // aria-hidden est disponible, et on ne le pose jamais en plus d'inert :
    // un conteneur à la fois masqué et atteignable au clavier est pire que
    // rien pour un lecteur d'écran.
    const attribute = 'inert' in HTMLElement.prototype ? 'inert' : 'aria-hidden'
    if (mobileMenuOpen) main.setAttribute(attribute, 'true')
    else main.removeAttribute(attribute)
    return () => main.removeAttribute(attribute)
  }, [mobileMenuOpen])

  useEffect(() => {
    if (!showUserMenu) return

    const focusId = window.requestAnimationFrame(() => {
      userMenuRef.current?.querySelector<HTMLElement>('[role^="menuitem"]')?.focus()
    })
    const handleClickOutside = (event: PointerEvent) => {
      if (userMenuRef.current && !userMenuRef.current.contains(event.target as Node)) {
        setShowUserMenu(false)
      }
    }
    document.addEventListener('pointerdown', handleClickOutside)
    return () => {
      window.cancelAnimationFrame(focusId)
      document.removeEventListener('pointerdown', handleClickOutside)
    }
  }, [showUserMenu])

  const _modulesConfig = orgSettings?.modules_config as Record<string, { enabled?: boolean }> | null | undefined
  const isModuleEnabled = (key: string) => {
    if (isSuperAdmin) return true
    // Si modules_config n'est pas configuré → rétrocompatibilité, tout visible
    if (!_modulesConfig) return true
    const modCfg = _modulesConfig[key]
    // Si modules_config existe : le module doit être présent ET activé
    return !!modCfg && modCfg.enabled !== false
  }

  const MODULE_KEY: Record<string, string> = { TREASURY: 'tresorerie', HR: 'rh', SECRETARIAT: 'secretariat', TABLEAU: 'tableau', COMPTABILITE: 'comptabilite', BIBLIOTHEQUE: 'bibliotheque' }
  const navItems: NavItem[] = isModuleEnabled(MODULE_KEY[activeApp] ?? '')
    ? activeApp === 'TREASURY'
      ? NAV_BY_APP.TREASURY
      : NAV_BY_APP[activeApp] ?? []
    : []

  const mobileNavItems = [
    { path: '/', label: 'Tableau de bord', icon: <LayoutDashboard size={22} />, permission: 'dashboard' },
    { path: '/tresorerie/caisse', label: 'Caisse', icon: <Wallet size={22} />, permission: 'espace_caisse' },
    { path: '/requisitions', label: 'Réquisitions', icon: <FileText size={22} />, permission: 'requisitions' },
    { path: '/validation', label: 'Validation', icon: <Send size={22} />, permission: 'validation' },
    { path: '/tresorerie/banque', label: 'Banque', icon: <Landmark size={22} />, permission: 'espace_banque' },
  ]

  // Surveillée depuis le Layout, donc sur TOUTE page : un validateur qui
  // saisit un encaissement doit apprendre qu'un dossier vient d'arriver sans
  // avoir à ouvrir l'écran de validation pour s'en douter.
  const alerteAValider = useAlerteAValider(!loading && Boolean(user))
  const [sonsAllumes, setSonsAllumes] = useState(() => sonsActifs())

  const basculerSons = () => {
    const prochain = !sonsAllumes
    setSonsAllumes(prochain)
    reglerSons(prochain)
    // Rallumer fait entendre ce qu'on vient de rallumer : sans ce retour, le
    // réglage est une case à cocher dont on ne vérifie jamais l'effet.
    if (prochain) jouer('ouverture')
  }

  // Sync activeApp with current URL
  useEffect(() => {
    const detectedApp = detectAppFromPath(location.pathname)
    if (detectedApp && detectedApp !== activeApp) {
      setActiveApp(detectedApp)
    }
  }, [location.pathname])

  // Un changement de route peut aussi venir du sélecteur d'application, de
  // l'historique ou d'un lien interne : le tiroir ne doit jamais masquer la
  // nouvelle page après la navigation.
  useEffect(() => {
    setMobileMenuOpen(false)
    setShowUserMenu(false)
  }, [location.pathname, location.search, location.hash])

  useEffect(() => {
    if (!orgSettings) return
    const root = document.documentElement
    if (orgSettings.theme_primary_color) root.style.setProperty('--tenant-primary', orgSettings.theme_primary_color)
    if (orgSettings.theme_sidebar_color) root.style.setProperty('--tenant-sidebar', orgSettings.theme_sidebar_color)
    if (orgSettings.theme_sidebar_text_color) root.style.setProperty('--tenant-sidebar-text', orgSettings.theme_sidebar_text_color)
    if (orgSettings.theme_sidebar_active_color) root.style.setProperty('--tenant-sidebar-active', orgSettings.theme_sidebar_active_color)
    if (orgSettings.theme_accent_color) root.style.setProperty('--tenant-accent', orgSettings.theme_accent_color)
    if (orgSettings.theme_text_color) root.style.setProperty('--tenant-text', orgSettings.theme_text_color)
    if (orgSettings.theme_button_text_color) root.style.setProperty('--tenant-button-text', orgSettings.theme_button_text_color)
  }, [orgSettings])

  const handleSignOut = async () => {
    try {
      await signOut()
      navigate('/login')
    } catch (error) {
      console.error('Error signing out:', error)
    }
  }

  const handleChangeTenant = async () => {
    const portalOrigin = getPortalOrigin()
    const portalLoginUrl = portalOrigin ? `${portalOrigin}/login` : '/login'
    try {
      await signOut()
    } catch (error) {
      console.error('Error signing out for tenant switch:', error)
    } finally {
      setMobileMenuOpen(false)
      setAccessToken(null)
      setTenantOverride(null)
      if (isTenantSubdomainHost()) {
        window.location.href = portalLoginUrl
      } else {
        navigate('/login', { replace: true })
      }
    }
  }

  const canAccessRoute = (permission: string) => hasPermission(permission)
  const canUseFinancialAi =
    hasPermission('dashboard') ||
    hasPermission('rapports') ||
    hasPermission('sorties_fonds') ||
    hasPermission('encaissements')

  const canAccessNavItem = (item: NavItem): boolean => {
    if (item.superAdminOnly && !isSuperAdmin) return false
    if (item.subItems) return item.subItems.some(sub => canAccessNavItem(sub))
    if (item.permission === 'super_admin') return isSuperAdmin
    const permissions = Array.isArray(item.permission) ? item.permission : [item.permission]
    return permissions.some(p => canAccessRoute(p))
  }

  const getNavItemKey = (item: NavItem, depth: number) => `${depth}:${item.path || item.label}`

  const toggleExpanded = (key: string, depth: number, label: string) => {
    const willOpen = openSectionsByDepth[depth] !== key
    setOpenSectionsByDepth(prev => {
      const next = { ...prev }
      if (next[depth] === key) {
        delete next[depth]
      } else {
        next[depth] = key
      }
      Object.keys(next).forEach((entryDepth) => {
        if (Number(entryDepth) > depth) delete next[Number(entryDepth)]
      })
      return next
    })
    setLastOpened(willOpen ? label : null)
  }

  // Recentre le groupe déplié dans la barre de navigation (le sous-menu doit
  // « venir au centre » au clic). Léger délai pour laisser jouer l'animation
  // d'ouverture ; respecte prefers-reduced-motion.
  useEffect(() => {
    if (!lastOpened) return
    const navEl = navRef.current
    if (!navEl) return
    const el = navEl.querySelector<HTMLElement>(`[data-group-label="${CSS.escape(lastOpened)}"]`)
    if (!el) return
    const reduce =
      typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    const id = window.setTimeout(
      () => el.scrollIntoView({ block: 'center', behavior: reduce ? 'auto' : 'smooth' }),
      reduce ? 0 : 260,
    )
    return () => window.clearTimeout(id)
  }, [lastOpened])

  const isPathActive = (path?: string, subItems?: NavItem[], matchPathPrefixes?: string[], matchSearches?: string[]): boolean => {
    if (matchPathPrefixes?.length) return matchPathPrefixes.some(p => location.pathname.startsWith(p))
    if (path) {
      const [pathWithoutHash, hash = ''] = path.split('#')
      const [pathname, search = ''] = pathWithoutHash.split('?')
      if (hash && location.hash !== `#${hash}`) return false
      if (matchSearches?.length) return location.pathname === pathname && matchSearches.includes(location.search)
      if (search) return location.pathname === pathname && location.search === `?${search}`
      return location.pathname === pathname
    }
    if (subItems) return subItems.some(item => isPathActive(item.path, item.subItems, item.matchPathPrefixes, item.matchSearches))
    return false
  }

  const handleLinkClick = () => {
    setMobileMenuOpen(false)
    setShowUserMenu(false)
  }

  const handleUserMenuKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      setShowUserMenu(false)
      userTriggerRef.current?.focus()
      return
    }

    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
    const items = Array.from(
      userMenuRef.current?.querySelectorAll<HTMLElement>('[role^="menuitem"]') || [],
    ).filter(element => element.offsetParent !== null)
    if (items.length === 0) return

    event.preventDefault()
    const currentIndex = items.indexOf(document.activeElement as HTMLElement)
    const nextIndex = event.key === 'Home'
      ? 0
      : event.key === 'End'
        ? items.length - 1
        : event.key === 'ArrowUp'
          ? (currentIndex <= 0 ? items.length - 1 : currentIndex - 1)
          : (currentIndex + 1) % items.length
    items[nextIndex]?.focus()
  }

  const toggleDesktopCollapsed = () => {
    setDesktopCollapsed(prev => {
      const next = !prev
      try {
        window.localStorage.setItem('sidebarCollapsed', next ? '1' : '0')
      } catch {
        /* stockage indisponible : on garde juste l'état en mémoire */
      }
      return next
    })
  }

  const renderSubNavItem = (subItem: NavItem, depth = 1): React.ReactNode => {
    if (!canAccessNavItem(subItem)) return null

    const hasNestedItems = subItem.subItems?.some(n => canAccessNavItem(n))
    const itemKey = getNavItemKey(subItem, depth)
    const submenuId = getSubmenuId(itemKey)
    const visualDepth = Math.max(0, depth - 1)
    const isExpanded = openSectionsByDepth[depth] === itemKey
    const isActive = isPathActive(subItem.path, subItem.subItems, subItem.matchPathPrefixes, subItem.matchSearches)

    if (hasNestedItems) {
      return (
        <div key={subItem.label} className={styles.subNavGroup} data-group-label={subItem.label}>
          <button
            type="button"
            className={`${styles.subNavItem} ${styles.subNavGroupButton} ${isActive ? styles.active : ''}`}
            data-depth={visualDepth}
            aria-expanded={isExpanded}
            aria-controls={submenuId}
            onClick={() => toggleExpanded(itemKey, depth, subItem.label)}
          >
            <span className={styles.subNavLabel}>
              <span className={styles.subNavIcon}>{subItem.icon}</span>
              {subItem.label}
            </span>
            <span className={`${styles.arrow} ${isExpanded ? styles.arrowExpanded : ''}`}>
              <ChevronDown size={14} />
            </span>
          </button>
          <div id={submenuId} className={`${styles.subMenuWrap} ${isExpanded ? styles.subMenuOpen : ''}`}>
            <div className={styles.subMenuInner}>
              <div className={styles.nestedSubMenu}>
                {subItem.subItems!.map(nested => renderSubNavItem(nested, depth + 1))}
              </div>
            </div>
          </div>
        </div>
      )
    }

    return (
      <Link
        key={subItem.path}
        to={subItem.path!}
        className={`${styles.subNavItem} ${isPathActive(subItem.path, undefined, subItem.matchPathPrefixes, subItem.matchSearches) ? styles.active : ''}`}
        data-depth={visualDepth}
        onClick={handleLinkClick}
        aria-current={isPathActive(subItem.path, undefined, subItem.matchPathPrefixes, subItem.matchSearches) ? 'page' : undefined}
      >
        <span className={styles.subNavIcon}>{subItem.icon}</span>
        {subItem.label}
      </Link>
    )
  }

  useEffect(() => {
    const id = window.setTimeout(() => setFenetreAlerteOuverte(false), 60000)
    return () => window.clearTimeout(id)
  }, [])

  // Une seule lecture : le bandeau ne survivant pas à la première minute, le
  // rafraîchir toutes les cinq minutes n'avait plus d'objet.
  useEffect(() => {
    if (loading) return
    if (!orgSettings?.is_ai_enabled || !canUseFinancialAi) { setCashAlert(null); return }
    let cancelled = false
    const loadAlert = async () => {
      try {
        const res = await getCashForecast({ lookback_days: 30, horizon_days: 30, reserve_threshold: 1000 })
        if (!cancelled) setCashAlert(res)
      } catch {
        if (!cancelled) setCashAlert(null)
      }
    }
    loadAlert()
    return () => { cancelled = true }
  }, [loading, orgSettings?.is_ai_enabled, canUseFinancialAi])

  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent).detail
      setPaymentAlert(detail?.message || 'Votre abonnement a expiré. Passage en lecture seule.')
    }
    window.addEventListener('payment-required', handler as EventListener)
    return () => window.removeEventListener('payment-required', handler as EventListener)
  }, [])

  // Le statut d'abonnement est déjà rendu par <BillingAlert />, qui interroge
  // /billing/status et gère le préavis d'échéance. Ne pas le dupliquer ici :
  // paymentAlert reste réservé à l'événement 'payment-required' émis par l'API.

  useEffect(() => {
    setImpersonationToken(getImpersonationReturnToken())
  }, [user?.id])

  useEffect(() => {
    const next: Record<number, string | undefined> = {}
    const expandActive = (items: NavItem[], depth = 0) => {
      items.forEach(item => {
        if (item.subItems && isPathActive(item.path, item.subItems, item.matchPathPrefixes, item.matchSearches)) {
          next[depth] = getNavItemKey(item, depth)
          expandActive(item.subItems, depth + 1)
        }
      })
    }
    expandActive(navItems)
    setOpenSectionsByDepth(next)
  }, [location.pathname, location.search, location.hash, activeApp])

  useLayoutEffect(() => {
    const navEl = navRef.current
    if (!navEl) return
    const target = navEl.querySelector<HTMLElement>('[data-nav-active="true"]')
    if (!target) {
      setNavIndicator(prev => ({ ...prev, opacity: 0 }))
      return
    }
    const navRect = navEl.getBoundingClientRect()
    const targetRect = target.getBoundingClientRect()
    setNavIndicator({
      top: targetRect.top - navRect.top + navEl.scrollTop,
      height: targetRect.height,
      opacity: 1,
    })
  }, [location.pathname, location.search, location.hash, openSectionsByDepth, activeApp, desktopCollapsed])

  const renderNavItem = (item: NavItem) => {
    if (!canAccessNavItem(item)) return null

    const hasSubItems = item.subItems && item.subItems.length > 0
    const itemKey = getNavItemKey(item, 0)
    const submenuId = getSubmenuId(itemKey)
    const isExpanded = openSectionsByDepth[0] === itemKey
    const isActive = isPathActive(item.path, item.subItems, item.matchPathPrefixes, item.matchSearches)

    if (hasSubItems) {
      return (
        <div key={item.label} className={styles.navItemWithSub} data-group-label={item.label}>
          <button
            type="button"
            className={`${styles.navItem} ${isActive ? styles.active : ''} ${styles.hasSubmenu}`}
            onClick={() => toggleExpanded(itemKey, 0, item.label)}
            data-nav-active={isActive || undefined}
            aria-expanded={isExpanded}
            aria-controls={submenuId}
          >
            <span className={styles.navItemContent}>
              <span className={styles.navIcon}>{item.icon}</span>
              <span>{item.label}</span>
            </span>
            <span className={`${styles.arrow} ${isExpanded ? styles.arrowExpanded : ''}`}>
              <ChevronDown size={16} />
            </span>
          </button>
          <div id={submenuId} className={`${styles.subMenuWrap} ${isExpanded ? styles.subMenuOpen : ''}`}>
            <div className={styles.subMenuInner}>
              <div className={styles.subMenu}>
                {item.subItems!.map(subItem => renderSubNavItem(subItem))}
              </div>
            </div>
          </div>
        </div>
      )
    }

    return (
      <Link
        key={item.path}
        to={item.path!}
        className={`${styles.navItem} ${isActive ? styles.active : ''}`}
        onClick={handleLinkClick}
        data-nav-active={isActive || undefined}
        aria-current={isActive ? 'page' : undefined}
      >
        <span className={styles.navItemContent}>
          <span className={styles.navIcon}>{item.icon}</span>
          <span>{item.label}</span>
        </span>
      </Link>
    )
  }

  if (loading) return <div>Chargement...</div>

  const nomComplet = [user?.prenom, user?.nom].filter(Boolean).join(' ')

  // Les raccourcis du bas mènent tous à la trésorerie : ailleurs, ils
  // renvoyaient hors du module consulté. Le contenu doit savoir si cette barre
  // occupe le bas de l'écran, sinon les autres modules gardent sur mobile une
  // réserve de 92 px sous leur dernière ligne.
  const showMobileBottomNav =
    isMobile &&
    !mobileMenuOpen &&
    activeApp === 'TREASURY' &&
    mobileNavItems.some(item => canAccessRoute(item.permission))

  return (
    <div className={`${styles.layout} ${desktopCollapsed ? styles.collapsed : ''}`}>
      <a className={styles.skipLink} href="#main-content">
        Aller au contenu
      </a>
      <button
        ref={mobileMenuButtonRef}
        type="button"
        className={`${styles.mobileMenuToggle} ${mobileMenuOpen ? styles.mobileMenuToggleOpen : ''}`}
        onClick={() => {
          setMobileMenuOpen(open => !open)
          setShowUserMenu(false)
        }}
        aria-label={mobileMenuOpen ? 'Fermer le menu principal' : 'Ouvrir le menu principal'}
        aria-controls="main-navigation-drawer"
        aria-expanded={mobileMenuOpen}
      >
        <span className={styles.hamburger} aria-hidden="true"></span>
        <span className={styles.hamburger} aria-hidden="true"></span>
        <span className={styles.hamburger} aria-hidden="true"></span>
      </button>

      {/* Bandeau mobile/tablette : fond opaque derrière le bouton du menu.
          Sans lui, le bouton flottait au-dessus du contenu qui défilait et
          masquait le début des barres de recherche collantes. Masqué
          au-delà de 1024 px (voir Layout.module.css). */}
      <div className={styles.mobileTopBar} aria-hidden="true">
        <span className={styles.mobileTopBarTitle}>{activeAppDef.label}</span>
      </div>

      <button
        type="button"
        className={styles.desktopReopen}
        onClick={toggleDesktopCollapsed}
        aria-label="Afficher le menu"
        title="Afficher le menu"
      >
        <PanelLeft size={20} />
      </button>

      {mobileMenuOpen && (
        <button
          type="button"
          className={styles.overlay}
          onClick={() => {
            setMobileMenuOpen(false)
            setShowUserMenu(false)
            window.requestAnimationFrame(() => mobileMenuButtonRef.current?.focus())
          }}
          aria-label="Fermer le menu principal"
          tabIndex={-1}
        />
      )}

      <aside
        ref={sidebarRef}
        id="main-navigation-drawer"
        className={`${styles.sidebar} ${mobileMenuOpen ? styles.sidebarOpen : ''}`}
        aria-label="Navigation de l'application"
      >
        <div className={styles.logo}>
          <div className={styles.logoHeader}>
            <img src="/imge_onec.png" alt="ONEC" className={styles.logoImage} />
            <button
              type="button"
              className={styles.collapseBtn}
              onClick={toggleDesktopCollapsed}
              aria-label="Replier le menu"
              title="Replier le menu"
            >
              <PanelLeftClose size={18} />
            </button>
          </div>
          <AppSwitcher />
          <p>{activeAppDef.subtitle}</p>
          {isServiceUser && !isAdminUser && activeApp === 'TREASURY' && (
            <span className={styles.serviceBadge}>Unité opérationnelle</span>
          )}
          {user?.plan_status && (
            <span
              className={`${styles.planBadge} ${
                user.plan_status?.toUpperCase() === 'ACTIVE'
                  ? styles.planActive
                  : user.plan_status?.toUpperCase() === 'TRIAL'
                    ? styles.planTrial
                    : styles.planExpired
              }`}
            >
              {user.plan_type ? `${user.plan_type} · ` : ''}
              {user.plan_status}
            </span>
          )}
        </div>

        <nav className={styles.nav} ref={navRef} aria-label={`Navigation ${activeAppDef.label}`}>
          <div
            className={styles.activeIndicator}
            style={{
              transform: `translateY(${navIndicator.top}px)`,
              height: `${navIndicator.height}px`,
              opacity: navIndicator.opacity,
            }}
          />
          {navItems.map(item => renderNavItem(item))}
        </nav>

        <div
          className={styles.userInfo}
          ref={userMenuRef}
          onBlur={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setShowUserMenu(false)
          }}
        >
          {showUserMenu && (
            <div
              id="account-menu"
              className={styles.userMenu}
              role="menu"
              aria-label="Actions du compte"
              onKeyDown={handleUserMenuKeyDown}
            >
              <button
                type="button"
                role="menuitem"
                onClick={() => { setShowChangePassword(true); setMobileMenuOpen(false); setShowUserMenu(false) }}
                className={styles.userMenuItem}
              >
                <UserCog size={16} />
                <span>Mot de passe</span>
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => { setShowUserMenu(false); handleChangeTenant() }}
                className={styles.userMenuItem}
              >
                <Building2 size={16} />
                <span>Changer d'antenne</span>
              </button>
              <button
                type="button"
                role="menuitemcheckbox"
                onClick={basculerSons}
                className={styles.userMenuItem}
                aria-checked={sonsAllumes}
              >
                {sonsAllumes ? <Volume2 size={16} /> : <VolumeX size={16} />}
                <span>{sonsAllumes ? 'Sons activés' : 'Sons coupés'}</span>
                {alerteAValider && alerteAValider.nb > 0 && (
                  <span style={{ marginLeft: 'auto', fontSize: 11, color: '#6b7280' }}>
                    {alerteAValider.nb} à valider
                  </span>
                )}
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => { setShowUserMenu(false); handleSignOut() }}
                className={`${styles.userMenuItem} ${styles.userMenuItemDanger}`}
              >
                <LogOut size={16} />
                <span>Déconnexion</span>
              </button>
            </div>
          )}
          <button
            ref={userTriggerRef}
            type="button"
            className={styles.userTrigger}
            onClick={() => setShowUserMenu(prev => !prev)}
            aria-expanded={showUserMenu}
            aria-haspopup="menu"
            aria-controls={showUserMenu ? 'account-menu' : undefined}
            aria-label={nomComplet ? `Menu du compte de ${nomComplet}` : 'Menu du compte'}
            onKeyDown={(event) => {
              if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
              event.preventDefault()
              setShowUserMenu(true)
            }}
          >
            <div className={styles.userAvatar}>
              {(user?.prenom?.[0] || '').toUpperCase()}
              {(user?.nom?.[0] || '').toUpperCase()}
            </div>
            <div className={styles.userTriggerText}>
              <div className={styles.userName}>{user?.prenom} {user?.nom}</div>
              <div className={styles.userRole}>{user?.role}</div>
            </div>
            <ChevronDown size={15} className={`${styles.userChevron} ${showUserMenu ? styles.userChevronOpen : ''}`} />
          </button>
        </div>
      </aside>

      <main
        ref={mainRef}
        id="main-content"
        tabIndex={-1}
        data-bottom-nav={showMobileBottomNav ? 'true' : undefined}
        className={`${styles.main} ${location.pathname === '/settings' ? styles.mainAllowXScroll : ''}`}
      >
        <BillingAlert />
        {paymentAlert && (
          <div className={styles.paymentBanner} role="alert">
            <span>{paymentAlert}</span>
            <button type="button" className={styles.paymentAction} onClick={() => navigate('/organisation-settings')}>
              Régulariser
            </button>
          </div>
        )}
        {impersonationToken && user?.role !== 'super_admin' && (
          <div className={styles.paymentBanner} role="alert">
            <span>Mode impersonation actif. Vos actions sont journalisées.</span>
            <button
              type="button"
              className={styles.paymentAction}
              onClick={async () => {
                setAccessToken(impersonationToken)
                clearImpersonationReturnToken()
                window.location.href = '/super-admin'
              }}
            >
              Revenir Super Admin
            </button>
          </div>
        )}
        {fenetreAlerteOuverte && cashAlert?.risk_level === 'CRITICAL' && (
          <div className={styles.criticalAlertBar} role="status">
            <span>
              Vigilance : {cashAlert.pending_total > 0
                ? 'Le volume des réquisitions en attente menace la réserve de sécurité à 30 jours.'
                : 'La projection de trésorerie à 30 jours passe sous la réserve de sécurité.'}
            </span>
            <button
              type="button"
              className={styles.alertAction}
              onClick={() => navigate('/?focus=forecast&stress=1')}
            >
              Voir l'analyse
            </button>
            <button
              type="button"
              className={styles.alertDismiss}
              onClick={() => setFenetreAlerteOuverte(false)}
              aria-label="Masquer ce rappel"
              title="Masquer"
            >
              <X size={13} />
            </button>
          </div>
        )}
        <div key={location.pathname} className={styles.pageTransition}>
          <Outlet />
        </div>
      </main>

      {showMobileBottomNav && (
        <MobileBottomNav items={mobileNavItems} hasPermission={canAccessRoute} />
      )}

      <WaterFlow aboveBottomNav={showMobileBottomNav} />

      {showChangePassword && (
        <ChangePasswordModal onClose={() => setShowChangePassword(false)} />
      )}

      {orgSettings?.is_ai_enabled && canUseFinancialAi && <OnecMind />}
    </div>
  )
}

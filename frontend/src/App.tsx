import { BrowserRouter, Routes, Route, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { Suspense, useEffect } from 'react'
import { lazyWithRetry } from './utils/lazyWithRetry'
import { QueryClientProvider } from '@tanstack/react-query'
import { queryClient } from './lib/queryClient'
import { AuthProvider, useAuth } from './contexts/AuthContext'
import { OrganisationSettingsProvider, useOrganisationSettings } from './contexts/OrganisationSettingsContext'
import { NotificationProvider, useNotification } from './contexts/NotificationContext'
import { ConfirmProvider } from './contexts/ConfirmContext'
import { AppProvider, useApp } from './contexts/AppContext'
import { PermissionsProvider } from './contexts/PermissionsContext'
import { usePermissions } from './hooks/usePermissions'
import { isAdminHost } from './utils/tenant'
import { estApresConnexion } from './utils/apresConnexion'
import NotificationContainer from './components/NotificationContainer'
import Layout from './components/Layout'
import { ErrorBoundary } from './components/ErrorBoundary'
import AccessDeniedState from './components/AccessDeniedState'
import PageLoader from './components/PageLoader'
import { initTilt3d } from './utils/tilt3d'

const Login = lazyWithRetry(() => import('./pages/Login'))
const ForgotPassword = lazyWithRetry(() => import('./pages/ForgotPassword'))
const ChangePassword = lazyWithRetry(() => import('./pages/ChangePassword'))
const Dashboard = lazyWithRetry(() => import('./pages/Dashboard'))
const Encaissements = lazyWithRetry(() => import('./pages/Encaissements'))
const TresorerieWorkspace = lazyWithRetry(() => import('./pages/TresorerieWorkspace'))
const FondsTiers = lazyWithRetry(() => import('./pages/FondsTiers'))
const RecettesAIdentifier = lazyWithRetry(() => import('./pages/RecettesAIdentifier'))
const Requisitions = lazyWithRetry(() => import('./pages/Requisitions'))
const SortieDirecteProgrammee = lazyWithRetry(() => import('./pages/SortieDirecteProgrammee'))
const ExamenDossier = lazyWithRetry(() => import('./pages/ExamenDossier'))
const DossiersExamen = lazyWithRetry(() => import('./pages/DossiersExamen'))
const RemboursementTransport = lazyWithRetry(() => import('./pages/RemboursementTransport'))
const Validation = lazyWithRetry(() => import('./pages/Validation'))
const RequisitionDetail = lazyWithRetry(() => import('./pages/RequisitionDetail'))
const SortiesFonds = lazyWithRetry(() => import('./pages/SortiesFonds'))
const AncienneAdresseTresorerie = lazyWithRetry(() => import('./pages/AncienneAdresseTresorerie'))
const Rapports = lazyWithRetry(() => import('./pages/Rapports'))
const RequisitionPdfSmart = lazyWithRetry(() => import('./pages/RequisitionPdfSmart'))
const AuditLogs = lazyWithRetry(() => import('./pages/AuditLogs'))
const ClotureCaisse = lazyWithRetry(() => import('./pages/ClotureCaisse'))
const Denominations = lazyWithRetry(() => import('./pages/Denominations'))
const Budget = lazyWithRetry(() => import('./pages/Budget'))
const ServiceDashboard = lazyWithRetry(() => import('./pages/ServiceDashboard'))
const ServicePortal = lazyWithRetry(() => import('./pages/ServicePortal'))
const ExpertsComptables = lazyWithRetry(() => import('./pages/ExpertsComptables'))
const NotesDebitExperts = lazyWithRetry(() => import('./pages/NotesDebitExperts'))
const NotesDebitParametres = lazyWithRetry(() => import('./pages/NotesDebitParametres'))
const Clients = lazyWithRetry(() => import('./pages/Clients'))
const Settings = lazyWithRetry(() => import('./pages/Settings'))
const ImportHistory = lazyWithRetry(() => import('./pages/ImportHistory'))
const AuditSortie = lazyWithRetry(() => import('./pages/AuditSortie'))
const OrganisationSettings = lazyWithRetry(() => import('./pages/OrganisationSettings'))
const SuperAdmin = lazyWithRetry(() => import('./pages/SuperAdmin'))
const AIProvidersPage = lazyWithRetry(() => import('./pages/AIProvidersPage'))
const AdminAccessDenied = lazyWithRetry(() => import('./pages/AdminAccessDenied'))
const GlobalMonitoring = lazyWithRetry(() => import('./pages/GlobalMonitoring'))
const Signup = lazyWithRetry(() => import('./pages/Signup'))
const Checkout = lazyWithRetry(() => import('./pages/Checkout'))
const HRModule = lazyWithRetry(() => import('./pages/HRModule'))
const SecretariatDashboardPage = lazyWithRetry(() => import('./pages/SecretariatDashboardPage'))
const AgentCourrierPage = lazyWithRetry(() => import('./pages/AgentCourrierPage'))
const AgentReunionPage = lazyWithRetry(() => import('./pages/AgentReunionPage'))
const AgentAgendaPage = lazyWithRetry(() => import('./pages/AgentAgendaPage'))
const AgentDocumentsPage = lazyWithRetry(() => import('./pages/AgentDocumentsPage'))
const AgentManagerPage = lazyWithRetry(() => import('./pages/AgentManagerPage'))
const SecretariatApprovalsPage = lazyWithRetry(() => import('./pages/SecretariatApprovalsPage'))
const SecretariatSettingsPage = lazyWithRetry(() => import('./pages/SecretariatSettingsPage'))
const TableauModulePage = lazyWithRetry(() => import('./pages/TableauModulePage'))
const Comptabilite = lazyWithRetry(() => import('./pages/Comptabilite'))
const BiblioCadre = lazyWithRetry(() => import('./pages/Bibliotheque/Cadre'))
const BiblioAccueil = lazyWithRetry(() => import('./pages/Bibliotheque/Accueil'))
const BiblioComptoir = lazyWithRetry(() => import('./pages/Bibliotheque/Comptoir'))
const BiblioCatalogue = lazyWithRetry(() => import('./pages/Bibliotheque/Catalogue'))
const BiblioFicheOuvrage = lazyWithRetry(() => import('./pages/Bibliotheque/FicheOuvrage'))
const BiblioLecteurs = lazyWithRetry(() => import('./pages/Bibliotheque/Lecteurs'))
const BiblioFicheLecteur = lazyWithRetry(() => import('./pages/Bibliotheque/FicheLecteur'))
const BiblioPrets = lazyWithRetry(() => import('./pages/Bibliotheque/Prets'))
const BiblioReservations = lazyWithRetry(() => import('./pages/Bibliotheque/Reservations'))
const BiblioVisites = lazyWithRetry(() => import('./pages/Bibliotheque/Visites'))
const BiblioRecolements = lazyWithRetry(() => import('./pages/Bibliotheque/Recolements'))
const BiblioRecolement = lazyWithRetry(() => import('./pages/Bibliotheque/Recolement'))
const BiblioImports = lazyWithRetry(() => import('./pages/Bibliotheque/Imports'))
const BiblioEtiquettes = lazyWithRetry(() => import('./pages/Bibliotheque/Etiquettes'))
const BiblioRapports = lazyWithRetry(() => import('./pages/Bibliotheque/Rapports'))
const BiblioReglages = lazyWithRetry(() => import('./pages/Bibliotheque/Reglages'))
const BiblioJournal = lazyWithRetry(() => import('./pages/Bibliotheque/Journal'))
const BiblioLivreScanne = lazyWithRetry(() => import('./pages/Bibliotheque/public/LivreScanne'))
const BiblioCataloguePublic = lazyWithRetry(() => import('./pages/Bibliotheque/public/CataloguePublic'))
const BiblioVisite = lazyWithRetry(() => import('./pages/Bibliotheque/public/Visite'))

function LoadingFallback() {
  return <PageLoader />
}

function AdminBlocked() {
  const { signOut } = useAuth()

  useEffect(() => {
    void signOut()
  }, [signOut])

  return <Navigate to="/admin-access-denied" replace />
}

function PrivateRoute({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth()
  const location = useLocation()

  if (loading) {
    return <PageLoader label="Vérification de la session..." />
  }

  if (!user) {
    // Un lien précis (relance par e-mail, par exemple) est rouvert après la
    // connexion, plutôt que la page d'accueil.
    return <Navigate to="/login" state={{ from: `${location.pathname}${location.search}${location.hash}` }} />
  }

  if (isAdminHost() && (user.role || '').toLowerCase() !== 'super_admin') {
    return <AdminBlocked />
  }

  // Vérifier si l'utilisateur doit changer son mot de passe
  if (user.must_change_password && window.location.pathname !== '/change-password') {
    return <Navigate to="/change-password" />
  }

  return <>{children}</>
}

function ProtectedRoute({ children, permission }: { children: React.ReactNode; permission: string | string[] }) {
  const { user, loading: authLoading } = useAuth()
  const { hasPermission, loading: permissionsLoading } = usePermissions()
  const location = useLocation()

  if (authLoading || permissionsLoading) {
    return <PageLoader label="Chargement des autorisations..." />
  }

  if (!user) {
    return <Navigate to="/login" />
  }

  if (isAdminHost() && (user.role || '').toLowerCase() !== 'super_admin') {
    return <AdminBlocked />
  }

  const permissions = Array.isArray(permission) ? permission : [permission]
  const authorized = permissions.some(p => hasPermission(p))

  if (!authorized) {
    // Page rouverte par la connexion mais interdite : on entre par l'accueil.
    if (estApresConnexion(location.state)) return <Accueil />
    return <AccessDeniedState message="Vous n'avez pas les permissions nécessaires pour accéder à cette page." />
  }

  return <>{children}</>
}

function SuperAdminRoute({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth()

  if (loading) {
    return <PageLoader label="Vérification des droits administrateur..." />
  }

  if (!user) {
    return <Navigate to="/login" />
  }

  if (isAdminHost() && (user.role || '').toLowerCase() !== 'super_admin') {
    return <AdminBlocked />
  }

  if ((user.role || '').toLowerCase() !== 'super_admin') {
    return <AccessDeniedState message="Cette section est réservée au Super Admin." />
  }

  return <>{children}</>
}

function ModuleRoute({ children, permission, moduleKey }: { children: React.ReactNode; permission: string | string[]; moduleKey: string }) {
  const { user, loading: authLoading } = useAuth()
  const { hasPermission, loading: permissionsLoading } = usePermissions()
  const { settings: orgSettings, loading: settingsLoading } = useOrganisationSettings()
  const location = useLocation()

  if (authLoading || permissionsLoading || settingsLoading) {
    return <PageLoader label="Préparation du module..." />
  }

  const apresConnexion = estApresConnexion(location.state)

  if (!user) {
    return <Navigate to="/login" />
  }

  if (isAdminHost() && (user.role || '').toLowerCase() !== 'super_admin') {
    return <AdminBlocked />
  }

  const isSuperAdmin = (user.role || '').toLowerCase() === 'super_admin'

  if (!isSuperAdmin) {
    const modulesConfig = orgSettings?.modules_config as Record<string, { enabled?: boolean }> | null | undefined
    if (modulesConfig) {
      const modCfg = modulesConfig[moduleKey]
      if (modCfg && modCfg.enabled === false) {
        if (apresConnexion) return <Accueil />
        return <AccessDeniedState message="Ce module n'est pas activé pour votre organisation." />
      }
    }
  }

  const permissions = Array.isArray(permission) ? permission : [permission]
  if (!permissions.some(p => hasPermission(p))) {
    if (apresConnexion) return <Accueil />
    return <AccessDeniedState message="Vous n'avez pas les permissions nécessaires pour accéder à cette page." />
  }

  return <>{children}</>
}

const AUCUN_MODULE =
  "Votre compte n'a encore accès à aucun module. Demandez à votre administrateur de vous attribuer un rôle."

/**
 * Arrivée après la connexion : le module d'accueil de l'utilisateur, sinon le
 * premier module de l'ordre de l'organisation qu'il peut ouvrir (voir
 * AppContext). Jamais un refus tant qu'une page lui est ouverte.
 */
function Accueil() {
  const { loading } = useAuth()
  const { appsLoading, cheminAccueil } = useApp()

  if (loading || appsLoading) {
    return <PageLoader label="Préparation de votre espace..." />
  }
  if (cheminAccueil) {
    return <Navigate to={cheminAccueil} replace />
  }
  return <AccessDeniedState message={AUCUN_MODULE} />
}

/** Le tableau de bord de la Trésorerie ; qui ne l'a pas entre par une autre page. */
function ServiceAwareDashboard() {
  const { loading } = useAuth()
  const { hasPermission, loading: permissionsLoading } = usePermissions()
  const { cheminEntree, appsLoading, availableApps } = useApp()

  if (loading || permissionsLoading || appsLoading) {
    return <PageLoader label="Préparation du tableau de bord..." />
  }

  if (hasPermission('dashboard')) {
    return (
      <Suspense fallback={<LoadingFallback />}>
        <Dashboard />
      </Suspense>
    )
  }

  // Hors Trésorerie (un membre du Tableau rattaché à un service, par
  // exemple), /dashboard ne mène pas à l'espace du service : il entre par son
  // module d'accueil, comme depuis /.
  const entree = availableApps.some(app => app.id === 'TREASURY') ? cheminEntree('TREASURY') : null
  if (entree && entree !== '/dashboard') {
    return <Navigate to={entree} replace />
  }
  // Rien d'ouvert en Trésorerie : on le conduit à son module d'accueil.
  return <Accueil />
}

function SessionExpiryHandler() {
  const navigate = useNavigate()
  const { clearSession } = useAuth()
  const { showWarning } = useNotification()

  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent<{ title?: string; message?: string }>).detail || {}
      clearSession()
      showWarning(
        detail.title || 'Session expirée',
        detail.message || 'Votre session a expiré. Veuillez vous reconnecter.'
      )
      navigate('/login', { replace: true, state: { sessionExpired: true } })
    }

    window.addEventListener('session-expired', handler as EventListener)
    return () => {
      window.removeEventListener('session-expired', handler as EventListener)
    }
  }, [clearSession, navigate, showWarning])

  return null
}

function Tilt3DController() {
  useEffect(() => {
    return initTilt3d()
  }, [])

  return null
}

function NumberInputWheelGuard() {
  useEffect(() => {
    const handler = (event: WheelEvent) => {
      const activeElement = document.activeElement

      if (!(activeElement instanceof HTMLInputElement) || activeElement.type !== 'number') {
        return
      }

      if (event.target instanceof Node && activeElement.contains(event.target)) {
        event.preventDefault()
        activeElement.blur()
      }
    }

    document.addEventListener('wheel', handler, { passive: false, capture: true })

    return () => {
      document.removeEventListener('wheel', handler, { capture: true })
    }
  }, [])

  return null
}

function AppRoutes() {
  return (
    <Routes>
      <Route path="/checkout/:sessionId" element={<Suspense fallback={<LoadingFallback />}><Checkout /></Suspense>} />
      <Route path="/login" element={<Suspense fallback={<LoadingFallback />}><Login /></Suspense>} />
      <Route path="/signup" element={<Suspense fallback={<LoadingFallback />}><Signup /></Suspense>} />
      <Route path="/admin-access-denied" element={<Suspense fallback={<LoadingFallback />}><AdminAccessDenied /></Suspense>} />
      <Route path="/forgot-password" element={<Suspense fallback={<LoadingFallback />}><ForgotPassword /></Suspense>} />
      <Route path="/audit/sortie" element={<Suspense fallback={<LoadingFallback />}><AuditSortie /></Suspense>} />
      <Route path="/change-password" element={<PrivateRoute><Suspense fallback={<LoadingFallback />}><ChangePassword required={true} /></Suspense></PrivateRoute>} />
      {/* Bibliothèque : pages ouvertes par un QR code, sans compte. */}
      <Route path="/b/:jeton" element={<Suspense fallback={<LoadingFallback />}><BiblioLivreScanne /></Suspense>} />
      <Route path="/biblio/:slug" element={<Suspense fallback={<LoadingFallback />}><BiblioCataloguePublic /></Suspense>} />
      <Route path="/biblio/:slug/visite" element={<Suspense fallback={<LoadingFallback />}><BiblioVisite /></Suspense>} />
      <Route path="/" element={<PrivateRoute><Layout /></PrivateRoute>}>
        <Route index element={<Accueil />} />
        <Route path="dashboard" element={<ServiceAwareDashboard />} />
        {/* Espace Trésorerie : /tresorerie/caisse/1/encaissements, /tresorerie/banque/3/sorties.
            Une adresse incomplète (/tresorerie/caisse) mène à la caisse par défaut et à son premier onglet. */}
        <Route path="tresorerie/:espace/:contexteId?/:onglet?" element={<ProtectedRoute permission={['espace_caisse', 'espace_banque']}><Suspense fallback={<LoadingFallback />}><TresorerieWorkspace /></Suspense></ProtectedRoute>} />
        {/* Créations ouvertes depuis l'espace Trésorerie : on y revient après l'enregistrement. */}
        <Route path="tresorerie/:espace/:contexteId/encaissements/nouveau" element={<ProtectedRoute permission="encaissements"><Suspense fallback={<LoadingFallback />}><Encaissements /></Suspense></ProtectedRoute>} />
        <Route path="tresorerie/:espace/:contexteId/sorties/nouvelle" element={<ProtectedRoute permission="sorties_fonds"><Suspense fallback={<LoadingFallback />}><SortiesFonds /></Suspense></ProtectedRoute>} />
        <Route path="services/mon-espace" element={<ProtectedRoute permission="services"><Suspense fallback={<LoadingFallback />}><ServicePortal /></Suspense></ProtectedRoute>} />
        <Route path="services/mon-espace/:serviceId" element={<ProtectedRoute permission="services"><Suspense fallback={<LoadingFallback />}><ServicePortal /></Suspense></ProtectedRoute>} />
        {/* Anciennes pages Encaissements et Sorties de fonds : retirées, leurs adresses mènent aux espaces. */}
        <Route path="encaissements" element={<ProtectedRoute permission={['espace_caisse', 'espace_banque']}><Suspense fallback={<LoadingFallback />}><AncienneAdresseTresorerie onglet="encaissements" /></Suspense></ProtectedRoute>} />
        <Route path="encaissements/nouveau" element={<ProtectedRoute permission={['espace_caisse', 'espace_banque']}><Suspense fallback={<LoadingFallback />}><AncienneAdresseTresorerie onglet="encaissements" creation /></Suspense></ProtectedRoute>} />
        <Route path="requisitions" element={<ProtectedRoute permission={['requisitions', 'services']}><Suspense fallback={<LoadingFallback />}><Requisitions /></Suspense></ProtectedRoute>} />
        <Route path="requisitions/nouvelle" element={<ProtectedRoute permission={['requisitions', 'services']}><Suspense fallback={<LoadingFallback />}><Requisitions /></Suspense></ProtectedRoute>} />
        <Route path="requisitions/sortie-directe" element={<ProtectedRoute permission={['sorties_fonds', 'requisitions', 'can_direct_disbursement']}><Suspense fallback={<LoadingFallback />}><SortieDirecteProgrammee /></Suspense></ProtectedRoute>} />
        <Route path="requisitions/examen/:dossierId" element={<ProtectedRoute permission="validation_examens"><Suspense fallback={<LoadingFallback />}><ExamenDossier /></Suspense></ProtectedRoute>} />
        <Route path="validation/examens" element={<ProtectedRoute permission="validation_examens"><Suspense fallback={<LoadingFallback />}><DossiersExamen /></Suspense></ProtectedRoute>} />
        <Route path="remboursement-transport" element={<ProtectedRoute permission={['remboursement_transport', 'services']}><Suspense fallback={<LoadingFallback />}><RemboursementTransport /></Suspense></ProtectedRoute>} />
        <Route path="validation" element={<ProtectedRoute permission="validation"><Suspense fallback={<LoadingFallback />}><Validation /></Suspense></ProtectedRoute>} />
        <Route path="validation/requisition/:id" element={<ProtectedRoute permission="validation"><Suspense fallback={<LoadingFallback />}><RequisitionDetail /></Suspense></ProtectedRoute>} />
        <Route path="fonds-tiers" element={<ProtectedRoute permission="encaissements"><Suspense fallback={<LoadingFallback />}><FondsTiers /></Suspense></ProtectedRoute>} />
        <Route path="recettes-a-identifier" element={<ProtectedRoute permission="encaissements"><Suspense fallback={<LoadingFallback />}><RecettesAIdentifier /></Suspense></ProtectedRoute>} />
        <Route path="sorties-fonds" element={<ProtectedRoute permission={['espace_caisse', 'espace_banque']}><Suspense fallback={<LoadingFallback />}><AncienneAdresseTresorerie onglet="sorties" /></Suspense></ProtectedRoute>} />
        <Route path="sorties-fonds/nouvelle" element={<ProtectedRoute permission={['espace_caisse', 'espace_banque']}><Suspense fallback={<LoadingFallback />}><AncienneAdresseTresorerie onglet="sorties" creation /></Suspense></ProtectedRoute>} />
        <Route path="rapports" element={<Navigate to="/rapports/synthese" replace />} />
        <Route path="rapports/:section" element={<ProtectedRoute permission="rapports"><Suspense fallback={<LoadingFallback />}><Rapports /></Suspense></ProtectedRoute>} />
        <Route path="requisitions-ocr" element={<ProtectedRoute permission="requisitions_ocr"><Suspense fallback={<LoadingFallback />}><RequisitionPdfSmart /></Suspense></ProtectedRoute>} />
        <Route path="audit-logs" element={<ProtectedRoute permission="audit_logs"><Suspense fallback={<LoadingFallback />}><AuditLogs /></Suspense></ProtectedRoute>} />
        <Route path="cloture-caisse" element={<ProtectedRoute permission="cloture_caisse"><Suspense fallback={<LoadingFallback />}><ClotureCaisse /></Suspense></ProtectedRoute>} />
        <Route path="budget" element={<ProtectedRoute permission="budget"><Suspense fallback={<LoadingFallback />}><Budget /></Suspense></ProtectedRoute>} />
        <Route path="secretariat" element={<ModuleRoute permission="secretariat.view" moduleKey="secretariat"><Suspense fallback={<LoadingFallback />}><SecretariatDashboardPage /></Suspense></ModuleRoute>} />
        <Route path="secretariat/courrier" element={<ModuleRoute permission="secretariat.use_agent_courrier" moduleKey="secretariat"><Suspense fallback={<LoadingFallback />}><AgentCourrierPage /></Suspense></ModuleRoute>} />
        <Route path="secretariat/reunion" element={<ModuleRoute permission="secretariat.use_agent_reunion" moduleKey="secretariat"><Suspense fallback={<LoadingFallback />}><AgentReunionPage /></Suspense></ModuleRoute>} />
        <Route path="secretariat/agenda" element={<ModuleRoute permission="secretariat.use_agent_agenda" moduleKey="secretariat"><Suspense fallback={<LoadingFallback />}><AgentAgendaPage /></Suspense></ModuleRoute>} />
        <Route path="secretariat/documents" element={<ModuleRoute permission="secretariat.use_agent_documents" moduleKey="secretariat"><Suspense fallback={<LoadingFallback />}><AgentDocumentsPage /></Suspense></ModuleRoute>} />
        <Route path="tableau" element={<ModuleRoute permission="tableau.view" moduleKey="tableau"><Suspense fallback={<LoadingFallback />}><TableauModulePage /></Suspense></ModuleRoute>} />
        <Route path="tableau/actualisations" element={<Navigate to="/tableau" replace />} />
        <Route path="tableau/base" element={<ModuleRoute permission="tableau.view" moduleKey="tableau"><Suspense fallback={<LoadingFallback />}><TableauModulePage /></Suspense></ModuleRoute>} />
        <Route path="tableau/imports" element={<ModuleRoute permission="tableau.import" moduleKey="tableau"><Suspense fallback={<LoadingFallback />}><TableauModulePage /></Suspense></ModuleRoute>} />
        <Route path="tableau/analyse" element={<ModuleRoute permission="tableau.view" moduleKey="tableau"><Suspense fallback={<LoadingFallback />}><TableauModulePage /></Suspense></ModuleRoute>} />
        <Route path="tableau/anomalies" element={<ModuleRoute permission="tableau.view" moduleKey="tableau"><Suspense fallback={<LoadingFallback />}><TableauModulePage /></Suspense></ModuleRoute>} />
        <Route path="tableau/comparaison" element={<ModuleRoute permission="tableau.compare" moduleKey="tableau"><Suspense fallback={<LoadingFallback />}><TableauModulePage /></Suspense></ModuleRoute>} />
        <Route path="tableau/rapports" element={<ModuleRoute permission="tableau.view" moduleKey="tableau"><Suspense fallback={<LoadingFallback />}><TableauModulePage /></Suspense></ModuleRoute>} />
        <Route path="tableau/reglages" element={<ModuleRoute permission="tableau.settings" moduleKey="tableau"><Suspense fallback={<LoadingFallback />}><TableauModulePage /></Suspense></ModuleRoute>} />
        <Route path="tableau/signature" element={<ModuleRoute permission="tableau.settings" moduleKey="tableau"><Suspense fallback={<LoadingFallback />}><TableauModulePage /></Suspense></ModuleRoute>} />
        <Route path="tableau/transferts" element={<ModuleRoute permission="tableau.view" moduleKey="tableau"><Suspense fallback={<LoadingFallback />}><TableauModulePage /></Suspense></ModuleRoute>} />
        <Route path="tableau/journal" element={<ModuleRoute permission="tableau.view_audit_logs" moduleKey="tableau"><Suspense fallback={<LoadingFallback />}><TableauModulePage /></Suspense></ModuleRoute>} />
        <Route element={<Suspense fallback={<LoadingFallback />}><BiblioCadre /></Suspense>}>
          <Route path="bibliotheque" element={<ModuleRoute permission="bibliotheque.view" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioAccueil /></Suspense></ModuleRoute>} />
          <Route path="bibliotheque/comptoir" element={<ModuleRoute permission="bibliotheque.prets" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioComptoir /></Suspense></ModuleRoute>} />
          <Route path="bibliotheque/catalogue" element={<ModuleRoute permission="bibliotheque.view" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioCatalogue /></Suspense></ModuleRoute>} />
          <Route path="bibliotheque/catalogue/:id" element={<ModuleRoute permission="bibliotheque.view" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioFicheOuvrage /></Suspense></ModuleRoute>} />
          <Route path="bibliotheque/lecteurs" element={<ModuleRoute permission="bibliotheque.view" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioLecteurs /></Suspense></ModuleRoute>} />
          <Route path="bibliotheque/lecteurs/:id" element={<ModuleRoute permission="bibliotheque.view" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioFicheLecteur /></Suspense></ModuleRoute>} />
          <Route path="bibliotheque/prets" element={<ModuleRoute permission="bibliotheque.view" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioPrets /></Suspense></ModuleRoute>} />
          <Route path="bibliotheque/reservations" element={<ModuleRoute permission="bibliotheque.prets" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioReservations /></Suspense></ModuleRoute>} />
          <Route path="bibliotheque/visites" element={<ModuleRoute permission="bibliotheque.lecteurs" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioVisites /></Suspense></ModuleRoute>} />
          <Route path="bibliotheque/recolement" element={<ModuleRoute permission="bibliotheque.recolement" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioRecolements /></Suspense></ModuleRoute>} />
          <Route path="bibliotheque/recolement/:id" element={<ModuleRoute permission="bibliotheque.recolement" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioRecolement /></Suspense></ModuleRoute>} />
          <Route path="bibliotheque/imports" element={<ModuleRoute permission="bibliotheque.import" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioImports /></Suspense></ModuleRoute>} />
          <Route path="bibliotheque/etiquettes" element={<ModuleRoute permission="bibliotheque.catalogue" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioEtiquettes /></Suspense></ModuleRoute>} />
          <Route path="bibliotheque/rapports" element={<ModuleRoute permission="bibliotheque.view" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioRapports /></Suspense></ModuleRoute>} />
          <Route path="bibliotheque/reglages" element={<ModuleRoute permission="bibliotheque.settings" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioReglages /></Suspense></ModuleRoute>} />
          <Route path="bibliotheque/journal" element={<ModuleRoute permission="bibliotheque.view_audit_logs" moduleKey="bibliotheque"><Suspense fallback={<LoadingFallback />}><BiblioJournal /></Suspense></ModuleRoute>} />
        </Route>
        <Route path="secretariat/manager" element={<ModuleRoute permission="secretariat.use_agent_manager" moduleKey="secretariat"><Suspense fallback={<LoadingFallback />}><AgentManagerPage /></Suspense></ModuleRoute>} />
        <Route path="secretariat/validations" element={<ModuleRoute permission="secretariat.view_approvals" moduleKey="secretariat"><Suspense fallback={<LoadingFallback />}><SecretariatApprovalsPage /></Suspense></ModuleRoute>} />
        <Route path="secretariat/parametres-ia" element={<ModuleRoute permission="secretariat.manage_ai_settings" moduleKey="secretariat"><Suspense fallback={<LoadingFallback />}><SecretariatSettingsPage /></Suspense></ModuleRoute>} />
        <Route path="rh/vue-ensemble" element={<ModuleRoute permission="rh.dashboard.view" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/employes" element={<ModuleRoute permission="rh.employees.view" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/contrats" element={<ModuleRoute permission="rh.contracts.view" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/presences" element={<ModuleRoute permission="rh.attendance.view" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/pointages" element={<ModuleRoute permission="rh.attendance.view" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/pointeuses" element={<ModuleRoute permission="rh.attendance.view" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/conges" element={<ModuleRoute permission="rh.leave.view" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/paie" element={<ModuleRoute permission="rh.payroll.view" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/bulletins" element={<ModuleRoute permission="rh.payslips.view" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/documents" element={<ModuleRoute permission="rh.documents.view" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/evaluations" element={<ModuleRoute permission="rh.evaluations.view" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/sanctions" element={<ModuleRoute permission="rh.sanctions.view" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/rapports" element={<ModuleRoute permission="rh.reports.view" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/configuration" element={<ModuleRoute permission="rh.settings.manage" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/configuration/:section" element={<ModuleRoute permission="rh.settings.manage" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/parametres" element={<ModuleRoute permission="rh.settings.manage" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="rh/parametres/:section" element={<ModuleRoute permission="rh.settings.manage" moduleKey="rh"><Suspense fallback={<LoadingFallback />}><HRModule /></Suspense></ModuleRoute>} />
        <Route path="services" element={<ProtectedRoute permission="services"><Suspense fallback={<LoadingFallback />}><ServiceDashboard /></Suspense></ProtectedRoute>} />
        <Route path="experts-comptables" element={<ProtectedRoute permission="experts_comptables"><Suspense fallback={<LoadingFallback />}><ExpertsComptables /></Suspense></ProtectedRoute>} />
        <Route path="experts-comptables/notes-debit" element={<ProtectedRoute permission="experts_comptables"><Suspense fallback={<LoadingFallback />}><NotesDebitExperts /></Suspense></ProtectedRoute>} />
        <Route path="experts-comptables/notes-debit/parametres" element={<ProtectedRoute permission="experts_comptables"><Suspense fallback={<LoadingFallback />}><NotesDebitParametres /></Suspense></ProtectedRoute>} />
        <Route path="clients" element={<ProtectedRoute permission={["encaissements", "sorties_fonds"]}><Suspense fallback={<LoadingFallback />}><Clients /></Suspense></ProtectedRoute>} />
        <Route path="settings" element={<ProtectedRoute permission="settings"><Suspense fallback={<LoadingFallback />}><Settings /></Suspense></ProtectedRoute>} />
        <Route path="historique-imports" element={<ProtectedRoute permission="historique_imports"><Suspense fallback={<LoadingFallback />}><ImportHistory /></Suspense></ProtectedRoute>} />
        <Route path="organisation-settings" element={<ProtectedRoute permission="organisation_settings"><Suspense fallback={<LoadingFallback />}><OrganisationSettings /></Suspense></ProtectedRoute>} />
        <Route path="super-admin" element={<SuperAdminRoute><Suspense fallback={<LoadingFallback />}><SuperAdmin /></Suspense></SuperAdminRoute>} />
        <Route path="ai-providers" element={<SuperAdminRoute><Suspense fallback={<LoadingFallback />}><AIProvidersPage /></Suspense></SuperAdminRoute>} />
        <Route path="global-monitoring" element={<SuperAdminRoute><Suspense fallback={<LoadingFallback />}><GlobalMonitoring /></Suspense></SuperAdminRoute>} />
        <Route path="denominations" element={<ProtectedRoute permission="denominations"><Suspense fallback={<LoadingFallback />}><Denominations /></Suspense></ProtectedRoute>} />
        <Route
          path="comptabilite"
          element={
            <ModuleRoute
              permission={['compta.lecture', 'compta.saisie', 'compta.validation', 'compta.cloture', 'compta.parametrage', 'compta.export']}
              moduleKey="comptabilite"
            >
              <Suspense fallback={<LoadingFallback />}><Comptabilite /></Suspense>
            </ModuleRoute>
          }
        />
      </Route>
    </Routes>
  )
}


export default function App() {
  return (
    <ErrorBoundary>
      <QueryClientProvider client={queryClient}>
      <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <AuthProvider>
          <PermissionsProvider>
            <NotificationProvider>
              <ConfirmProvider>
                <NumberInputWheelGuard />
                <Tilt3DController />
                <SessionExpiryHandler />
                <NotificationContainer />
                <OrganisationSettingsProvider>
                  <AppProvider>
                    <AppRoutes />
                  </AppProvider>
                </OrganisationSettingsProvider>
              </ConfirmProvider>
            </NotificationProvider>
          </PermissionsProvider>
        </AuthProvider>
      </BrowserRouter>
      </QueryClientProvider>
    </ErrorBoundary>
  )
}

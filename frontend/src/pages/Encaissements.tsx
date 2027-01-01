import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { ArrowRightLeft, Ban, Check, Landmark, Printer, Wallet } from 'lucide-react'
import { format } from 'date-fns'
import { downloadExcel } from '../utils/download'

import { apiRequest, ApiError } from '../lib/apiClient'
import { getBudgetPostes } from '../api/budget'
import { getServicesActifsEnCache } from '../api/services'
import { listComptesBancairesActifsEnCache } from '../api/banques'
import { listProjetsActivitesEnCache, ProjetActivite } from '../api/projetsActivites'
import { useAuth } from '../contexts/AuthContext'
import { usePermissions } from '../hooks/usePermissions'
import { Encaissement, Service } from '../types'
import type { CompteBancaire } from '../types/banque'
import { getPrintSettingsEnCache } from '../api/settings'
import type { EntreeCaisseLigne } from '../api/clotures'
import { toNumber } from '../utils/amount'
import { compareBudgetCodes } from '../utils/budgetCode'

import styles from './Encaissements.module.css'
import PrintReceipt from '../components/PrintReceipt'
import PaymentManager from '../components/PaymentManager'
import NotificationModal from '../components/NotificationModal'
import EncaissementForm from '../components/EncaissementForm'
import EncaissementTable from '../components/EncaissementTable'
import { useToast } from '../hooks/useToast'
import AffecterBudgetModal from '../components/AffecterBudgetModal'
import { libelleFiltreNature } from '../api/mouvementsHorsBudget'
import ReimputationEncaissement from '../components/ReimputationEncaissement'
import EncaissementFilters from '../components/EncaissementFilters'
// pdfGeneratorReports tire jspdf (135 ko gz) : importe statiquement ici, il
// pesait 82 % du chunk de cette route pour une action que l'utilisateur ne
// declenche peut-etre jamais. Meme patron que pages/Requisitions.tsx.
type PdfGeneratorReportsModule = typeof import('../utils/pdfGeneratorReports')
let _pdfGeneratorReportsModulePromise: Promise<PdfGeneratorReportsModule> | null = null
function loadPdfGeneratorReportsModule(): Promise<PdfGeneratorReportsModule> {
  if (!_pdfGeneratorReportsModulePromise) _pdfGeneratorReportsModulePromise = import('../utils/pdfGeneratorReports')
  return _pdfGeneratorReportsModulePromise
}
const generateEncaissementsReportPDF: PdfGeneratorReportsModule['generateEncaissementsReportPDF'] = async (...args) => {
  const mod = await loadPdfGeneratorReportsModule()
  return mod.generateEncaissementsReportPDF(...args)
}
import PageHeader from '../components/PageHeader'
import CaisseSessionBanner from '../components/CaisseSessionBanner'
import { listCaissesEnCache, type Caisse } from '../api/caisses'
import { useTreasuryLock } from '../hooks/useTreasuryLock'
import { useConfirmWithInput } from '../contexts/ConfirmContext'
import { useDebouncedValue } from '../hooks/useDebouncedValue'
import { libelleCompteBancaire } from '../utils/compteBancaire'
import { filtreEspacePdf } from '../utils/espaceTresoreriePdf'
import { useContexteTresorerie } from '../hooks/useContexteTresorerie'

interface Notification {
  type: 'success' | 'error' | 'warning' | 'info'
  title: string
  message: string
  details?: string
}

function buildQuery(params: Record<string, any>) {
  const sp = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v === undefined || v === null || v === '') return
    sp.set(k, String(v))
  })
  const qs = sp.toString()
  return qs ? `?${qs}` : ''
}

const normalizeDateInput = (value: string | null | undefined) => {
  if (!value) return null
  const raw = String(value).trim()
  if (/^\d{2}\/\d{2}\/\d{4}$/.test(raw)) {
    const [day, month, year] = raw.split('/')
    return `${year}-${month}-${day}`
  }
  if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) {
    return raw
  }
  const parsed = new Date(raw)
  if (Number.isNaN(parsed.getTime())) return null
  return format(parsed, 'yyyy-MM-dd')
}

interface EncaissementsProps {
  /** Intégrée à l'espace Trésorerie : ni en-tête ni bandeau de session, que l'espace porte. */
  embedded?: boolean
}

export default function Encaissements({ embedded = false }: EncaissementsProps = {}) {
  const { user } = useAuth()
  const { hasPermission, loading: permissionsLoading } = usePermissions()
  const confirmWithInput = useConfirmWithInput()
  const location = useLocation()
  // Posé par le tableau de bord (« À régulariser ») : un encours n'a pas de
  // période, la liste l'affiche donc sans borne de dates tant qu'il est actif.
  const [searchParams, setSearchParams] = useSearchParams()
  const natureParam = (searchParams.get('nature_mouvement') || '').toUpperCase()
  const navigate = useNavigate()
  // Dans l'espace Trésorerie (/tresorerie/caisse ou /banque), la liste est
  // l'espace lui-même et la création s'ouvre sous lui : on y revient ensuite.
  const dansEspace = location.pathname.startsWith('/tresorerie/')
  const isCreatePage = location.pathname.endsWith('/encaissements/nouveau')
  // Liste : /tresorerie/caisse/1/encaissements ; création : la même suivie de /nouveau.
  const listPath = dansEspace
    ? location.pathname.replace(/\/nouveau$/, '')
    : '/encaissements'
  const createPath = `${listPath}/nouveau`
  // Espace Caisse : une caisse précise ; espace Banque : un compte précis.
  const {
    canal: workspaceCanal,
    compteId: workspaceCompteId,
    caisseId: workspaceCaisseId,
    tous: vueEnsemble,
  } = useContexteTresorerie()
  const espaceBanque = workspaceCanal === 'BANQUE' && Boolean(workspaceCompteId)

  const [showForm, setShowForm] = useState(false)
  const [encaissements, setEncaissements] = useState<Encaissement[]>([])
  const [budgetLines, setBudgetPostes] = useState<any[]>([])
  /** L'année du budget dont viennent ces postes : l'exercice proposé pour une note. */
  const [anneeBudget, setAnneeBudget] = useState<number | null>(null)
  const [services, setServices] = useState<Service[]>([])
  const [projetsActivites, setProjetsActivites] = useState<ProjetActivite[]>([])
  const [loading, setLoading] = useState(true)
  const [pageSize, setPageSize] = useState(15)
  const [page, setPage] = useState(1)
  const [totalCount, setTotalCount] = useState(0)
  const [summaryTotals, setSummaryTotals] = useState({ totalNotesDebit: 0, totalPaye: 0 })
  const { isCaisseClosed: isCashClosed } = useTreasuryLock(workspaceCaisseId ? Number(workspaceCaisseId) : null)
  const [caisses, setCaisses] = useState<Caisse[]>([])
  useEffect(() => {
    // Aussi dans l'espace Banque : une note trouvée ailleurs nomme sa caisse.
    listCaissesEnCache().then(setCaisses).catch(() => {})
  }, [])
  const [comptesBancaires, setComptesBancaires] = useState<CompteBancaire[]>([])
  const [comptesBancairesLoading, setComptesBancairesLoading] = useState(true)

  const [proformas, setProformas] = useState<Encaissement[]>([])
  // Entrées de caisse qui ne passent pas par une note de débit : aujourd'hui les
  // approvisionnements banque -> caisse. Volontairement tenues hors des totaux
  // d'encaissements (ce ne sont pas des recettes clients).
  const [entreesCaisse, setEntreesCaisse] = useState<EntreeCaisseLigne[]>([])
  // Versements reçus dans la période sur des notes émises AVANT elle : la
  // liste ci-dessus range les notes à leur date d'émission, un complément
  // payé aujourd'hui sur une note de la semaine dernière n'y figurait pas.
  const [complementsAnterieurs, setComplementsAnterieurs] = useState<any[]>([])
  const [entreesCaisseTotaux, setEntreesCaisseTotaux] = useState({ usd: 0, cdf: 0 })

  const [printingEncaissement, setPrintingEncaissement] = useState<Encaissement | null>(null)
  const [managingPayment, setManagingPayment] = useState<Encaissement | null>(null)
  // Recherche (N° ou nom) dans un espace : les notes trouvées ailleurs, grisées,
  // avec leur espace légitime — payée à la caisse, cherchée à la banque.
  const [ailleurs, setAilleurs] = useState<Encaissement[]>([])
  const [ouvertureAilleurs, setOuvertureAilleurs] = useState<string | null>(null)
  const { notifyError } = useToast()

  const [notification, setNotification] = useState<Notification | null>(null)
  // Encaissement reçu hors budget dont on est en train de décider l'imputation.
  const [affectationEncaissement, setAffectationEncaissement] = useState<Encaissement | null>(null)
  const [reimputationEncaissement, setReimputationEncaissement] = useState<Encaissement | null>(null)
  // Garde de réentrance de l'export Excel. Le bouton vit dans le composant
  // de filtres (EncaissementsFilters), qui n'expose pas d'état occupé : un
  // useRef est ce qui empêche ici cinq clics de créer cinq jobs quand le
  // serveur répond 202 et que rien ne bouge pendant deux minutes. Un ref et
  // non un state : la valeur est lue et écrite dans le même tour, avant le
  // prochain rendu.
  const exportExcelEnCoursRef = useRef(false)

  const today = useMemo(() => format(new Date(), 'yyyy-MM-dd'), [])
  const [dateDebut, setDateDebut] = useState(today)
  const [dateFin, setDateFin] = useState(today)
  const [pendingDateDebut, setPendingDateDebut] = useState(today)
  const [pendingDateFin, setPendingDateFin] = useState(today)
  const [filterStatut, setFilterStatut] = useState<string>('')
  const [filterOperationStatus, setFilterOperationStatus] = useState<string>('ACTIVE')
  const [filterDeletedStatus, setFilterDeletedStatus] = useState<string>('all')
  // Les annulées et supprimées restent dans le classeur pour la trace, hors
  // totaux ; décoché, l'export ne porte que les actives.
  const [exportAvecAnnulations, setExportAvecAnnulations] = useState(true)
  // Le numéro de note de débit se cherche comme un client se choisit dans le
  // formulaire : la frappe alimente une liste de propositions, et RIEN d'autre.
  // Le filtre — donc la liste, ses totaux et sa pagination — ne bouge qu'au
  // numéro retenu. Retarder l'appel ne suffisait pas : même différé, il
  // réorganisait l'écran sous les doigts de qui tape.
  const [numeroSaisi, setNumeroSaisi] = useState('')
  const [filterNumeroRecu, setFilterNumeroRecu] = useState('')
  const [numeroSuggestions, setNumeroSuggestions] = useState<any[]>([])
  const [isSearchingNumeros, setIsSearchingNumeros] = useState(false)
  //: Vrai quand la recherche n'a PAS abouti. « Aucun résultat » et « la
  //: requête a échoué » sont deux réponses différentes : les confondre fait
  //: conclure qu'une note n'existe pas alors qu'on n'a pas su la chercher.
  const [rechercheNumerosEnEchec, setRechercheNumerosEnEchec] = useState(false)
  const debouncedNumeroSaisi = useDebouncedValue(numeroSaisi)

  // Le payeur se cherche comme le numéro : la frappe propose, le choix filtre.
  // Retarder l'appel ne suffisait pas — même différé, il réorganisait la liste,
  // ses totaux et sa pagination pendant qu'on tapait.
  const [clientSaisi, setClientSaisi] = useState('')
  const [filterClient, setFilterClient] = useState('')
  const [clientSuggestions, setClientSuggestions] = useState<any[]>([])
  const [isSearchingClients, setIsSearchingClients] = useState(false)
  const [rechercheClientsEnEchec, setRechercheClientsEnEchec] = useState(false)
  const debouncedClientSaisi = useDebouncedValue(clientSaisi)
  const [filterBudgetPosteId, setFilterBudgetPosteId] = useState<string>('')
  // Caisse ou banque : la note répond par ses versements, son en-tête à défaut
  // (même règle côté serveur que les rapports de trésorerie).
  const [filterCanal, setFilterCanal] = useState<string>(workspaceCanal)
  const [tauxChange, setTauxChange] = useState<number>(1)
  const [libellePresets, setLibellePresets] = useState<string[]>([])

  const userServiceIds = useMemo(() => {
    if (user?.service_ids && user.service_ids.length > 0) return user.service_ids
    if (user?.service_id) return [user.service_id]
    return []
  }, [user?.service_ids, user?.service_id])

  const isServiceUser = useMemo(() => {
    return userServiceIds.length > 0 && user?.role !== 'admin' && user?.role !== 'super_admin'
  }, [userServiceIds, user?.role])

  const formatCurrency = useCallback((amount: string | number | null | undefined) => {
    return new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'USD' }).format(toNumber(amount))
  }, [])

  /** Ce qui reste à imputer sur un encaissement hors budget : le montant
   *  réellement encaissé, moins ce que des régularisations partielles ont déjà
   *  affecté. Le serveur refait ce calcul et tranche ; l'afficher ici évite
   *  seulement de proposer un plafond qu'il refusera. */
  const resteAAffecter = useCallback((enc: Encaissement) => {
    const encaisse = toNumber(enc.montant_paye || enc.montant_total || enc.montant || 0)
    const dejaAffecte = toNumber(enc.montant_affecte_budget || 0)
    return Math.max(0, Math.round((encaisse - dejaAffecte + Number.EPSILON) * 100) / 100)
  }, [])

  const loadData = useCallback(async () => {
    try {
      setLoading(true)

      // La page de création n'affiche ni liste, ni pro forma, ni entrées de
      // caisse. Sur mobile, attendre ces trois requêtes avant de montrer le
      // formulaire donnait l'impression que l'encaissement était impossible.
      // Seul le référentiel de services est nécessaire à la saisie ; les autres
      // dépendances du formulaire se chargent déjà séparément en parallèle.
      if (isCreatePage) {
        const servicesRes = await getServicesActifsEnCache()
        setServices(Array.isArray(servicesRes) ? servicesRes : [])
        return
      }

      // Chercher un numéro ou un payeur précis, c'est vouloir CES opérations —
      // pas « celles qui tombent dans la période affichée ». L'écran s'ouvre sur
      // aujourd'hui : sans cette exception, une note retrouvée par son numéro
      // reste muette derrière une période qu'on n'a pas pensé à élargir, et
      // l'écran répond « aucun encaissement » à propos de ce qu'il venait de
      // proposer lui-même. La période reste maîtresse du reste du temps.
      const rechercheCiblee = Boolean(filterNumeroRecu || filterClient || natureParam)

      const encPath =
        '/encaissements' + buildQuery({
          include: 'expert_comptable',
          date_debut: rechercheCiblee ? '' : dateDebut,
          date_fin: rechercheCiblee ? '' : dateFin,
          statut_paiement: filterStatut,
          numero_recu: filterNumeroRecu,
          client: filterClient,
          budget_poste_id: filterBudgetPosteId,
          canal: filterCanal,
          compte_bancaire_id: workspaceCompteId,
          caisse_id: workspaceCaisseId,
          operation_status: filterOperationStatus,
          // Le tableau de bord ne compte pas les notes supprimées.
          deleted_status: natureParam ? 'active' : filterDeletedStatus,
          nature_mouvement: natureParam,
          est_proforma: false,
          order: 'date_encaissement.desc',
          limit: pageSize,
          offset: (page - 1) * pageSize,
          include_summary: true,
        })
      const proformaPath =
        '/encaissements' +
        buildQuery({
          include: 'expert_comptable',
          est_proforma: true,
          canal: filterCanal,
          compte_bancaire_id: workspaceCompteId,
          caisse_id: workspaceCaisseId,
          order: 'date_encaissement.desc',
          limit: 200,
          offset: 0,
        })

      // Entrées hors notes : dans l'espace d'une caisse, ce qu'elle a reçu
      // (approvisionnements, transferts) ; dans celui d'un compte bancaire,
      // ce que le compte a reçu (versements de la caisse, transferts).
      const entreesPath = espaceBanque
        ? '/encaissements/entrees-banque' +
          buildQuery({ compte_bancaire_id: workspaceCompteId, date_debut: dateDebut, date_fin: dateFin, limit: 200 })
        : '/encaissements/entrees-caisse' +
          buildQuery({ date_debut: dateDebut, date_fin: dateFin, caisse_id: workspaceCaisseId, limit: 200 })

      const versementsPath =
        '/reports/versements' + buildQuery({ date_debut: dateDebut, date_fin: dateFin, canal: filterCanal, compte_bancaire_id: workspaceCompteId, caisse_id: workspaceCaisseId })

      const [encRes, proRes, servicesRes, entreesRes, versementsRes] = await Promise.all([
        apiRequest<any>('GET', encPath),
        apiRequest<any>('GET', proformaPath),
        getServicesActifsEnCache(),
        // Cette liste est indicative : son échec ne doit pas vider l'écran.
        apiRequest<any>('GET', entreesPath).catch(() => null),
        // Indicative aussi ; inutile pour une recherche ciblée, qui ignore la période.
        rechercheCiblee || !dateDebut
          ? Promise.resolve(null)
          : apiRequest<any>('GET', versementsPath).catch(() => null),
      ])

      // Seuls les versements dont la note est ANTÉRIEURE à la période : les
      // autres sont déjà visibles dans la liste, sur la ligne de leur note.
      setComplementsAnterieurs(
        (Array.isArray(versementsRes) ? versementsRes : []).filter(
          (v: any) => v.date_encaissement && format(new Date(v.date_encaissement), 'yyyy-MM-dd') < dateDebut,
        ),
      )

      setEntreesCaisse(Array.isArray(entreesRes?.items) ? entreesRes.items : [])
      setEntreesCaisseTotaux({
        usd: toNumber(entreesRes?.total_usd ?? 0),
        cdf: toNumber(entreesRes?.total_cdf ?? 0),
      })

      const encItems = Array.isArray(encRes) ? encRes : (encRes?.items ?? [])
      setEncaissements(encItems)
      const proItems = Array.isArray(proRes) ? proRes : (proRes?.items ?? [])
      setProformas(Array.isArray(proItems) ? proItems : [])
      setTotalCount(
        typeof encRes?.total === 'number' ? encRes.total : Array.isArray(encItems) ? encItems.length : 0
      )
      if (encRes?.total_montant_facture !== undefined || encRes?.total_montant_paye !== undefined) {
        setSummaryTotals({
          totalNotesDebit: toNumber(encRes.total_montant_facture ?? 0),
          totalPaye: toNumber(encRes.total_montant_paye ?? 0),
        })
      } else {
        const fallbackTotalNotesDebit = (encItems as Encaissement[]).reduce(
          (sum, e) => sum + toNumber(e.montant_total || e.montant || 0),
          0
        )
        const fallbackTotalPaye = (encItems as Encaissement[]).reduce(
          (sum, e) => sum + toNumber(e.montant_paye || 0),
          0
        )
        setSummaryTotals({ totalNotesDebit: fallbackTotalNotesDebit, totalPaye: fallbackTotalPaye })
      }
      setServices(Array.isArray(servicesRes) ? servicesRes : [])
    } catch (error) {
      console.error('Error loading data:', error)
      let details = 'Vérifie la connexion au backend / API_BASE_URL.'
      if (error instanceof ApiError) {
        const payloadDetail = (error.payload as any)?.detail
        if (typeof payloadDetail === 'string') {
          details = payloadDetail
        } else if (Array.isArray(payloadDetail)) {
          details = payloadDetail.map((d) => d?.msg || d?.message || String(d)).join(' | ')
        } else if (error.message) {
          details = error.message
        }
        if (error.payload) {
          const payloadStr = JSON.stringify(error.payload)
          if (payloadStr && payloadStr !== '{}' && !details.includes(payloadStr)) {
            details = `${details} | ${payloadStr}`
          }
        }
      } else if (error && typeof (error as any).message === 'string') {
        details = (error as any).message
      } else {
        details = String(error)
      }
      setNotification({
        type: 'error',
        title: 'Erreur de chargement',
        message: 'Impossible de charger les données.',
        details,
      })
    } finally {
      setLoading(false)
    }
  }, [
    espaceBanque,
    dateDebut,
    dateFin,
    filterStatut,
    filterNumeroRecu,
    filterClient,
    filterBudgetPosteId,
    filterCanal,
    filterOperationStatus,
    filterDeletedStatus,
    workspaceCompteId,
    workspaceCaisseId,
    natureParam,
    pageSize,
    page,
    isCreatePage,
  ])

  const loadBudgetLines = useCallback(
    async (serviceId: number | null) => {
      if (isServiceUser && !serviceId) {
        setBudgetPostes([])
        return
      }
      if (isServiceUser || serviceId) {
        const res = await apiRequest<any>('GET', '/budget/lines/autorisees', {
          params: {
            type: 'RECETTE',
            active: true,
            service_id: serviceId ?? undefined,
          },
        })
        setBudgetPostes(res?.lignes ?? [])
        setAnneeBudget(res?.annee ?? null)
        return
      }
      const budgetRes = await getBudgetPostes({ type: 'RECETTE', active: true })
      setBudgetPostes(budgetRes?.postes ?? [])
      setAnneeBudget(budgetRes?.annee ?? null)
    },
    [isServiceUser]
  )

  useEffect(() => {
    loadData()
  }, [loadData])

  // Canal temps réel : un encaissement enregistré, modifié ou annulé par un autre
  // utilisateur recharge la liste affichée (pas le formulaire de saisie).
  useEffect(() => {
    if (isCreatePage) return
    let minuteur: number | null = null
    const surModification = (event: Event) => {
      const chemin = String((event as CustomEvent<{ chemin?: string }>).detail?.chemin || '')
      if (!/^\/(encaissements|recettes-a-identifier|fonds-tiers|clotures)(\/|$)/.test(chemin)) return
      if (minuteur !== null) window.clearTimeout(minuteur)
      minuteur = window.setTimeout(() => { minuteur = null; void loadData() }, 400)
    }
    window.addEventListener('donnees-modifiees', surModification)
    return () => {
      window.removeEventListener('donnees-modifiees', surModification)
      if (minuteur !== null) window.clearTimeout(minuteur)
    }
  }, [isCreatePage, loadData])

  useEffect(() => {
    const loadComptes = async () => {
      try {
        const res = await listComptesBancairesActifsEnCache()
        setComptesBancaires(Array.isArray(res) ? res : [])
      } catch {
        setComptesBancaires([])
      } finally {
        setComptesBancairesLoading(false)
      }
    }
    loadComptes()
  }, [])

  useEffect(() => {
    listProjetsActivitesEnCache(true).then(setProjetsActivites).catch(() => setProjetsActivites([]))
  }, [])

  useEffect(() => {
    loadBudgetLines(null)
  }, [loadBudgetLines])

  const loadPrintSettings = useCallback(async () => {
    try {
      const settings = await getPrintSettingsEnCache()
      const rate = Number(settings.exchange_rate_cdf || settings.exchange_rate || 1)
      setTauxChange(rate > 0 ? rate : 1)
      const presetsRaw = String(settings.encaissement_libelle_presets || '')
      const presets = presetsRaw
        .split(/\r?\n+/)
        .map((item) => item.trim())
        .filter((item) => item.length > 0)
      setLibellePresets(presets)
    } catch {
      setTauxChange(1)
      setLibellePresets([])
    }
  }, [])

  useEffect(() => {
    loadPrintSettings()
  }, [loadPrintSettings])

  useEffect(() => {
    setPage(1)
  }, [dateDebut, dateFin, filterStatut, filterNumeroRecu, filterClient, filterBudgetPosteId, filterCanal, filterOperationStatus, filterDeletedStatus, pageSize])

  // Propositions de numéros pendant la frappe. Cet appel ne touche NI la liste,
  // NI les totaux, NI la pagination : il ne remplit qu'un menu sous le champ.
  // C'est toute la différence avec l'ancien comportement.
  useEffect(() => {
    const terme = debouncedNumeroSaisi.trim()
    if (terme.length < 2) {
      setNumeroSuggestions([])
      setRechercheNumerosEnEchec(false)
      return
    }
    let annule = false
    setIsSearchingNumeros(true)
    setRechercheNumerosEnEchec(false)
    apiRequest<any[]>('GET', '/encaissements/suggestions-numero', {
      params: { q: terme, limit: 8 },
    })
      .then((res) => {
        if (!annule) setNumeroSuggestions(Array.isArray(res) ? res : [])
      })
      .catch((error) => {
        if (!annule) {
          console.error('Error searching note numbers:', error)
          setNumeroSuggestions([])
          setRechercheNumerosEnEchec(true)
        }
      })
      .finally(() => {
        if (!annule) setIsSearchingNumeros(false)
      })
    return () => { annule = true }
  }, [debouncedNumeroSaisi])

  // Propositions de payeurs. Elles viennent des encaissements eux-mêmes, jamais
  // du référentiel clients : tout ce qui est proposé rend au moins une ligne, et
  // le compte annoncé le dit d'avance.
  useEffect(() => {
    const terme = debouncedClientSaisi.trim()
    if (terme.length < 2) {
      setClientSuggestions([])
      setRechercheClientsEnEchec(false)
      return
    }
    let annule = false
    setIsSearchingClients(true)
    setRechercheClientsEnEchec(false)
    apiRequest<any[]>('GET', '/encaissements/suggestions-client', {
      params: { q: terme, limit: 8 },
    })
      .then((res) => {
        if (!annule) setClientSuggestions(Array.isArray(res) ? res : [])
      })
      .catch((error) => {
        if (!annule) {
          console.error('Error searching payers:', error)
          setClientSuggestions([])
          setRechercheClientsEnEchec(true)
        }
      })
      .finally(() => {
        if (!annule) setIsSearchingClients(false)
      })
    return () => { annule = true }
  }, [debouncedClientSaisi])

  const appliquerClient = useCallback((valeur: string) => {
    const payeur = valeur.trim()
    setClientSaisi(payeur)
    setFilterClient(payeur)
    setClientSuggestions([])
  }, [])

  const changerClientSaisi = useCallback((valeur: string) => {
    setClientSaisi(valeur)
    if (!valeur.trim()) {
      setFilterClient('')
      setClientSuggestions([])
    }
  }, [])

  // Le filtre ne bouge qu'ici : sur un numéro choisi, sur Entrée, ou quand le
  // champ est vidé. Vider doit rendre l'écran complet, pas « aucun résultat ».
  const appliquerNumero = useCallback((valeur: string) => {
    const numero = valeur.trim()
    setNumeroSaisi(numero)
    setFilterNumeroRecu(numero)
    setNumeroSuggestions([])
  }, [])

  // Arrivée depuis un autre espace (« Ouvrir dans l'espace Caisse ») : la
  // recherche suit, la note est trouvée d'emblée.
  useEffect(() => {
    const numero = searchParams.get('numero')
    if (!numero) return
    appliquerNumero(numero)
    const next = new URLSearchParams(searchParams)
    next.delete('numero')
    setSearchParams(next, { replace: true })
  }, [searchParams, setSearchParams, appliquerNumero])

  const changerNumeroSaisi = useCallback((valeur: string) => {
    setNumeroSaisi(valeur)
    // Champ vidé : le filtre tombe tout de suite, sans attendre une validation
    // que personne ne pense à faire après avoir tout effacé.
    if (!valeur.trim()) {
      setFilterNumeroRecu('')
      setNumeroSuggestions([])
    }
  }, [])

  const totalPages = Math.max(1, Math.ceil(totalCount / pageSize))
  const safePage = Math.min(page, totalPages)

  const budgetTree = useMemo(() => {
    const nodes = new Map<number, any>()
    const roots: any[] = []

    budgetLines.forEach((line: any) => {
      nodes.set(line.id, { ...line, children: [] })
    })

    budgetLines.forEach((line: any) => {
      const node = nodes.get(line.id)
      if (line.parent_id && nodes.has(line.parent_id)) {
        nodes.get(line.parent_id).children.push(node)
      } else {
        roots.push(node)
      }
    })

    const sortNodes = (list: any[]) => {
      list.sort((a, b) => compareBudgetCodes(a.code, b.code))
      list.forEach((item) => sortNodes(item.children))
    }
    sortNodes(roots)
    return roots
  }, [budgetLines])

  useEffect(() => {
    if (page > totalPages) {
      setPage(totalPages)
    }
  }, [page, totalPages])

  const filteredEncaissements = useMemo(() => {
    const items = Array.isArray(encaissements) ? [...encaissements] : []
    items.sort((a, b) => {
      const da = new Date(a.date_encaissement).getTime()
      const db = new Date(b.date_encaissement).getTime()
      if (db !== da) return db - da
      const ca = new Date(a.created_at).getTime()
      const cb = new Date(b.created_at).getTime()
      return cb - ca
    })
    return items
  }, [encaissements])

  const totalEncaissements = useMemo(() => summaryTotals.totalPaye, [summaryTotals.totalPaye])
  const totalMontantNotesDebit = useMemo(() => summaryTotals.totalNotesDebit, [summaryTotals.totalNotesDebit])
  const totalResteAPayer = useMemo(() => totalMontantNotesDebit - totalEncaissements, [totalMontantNotesDebit, totalEncaissements])

  const resetFilters = useCallback(() => {
    setPendingDateDebut(today)
    setPendingDateFin(today)
    setDateDebut(today)
    setDateFin(today)
    setFilterStatut('')
    setFilterOperationStatus('ACTIVE')
    setFilterDeletedStatus('all')
    setNumeroSaisi('')
    setFilterNumeroRecu('')
    setNumeroSuggestions([])
    setClientSaisi('')
    setFilterClient('')
    setClientSuggestions([])
    setFilterBudgetPosteId('')
    // Dans un espace, le canal reste celui de l'espace.
    setFilterCanal(workspaceCanal)
    setPage(1)
  }, [today, workspaceCanal])

  const applyDateFilters = useCallback(() => {
    setDateDebut(pendingDateDebut)
    setDateFin(pendingDateFin)
    setPage(1)
  }, [pendingDateDebut, pendingDateFin])

  const hasPendingDateFilters = pendingDateDebut !== dateDebut || pendingDateFin !== dateFin
  // Filtres qui n'ont de sens que pour une note de débit : quand l'un d'eux est
  // actif, les entrées internes sont masquées (écran comme exports), sinon la
  // liste contredirait les filtres affichés.
  const hasClientFilters = Boolean(
    filterStatut || filterNumeroRecu || filterClient || filterBudgetPosteId
  )
  // Une entrée interne de caisse (approvisionnement) entre en caisse : un
  // filtre « Banque » l'écarte, comme le fait l'export Excel.
  const masquerEntreesCaisse = hasClientFilters || (filterCanal === 'BANQUE' && !espaceBanque)
  // Recherche par N° ou par nom dans un espace précis : ce qui correspond
  // ailleurs (autre caisse, autre compte, autre canal) est montré à part, grisé.
  const espacePrecis = Boolean(workspaceCaisseId || workspaceCompteId) && !vueEnsemble
  const caisseParDefaut = caisses.find((c) => c.is_default)
  const estIci = useCallback(
    (l: NonNullable<Encaissement['lieux']>[number]) =>
      workspaceCaisseId
        ? l.canal === 'CAISSE' && String(l.caisse_id ?? caisseParDefaut?.id ?? '') === String(workspaceCaisseId)
        : l.canal === 'BANQUE' && String(l.compte_bancaire_id ?? '') === String(workspaceCompteId),
    [workspaceCaisseId, workspaceCompteId, caisseParDefaut?.id],
  )
  const nomDuLieu = (l: NonNullable<Encaissement['lieux']>[number]) => {
    if (l.canal === 'CAISSE') {
      const caisse = caisses.find((c) => c.id === l.caisse_id) || (l.caisse_id == null ? caisseParDefaut : undefined)
      return caisse?.nom || 'Caisse'
    }
    const compte = comptesBancaires.find((c) => c.id === l.compte_bancaire_id)
    return compte ? `Banque ${libelleCompteBancaire(compte, { numero: false })}` : 'Banque'
  }
  const cheminVersLieu = (l: NonNullable<Encaissement['lieux']>[number], numero?: string | null) => {
    const id = l.canal === 'CAISSE' ? l.caisse_id ?? caisseParDefaut?.id : l.compte_bancaire_id
    const base = `/tresorerie/${l.canal === 'CAISSE' ? 'caisse' : 'banque'}/${id ?? 'tous'}/encaissements`
    return numero ? `${base}?numero=${encodeURIComponent(numero)}` : base
  }
  useEffect(() => {
    const numero = filterNumeroRecu.trim()
    const payeur = filterClient.trim()
    if (loading || !espacePrecis || (!numero && !payeur)) {
      setAilleurs([])
      return
    }
    let actif = true
    apiRequest<any>('GET', '/encaissements', {
      params: {
        include: 'expert_comptable',
        ...(numero ? { numero_recu: numero } : {}),
        ...(payeur ? { client: payeur } : {}),
        operation_status: 'ACTIVE',
        est_proforma: false,
        order: 'date_encaissement.desc',
        limit: 20,
      },
    })
      .then((res) => {
        if (!actif) return
        const items: Encaissement[] = Array.isArray(res) ? res : res?.items ?? []
        const ici = new Set(encaissements.map((e) => e.id))
        // Une note entrée aussi ici (réglée aux deux endroits) est dans la liste normale.
        setAilleurs(items.filter((e) => !ici.has(e.id) && !(e.lieux || []).some(estIci)))
      })
      .catch(() => { if (actif) setAilleurs([]) })
    return () => { actif = false }
  }, [loading, espacePrecis, filterNumeroRecu, filterClient, encaissements, estIci])

  const hasActiveFilters = dateDebut || dateFin || filterStatut || filterNumeroRecu || filterClient || filterBudgetPosteId || (filterCanal && !workspaceCanal) || filterOperationStatus !== 'ACTIVE' || filterDeletedStatus !== 'all'
  // Présentation seule : ce qu'annonce le bouton « Filtres » quand le panneau
  // est replié sur téléphone. La période par défaut (aujourd'hui) ne compte pas
  // comme un filtre ; elle est ignorée, comme à l'écran, pendant une recherche ciblée.
  const rechercheCiblee = Boolean(filterNumeroRecu || filterClient)
  const nbFiltresActifs = [
    !rechercheCiblee && (dateDebut !== today || dateFin !== today),
    filterStatut,
    filterNumeroRecu,
    filterClient,
    filterBudgetPosteId,
    filterCanal,
    filterOperationStatus !== 'ACTIVE',
    filterDeletedStatus !== 'all',
  ].filter(Boolean).length
  const jourCourt = (iso: string) => (iso ? iso.split('-').reverse().join('/') : '…')
  const resumeFiltres = filterNumeroRecu
    ? `N° ${filterNumeroRecu}`
    : filterClient
    ? filterClient
    : dateDebut === dateFin
    ? (dateDebut === today ? 'Aujourd’hui' : jourCourt(dateDebut))
    : `${jourCourt(dateDebut)} → ${jourCourt(dateFin)}`

  const exportToExcel = useCallback(async () => {
    // Sans cette garde, un export mis en file (202) laisse le bouton muet : le
    // réflexe est de recliquer, et le serveur refuse au sixième job actif
    // (429, export_jobs.soumettre) après en avoir créé cinq pour rien.
    if (exportExcelEnCoursRef.current) {
      setNotification({
        type: 'info',
        title: 'Export en cours',
        message: "Un export Excel est déjà en cours de préparation. Le téléchargement démarrera automatiquement dès qu'il sera prêt.",
      })
      return
    }
    exportExcelEnCoursRef.current = true
    try {
      // Même exception que la liste et l'export PDF : le classeur doit contenir
      // ce que la recherche a montré, quelle que soit la période affichée.
      const rechercheCiblee = Boolean(filterNumeroRecu || filterClient)
      const suffix = rechercheCiblee
        ? (filterNumeroRecu || filterClient).replace(/[^\w-]+/g, '_')
        : `${dateDebut || 'debut'}_${dateFin || 'fin'}`
      await downloadExcel('/exports/encaissements', {
        date_debut: rechercheCiblee ? '' : dateDebut,
        date_fin: rechercheCiblee ? '' : dateFin,
        statut_paiement: filterStatut,
        numero_recu: filterNumeroRecu,
        client: filterClient,
        budget_poste_id: filterBudgetPosteId,
        canal: filterCanal,
        compte_bancaire_id: workspaceCompteId,
        caisse_id: workspaceCaisseId,
        operation_status: filterOperationStatus,
        deleted_status: filterDeletedStatus,
        est_proforma: false,
        avec_annulations: exportAvecAnnulations,
      }, `encaissements_${suffix}.xlsx`, {
        // Seul instant où la page apprend que l'export part en file d'attente :
        // le serveur a répondu 202, la génération dure, et sans ce message rien
        // a l'ecran ne distingue cette attente d'un bouton casse.
        onMiseEnFile: () =>
          setNotification({
            type: 'info',
            title: 'Export en préparation',
            message: "Cet export est généré en arrière-plan. Laissez cette page ouverte : le téléchargement démarrera automatiquement dès que le fichier sera prêt.",
          }),
      })
    } catch (error: any) {
      console.error('Error exporting encaissements:', error)
      setNotification({
        type: 'error',
        // Le serveur explique pourquoi il refuse (export trop volumineux :
        // combien de lignes, quelle limite, quoi faire). Le message générique
        // ne sert que si la requête n'a même pas abouti.
        message: error?.message || "Impossible d'exporter les encaissements.",
        title: "Erreur d'export",
      })
    } finally {
      exportExcelEnCoursRef.current = false
    }
  }, [
    dateDebut,
    dateFin,
    filterStatut,
    filterNumeroRecu,
    filterClient,
    filterBudgetPosteId,
    filterCanal,
    filterOperationStatus,
    filterDeletedStatus,
    exportAvecAnnulations,
    workspaceCompteId,
    workspaceCaisseId,
  ])

  const exportToPDF = useCallback(async () => {
    // Même exception que la liste : un export lancé sur une recherche ciblée
    // doit contenir ce qui a été trouvé, pas un document vide.
    const rechercheCiblee = Boolean(filterNumeroRecu || filterClient)
    const startFilter = rechercheCiblee ? null : normalizeDateInput(dateDebut)
    const endFilter = rechercheCiblee ? null : normalizeDateInput(dateFin)
    const exportPath =
      '/encaissements' +
      buildQuery({
        include: 'expert_comptable',
        date_debut: rechercheCiblee ? '' : (startFilter ?? dateDebut),
        date_fin: rechercheCiblee ? '' : (endFilter ?? dateFin),
        statut_paiement: filterStatut,
        numero_recu: filterNumeroRecu,
        client: filterClient,
        budget_poste_id: filterBudgetPosteId,
        canal: filterCanal,
        compte_bancaire_id: workspaceCompteId,
        caisse_id: workspaceCaisseId,
        operation_status: filterOperationStatus,
        deleted_status: filterDeletedStatus,
        est_proforma: false,
        order: 'date_encaissement.desc',
        limit: 5000,
        offset: 0,
      })
    const exportRes = await apiRequest<Encaissement[]>('GET', exportPath)
    const exportItems = Array.isArray(exportRes) ? exportRes : (exportRes as any)?.items ?? []

    const filteredItems = (startFilter || endFilter)
      ? exportItems.filter((enc: Encaissement) => {
          const encDate = normalizeDateInput(String(enc.date_encaissement || ''))
          if (!encDate) return false
          if (startFilter && encDate < startFilter) return false
          if (endFilter && encDate > endFilter) return false
          return true
        })
      : exportItems

    const dataForPDF = filteredItems.map((enc: Encaissement) => ({
      ...enc,
      client: enc.expert_comptable
        ? `${enc.expert_comptable.numero_ordre} - ${enc.expert_comptable.nom_denomination}`
        : enc.client_nom || '',
      matricule: enc.expert_comptable?.numero_ordre || (enc as any).matricule || '',
      rubrique: enc.budget_poste_code
        ? `${enc.budget_poste_code} - ${enc.budget_poste_libelle || ''}`.trim()
        : '—',
    }))

    const start = startFilter || dateDebut || format(new Date(), 'yyyy-MM-dd')
    const end = endFilter || dateFin || format(new Date(), 'yyyy-MM-dd')

    await generateEncaissementsReportPDF(dataForPDF as any, {
      dateDebut: start,
      dateFin: end,
      filters: [
        filterStatut
          ? {
              label: 'Statut',
              value:
                filterStatut === 'complet'
                  ? 'Payé'
                  : filterStatut === 'partiel'
                  ? 'Partiel'
                  : filterStatut === 'avance'
                  ? 'Avance'
                  : filterStatut,
            }
          : null,
        filterNumeroRecu ? { label: 'N° Note de débit', value: filterNumeroRecu } : null,
        filterClient ? { label: 'Client', value: filterClient } : null,
        filterCanal && !workspaceCanal ? { label: 'Encaissé sur', value: filterCanal === 'BANQUE' ? 'Banque' : 'Caisse' } : null,
        filtreEspacePdf({
          canal: workspaceCanal,
          caisseId: workspaceCaisseId,
          compteId: workspaceCompteId,
          tous: vueEnsemble,
          caisses,
          comptes: comptesBancaires,
        }),
        filterOperationStatus !== 'ACTIVE'
          ? { label: 'Opérations', value: filterOperationStatus }
          : null,
        filterDeletedStatus !== 'all'
          ? { label: 'Suppression', value: filterDeletedStatus === 'deleted' ? 'Supprimés' : 'Actifs' }
          : null,
      ],
      // Un filtre propre aux notes de débit (client, poste, statut) n'a pas de
      // sens pour un transfert interne : on les omet alors, comme l'export Excel.
      entreesInternes: masquerEntreesCaisse ? [] : entreesCaisse,
    })
  }, [dateDebut, dateFin, filterStatut, filterNumeroRecu, filterClient, filterBudgetPosteId, filterCanal, filterOperationStatus, filterDeletedStatus, entreesCaisse, masquerEntreesCaisse, workspaceCanal, workspaceCaisseId, workspaceCompteId, vueEnsemble, caisses, comptesBancaires])

  const handleConvertProforma = async (proforma: Encaissement) => {
    if (!proforma?.id) return
    const confirmed = window.confirm(
      `Confirmer le paiement de la pro forma de note de débit ${proforma.numero_proforma || ''} ?`
    )
    if (!confirmed) return
    try {
      const montantPaye =
        (proforma.devise_perception || 'USD') === 'CDF'
          ? Number(proforma.montant_percu || 0)
          : Number(proforma.montant_total || proforma.montant || 0)
      const res = await apiRequest<any>('POST', `/encaissements/${proforma.id}/convertir`, {
        montant_paye: montantPaye,
        mode_paiement: proforma.mode_paiement,
        reference: proforma.reference || null,
        canal: proforma.canal,
        compte_bancaire_id: proforma.compte_bancaire_id || null,
      })
      const converted = Array.isArray(res) ? res[0] : res
      await loadData()
      window.dispatchEvent(new Event('dashboard-refresh'))
      setNotification({
        type: 'success',
        title: 'Paiement confirmé',
        message: `La pro forma de note de débit a été convertie en note de débit ${converted?.numero_recu || ''}.`,
      })
    } catch (error: any) {
      console.error('Error converting proforma:', error)
      setNotification({
        type: 'error',
        title: 'Conversion impossible',
        message: error?.message || 'Une erreur est survenue lors de la conversion.',
      })
    }
  }

  const handleCancelProforma = async (proforma: Encaissement) => {
    if (!proforma?.id) return
    const confirmed = window.confirm(
      `Annuler la pro forma de note de débit ${proforma.numero_proforma || ''} ?`
    )
    if (!confirmed) return
    try {
      await apiRequest('POST', `/encaissements/${proforma.id}/cancel-proforma`)
      await loadData()
      window.dispatchEvent(new Event('dashboard-refresh'))
      setNotification({
        type: 'success',
        title: 'Pro forma annulée',
        message: `La pro forma de note de débit a été annulée.`,
      })
    } catch (error: any) {
      console.error('Error canceling proforma:', error)
      setNotification({
        type: 'error',
        title: 'Annulation impossible',
        message: error?.message || 'Une erreur est survenue lors de l\'annulation.',
      })
    }
  }

  const handleCancelEncaissement = async (encaissement: Encaissement) => {
    const result = await confirmWithInput({
      title: 'Annuler cette opération ?',
      description: 'Voulez-vous vraiment annuler cette opération ? Cette action modifiera les soldes et les rapports financiers.',
      confirmText: 'Annuler l’opération',
      variant: 'danger',
      inputLabel: 'Motif d’annulation (obligatoire)',
      inputPlaceholder: 'Ex: opération saisie deux fois',
      inputRequired: true,
      inputMultiline: true,
      inputRows: 3,
    })
    if (!result.confirmed) return
    if (!result.value?.trim()) {
      setNotification({
        type: 'warning',
        title: 'Motif requis',
        message: "Le motif d'annulation est obligatoire.",
      })
      return
    }
    try {
      await apiRequest('POST', `/encaissements/${encaissement.id}/cancel-operation`, {
        motif_annulation: result.value.trim(),
      })
      await loadData()
      if (managingPayment?.id === encaissement.id) setManagingPayment(null)
      if (printingEncaissement?.id === encaissement.id) setPrintingEncaissement(null)
      window.dispatchEvent(new Event('dashboard-refresh'))
      setNotification({
        type: 'success',
        title: 'Opération annulée',
        message: `La note de débit ${encaissement.numero_recu || '—'} a été annulée.`,
      })
    } catch (error: any) {
      setNotification({
        type: 'error',
        title: 'Annulation impossible',
        message: error?.message || 'Une erreur est survenue lors de l’annulation.',
      })
    }
  }

  if (loading || permissionsLoading) {
    return (
      <div className={styles.loading}>
        <div className={styles.skeletonGrid}>
          {Array.from({ length: 4 }).map((_, idx) => (
            <div key={`enc-skel-${idx}`} className={styles.skeletonCard}>
              <div className={styles.skeletonLine} />
              <div className={styles.skeletonLineShort} />
              <div className={styles.skeletonLine} />
            </div>
          ))}
        </div>
      </div>
    )
  }

  const form = (
    <EncaissementForm
      // Changer d'espace repart d'un formulaire neuf : la destination est lue à l'ouverture.
      key={`${workspaceCanal}-${workspaceCompteId}-${workspaceCaisseId}`}
      user={user}
      services={services}
      projetsActivites={projetsActivites}
      comptesBancaires={comptesBancaires}
      comptesBancairesLoading={comptesBancairesLoading}
      isCashClosed={isCashClosed}
      tauxChange={tauxChange}
      libellePresets={libellePresets}
      budgetTree={budgetTree}
      anneeBudget={anneeBudget}
      variant={isCreatePage ? 'page' : 'modal'}
      formId="encaissement-form"
      destinationContext={workspaceCanal ? {
        canal: workspaceCanal,
        compteBancaireId: workspaceCanal === 'BANQUE' ? workspaceCompteId || null : null,
        caisseId: workspaceCanal === 'CAISSE' && workspaceCaisseId ? Number(workspaceCaisseId) : null,
        label: workspaceCanal === 'BANQUE'
          ? (workspaceCompteId
            ? libelleCompteBancaire(comptesBancaires.find((c) => String(c.id) === workspaceCompteId)) || `Compte #${workspaceCompteId}`
            : 'Banque')
          : caisses.find((c) => String(c.id) === workspaceCaisseId)?.nom || 'Caisse',
      } : undefined}
      onClose={() => {
        // Venu identifier une recette : retour à la liste des recettes du compte.
        if (isCreatePage && espaceBanque && searchParams.has('identifier')) {
          navigate(`/tresorerie/banque/${workspaceCompteId}/recettes-a-identifier`)
        } else if (isCreatePage) navigate(`${listPath}${location.search}`)
        else setShowForm(false)
      }}
      onSuccess={(message, details) => {
        setNotification({
          type: 'success',
          title: 'Encaissement créé',
          message,
          details,
        })
      }}
      onError={(title, message, details) => {
        setNotification({
          type: 'error',
          title,
          message,
          details,
        })
      }}
      onProformaCreated={(numero, montant) => {
        setNotification({
          type: 'success',
          title: 'Pro forma créée',
          message: `La pro forma de note de débit ${numero} a été enregistrée.`,
          details: `Montant total : ${formatCurrency(montant)}`,
        })
      }}
      loadData={loadData}
      loadBudgetLines={loadBudgetLines}
    />
  )

  return (
    <div className={isCreatePage ? styles.container : `${styles.container} ${styles.listView}`}>
      {!embedded && (
        <PageHeader
          title={isCreatePage ? 'Nouvel encaissement' : 'Encaissements'}
          subtitle={isCreatePage ? 'Enregistrez un paiement ou une recette' : 'Enregistrement des paiements et recettes'}
          actions={
            isCreatePage ? (
              <div className={styles.headerActions}>
                <Link to="/" className={styles.breadcrumbLink}>Accueil</Link>
                <span className={styles.breadcrumbSeparator}>›</span>
                <Link to={`${listPath}${location.search}`} className={styles.breadcrumbLink}>{dansEspace ? 'Trésorerie' : 'Encaissements'}</Link>
                <span className={styles.breadcrumbSeparator}>›</span>
                <span className={styles.breadcrumbCurrent}>Nouvel encaissement</span>
                <Link to={`${listPath}${location.search}`} className={styles.secondaryBtn}>
                  Retour à la liste
                </Link>
                <button
                  type="submit"
                  form="encaissement-form"
                  className={styles.primaryBtn}
                >
                  Enregistrer l’encaissement
                </button>
              </div>
            ) : hasPermission('encaissements') && (
              <div className={`${styles.headerActions} ${styles.listHeaderActions}`}>
                <Link to="/clients" className={styles.secondaryBtn}>
                  Gérer les clients
                </Link>
                <Link to={`${createPath}${location.search}`} className={styles.primaryBtn}>
                  + Nouvel encaissement
                </Link>
              </div>
            )
          }
        />
      )}
      {embedded && !isCreatePage && !vueEnsemble && (
        <div className={styles.embeddedToolbar}>
          {hasPermission('encaissements') && (
            <div className={`${styles.headerActions} ${styles.listHeaderActions}`}>
              <Link to="/clients" className={styles.secondaryBtn}>
                Gérer les clients
              </Link>
              <Link to={`${createPath}${location.search}`} className={styles.primaryBtn}>
                + Nouvel encaissement
              </Link>
            </div>
          )}
        </div>
      )}

      {!embedded && <CaisseSessionBanner caisseId={workspaceCaisseId ? Number(workspaceCaisseId) : null} />}

      {isCreatePage && (
        <>
          {form}
          {notification && (
            <NotificationModal
              type={notification.type}
              title={notification.title}
              message={notification.message}
              details={notification.details}
              onClose={() => setNotification(null)}
              autoClose={notification.type === 'success'}
            />
          )}
        </>
      )}

      {!isCreatePage && (
        <>

      {totalCount > 0 && (
        <div className={styles.pagination}>
          <button
            className={styles.pageBtn}
            onClick={() => setPage((p) => Math.max(1, p - 1))}
            disabled={safePage === 1}
          >
            ← Précédent
          </button>
          <span className={styles.pageInfo}>
            Page {safePage} / {totalPages}
          </span>
          <button
            className={styles.pageBtn}
            onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            disabled={safePage === totalPages}
          >
            Suivant →
          </button>
        </div>
      )}

      {natureParam && !isCreatePage && (
        <div className={styles.filtreNature}>
          <span>
            <strong>{libelleFiltreNature(natureParam)}</strong> · toutes périodes, les dates sont ignorées
          </span>
          <button
            type="button"
            onClick={() => {
              const next = new URLSearchParams(searchParams)
              next.delete('nature_mouvement')
              setSearchParams(next, { replace: true })
              setPage(1)
            }}
            aria-label="Retirer ce filtre"
          >
            Retirer ×
          </button>
        </div>
      )}

      <EncaissementFilters
        dateDebut={pendingDateDebut}
        setDateDebut={setPendingDateDebut}
        dateFin={pendingDateFin}
        setDateFin={setPendingDateFin}
        applyDateFilters={applyDateFilters}
        hasPendingDateFilters={hasPendingDateFilters}
        filterStatut={filterStatut}
        setFilterStatut={setFilterStatut}
        numeroSaisi={numeroSaisi}
        setNumeroSaisi={changerNumeroSaisi}
        appliquerNumero={appliquerNumero}
        numeroSuggestions={numeroSuggestions}
        isSearchingNumeros={isSearchingNumeros}
        rechercheNumerosEnEchec={rechercheNumerosEnEchec}
        filterNumeroRecu={filterNumeroRecu}
        clientSaisi={clientSaisi}
        setClientSaisi={changerClientSaisi}
        appliquerClient={appliquerClient}
        clientSuggestions={clientSuggestions}
        isSearchingClients={isSearchingClients}
        rechercheClientsEnEchec={rechercheClientsEnEchec}
        filterClient={filterClient}
        filterBudgetPosteId={filterBudgetPosteId}
        setFilterBudgetPosteId={setFilterBudgetPosteId}
        filterCanal={filterCanal}
        setFilterCanal={setFilterCanal}
        canalImpose={Boolean(workspaceCanal)}
        filterOperationStatus={filterOperationStatus}
        setFilterOperationStatus={setFilterOperationStatus}
        filterDeletedStatus={filterDeletedStatus}
        setFilterDeletedStatus={setFilterDeletedStatus}
        canViewCancelled={hasPermission('view_cancelled_financial_operations')}
        budgetLines={budgetLines}
        pageSize={pageSize}
        setPageSize={setPageSize}
        hasActiveFilters={!!hasActiveFilters}
        resetFilters={resetFilters}
        totalCount={totalCount}
        exportToExcel={exportToExcel}
        exportAvecAnnulations={exportAvecAnnulations}
        setExportAvecAnnulations={setExportAvecAnnulations}
        exportToPDF={exportToPDF}
        totalMontantNotesDebit={totalMontantNotesDebit}
        totalEncaissements={totalEncaissements}
        totalResteAPayer={totalResteAPayer}
        formatCurrency={formatCurrency}
        filteredCount={filteredEncaissements.length}
        nbFiltresActifs={nbFiltresActifs}
        resumeFiltres={resumeFiltres}
      />

      {showForm && form}

      <div className={styles.proformaSection}>
        <div className={styles.sectionHeader}>
          <h3>Pro formas de notes de débit en attente</h3>
          <span className={styles.countBadge}>{proformas.length}</span>
        </div>
        {proformas.length === 0 ? (
          <div className={styles.emptyCards}>Aucune pro forma de note de débit en attente</div>
        ) : (
          <div className={styles.proformaTableContainer}>
            <table className={styles.proformaTable}>
              <thead>
                <tr>
                  <th>N° Pro forma</th>
                  <th>Date</th>
                  <th>Client</th>
                  <th>Libellé</th>
                  <th>Montant</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {proformas.map((pro) => (
                  <tr key={`pro-${pro.id}`}>
                    <td>
                      <strong>{pro.numero_proforma || '—'}</strong>
                    </td>
                    <td>{format(new Date(pro.date_encaissement), 'dd/MM/yyyy')}</td>
                    <td>
                      {pro.expert_comptable
                        ? `${pro.expert_comptable.nom_denomination} (${pro.expert_comptable.numero_ordre})`
                        : pro.client_nom || '—'}
                    </td>
                    <td>{pro.libelle || '—'}</td>
                    <td>
                      <strong>{formatCurrency(pro.montant_total || pro.montant || 0)}</strong>
                      {pro.devise_perception === 'CDF' && (
                        <div className={styles.inlineNote}>
                          Perçu: {formatCurrency(pro.montant_percu)} CDF
                        </div>
                      )}
                    </td>
                    <td>
                      <div className={styles.actionBtns}>
                        <button
                          onClick={() => handleConvertProforma(pro)}
                          className={`${styles.paymentBtn} ${styles.actionIconBtn}`}
                          title="Confirmer le paiement"
                          aria-label="Confirmer le paiement"
                        >
                          <Check size={16} />
                        </button>
                        <button
                          onClick={() => setPrintingEncaissement(pro)}
                          className={`${styles.printBtn} ${styles.actionIconBtn}`}
                          title="Imprimer la pro forma de note de débit"
                          aria-label="Imprimer la pro forma de note de débit"
                        >
                          <Printer size={16} />
                        </button>
                        <button
                          onClick={() => handleCancelProforma(pro)}
                          className={`${styles.deleteBtn} ${styles.actionIconBtn}`}
                          title="Annuler la pro forma de note de débit"
                          aria-label="Annuler la pro forma de note de débit"
                        >
                          <Ban size={16} />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {complementsAnterieurs.length > 0 && !hasClientFilters && (
        <div className={styles.proformaSection}>
          <div className={styles.sectionHeader}>
            <h3>Versements reçus sur des notes antérieures</h3>
            <span className={styles.countBadge}>{complementsAnterieurs.length}</span>
          </div>
          <p style={{ margin: '0 0 10px', fontSize: 12, color: '#64748b' }}>
            Acomptes complétés ou soldés sur la période, pour des notes émises avant elle. La note
            garde sa date d'émission ; le versement apparaît ici, à la date où l'argent est entré.
          </p>
          <div className={styles.proformaTableContainer}>
            <table className={styles.proformaTable}>
              <thead>
                <tr>
                  <th>Date</th>
                  <th>N° Note de débit</th>
                  <th>Date de la note</th>
                  <th>Client</th>
                  <th>Nature du versement</th>
                  <th>Montant payé</th>
                  <th>Reste après versement</th>
                </tr>
              </thead>
              <tbody>
                {complementsAnterieurs.map((v) => (
                  <tr key={`versement-${v.id}`}>
                    <td>{format(new Date(v.date_versement), 'dd/MM/yyyy')}</td>
                    <td><strong>{v.numero_recu || '—'}</strong></td>
                    <td>{format(new Date(v.date_encaissement), 'dd/MM/yyyy')}</td>
                    <td>{v.expert_comptable?.nom_denomination || v.client_nom || '—'}</td>
                    <td>{v.nature_versement} ({v.rang}/{v.nombre_versements})</td>
                    <td style={{ color: '#166534', fontWeight: 700 }}>
                      + {toNumber(v.montant_paye).toLocaleString('fr-FR', { minimumFractionDigits: 2 })}{' '}
                      {v.devise_perception}
                    </td>
                    <td>
                      {toNumber(v.reste_apres).toLocaleString('fr-FR', { minimumFractionDigits: 2 })}{' '}
                      {v.devise_perception}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {entreesCaisse.length > 0 && !masquerEntreesCaisse && (
        <div className={styles.proformaSection}>
          <div className={styles.sectionHeader}>
            <h3>{espaceBanque ? 'Entrées sur le compte hors notes de débit' : 'Entrées de caisse hors notes de débit'}</h3>
            <span className={styles.countBadge}>{entreesCaisse.length}</span>
          </div>
          <p style={{ margin: '0 0 10px', fontSize: 12, color: '#64748b' }}>
            {espaceBanque
              ? "Versements de la caisse à la banque et transferts reçus sur la période : une sortie pour la caisse, une entrée pour ce compte. Ce ne sont pas des recettes clients — ils ne sont donc pas comptés dans les totaux d'encaissements ci-dessus."
              : "Approvisionnements banque → caisse sur la période : une sortie pour le compte bancaire, une entrée pour la caisse. Ce ne sont pas des recettes clients — ils ne sont donc pas comptés dans les totaux d'encaissements ci-dessus."}
          </p>
          <div className={styles.proformaTableContainer}>
            <table className={styles.proformaTable}>
              <thead>
                <tr>
                  <th>Référence</th>
                  <th>Date</th>
                  <th>{espaceBanque ? 'Provenance' : 'Banque source'}</th>
                  <th>Libellé</th>
                  <th>Entrée en caisse</th>
                </tr>
              </thead>
              <tbody>
                {entreesCaisse.map((ligne) => (
                  <tr key={`entree-${ligne.id}`}>
                    <td><strong>{ligne.reference || '—'}</strong></td>
                    <td>{ligne.date ? format(new Date(ligne.date), 'dd/MM/yyyy') : '—'}</td>
                    <td>{espaceBanque ? (ligne.caisse || ligne.provenance || '—') : ligne.source}</td>
                    <td>{ligne.libelle}</td>
                    <td style={{ color: '#166534', fontWeight: 700 }}>
                      + {toNumber(ligne.montant).toLocaleString('fr-FR', { minimumFractionDigits: 2 })}{' '}
                      {ligne.devise}
                    </td>
                  </tr>
                ))}
                <tr>
                  <td colSpan={4}><strong>Total des entrées internes</strong></td>
                  <td>
                    <strong>
                      {entreesCaisseTotaux.usd.toLocaleString('fr-FR', { minimumFractionDigits: 2 })} USD
                      {entreesCaisseTotaux.cdf > 0 &&
                        ` / ${entreesCaisseTotaux.cdf.toLocaleString('fr-FR', { minimumFractionDigits: 2 })} CDF`}
                    </strong>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      )}

      {ailleurs.length > 0 && (
        <section className={styles.ailleurs} aria-label="Trouvé dans un autre espace">
          <div className={styles.ailleursTitre}>
            Trouvé dans un autre espace
            <span className={styles.ailleursSous}>
              {ailleurs.length} note{ailleurs.length > 1 ? 's' : ''} correspond{ailleurs.length > 1 ? 'ent' : ''} à la recherche, payée{ailleurs.length > 1 ? 's' : ''} ailleurs {espaceBanque ? 'que sur ce compte' : "qu'à cette caisse"}.
            </span>
          </div>
          {ailleurs.map((enc) => {
            const lieux = enc.lieux || []
            const cible = lieux[0]
            const reste = toNumber(enc.montant_total || enc.montant || 0) - toNumber(enc.montant_paye || 0)
            const annulee = (enc.statut_operation || 'ACTIVE') === 'ANNULEE'
            const permis = cible ? hasPermission(cible.canal === 'CAISSE' ? 'espace_caisse' : 'espace_banque') : false
            return (
              <div key={enc.id} className={styles.ailleursLigne}>
                <div className={styles.ailleursTexte}>
                  <div>
                    <strong>{enc.numero_recu || 'Sans numéro'}</strong>
                    {' · '}{enc.expert_comptable?.nom_denomination || enc.client_nom || '—'}
                    {enc.libelle ? ` · ${enc.libelle}` : ''}
                  </div>
                  <div className={styles.ailleursDetail}>
                    {enc.date_encaissement ? `Du ${format(new Date(enc.date_encaissement), 'dd/MM/yyyy')} · ` : ''}
                    {formatCurrency(enc.montant_paye || 0)} payé sur {formatCurrency(enc.montant_total || enc.montant || 0)}
                    {annulee ? ' · Annulée' : reste > 0.005 ? ` · Reste dû ${formatCurrency(reste)}` : ' · Soldée'}
                  </div>
                  <div className={styles.ailleursLieux}>
                    {lieux.map((l, i) => (
                      <span key={i} className={styles.ailleursLieu}>
                        {l.canal === 'CAISSE' ? <Wallet size={13} aria-hidden="true" /> : <Landmark size={13} aria-hidden="true" />}
                        {nomDuLieu(l)}
                      </span>
                    ))}
                  </div>
                </div>
                <div className={styles.ailleursActions}>
                  {/* Le reste dû se règle d'ici : pas besoin de changer d'espace. */}
                  {!annulee && reste > 0.005 && (
                    <button
                      type="button"
                      className={styles.ailleursCompleter}
                      disabled={ouvertureAilleurs === enc.id}
                      onClick={async () => {
                        setOuvertureAilleurs(enc.id)
                        try {
                          setManagingPayment(
                            await apiRequest<Encaissement>('GET', `/encaissements/${enc.id}`, { params: { include: 'expert_comptable' } }),
                          )
                        } catch (err) {
                          notifyError('Ouverture impossible', err instanceof ApiError ? err.message : "La note n'a pas pu être ouverte.")
                        } finally {
                          setOuvertureAilleurs(null)
                        }
                      }}
                    >
                      {ouvertureAilleurs === enc.id ? 'Ouverture…' : 'Compléter le paiement ici'}
                    </button>
                  )}
                  {cible && permis && (
                    <button
                      type="button"
                      className={styles.ailleursBasculer}
                      onClick={() => navigate(cheminVersLieu(cible, enc.numero_recu))}
                    >
                      <ArrowRightLeft size={14} aria-hidden="true" />
                      Ouvrir dans l'espace {cible.canal === 'CAISSE' ? 'Caisse' : 'Banque'}
                    </button>
                  )}
                </div>
              </div>
            )
          })}
        </section>
      )}

      <EncaissementTable
        encaissements={filteredEncaissements}
        hasActiveFilters={!!hasActiveFilters}
        formatCurrency={formatCurrency}
        onManagePayment={setManagingPayment}
        onPrintReceipt={setPrintingEncaissement}
        onCancelOperation={handleCancelEncaissement}
        canCancelOperation={hasPermission('cancel_encaissement')}
        onAffecterBudget={setAffectationEncaissement}
        canAffecterBudget={hasPermission('treso.budget.update')}
        onReimputer={setReimputationEncaissement}
        canReimputer={hasPermission('treso.encaissements.reimputer')}
      />

      {reimputationEncaissement && (
        <ReimputationEncaissement
          encaissement={reimputationEncaissement}
          onClose={() => setReimputationEncaissement(null)}
          onSuccess={async (resultat) => {
            setReimputationEncaissement(null)
            const portee = resultat.lignes_deplacees < resultat.lignes_total
              ? `${resultat.lignes_deplacees} ligne(s) sur ${resultat.lignes_total} ré-imputée(s)`
              : 'Encaissement ré-imputé'
            const realise = Number(resultat.montant_paye_deplace)
            setNotification({
              type: 'success',
              title: 'Poste budgétaire corrigé',
              message: `${portee} sur ${resultat.nouveau_poste_code}`
                + (realise ? ` : ${formatCurrency(realise)} de réalisé déplacé.` : '.'),
            })
            await loadData()
            window.dispatchEvent(new Event('dashboard-refresh'))
          }}
        />
      )}

      {affectationEncaissement && (
        <AffecterBudgetModal
          cible="encaissement"
          mouvementId={affectationEncaissement.id}
          resteAAffecter={resteAAffecter(affectationEncaissement)}
          devise={affectationEncaissement.devise_perception || 'USD'}
          libelle={`Encaissement ${affectationEncaissement.numero_recu || ''}`.trim()}
          onClose={() => setAffectationEncaissement(null)}
          onSuccess={async (message) => {
            setNotification({ type: 'success', title: 'Affectation enregistrée', message })
            await loadData()
            window.dispatchEvent(new Event('dashboard-refresh'))
          }}
          onError={(title, message) => setNotification({ type: 'error', title, message })}
        />
      )}

      {printingEncaissement && (
        <PrintReceipt
          encaissement={printingEncaissement}
          autoPrint={true}
          onClose={() => setPrintingEncaissement(null)}
        />
      )}

      {managingPayment && (
        <PaymentManager encaissement={managingPayment} onClose={() => setManagingPayment(null)} onUpdate={loadData} />
      )}

      {notification && (
        <NotificationModal
          type={notification.type}
          title={notification.title}
          message={notification.message}
          details={notification.details}
          onClose={() => setNotification(null)}
          autoClose={notification.type === 'success'}
        />
      )}
      </>
      )}
    </div>
  )
}

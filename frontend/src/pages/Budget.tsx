import { Fragment, Suspense, useCallback, useEffect, useMemo, useState } from 'react'
import { lazyWithRetry } from '../utils/lazyWithRetry'
import { Check, ChevronDown, Columns3, Download, FileText, Gauge, Globe, MessageSquare, MoreVertical, Plus, Table, X } from 'lucide-react'
import { closeBudgetExercise, createBudgetCommentaire, updateBudgetCommentaire, createBudgetExercise, createBudgetPoste, deleteBudgetPoste, getBudgetCommentaireGeneral, getBudgetCommentaires, getBudgetExercises, getBudgetPostesTree, getBudgetSummary, getReportsCreances, initializeBudgetExercise, reopenBudgetExercise, reporterCreancesExercice, saveBudgetCommentaireGeneral, setPosteArrieres, updateBudgetPoste } from '../api/budget'
import type { BudgetCommentaire, BudgetCommentaireGeneral, ReportCreancesRefus, ReportCreancesResult, ReportsCreancesPoste } from '../api/budget'
import { getServices } from '../api/services'
import { getPrintSettings } from '../api/settings'
import styles from './Budget.module.css'
import FiltresMobileToggle from '../components/FiltresMobileToggle'
import { formatAmount, toNumber } from '../utils/amount'
import { compareBudgetCodes, normalizeBudgetCode as normalizeCode } from '../utils/budgetCode'
import type { BudgetExerciseSummary, BudgetPosteSummary, BudgetPosteTree } from '../types/budget'
import type { Service } from '../types'
import { ApiError } from '../lib/apiClient'
import { useAuth } from '../contexts/AuthContext'
import { usePermissions } from '../hooks/usePermissions'
import { downloadExcel } from '../utils/download'

// `budget` est le premier type ouvert a la file (EXPORT_ASYNC_TYPES, phase 1
// de docs/architecture-exports-asynchrones-20260828.md) : c'est ici que
// l'attente d'un 202 devient visible en premier. Le bouton est deja desactive
// par `exporting` ; ce message dit POURQUOI il l'est.
const MESSAGE_EXPORT_EN_FILE =
  "Cet export est généré en arrière-plan. Laissez cette page ouverte : le téléchargement démarrera automatiquement dès que le fichier sera prêt."
// jsPDF/jspdf-autotable sont lourds : chargement dynamique au moment de l'export,
// pas au chargement de la page.
type PdfGeneratorModule = typeof import('../utils/pdfGenerator')
let _pdfGeneratorModulePromise: Promise<PdfGeneratorModule> | null = null
function loadPdfGeneratorModule(): Promise<PdfGeneratorModule> {
  if (!_pdfGeneratorModulePromise) _pdfGeneratorModulePromise = import('../utils/pdfGenerator')
  return _pdfGeneratorModulePromise
}
const generateBudgetPDF: PdfGeneratorModule['generateBudgetPDF'] = async (...args) => {
  const mod = await loadPdfGeneratorModule()
  return mod.generateBudgetPDF(...args)
}
const generateServiceBudgetReportPDF: PdfGeneratorModule['generateServiceBudgetReportPDF'] = async (...args) => {
  const mod = await loadPdfGeneratorModule()
  return mod.generateServiceBudgetReportPDF(...args)
}
import { useConfirm } from '../contexts/ConfirmContext'
import { useToast } from '../hooks/useToast'
import { useTreeBranchReveal } from '../hooks/useTreeBranchReveal'
import PageHeader from '../components/PageHeader'
import ClotureBudgetDialog from '../components/ClotureBudgetDialog'
// xlsx est lourd : le composant d'import n'est chargé qu'à l'ouverture de la
// modale (importOpen), pas au chargement de la page Budget.
const ImportBudgetPostes = lazyWithRetry(() => import('../components/ImportBudgetPostes'))

type BudgetTypeFilter = 'TOUT' | 'DEPENSE' | 'RECETTE'
type BudgetPosteNode = BudgetPosteTree

/** Le refus de clôture arrive en objet — un message et les postes à régler —
 *  que React ne sait pas afficher tel quel. Les autres refus restent du texte. */
function detailErreur(err: any, repli: string): string {
  const detail = err?.payload?.detail
  if (detail && typeof detail === 'object' && 'message' in detail) {
    const refus = detail as ReportCreancesRefus
    const postes = (refus.postes || []).map((p) => `${p.code} ${p.libelle} : ${p.raison}`)
    return postes.length ? `${refus.message} ${postes.join(' ; ')}.` : refus.message
  }
  return (typeof detail === 'string' && detail) || err?.message || repli
}

function resumeReport(report?: ReportCreancesResult | null): string {
  if (!report || !report.notes_reportees) return 'Aucune note impayée à reporter.'
  const postes = report.postes.map((p) => `${p.code} ${p.libelle} : ${formatAmount(p.montant)}`).join(' ; ')
  return `${report.notes_reportees} note(s) impayée(s) passée(s) en arriérés sur ${report.exercice_cible} (${postes}).`
}

// Part du crédit déjà consommée par un poste. Une seule définition du
// disponible dans toute l'application : celle que le contrôle de saisie
// applique, `prévu - max(engagé, payé)` pour une dépense (cf. `_base_consomme`,
// côté serveur). Ne retenir que le payé promettait ici un crédit que la
// création de réquisition refuse, et rendait invisible toute correction
// d'imputation non encore payée : l'engagement changeait de poste sans qu'une
// seule colonne ne bouge.
//
// Les postes de recettes n'ont pas de circuit d'engagement : `montant_engage`
// y porte le réalisé, et `montant_paye` le suit.
/** Le jour courant en ISO, lu sur l'horloge locale : `toISOString` renverrait
 *  la veille passé 23 h à Kinshasa, et le rapport perdrait sa dernière journée. */
const jourISO = (d = new Date()) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`

/** Fin de période proposée à l'ouverture : aujourd'hui pour l'exercice en cours,
 *  le 31 décembre pour un exercice déjà passé — « aujourd'hui » y serait hors
 *  cadre. Un exercice à venir n'a rien à montrer : on n'y propose rien. */
const finParDefaut = (annee: number): string | null => {
  const courante = new Date().getFullYear()
  if (annee === courante) return jourISO()
  if (annee < courante) return `${annee}-12-31`
  return null
}

/** Une borne vide vaut le bord de l'exercice : c'est ce que le serveur retient. */
const formatDateFr = (valeur: string, annee: number | null, bord: 'debut' | 'fin') => {
  if (!valeur) return bord === 'debut' ? `01/01/${annee ?? ''}` : `31/12/${annee ?? ''}`
  const [a, m, j] = valeur.split('-')
  return `${j}/${m}/${a}`
}

const baseConsommee = (type: string | null | undefined, engage: number, paye: number) =>
  (type || '').toUpperCase() === 'DEPENSE' ? Math.max(engage, paye) : engage

/** Montants d'un poste, sous-postes compris, et les lectures qu'on en tire.
 *  Les indicateurs gardent les mêmes définitions que l'export Excel :
 *  `taux d'engagement = engagé / prévu`, `taux de réalisation = payé / prévu`.
 *  `pourcentage` reste la consommation du crédit — celle qui déclenche les
 *  alertes et remplit les barres : un poste engagé à 100 % doit alerter, même
 *  si rien n'en est encore décaissé. */
type BudgetTotals = {
  prevu: number
  engage: number
  paye: number
  /** Réalisé depuis l'ouverture de l'exercice jusqu'à la fin de la période. */
  payeCumule: number
  /** Prévision ramenée aux jours écoulés, pour situer le réalisé. */
  prevuADate: number
  disponible: number
  pourcentage: number
  tauxEngagement: number
  tauxRealisation: number
}

export default function Budget() {
  const [lines, setLines] = useState<BudgetPosteNode[]>([])
  const [annee, setAnnee] = useState<number | null>(null)
  const [statut, setStatut] = useState<string | null>(null)
  const [exercices, setExercices] = useState<BudgetExerciseSummary[]>([])
  const [selectedYear, setSelectedYear] = useState<number | null>(null)
  // Période d'exécution. Vide = l'exercice entier, c'est-à-dire l'écran d'avant :
  // les colonnes de montants sont des cumuls à ce jour, qui ne savent pas de
  // quand ils datent ; dès qu'une borne est posée, le serveur recalcule le
  // réalisé depuis les mouvements.
  const [periodeDebut, setPeriodeDebut] = useState('')
  const [periodeFin, setPeriodeFin] = useState('')
  // Exercice dont la période par défaut a déjà été posée. Sans ce témoin, un
  // agent qui élargit à tout l'exercice verrait ses bornes revenir aussitôt.
  const [periodeInitialiseePour, setPeriodeInitialiseePour] = useState<number | null>(null)
  // Le budget est voté pour une année : une période d'exécution ne peut pas en
  // sortir, sinon on comparerait un réalisé d'un autre exercice à la prévision
  // de celui-ci, et le prorata temporis n'aurait plus de dénominateur.
  const bornesExercice = selectedYear
    ? { min: `${selectedYear}-01-01`, max: `${selectedYear}-12-31` }
    : { min: undefined, max: undefined }
  // Bornes réellement transmises. Changer d'exercice met à jour `selectedYear`
  // avant que l'effet de recadrage n'ait rejoué : pendant ce rendu, les champs
  // portent encore les dates de l'exercice quitté, et la requête repartait avec
  // — le serveur la refusait, à juste titre, et l'écran affichait une erreur
  // pour une manipulation parfaitement normale. On ne transmet donc que ce qui
  // appartient à l'exercice affiché.
  const dansExercice = (valeur: string) => Boolean(valeur) && valeur.startsWith(`${selectedYear}-`)
  const debutEffectif = dansExercice(periodeDebut) ? periodeDebut : ''
  const finEffective = dansExercice(periodeFin) ? periodeFin : ''
  const periodeActive = Boolean(debutEffectif || finEffective)
  const periodeParams = periodeActive
    ? { date_debut: debutEffectif || undefined, date_fin: finEffective || undefined }
    : {}
  // Le cumul depuis l'ouverture de l'exercice ne dit quelque chose de plus que
  // si la période ne part pas du 1er janvier.
  const afficheCumul = Boolean(debutEffectif) && debutEffectif > `${selectedYear ?? ''}-01-01`
  // Date à laquelle la prévision est ramenée : la fin de la période, ou
  // aujourd'hui — bornée à l'exercice, comme le calcul du serveur.
  const dateRepere = (() => {
    if (finEffective) return formatDateFr(finEffective, selectedYear, 'fin')
    const aujourdhui = new Date()
    if (selectedYear && aujourdhui.getFullYear() > selectedYear) return `31/12/${selectedYear}`
    if (selectedYear && aujourdhui.getFullYear() < selectedYear) return `01/01/${selectedYear}`
    return aujourdhui.toLocaleDateString('fr-FR')
  })()
  // Ce que les exports doivent afficher : un lecteur de PDF ou de classeur ne
  // voit pas les filtres de l'écran.
  const periodeLisible = periodeActive
    ? {
        debut: formatDateFr(debutEffectif, selectedYear, 'debut'),
        fin: formatDateFr(finEffective, selectedYear, 'fin'),
      }
    : undefined
  const suffixeFichierPeriode = periodeActive
    ? `_${debutEffectif || `${selectedYear}-01-01`}_${finEffective || `${selectedYear}-12-31`}`
    : ''
  const [services, setServices] = useState<Service[]>([])
  const [selectedServiceId, setSelectedServiceId] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [filter, setFilter] = useState<BudgetTypeFilter>('DEPENSE')
  const [draftId, setDraftId] = useState(-1)
  const [rowStatus, setRowStatus] = useState<Record<number, 'idle' | 'saving' | 'saved' | 'error'>>({})
  const [openMenuId, setOpenMenuId] = useState<number | null>(null)
  const [collapsedIds, setCollapsedIds] = useState<Set<number>>(() => new Set())
  const [closing, setClosing] = useState(false)
  const [clotureOpen, setClotureOpen] = useState(false)
  const [reopening, setReopening] = useState(false)
  const [reportingCreances, setReportingCreances] = useState(false)
  const [arrieresLine, setArrieresLine] = useState<BudgetPosteNode | null>(null)
  const [arrieresCode, setArrieresCode] = useState('')
  const [arrieresSaving, setArrieresSaving] = useState(false)
  // Créances passées en arriérés, par poste : celles que l'exercice a reçues de
  // N-1 (sur ses postes d'arriérés) et celles qu'il a reportées sur N+1.
  const [reportsRecus, setReportsRecus] = useState<Record<number, ReportsCreancesPoste>>({})
  const [reportsEmis, setReportsEmis] = useState<Record<number, ReportsCreancesPoste>>({})
  const [initOpen, setInitOpen] = useState(false)
  const [initTargetYear, setInitTargetYear] = useState<number | null>(null)
  const [initCoefficient, setInitCoefficient] = useState(0)
  const [initOverwrite, setInitOverwrite] = useState(false)
  const [initLoading, setInitLoading] = useState(false)
  const [subOpen, setSubOpen] = useState(false)
  const [subParent, setSubParent] = useState<BudgetPosteNode | null>(null)
  const [subCode, setSubCode] = useState('')
  const [subLibelle, setSubLibelle] = useState('')
  const [subPrevu, setSubPrevu] = useState(0)
  const [subSaving, setSubSaving] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [selectedLeafIds, setSelectedLeafIds] = useState<Set<number>>(() => new Set())
  const [exporting, setExporting] = useState<'excel' | 'pdf' | null>(null)
  const [exportMenuOpen, setExportMenuOpen] = useState(false)
  // Téléphone : service, période, création d'exercice et colonnes optionnelles
  // se replient derrière « Filtres » pour que le tableau remonte. Sans effet
  // au-delà de 768 px (CSS seul).
  const [filtresMobileOuverts, setFiltresMobileOuverts] = useState(false)
  const [moreMenuOpen, setMoreMenuOpen] = useState(false)
  const [alertThreshold, setAlertThreshold] = useState(80)
  // Les deux colonnes de comparaison N-1 immobilisent 200 px en permanence
  // pour une lecture ponctuelle. Elles sont repliees par defaut : le budget
  // de l'exercice tient alors dans la largeur d'un 1366. L'etat suit l'agent
  // d'une visite a l'autre.
  const [compareN1, setCompareN1] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem('budget.comparaisonN1') === 'open'
    } catch {
      return false
    }
  })

  const toggleCompareN1 = () => {
    setCompareN1((open) => {
      const next = !open
      try {
        window.localStorage.setItem('budget.comparaisonN1', next ? 'open' : 'closed')
      } catch {
        /* Navigation privee : le choix vaut pour la session. */
      }
      return next
    })
  }
  // Suivi du rythme : prévision ramenée aux jours écoulés, et l'avance ou le
  // retard du réalisé sur elle. Lecture ponctuelle, comme la comparaison N-1 :
  // repliée par défaut, et l'état suit l'agent d'une visite à l'autre.
  const [suiviRythme, setSuiviRythme] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem('budget.suiviRythme') === 'open'
    } catch {
      return false
    }
  })

  const toggleSuiviRythme = () => {
    setSuiviRythme((open) => {
      const next = !open
      try {
        window.localStorage.setItem('budget.suiviRythme', next ? 'open' : 'closed')
      } catch {
        /* Navigation privee : le choix vaut pour la session. */
      }
      return next
    })
  }
  const [prevYearTotalsByCode, setPrevYearTotalsByCode] = useState<Map<string, number>>(() => new Map())
  const [prevYearLoading, setPrevYearLoading] = useState(false)
  // Fil de commentaires de l'exercice, indexé par code de poste. Chargé en un
  // seul appel : un budget dépasse la centaine de lignes, une requête par ligne
  // écroulerait la page. Le code est l'ancre — il survit aux réimports.
  const [commentairesByCode, setCommentairesByCode] = useState<Map<string, BudgetCommentaire[]>>(() => new Map())
  const [commentPanelCode, setCommentPanelCode] = useState<string | null>(null)
  const [commentPanelLibelle, setCommentPanelLibelle] = useState('')
  const [commentDraft, setCommentDraft] = useState('')
  const [commentSaving, setCommentSaving] = useState(false)
  const [commentEditingId, setCommentEditingId] = useState<number | null>(null)
  const [commentEditDraft, setCommentEditDraft] = useState('')
  // Commentaire général de l'exercice : un texte par vue, repris sous le
  // tableau dans tous les exports. Les deux vues sont chargées ensemble, la
  // bascule dépenses/recettes ne doit pas rappeler le serveur.
  const [commentGeneral, setCommentGeneral] = useState<BudgetCommentaireGeneral | null>(null)
  const [commentGeneralDraft, setCommentGeneralDraft] = useState('')
  const [commentGeneralSaving, setCommentGeneralSaving] = useState(false)
  const [budgetSummary, setBudgetSummary] = useState<{
    annee: number | null
    recettes: { prevu: number; reel: number }
    depenses: { prevu: number; reel: number; engage?: number; paye?: number }
    service_id?: number | null
    total_recettes?: number
    total_depenses?: number
    solde?: number
  } | null>(null)
  const [summaryLoading, setSummaryLoading] = useState(false)
  const [createExerciseOpen, setCreateExerciseOpen] = useState(false)
  const [createExerciseYear, setCreateExerciseYear] = useState<number>(new Date().getFullYear())
  const [createExerciseLoading, setCreateExerciseLoading] = useState(false)
  const selectedService = useMemo(
    () => services.find((service) => service.id === selectedServiceId) || null,
    [services, selectedServiceId]
  )

  const confirm = useConfirm()
  const { notifyError, notifySuccess, notifyInfo } = useToast()
  const revealTreeBranch = useTreeBranchReveal()
  const { user } = useAuth()
  // Ouvrir l'écran (`menu_budget`) ne donne que la consultation. Chaque
  // écriture demande son droit d'action, comme au serveur qui les refuse.
  const { hasPermission } = usePermissions()
  const peutCreer = hasPermission('treso.budget.create')
  const peutModifier = hasPermission('treso.budget.update')
  const peutSupprimer = hasPermission('treso.budget.delete')
  const peutValider = hasPermission('treso.budget.validate')
  const consultationSeule = !peutCreer && !peutModifier && !peutSupprimer && !peutValider
  const isSuperAdmin = (user?.role || '').toLowerCase() === 'super_admin'
  const hasExercises = exercices.length > 0
  const hasSelectedExercise = selectedYear !== null
  const closeMenus = () => {
    setExportMenuOpen(false)
    setMoreMenuOpen(false)
  }

  const normalizeTree = (nodes: BudgetPosteNode[]): BudgetPosteNode[] =>
    [...nodes]
      .sort((a, b) => compareBudgetCodes(a.code, b.code))
      .map((node) => ({
        ...node,
        children: normalizeTree(node.children ?? []),
      }))

  const collectParentIds = (nodes: BudgetPosteNode[], acc: Set<number> = new Set()): Set<number> => {
    nodes.forEach((node) => {
      if (node.children && node.children.length > 0) {
        acc.add(node.id)
        collectParentIds(node.children, acc)
      }
    })
    return acc
  }

  const flattenTree = (nodes: BudgetPosteNode[], acc: BudgetPosteNode[] = []): BudgetPosteNode[] => {
    nodes.forEach((node) => {
      acc.push(node)
      if (node.children && node.children.length > 0) {
        flattenTree(node.children, acc)
      }
    })
    return acc
  }

  const computeNodeTotals = (node: BudgetPosteNode, map: Map<number, BudgetTotals>) => {
    let prevu = toNumber(node.montant_prevu)
    let engage = toNumber(node.montant_engage)
    let paye = toNumber(node.montant_paye)
    let payeCumule = toNumber(node.montant_paye_cumule ?? node.montant_paye)
    let prevuADate = toNumber(node.montant_prevu_a_date ?? node.montant_prevu)

    if (node.children && node.children.length > 0) {
      prevu = 0
      engage = 0
      paye = 0
      payeCumule = 0
      prevuADate = 0
      node.children.forEach((child) => {
        // Les totaux de l'enfant sont calculés dans tous les cas : une ligne
        // hors calcul reste affichée avec ses montants. Seule son addition au
        // parent est sautée.
        const childTotals = computeNodeTotals(child, map)
        if (child.inclure_dans_calculs === false) return
        prevu += childTotals.prevu
        engage += childTotals.engage
        paye += childTotals.paye
        payeCumule += childTotals.payeCumule
        prevuADate += childTotals.prevuADate
      })
    }

    const baseConsomme = baseConsommee(node.type, engage, paye)
    const disponible = prevu - baseConsomme
    const pourcentage = prevu > 0 ? (baseConsomme / prevu) * 100 : 0
    const totals: BudgetTotals = {
      prevu,
      engage,
      paye,
      payeCumule,
      prevuADate,
      disponible,
      pourcentage,
      tauxEngagement: prevu > 0 ? (engage / prevu) * 100 : 0,
      tauxRealisation: prevu > 0 ? (paye / prevu) * 100 : 0,
    }
    map.set(node.id, totals)
    return totals
  }

  const loadBudget = useCallback(async () => {
    try {
      if (!selectedYear) {
        setLines([])
        setAnnee(null)
        setStatut(null)
        setLoading(false)
        return
      }
      setLoading(true)
      setError(null)
      const params = filter === 'TOUT'
        ? { annee: selectedYear, service_id: selectedServiceId, ...periodeParams }
        : { annee: selectedYear, type: filter, service_id: selectedServiceId, ...periodeParams }
      const response = await getBudgetPostesTree(params)
      const normalized = normalizeTree(response.postes || [])
      setLines(normalized)
      setCollapsedIds(collectParentIds(normalized))
      setSelectedLeafIds(new Set())
      setAnnee(response.annee ?? null)
      setStatut(response.statut ?? null)
    } catch (err: any) {
      const status = err instanceof ApiError ? `HTTP ${err.status}` : null
      const detail = err?.payload?.detail || err?.payload?.message || err?.message || null
      const message = [status, detail].filter(Boolean).join(' - ')
      setError(message || 'Impossible de charger le budget')
    } finally {
      setLoading(false)
    }
  }, [filter, selectedYear, selectedServiceId, debutEffectif, finEffective])

  useEffect(() => {
    if (!selectedYear) return
    // Premier affichage d'un exercice : on propose du 1er janvier à aujourd'hui,
    // la lecture courante d'un budget. Le bouton « Tout l'exercice » l'élargit.
    if (periodeInitialiseePour !== selectedYear) {
      const fin = finParDefaut(selectedYear)
      setPeriodeDebut(fin ? `${selectedYear}-01-01` : '')
      setPeriodeFin(fin ?? '')
      setPeriodeInitialiseePour(selectedYear)
      return
    }
    const { min, max } = bornesExercice
    const horsCadre = (valeur: string) => valeur && (valeur < (min || '') || valeur > (max || ''))
    if (horsCadre(periodeDebut)) setPeriodeDebut('')
    if (horsCadre(periodeFin)) setPeriodeFin('')
  }, [selectedYear, periodeDebut, periodeFin, periodeInitialiseePour])

  useEffect(() => {
    loadBudget()
  }, [loadBudget])

  const loadReportsCreances = useCallback(async () => {
    if (!selectedYear) {
      setReportsRecus({})
      setReportsEmis({})
      return
    }
    try {
      const res = await getReportsCreances(selectedYear)
      setReportsRecus(Object.fromEntries(res.recus.map((p) => [p.poste_id, p])))
      setReportsEmis(Object.fromEntries(res.reportes.map((p) => [p.poste_id, p])))
    } catch {
      // Information d'appoint : le budget reste lisible sans elle.
      setReportsRecus({})
      setReportsEmis({})
    }
  }, [selectedYear])

  useEffect(() => {
    loadReportsCreances()
  }, [loadReportsCreances])

  const loadExercises = useCallback(async () => {
    try {
      const response = await getBudgetExercises()
      const items = response.exercices || []
      setExercices(items)
      setSelectedYear((current) => {
        if (items.length === 0) return null
        if (current && items.some((item) => item.annee === current)) return current
        return items[0].annee
      })
    } catch (err: any) {
      const status = err instanceof ApiError ? `HTTP ${err.status}` : null
      const detail = err?.payload?.detail || err?.payload?.message || err?.message || null
      const message = [status, detail].filter(Boolean).join(' - ')
      setError(message || 'Impossible de charger les exercices')
    }
  }, [])

  useEffect(() => {
    loadExercises()
  }, [loadExercises])

  useEffect(() => {
    const loadServices = async () => {
      try {
        const response = await getServices({ active: true })
        const items = Array.isArray(response) ? response : []
        setServices(items)
      } catch (err) {
        console.error('Erreur de chargement des services', err)
      }
    }
    loadServices()
  }, [])

  useEffect(() => {
    const loadSettings = async () => {
      try {
        const settings = await getPrintSettings()
        if (typeof settings.budget_alert_threshold === 'number') {
          setAlertThreshold(settings.budget_alert_threshold)
        }
      } catch {
        setAlertThreshold(80)
      }
    }
    loadSettings()
  }, [])

  useEffect(() => {
    const loadSummary = async () => {
      if (!selectedYear) {
        setBudgetSummary(null)
        return
      }
      try {
        setSummaryLoading(true)
        const summary = await getBudgetSummary({ annee: selectedYear, service_id: selectedServiceId })
        setBudgetSummary(summary)
      } catch {
        setBudgetSummary(null)
      } finally {
        setSummaryLoading(false)
      }
    }
    loadSummary()
  }, [selectedYear, selectedServiceId])

  useEffect(() => {
    const loadPrevYear = async () => {
      if (!selectedYear) return
      const prevYear = selectedYear - 1
      const hasPrev = exercices.some((ex) => ex.annee === prevYear)
      if (!hasPrev) {
        setPrevYearTotalsByCode(new Map())
        return
      }
      try {
        setPrevYearLoading(true)
        const params = filter === 'TOUT' ? { annee: prevYear } : { annee: prevYear, type: filter }
        const response = await getBudgetPostesTree(params)
        const normalized = normalizeTree(response.postes || [])
        const totalsMap = new Map<number, BudgetTotals>()
        normalized.forEach((node) => computeNodeTotals(node, totalsMap))
        const flatPrev = flattenTree(normalized, [])
        const codeMap = new Map<string, number>()
        flatPrev.forEach((node) => {
          const code = normalizeCode(node.code)
          if (!code) return
          const totals = totalsMap.get(node.id)
          codeMap.set(code, totals ? totals.prevu : toNumber(node.montant_prevu))
        })
        setPrevYearTotalsByCode(codeMap)
      } catch {
        setPrevYearTotalsByCode(new Map())
      } finally {
        setPrevYearLoading(false)
      }
    }
    loadPrevYear()
  }, [selectedYear, filter, exercices])

  const loadCommentaires = useCallback(async () => {
    if (!selectedYear) {
      setCommentairesByCode(new Map())
      return
    }
    try {
      const res = await getBudgetCommentaires({ annee: selectedYear })
      const map = new Map<string, BudgetCommentaire[]>()
      for (const c of res.commentaires || []) {
        const key = normalizeCode(c.code)
        if (!key) continue
        const fil = map.get(key)
        if (fil) fil.push(c)
        else map.set(key, [c])
      }
      setCommentairesByCode(map)
    } catch {
      // Les commentaires sont un enrichissement : leur indisponibilité ne doit
      // pas empêcher de travailler le budget lui-même.
      setCommentairesByCode(new Map())
    }
  }, [selectedYear])

  useEffect(() => {
    loadCommentaires()
  }, [loadCommentaires])

  const loadCommentGeneral = useCallback(async () => {
    if (!selectedYear) {
      setCommentGeneral(null)
      return
    }
    try {
      setCommentGeneral(await getBudgetCommentaireGeneral({ annee: selectedYear }))
    } catch {
      // Même principe que le fil de ligne : un commentaire indisponible ne doit
      // pas empêcher de travailler le budget.
      setCommentGeneral(null)
    }
  }, [selectedYear])

  useEffect(() => {
    loadCommentGeneral()
  }, [loadCommentGeneral])

  // Texte de la vue courante. Les recettes et les dépenses sortent en deux
  // documents distincts, chacun avec son propre commentaire ; la vue « Tout »
  // édite celui des dépenses, qui est le budget principal.
  const vueExport: 'DEPENSE' | 'RECETTE' = filter === 'RECETTE' ? 'RECETTE' : 'DEPENSE'
  const commentGeneralTexte =
    (vueExport === 'RECETTE' ? commentGeneral?.recette : commentGeneral?.depense) || ''

  // Le brouillon de saisie suit la vue et l'exercice sélectionnés, tant que
  // l'utilisateur n'est pas en train de le modifier.
  useEffect(() => {
    setCommentGeneralDraft(commentGeneralTexte)
  }, [commentGeneralTexte, selectedYear, vueExport])

  const commentGeneralModifiable = commentGeneral?.modifiable !== false
  const commentGeneralDirty = commentGeneralDraft.trim() !== commentGeneralTexte.trim()

  const handleSaveCommentGeneral = async () => {
    if (!selectedYear || !peutModifier) return
    try {
      setCommentGeneralSaving(true)
      const res = await saveBudgetCommentaireGeneral({
        annee: selectedYear,
        vue: vueExport,
        texte: commentGeneralDraft,
      })
      setCommentGeneral(res)
      notifySuccess(
        'Commentaire général enregistré',
        'Il apparaîtra sous le tableau dans les exports PDF et Excel.'
      )
    } catch (err: any) {
      notifyError(
        'Enregistrement impossible',
        err?.payload?.detail || err?.message || 'Réessaie dans un instant.'
      )
    } finally {
      setCommentGeneralSaving(false)
    }
  }

  const commentairesDuPoste = (code?: string | null) =>
    commentairesByCode.get(normalizeCode(code)) || []

  const handleUpdateCommentaire = async (id: number) => {
    const texte = commentEditDraft.trim()
    if (!texte || !peutModifier) return
    try {
      setCommentSaving(true)
      await updateBudgetCommentaire(id, { texte })
      setCommentEditingId(null)
      setCommentEditDraft('')
      await loadCommentaires()
    } catch (err: any) {
      notifyError('Modification impossible', err?.message || 'Réessaie dans un instant.')
    } finally {
      setCommentSaving(false)
    }
  }

  const handleAddCommentaire = async () => {
    const texte = commentDraft.trim()
    if (!texte || !commentPanelCode || !selectedYear || !peutModifier) return
    try {
      setCommentSaving(true)
      await createBudgetCommentaire({ annee: selectedYear, code: commentPanelCode, texte })
      setCommentDraft('')
      await loadCommentaires()
    } catch (err: any) {
      notifyError('Commentaire non enregistré', err?.message || 'Réessaie dans un instant.')
    } finally {
      setCommentSaving(false)
    }
  }

  const { totalsById, rootTotals, flatLines } = useMemo(() => {
    const totalsMap = new Map<number, BudgetTotals>()
    const rootTotals = { prevu: 0, engage: 0, paye: 0, disponible: 0 }

    lines.forEach((line) => {
      const totals = computeNodeTotals(line, totalsMap)
      if (line.inclure_dans_calculs === false) return
      rootTotals.prevu += totals.prevu
      rootTotals.engage += totals.engage
      rootTotals.paye += totals.paye
      rootTotals.disponible += totals.disponible
    })

    const flatLines = flattenTree(lines, [])
    return { totalsById: totalsMap, rootTotals, flatLines }
  }, [lines])


  const isRecetteView = filter === 'RECETTE'
  /** Écart au rythme : en recette, l'avance est bonne nouvelle ; en dépense,
   *  aller plus vite que le rythme prévu est ce qui doit alerter. */
  const classeRythme = (ecart: number, type: string | null | undefined) => {
    if (Math.abs(ecart) < 0.005) return styles.rythmeNeutre
    if ((type || '').toUpperCase() === 'RECETTE') return ecart > 0 ? styles.rythmeAvance : styles.rythmeRetard
    return ecart > 0 ? styles.rythmeRetard : styles.rythmeNeutre
  }
  const formatEcartRythme = (ecart: number) =>
    `${ecart > 0.005 ? '+' : ''}${formatAmount(ecart)}`
  // Le brouillon est le seul état où un commentaire reste corrigeable. Le
  // serveur reste l'autorité (champ `modifiable`) ; ce booléen ne sert qu'au
  // libellé d'aide, pour annoncer la règle avant que l'on écrive.
  const isBrouillon = statut?.toLowerCase() === 'brouillon'
  const isClosed = statut?.toLowerCase() === 'clôturé'
  /** L'exercice en cours : celui de l'année civile s'il existe, sinon le plus
   *  récent ouvert. Reculer d'un exercice ne doit jamais passer inaperçu — les
   *  colonnes gardent la même allure, seuls les chiffres changent. */
  const exerciceEnCours = useMemo(() => {
    if (exercices.length === 0) return null
    const anneeCivile = new Date().getFullYear()
    const deLAnnee = exercices.find((ex) => ex.annee === anneeCivile)
    if (deLAnnee) return deLAnnee
    const ouverts = exercices.filter((ex) => (ex.statut || '').toLowerCase() !== 'clôturé')
    const candidats = ouverts.length > 0 ? ouverts : exercices
    return candidats.reduce((recent, ex) => (ex.annee > recent.annee ? ex : recent))
  }, [exercices])
  const surExerciceEnCours = exerciceEnCours !== null && selectedYear === exerciceEnCours.annee
  // Le verrou suit le calendrier, pas le classement — même règle qu'au serveur
  // (`_is_locked_exercise`). Ouvrir le budget N+1 ne gèle plus l'exercice en
  // cours : un exercice à venir se prépare, seul le passé ne se réécrit pas.
  const anneeCivile = new Date().getFullYear()
  const isOlderYearLocked = selectedYear !== null && selectedYear < anneeCivile
  const isFutureExercise = selectedYear !== null && selectedYear > anneeCivile
  // Verrou du calendrier (exercice clôturé ou passé), distinct des droits.
  const verrouExercice = isClosed || isOlderYearLocked
  /** Une ligne encore en brouillon se crée, une ligne enregistrée se modifie. */
  const ligneVerrouillee = (line: { id: number }) =>
    verrouExercice || (line.id < 0 ? !peutCreer : !peutModifier)
  const hasActiveEditableExercise = hasSelectedExercise && !verrouExercice
  const canImport = hasActiveEditableExercise && peutCreer && filter !== 'TOUT'
  const emptyStateMessage = hasExercises
    ? "Aucun exercice budgétaire actif. Veuillez créer ou sélectionner un exercice avant d’ajouter des postes budgétaires."
    : "Aucun exercice budgétaire actif. Veuillez créer ou sélectionner un exercice avant d’ajouter des postes budgétaires."
  const selectionHint = hasExercises
    ? "Sélectionnez un exercice actif pour ajouter, importer ou modifier des postes budgétaires."
    : emptyStateMessage

  const handleAddDraft = () => {
    if (!selectedYear || verrouExercice || !peutCreer) return
    const newDraftId = draftId - 1
    setDraftId(newDraftId)
    setLines((prev) => [
      {
        id: newDraftId,
        code: '',
        libelle: '',
        parent_code: null,
        parent_id: null,
        type: filter === 'TOUT' ? 'DEPENSE' : filter,
        active: true,
        montant_prevu: 0,
        montant_engage: 0,
        montant_paye: 0,
        montant_disponible: 0,
        pourcentage_consomme: 0,
        children: [],
      },
      ...prev,
    ])
  }

  const handleAddChild = (parent: BudgetPosteNode) => {
    if (!selectedYear || verrouExercice || !peutCreer) return
    setSubParent(parent)
    setSubCode('')
    setSubLibelle('')
    setSubPrevu(0)
    setSubOpen(true)
  }

  const toggleCollapse = (id: number) => {
    setCollapsedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) {
        next.delete(id)
      } else {
        next.add(id)
      }
      return next
    })
  }

  const updateTreeNode = (
    nodes: BudgetPosteNode[],
    id: number,
    patch: Partial<BudgetPosteSummary>
  ): BudgetPosteNode[] =>
    nodes.map((node) => {
      if (node.id === id) {
        return { ...node, ...patch }
      }
      if (node.children && node.children.length > 0) {
        return { ...node, children: updateTreeNode(node.children, id, patch) }
      }
      return node
    })

  const replaceTreeNode = (nodes: BudgetPosteNode[], id: number, replacement: BudgetPosteNode): BudgetPosteNode[] =>
    nodes.map((node) => {
      if (node.id === id) {
        return replacement
      }
      if (node.children && node.children.length > 0) {
        return { ...node, children: replaceTreeNode(node.children, id, replacement) }
      }
      return node
    })

  const insertChildNode = (nodes: BudgetPosteNode[], parentId: number, child: BudgetPosteNode): BudgetPosteNode[] =>
    nodes.map((node) => {
      if (node.id === parentId) {
        return { ...node, children: [child, ...(node.children ?? [])] }
      }
      if (node.children && node.children.length > 0) {
        return { ...node, children: insertChildNode(node.children, parentId, child) }
      }
      return node
    })

  const removeTreeNode = (nodes: BudgetPosteNode[], id: number): BudgetPosteNode[] =>
    nodes
      .filter((node) => node.id !== id)
      .map((node) => {
        if (node.children && node.children.length > 0) {
          return { ...node, children: removeTreeNode(node.children, id) }
        }
        return node
      })

  const updateLocalLine = (id: number, patch: Partial<BudgetPosteSummary>) => {
    setLines((prev) => updateTreeNode(prev, id, patch))
  }

  const handlePersist = async (line: BudgetPosteNode) => {
    if (!selectedYear || ligneVerrouillee(line)) return
    if (!line.code || !line.libelle) return
    const hasChildren = line.children && line.children.length > 0
    try {
      setError(null)
      setRowStatus((prev) => ({ ...prev, [line.id]: 'saving' }))
      if (line.id < 0) {
        const created = await createBudgetPoste({
          annee: selectedYear,
          code: line.code,
          libelle: line.libelle,
          parent_code: line.parent_code ?? null,
          parent_id: line.parent_id ?? null,
          type: line.type || 'DEPENSE',
          active: line.active ?? true,
          inclure_dans_calculs: line.inclure_dans_calculs ?? true,
          montant_prevu: hasChildren ? 0 : line.montant_prevu,
        })
        setLines((prev) =>
          replaceTreeNode(prev, line.id, { ...created, children: line.children ?? [] })
        )
        setRowStatus((prev) => ({ ...prev, [created.id]: 'saved' }))
      } else {
        const updatePayload: Partial<{
          code: string
          libelle: string
          parent_code?: string | null
          parent_id?: number | null
          type: string
          active?: boolean
          inclure_dans_calculs?: boolean
          montant_prevu: string | number
        }> = {
          code: line.code,
          libelle: line.libelle,
          parent_code: line.parent_code ?? null,
          parent_id: line.parent_id ?? null,
          type: line.type || 'DEPENSE',
          active: line.active ?? true,
          inclure_dans_calculs: line.inclure_dans_calculs ?? true,
        }
        if (!hasChildren) {
          updatePayload.montant_prevu = line.montant_prevu
        }
        await updateBudgetPoste(line.id, updatePayload)
        setRowStatus((prev) => ({ ...prev, [line.id]: 'saved' }))
      }
    } catch (err: any) {
      const status = err instanceof ApiError ? `HTTP ${err.status}` : null
      const detail = err?.payload?.detail || err?.payload?.message || err?.message || 'Impossible de sauvegarder la ligne.'
      const message = [status, detail].filter(Boolean).join(' - ')
      setError(message)
      notifyError('Sauvegarde impossible', message)
      setRowStatus((prev) => ({ ...prev, [line.id]: 'error' }))
      return
    }
    setTimeout(() => {
      setRowStatus((prev) => {
        if (prev[line.id] === 'saved') {
          const next = { ...prev }
          next[line.id] = 'idle'
          return next
        }
        return prev
      })
    }, 1500)
  }

  const handleDelete = async (line: BudgetPosteNode) => {
    if (verrouExercice || (line.id >= 0 && !peutSupprimer)) return
    if (line.id < 0) {
      setLines((prev) => removeTreeNode(prev, line.id))
      return
    }
    const confirmed = await confirm({
      title: 'Supprimer le poste budgétaire ?',
      description: `${line.code} - ${line.libelle}`,
      confirmText: 'Supprimer',
      variant: 'danger',
    })
    if (!confirmed) return
    try {
      await deleteBudgetPoste(line.id)
      await loadBudget()
      notifySuccess('Poste supprimé', 'Le poste budgétaire a été supprimé.')
    } catch (err: any) {
      const detail = err?.payload?.detail || err?.message || 'Impossible de supprimer la ligne.'
      setError(detail)
      notifyError('Suppression impossible', detail)
    }
  }

  const handleDeleteSelection = async () => {
    if (verrouExercice || !peutSupprimer) return
    const ids = Array.from(selectedLeafIds)
    if (ids.length === 0) return
    const selectedLines = flattenTree(lines).filter((line) => ids.includes(line.id))
    const hasGlobal = selectedLines.some((line) => line.is_global)
    if (hasGlobal && !isSuperAdmin) {
      notifyInfo('Action limitée', 'Certaines lignes sont officielles et ne peuvent pas être supprimées.')
      return
    }
    const confirmed = await confirm({
      title: 'Supprimer la sélection ?',
      description: `${ids.length} sous-poste(s) vont être supprimés.`,
      confirmText: 'Supprimer',
      variant: 'danger',
    })
    if (!confirmed) return

    try {
      const draftIds = ids.filter((id) => id < 0)
      const realIds = ids.filter((id) => id >= 0)

      if (draftIds.length > 0) {
        setLines((prev) => draftIds.reduce((acc, id) => removeTreeNode(acc, id), prev))
      }

      for (const id of realIds) {
        await deleteBudgetPoste(id)
      }

      await loadBudget()
      setSelectedLeafIds(new Set())
      notifySuccess('Suppression terminée', `${ids.length} sous-poste(s) supprimé(s).`)
    } catch (err: any) {
      const detail = err?.payload?.detail || err?.message || 'Impossible de supprimer la sélection.'
      setError(detail)
      notifyError('Suppression impossible', detail)
    }
  }

  const handleCloseExercise = () => {
    if (!selectedYear || isClosed || !peutValider) return
    setClotureOpen(true)
  }

  // Un refus remonte à la fenêtre de clôture, qui l'affiche et relit la liste.
  const handleConfirmCloture = async (postesArrieres: Record<number, string>) => {
    if (!selectedYear) return
    try {
      setClosing(true)
      const res = await closeBudgetExercise(selectedYear, postesArrieres)
      setClotureOpen(false)
      setStatut(res.statut || 'Clôturé')
      await loadBudget()
      await loadReportsCreances()
      notifySuccess(
        'Exercice clôturé',
        `L’année ${selectedYear} est maintenant en lecture seule. ${resumeReport(res.report)}`,
      )
    } catch (err: any) {
      throw new Error(detailErreur(err, 'Impossible de clôturer l’exercice.'))
    } finally {
      setClosing(false)
    }
  }

  const handleReopenExercise = async () => {
    if (!selectedYear || !isClosed || !peutValider) return
    const confirmed = await confirm({
      title: `Déverrouiller l’exercice ${selectedYear} ?`,
      description: 'Cette action rouvre la modification des postes budgétaires.',
      confirmText: 'Déverrouiller',
    })
    if (!confirmed) return
    try {
      setReopening(true)
      const res = await reopenBudgetExercise(selectedYear)
      setStatut(res.statut || 'Brouillon')
      await loadBudget()
      await loadReportsCreances()
      notifySuccess('Exercice déverrouillé', `L’année ${selectedYear} est de nouveau modifiable.`)
    } catch (err: any) {
      const detail = detailErreur(err, "Impossible de déverrouiller l’exercice.")
      setError(detail)
      notifyError('Déverrouillage impossible', detail)
    } finally {
      setReopening(false)
    }
  }

  // Rattrapage des exercices clôturés avant le report : leurs notes impayées
  // ne s'encaissent plus tant qu'elles ne sont pas passées en arriérés.
  const handleReporterCreances = async () => {
    if (!selectedYear || !isClosed || !peutValider) return
    const confirmed = await confirm({
      title: `Reporter les créances de ${selectedYear} ?`,
      description: `Les notes restées impayées passent en arriérés sur ${selectedYear + 1}. Une note déjà reportée ne l’est pas deux fois.`,
      confirmText: 'Reporter',
    })
    if (!confirmed) return
    try {
      setReportingCreances(true)
      const res = await reporterCreancesExercice(selectedYear)
      await loadReportsCreances()
      notifySuccess('Créances reportées', resumeReport(res))
    } catch (err: any) {
      const detail = detailErreur(err, 'Impossible de reporter les créances.')
      setError(detail)
      notifyError('Report impossible', detail)
    } finally {
      setReportingCreances(false)
    }
  }

  const handleOpenArrieres = (line: BudgetPosteNode) => {
    setOpenMenuId(null)
    setArrieresLine(line)
    setArrieresCode(line.code_poste_arrieres || '')
  }

  const handleSaveArrieres = async () => {
    if (!arrieresLine || !peutModifier) return
    const code = arrieresCode.trim() || null
    try {
      setArrieresSaving(true)
      await setPosteArrieres(arrieresLine.id, code)
      updateLocalLine(arrieresLine.id, { code_poste_arrieres: code })
      setArrieresLine(null)
    } catch (err: any) {
      notifyError('Enregistrement impossible', detailErreur(err, 'Impossible d’enregistrer le poste d’arriérés.'))
    } finally {
      setArrieresSaving(false)
    }
  }

  const handleOpenInit = () => {
    if (!selectedYear || !peutCreer) return
    setInitTargetYear(selectedYear + 1)
    setInitCoefficient(0)
    setInitOverwrite(false)
    setInitOpen(true)
  }

  const handleOpenCreateExercise = () => {
    const suggestedYear = exercices.length > 0
      ? Math.max(...exercices.map((item) => item.annee)) + 1
      : new Date().getFullYear()
    setCreateExerciseYear(suggestedYear)
    setCreateExerciseOpen(true)
  }

  const handleCreateExercise = async () => {
    if (!peutCreer) return
    if (!Number.isFinite(createExerciseYear) || createExerciseYear <= 0) {
      notifyError('Création impossible', "L'année de l'exercice est invalide.")
      return
    }
    try {
      setCreateExerciseLoading(true)
      setError(null)
      const created = await createBudgetExercise({ annee: createExerciseYear })
      await loadExercises()
      setSelectedYear(created.annee)
      setCreateExerciseOpen(false)
      notifySuccess('Exercice créé', `L’exercice ${created.annee} est prêt.`)
    } catch (err: any) {
      const detail = err?.payload?.detail || err?.message || "Impossible de créer l'exercice."
      setError(detail)
      notifyError('Création impossible', detail)
    } finally {
      setCreateExerciseLoading(false)
    }
  }

  const handleInitialize = async () => {
    if (!selectedYear || !initTargetYear || !peutCreer) return
    try {
      setInitLoading(true)
      await initializeBudgetExercise({
        annee_source: selectedYear,
        annee_cible: initTargetYear,
        coefficient: initCoefficient,
        overwrite: initOverwrite,
      })
      await loadExercises()
      setSelectedYear(initTargetYear)
      setInitOpen(false)
      notifySuccess('Exercice initialisé', `Le budget ${initTargetYear} est prêt.`)
    } catch (err: any) {
      const detail = err?.payload?.detail || err?.message || "Impossible d'initialiser l'exercice."
      setError(detail)
      notifyError('Initialisation impossible', detail)
    } finally {
      setInitLoading(false)
    }
  }

  const handleExportExcel = async () => {
    if (!selectedYear) return
    try {
      setExporting('excel')
      await downloadExcel(
        '/exports/budget',
        { annee: selectedYear, type: filter, ...periodeParams },
        `budget_${selectedYear}_${filter}${suffixeFichierPeriode}.xlsx`,
        { onMiseEnFile: () => notifyInfo('Export en préparation', MESSAGE_EXPORT_EN_FILE) }
      )
      notifyInfo('Export Excel', 'Le fichier a été téléchargé.')
    } catch (err: any) {
      const detail = err?.message || "Impossible d'exporter le fichier Excel."
      setError(detail)
      notifyError('Export Excel impossible', detail)
    } finally {
      setExporting(null)
    }
  }

  const handleExportServiceExcel = async () => {
    if (!selectedYear || !selectedServiceId) return
    try {
      setExporting('excel')
      await downloadExcel(
        '/exports/budget',
        { annee: selectedYear, type: filter, service_id: selectedServiceId, ...periodeParams },
        `budget_${selectedYear}_${filter}_service${selectedServiceId}${suffixeFichierPeriode}.xlsx`,
        { onMiseEnFile: () => notifyInfo('Export en préparation', MESSAGE_EXPORT_EN_FILE) }
      )
      notifyInfo('Export Excel (service)', 'Le fichier du service a été téléchargé.')
    } catch (err: any) {
      const detail = err?.message || "Impossible d'exporter le fichier Excel du service."
      setError(detail)
      notifyError('Export Excel impossible', detail)
    } finally {
      setExporting(null)
    }
  }

  const handleExportPDF = async (avecCommentaires = false) => {
    if (!selectedYear) return
    try {
      setExporting('pdf')
      // Arbre complet : les postes parents (lignes annuelles) sont exportés avec
      // leurs sous-postes. Les montants d'un parent = somme de ses enfants.
      const totalsMap = new Map<number, BudgetTotals>()
      lines.forEach((root) => computeNodeTotals(root, totalsMap))
      const depthMap = new Map<number, number>()
      const walkDepth = (nodes: BudgetPosteNode[], d: number) => {
        nodes.forEach((n) => {
          depthMap.set(n.id, d)
          if (n.children && n.children.length > 0) walkDepth(n.children, d + 1)
        })
      }
      walkDepth(lines, 0)
      const hierarchicalLines = flatLines.map((node) => {
        const t = totalsMap.get(node.id)
        const hasChildren = !!(node.children && node.children.length > 0)
        return {
          code: node.code,
          libelle: node.libelle,
          type: node.type,
          montant_prevu: t ? t.prevu : toNumber(node.montant_prevu),
          montant_engage: t ? t.engage : toNumber(node.montant_engage),
          montant_paye: t ? t.paye : toNumber(node.montant_paye),
          montant_disponible: t ? t.disponible : toNumber(node.montant_disponible),
          pourcentage_consomme: t ? t.pourcentage : toNumber(node.pourcentage_consomme),
          is_parent: hasChildren,
          level: depthMap.get(node.id) ?? 0,
          inclure_dans_calculs: node.inclure_dans_calculs !== false,
        }
      })
      // La version annotée bascule en paysage et ajoute une colonne. On ne
      // transmet la carte des commentaires que dans ce cas : c'est sa présence
      // qui commande l'orientation, une carte vide garderait le portrait. Le
      // commentaire général, lui, accompagne les deux versions.
      await generateBudgetPDF(
        hierarchicalLines,
        selectedYear,
        vueExport,
        {
          commentaires: avecCommentaires ? commentairesByCode : undefined,
          commentaireGeneral: commentGeneralTexte,
          // La comparaison N-1 n'a pas d'export dédié : elle voyage avec la
          // version annotée, seule variante déjà en paysage — le portrait est
          // plein à 180 mm sur 182 utiles, deux colonnes de plus n'y entrent
          // pas sans écraser le libellé des postes.
          comparaisonN1: avecCommentaires ? prevYearTotalsByCode : undefined,
          periode: periodeLisible,
        }
      )
      notifyInfo(
        'Export PDF',
        avecCommentaires
          ? 'Version annotée générée (paysage, commentaires et comparaison N-1).'
          : 'Le fichier a été généré.'
      )
    } catch (err: any) {
      const detail = err?.message || "Impossible d'exporter le PDF."
      setError(detail)
      notifyError('Export PDF impossible', detail)
    } finally {
      setExporting(null)
    }
  }

  const handlePrintServiceReport = async () => {
    if (!selectedYear || !selectedService) return
    try {
      const leafLines = flatLines.filter((line) => !(line.children && line.children.length > 0))
      await generateServiceBudgetReportPDF({
        lignes: leafLines,
        annee: selectedYear,
        vue: vueExport,
        serviceLabel: `${selectedService.code} - ${selectedService.libelle}`,
        totals: {
          recettes: Number(budgetSummary?.total_recettes ?? budgetSummary?.recettes?.reel ?? 0),
          depenses: Number(budgetSummary?.total_depenses ?? budgetSummary?.depenses?.reel ?? 0),
          solde: Number(budgetSummary?.solde ?? 0),
        },
        commentaireGeneral: commentGeneralTexte,
      })
      notifyInfo('Rapport service', 'Le rapport a été généré.')
    } catch (err: any) {
      const detail = err?.message || "Impossible de générer le rapport."
      setError(detail)
      notifyError('Rapport service impossible', detail)
    }
  }


  const handleCreateSubRubrique = async () => {
    if (!selectedYear || !subParent || !peutCreer) return
    if (!subCode.trim() || !subLibelle.trim()) return
    try {
      setSubSaving(true)
      await createBudgetPoste({
        annee: selectedYear,
        code: subCode,
        libelle: subLibelle,
        parent_id: subParent.id,
        parent_code: subParent.code,
        type: subParent.type ?? (filter === 'TOUT' ? 'DEPENSE' : filter),
        active: true,
        montant_prevu: subPrevu,
      })
      setSubOpen(false)
      setCollapsedIds((prev) => {
        const next = new Set(prev)
        next.delete(subParent.id)
        return next
      })
      await loadBudget()
      notifySuccess('Poste ajouté', `Ajouté sous ${subParent.code}.`)
    } catch (err: any) {
      const detail = err?.payload?.detail || err?.message || 'Impossible de créer le poste budgétaire.'
      setError(detail)
      notifyError('Création impossible', detail)
    } finally {
      setSubSaving(false)
    }
  }

  const renderRows = (nodes: BudgetPosteNode[], depth = 0, branchIds: number[] = []): JSX.Element[] =>
    nodes.map((line) => {
      const hasChildren = line.children && line.children.length > 0
      const isCollapsed = collapsedIds.has(line.id)
      const isLeaf = !hasChildren
      const totals: BudgetTotals = totalsById.get(line.id) || {
        prevu: toNumber(line.montant_prevu),
        engage: toNumber(line.montant_engage),
        paye: toNumber(line.montant_paye),
        payeCumule: toNumber(line.montant_paye_cumule ?? line.montant_paye),
        prevuADate: toNumber(line.montant_prevu_a_date ?? line.montant_prevu),
        disponible: toNumber(line.montant_disponible),
        pourcentage: toNumber(line.pourcentage_consomme),
        tauxEngagement: toNumber(line.montant_prevu) > 0
          ? (toNumber(line.montant_engage) / toNumber(line.montant_prevu)) * 100
          : 0,
        tauxRealisation: toNumber(line.montant_prevu) > 0
          ? (toNumber(line.montant_paye) / toNumber(line.montant_prevu)) * 100
          : 0,
      }
      const pourcentage = totals.pourcentage
      const warningThreshold = Math.max(0, Math.min(100, alertThreshold))
      const isOverrun = !isRecetteView && totals.disponible < -0.005
      const isAtLimit = !isRecetteView && !isOverrun && Math.abs(totals.disponible) <= 0.005
      const isNearLimit = !isRecetteView && !isAtLimit && pourcentage >= warningThreshold && pourcentage < 100
      const tone = isOverrun ? 'danger' : (isAtLimit || isNearLimit) ? 'warning' : 'ok'
      const ecartRythme = totals.payeCumule - totals.prevuADate
      const objectif = totals.prevu
      const atteint = totals.paye
      const ecart = atteint - objectif
      const recetteStatus =
        objectif === 0
          ? 'Aucun objectif'
          : ecart >= 0
            ? `Objectif dépassé de ${formatAmount(ecart)}`
            : `Manque ${formatAmount(Math.abs(ecart))}`
      const prevPrevu = prevYearTotalsByCode.get(normalizeCode(line.code))
      const ecartValue = prevPrevu === undefined ? null : totals.prevu - prevPrevu

      return (
        <Fragment key={line.id}>
          <tr
            className={`${styles.tableRow} ${line.inclure_dans_calculs === false ? styles.rowHorsCalcul : ''} ${line.active === false ? styles.rowInactive : ''} ${hasChildren ? styles.parentRow : ''} ${hasChildren && !isCollapsed ? styles.parentRowOpen : ''} ${depth > 0 ? styles.childRow : ''}`}
            style={openMenuId === line.id ? { position: 'relative', zIndex: 50 } : {}}
            data-tree-node={String(line.id)}
            data-tree-branch={branchIds.length > 0 ? branchIds.join(' ') : undefined}
            onClick={(event) => {
              if (!hasChildren) return
              const target = event.target as HTMLElement
              if (target.closest('input,select,button,label,textarea')) return
              event.preventDefault()
              event.stopPropagation()
              const willOpen = isCollapsed
              toggleCollapse(line.id)
              if (willOpen) revealTreeBranch(event.currentTarget)
            }}
          >
            <td className={`${styles.colCode} ${styles.code}`}>
              <input
                className={styles.inlineInput}
                value={line.code}
                onChange={(e) => updateLocalLine(line.id, { code: e.target.value })}
                onBlur={() => handlePersist(line)}
                placeholder="Code"
                disabled={ligneVerrouillee(line) || (line.is_global && !isSuperAdmin)}
              />
            </td>
            <td className={styles.colLabel}>
              <div className={styles.treeCell} style={{ paddingLeft: `${depth * 18}px` }}>
                {hasChildren ? (
                  <span className={`${styles.treeToggle} ${isCollapsed ? styles.treeToggleCollapsed : ''}`} aria-hidden />
                ) : (
                  <span className={styles.treeSpacer} />
                )}
                <input
                  className={styles.inlineInput}
                  value={line.libelle}
                  onChange={(e) => updateLocalLine(line.id, { libelle: e.target.value })}
                  onBlur={() => handlePersist(line)}
                  placeholder="Poste budgétaire"
                  disabled={ligneVerrouillee(line) || (line.is_global && !isSuperAdmin)}
                />
                {line.is_global && (
                  <span className={styles.globalBadge}>
                    <Globe size={11} aria-hidden="true" />
                    Officiel
                  </span>
                )}
                {line.active === false && (
                  <span
                    className={styles.inactifBadge}
                    title="Poste désactivé : il n'est plus proposé à la saisie des réquisitions"
                  >
                    Inactif
                  </span>
                )}
                {line.inclure_dans_calculs === false && (
                  <span
                    className={styles.horsCalculBadge}
                    title="Ligne affichée mais exclue des totaux, des pourcentages et de la synthèse"
                  >
                    Hors calcul
                  </span>
                )}
                {/* Créances d'un exercice clos : ce que le poste d'arriérés a
                    reçu à recouvrer, ce que le poste d'origine a transmis. Pour
                    mémoire, à côté du prévu — jamais additionné au réalisé. */}
                {reportsRecus[line.id] && (
                  <span
                    className={styles.arrieresBadge}
                    title={`${reportsRecus[line.id].notes} note(s) impayée(s) reportée(s) à la clôture de ${selectedYear ? selectedYear - 1 : ''}, à recouvrer sur ce poste`}
                  >
                    Reçu de {selectedYear ? selectedYear - 1 : ''} : {formatAmount(reportsRecus[line.id].montant)}
                  </span>
                )}
                {reportsEmis[line.id] && (
                  <span
                    className={styles.arrieresBadge}
                    title={`${reportsEmis[line.id].notes} note(s) restée(s) impayée(s) à la clôture, passée(s) en arriérés sur ${selectedYear ? selectedYear + 1 : ''}`}
                  >
                    Reporté sur {selectedYear ? selectedYear + 1 : ''} : {formatAmount(reportsEmis[line.id].montant)}
                  </span>
                )}
                {/* Pastille de commentaires : pas de douzième colonne, la table
                    en compte déjà onze. Le compteur reste visible même à zéro au
                    survol, sinon on ne découvre jamais la fonctionnalité. */}
                <button
                  type="button"
                  className={`${styles.commentBadge} ${commentairesDuPoste(line.code).length > 0 ? styles.commentBadgeActive : ''}`}
                  title={
                    commentairesDuPoste(line.code).length > 0
                      ? `${commentairesDuPoste(line.code).length} commentaire(s) — cliquer pour lire`
                      : peutModifier ? 'Ajouter un commentaire' : 'Aucun commentaire'
                  }
                  onClick={(event) => {
                    event.stopPropagation()
                    setCommentPanelCode(line.code)
                    setCommentPanelLibelle(line.libelle || '')
                    setCommentDraft('')
                  }}
                >
                  <MessageSquare size={13} />
                  {commentairesDuPoste(line.code).length > 0 && (
                    <span>{commentairesDuPoste(line.code).length}</span>
                  )}
                </button>
              </div>
            </td>
            <td className={styles.colAmount}>
              {hasChildren ? (
                <span className={styles.readonlyAmount}>
                  {formatAmount(totals.prevu)}
                  <span
                    className={styles.autoSumLabel}
                    title="Somme automatique des sous-postes"
                  >
                    Σ
                  </span>
                </span>
              ) : (
                <input
                  className={styles.inlineInput}
                  type="number"
                  step="0.01"
                  value={toNumber(line.montant_prevu)}
                  onChange={(e) => updateLocalLine(line.id, { montant_prevu: Number(e.target.value) })}
                  onBlur={() => handlePersist(line)}
                  disabled={ligneVerrouillee(line)}
                />
              )}
            </td>
            {compareN1 && (
              <>
                <td className={styles.colPrevYear}>
                  {prevPrevu === undefined ? (
                    <span className={styles.mutedValue}>—</span>
                  ) : (
                    <span className={styles.prevValue}>{formatAmount(prevPrevu)}</span>
                  )}
                </td>
                <td className={styles.colDelta}>
                  {ecartValue === null ? (
                    <span className={styles.mutedValue}>—</span>
                  ) : (
                    <span
                      className={
                        ecartValue > 0
                          ? styles.deltaPositive
                          : ecartValue < 0
                            ? styles.deltaNegative
                            : styles.deltaNeutral
                      }
                    >
                      {formatAmount(ecartValue)}
                    </span>
                  )}
                </td>
              </>
            )}
            {!isRecetteView && <td className={styles.colEngage}>{formatAmount(totals.engage)}</td>}
            <td className={styles.colReal}>{formatAmount(totals.paye)}</td>
            {afficheCumul && (
              <td className={styles.colReal}>{formatAmount(totals.payeCumule)}</td>
            )}
            {suiviRythme && (
              <>
                {/* Repère, pas un droit à dépenser : le crédit voté reste annuel. */}
                <td className={styles.colAmount}>{formatAmount(totals.prevuADate)}</td>
                <td className={styles.colDelta}>
                  {/* Le repère court depuis le 1er janvier : il se compare au
                      réalisé cumulé, jamais à celui d'une période qui
                      commencerait plus tard. */}
                  <span className={classeRythme(ecartRythme, line.type)}>
                    {formatEcartRythme(ecartRythme)}
                  </span>
                </td>
              </>
            )}
            <td className={`${styles.colAvailable} ${isOverrun ? styles.overrunValue : ''}`}>
              {/* En recette, le solde est ce qui manque (ou dépasse) à l'objectif :
                  réalisé moins prévu, comme l'export Excel et le PDF. Cette
                  cellule répétait le réalisé de la colonne voisine. */}
              {isRecetteView ? (
                <span className={ecart > 0.005 ? styles.deltaPositive : ecart < -0.005 ? styles.deltaNegative : styles.deltaNeutral}>
                  {formatAmount(ecart)}
                </span>
              ) : formatAmount(totals.disponible)}
              {!isRecetteView && selectedServiceId && (
                <div
                  className={styles.remainingBar}
                  title={`Reste à dépenser: ${Math.max(0, 100 - pourcentage).toFixed(1)}%`}
                >
                  <div
                    className={`${styles.remainingFill} ${styles[`remaining${tone}`]}`}
                    style={{ width: `${Math.max(0, Math.min(100, 100 - pourcentage))}%` }}
                  />
                </div>
              )}
            </td>
            {!isRecetteView && (
              <td className={styles.colTauxEngagement}>
                {totals.prevu > 0 ? `${totals.tauxEngagement.toFixed(1)} %` : '—'}
              </td>
            )}
            <td className={styles.colProgress}>
              {isRecetteView ? (
                <span className={ecart >= 0 ? styles.statusOk : styles.statusWarn}>{recetteStatus}</span>
              ) : (
                <div className={styles.progressRow}>
                  {/* La barre pleine vaut le nombre écrit à côté — payé sur
                      prévu. Derrière, en teinte claire, le crédit consommé
                      (engagé ou payé) : les confondre affichait une barre
                      remplie à côté d'un 0 %. */}
                  <div
                    className={styles.progressTrack}
                    title={
                      `Réalisé : ${totals.tauxRealisation.toFixed(1)} % du prévu\n` +
                      `Crédit consommé (engagé ou payé) : ${pourcentage.toFixed(1)} %`
                    }
                  >
                    <div
                      className={`${styles.progressEngage} ${styles[`progress${tone}`]}`}
                      style={{ width: `${Math.max(0, Math.min(pourcentage, 100))}%` }}
                    />
                    <div
                      className={`${styles.progressFill} ${styles[`progress${tone}`]}`}
                      style={{ width: `${Math.max(0, Math.min(totals.tauxRealisation, 100))}%` }}
                    />
                  </div>
                  <span className={styles.progressLabel}>{totals.tauxRealisation.toFixed(1)}%</span>
                </div>
              )}
            </td>
            <td className={styles.colActions}>
              <div className={styles.rowActions}>
                {isOverrun && <span className={styles.badgeError}>Dépassement</span>}
                {isAtLimit && <span className={styles.badgeWarn}>Plafond atteint</span>}
                {isNearLimit && <span className={styles.badgeWarn}>Alerte {alertThreshold}%</span>}
                {rowStatus[line.id] === 'saving' && <span className={styles.badgeSaving}>Sauvegarde…</span>}
                {rowStatus[line.id] === 'saved' && (
                  <span className={styles.badgeSaved}>
                    <Check size={11} aria-hidden="true" />
                    Sauvegardé
                  </span>
                )}
                {rowStatus[line.id] === 'error' && <span className={styles.badgeError}>Erreur</span>}
                <div className={styles.menuWrapper}>
                  <button
                    className={`${styles.menuButton} ${styles.iconBtn}`}
                    onClick={() => setOpenMenuId(openMenuId === line.id ? null : line.id)}
                    aria-label="Actions"
                    disabled={verrouExercice || !(peutCreer || peutModifier || peutSupprimer)}
                  >
                    <MoreVertical size={16} />
                  </button>
          {openMenuId === line.id && (
            <div className={styles.menu}>
              {/* Ancienne colonne « Actif » : l'interrupteur occupait une
                  colonne entiere pour une action rare. Le libelle porte a la
                  fois l'action et, par deduction, l'etat courant — pas de
                  role="menuitemcheckbox" ici, le conteneur n'implemente pas
                  la navigation au clavier qu'un role menu ferait attendre. */}
              <button
                type="button"
                className={styles.menuItem}
                onClick={() => {
                  const nextActive = line.active === false
                  setOpenMenuId(null)
                  updateLocalLine(line.id, { active: nextActive })
                  handlePersist({ ...line, active: nextActive })
                }}
                disabled={ligneVerrouillee(line) || (line.is_global && !isSuperAdmin)}
                title={
                  line.active === false
                    ? 'Le poste redevient disponible à la saisie des réquisitions'
                    : "Le poste reste au budget mais n'est plus proposé à la saisie"
                }
              >
                {line.active === false ? 'Activer le poste' : 'Désactiver le poste'}
              </button>
              <button
                className={styles.menuItem}
                onClick={() => handleAddChild(line)}
                disabled={verrouExercice || !peutCreer || (line.is_global && !isSuperAdmin)}
              >
                Ajouter un sous-poste
              </button>
              {/* Exclure une ligne des calculs : elle reste affichée, ses
                  montants sortent des totaux et de la synthèse. Cas type, le
                  report d'un exercice antérieur, qui n'est pas une recette de
                  l'année. L'exclusion s'applique à toute la branche. */}
              <button
                className={styles.menuItem}
                onClick={() => {
                  const inclure = line.inclure_dans_calculs === false
                  setOpenMenuId(null)
                  updateLocalLine(line.id, { inclure_dans_calculs: inclure })
                  handlePersist({ ...line, inclure_dans_calculs: inclure })
                }}
                disabled={ligneVerrouillee(line) || (line.is_global && !isSuperAdmin)}
                title={
                  hasChildren
                    ? 'Le changement s’applique aussi à tous les sous-postes'
                    : 'La ligne reste affichée, ses montants sortent des totaux'
                }
              >
                {line.inclure_dans_calculs === false
                  ? 'Réintégrer aux calculs'
                  : 'Exclure des calculs'}
              </button>
              {/* Réglage de clôture, pas une modification du poste : il reste
                  ouvert sur un exercice clôturé, dont on rattrape les reports. */}
              {(line.type || '').toUpperCase() === 'RECETTE' && (
                <button
                  className={styles.menuItem}
                  onClick={() => handleOpenArrieres(line)}
                  disabled={!peutModifier}
                  title="Poste de l’exercice suivant qui reprend, à la clôture, ce qui reste dû sur celui-ci"
                >
                  {line.code_poste_arrieres
                    ? `Arriérés : ${line.code_poste_arrieres}`
                    : 'Désigner le poste d’arriérés'}
                </button>
              )}
              <button
                className={styles.menuItemDanger}
                onClick={() => handleDelete(line)}
                disabled={verrouExercice || (line.id >= 0 && !peutSupprimer) || (line.is_global && !isSuperAdmin)}
              >
                        Supprimer
                      </button>
                    </div>
                  )}
                </div>
              </div>
            </td>
            <td className={`${styles.colSelect} ${styles.selectCell}`}>
              {isLeaf && (
                <input
                  type="checkbox"
                  checked={selectedLeafIds.has(line.id)}
                  onChange={(event) => {
                    const checked = event.target.checked
                    setSelectedLeafIds((prev) => {
                      const next = new Set(prev)
                      if (checked) {
                        next.add(line.id)
                      } else {
                        next.delete(line.id)
                      }
                      return next
                    })
                  }}
                  disabled={verrouExercice || !peutSupprimer}
                />
              )}
            </td>
          </tr>
          {!isCollapsed && hasChildren && renderRows(line.children ?? [], depth + 1, [...branchIds, line.id])}
        </Fragment>
      )
    })

  return (
    <div className={styles.page}>
      <PageHeader
        title="Suivi budgétaire"
        subtitle={`${annee ? `Exercice ${annee}` : 'Aucun exercice'}${statut ? ` · ${statut}` : ''}`}
        actions={
          <div
            id="budget-filtres"
            className={`${styles.toolbar} ${filtresMobileOuverts ? styles.toolbarOpen : ''}`}
          >
            <div className={styles.toolbarRow}>
              <div className={styles.toolbarFilters}>
                <select
                  className={styles.yearSelect}
                  aria-label="Exercice budgétaire"
                  value={selectedYear ?? ''}
                  onChange={(e) => setSelectedYear(e.target.value ? Number(e.target.value) : null)}
                >
                  {exercices.length === 0 && <option value="">Aucun exercice</option>}
                  {exercices.map((item) => (
                    <option key={item.annee} value={item.annee}>
                      {item.annee} {item.statut ? `· ${item.statut}` : ''}
                    </option>
                  ))}
                </select>
                <FiltresMobileToggle
                  ouvert={filtresMobileOuverts}
                  onToggle={() => setFiltresMobileOuverts((prev) => !prev)}
                  controle="budget-filtres"
                  actifs={
                    (selectedServiceId ? 1 : 0) + (periodeActive ? 1 : 0) + (compareN1 ? 1 : 0) + (suiviRythme ? 1 : 0)
                  }
                />
                {peutCreer && (
                <button
                  type="button"
                  className={`${styles.secondaryAction} ${styles.mobileSecondary}`}
                  onClick={handleOpenCreateExercise}
                  disabled={createExerciseLoading}
                >
                  {createExerciseLoading ? 'Création...' : 'Créer un exercice budgétaire'}
                </button>
                )}
                <select
                  className={`${styles.yearSelect} ${styles.serviceSelect} ${styles.mobileSecondary}`}
                  aria-label="Filtrer par service"
                  value={selectedServiceId ?? ''}
                  onChange={(e) => setSelectedServiceId(e.target.value ? Number(e.target.value) : null)}
                >
                  <option value="">Tous les services</option>
                  {services.map((service) => (
                    <option key={service.id} value={service.id}>
                      {service.code} - {service.libelle}
                    </option>
                  ))}
                </select>
                {/* Période d'exécution. Laissée vide, l'écran est celui d'avant :
                    les montants de l'exercice entier. */}
                <div className={`${styles.periodeFilter} ${styles.mobileSecondary}`}>
                  <label htmlFor="budget-periode-debut">Du</label>
                  <input
                    id="budget-periode-debut"
                    type="date"
                    className={styles.periodeInput}
                    value={periodeDebut}
                    min={bornesExercice.min}
                    max={periodeFin || bornesExercice.max}
                    onChange={(e) => setPeriodeDebut(e.target.value)}
                  />
                  <label htmlFor="budget-periode-fin">au</label>
                  <input
                    id="budget-periode-fin"
                    type="date"
                    className={styles.periodeInput}
                    value={periodeFin}
                    min={periodeDebut || bornesExercice.min}
                    max={bornesExercice.max}
                    onChange={(e) => setPeriodeFin(e.target.value)}
                  />
                  {periodeActive && (
                    <button
                      type="button"
                      className={styles.periodeReset}
                      onClick={() => { setPeriodeDebut(''); setPeriodeFin('') }}
                    >
                      Tout l'exercice
                    </button>
                  )}
                </div>
              </div>
              <div className={styles.toolbarRight}>
                {/* Où l'on se trouve, et où revenir. Un exercice antérieur a la
                    même allure qu'un exercice en cours : seuls les chiffres
                    changent, et rien ne le disait à l'écran. */}
                {exerciceEnCours && (
                  surExerciceEnCours ? (
                    <span className={`${styles.exerciceBadge} ${styles.exerciceBadgeEnCours}`}>
                      Exercice en cours · {exerciceEnCours.annee}
                      {statut ? ` · ${statut}` : ''}
                    </span>
                  ) : (
                    <span
                      className={`${styles.exerciceBadge} ${
                        isFutureExercise ? styles.exerciceBadgePreparation : styles.exerciceBadgeArchive
                      }`}
                    >
                      {isFutureExercise ? 'Préparation' : 'Consultation'} · {selectedYear}
                      {statut ? ` (${statut})` : ''}
                      <button
                        type="button"
                        className={styles.exerciceRetour}
                        onClick={() => setSelectedYear(exerciceEnCours.annee)}
                      >
                        Revenir à {exerciceEnCours.annee}
                      </button>
                    </span>
                  )
                )}
                <button className={styles.primaryAction} onClick={handleAddDraft} disabled={!hasActiveEditableExercise || !peutCreer}>
                  <Plus size={16} />
                  Nouveau poste budgétaire
                </button>
              </div>
            </div>
            <div className={styles.toolbarRow}>
              <div className={styles.toolbarPills}>
                <button
                  className={`${styles.filterButton} ${filter === 'DEPENSE' ? styles.filterActive : ''}`}
                  onClick={() => setFilter('DEPENSE')}
                >
                  Dépenses (Contrôle)
                </button>
                <button
                  className={`${styles.filterButton} ${filter === 'RECETTE' ? styles.filterActive : ''}`}
                  onClick={() => setFilter('RECETTE')}
                >
                  Recettes (Objectifs)
                </button>
                {/* Deux colonnes de comparaison, 200 px : on les appelle
                    quand on en a besoin plutot que de les subir. */}
                <button
                  type="button"
                  className={`${styles.toggleButton} ${compareN1 ? styles.toggleButtonOn : ''} ${styles.mobileSecondary}`}
                  onClick={toggleCompareN1}
                  aria-pressed={compareN1}
                  title={
                    compareN1
                      ? "Masquer les colonnes Budget N-1 et Écart N-1"
                      : "Afficher les colonnes Budget N-1 et Écart N-1"
                  }
                >
                  <Columns3 size={14} aria-hidden="true" />
                  Comparer à N-1
                </button>
                <button
                  type="button"
                  className={`${styles.toggleButton} ${suiviRythme ? styles.toggleButtonOn : ''} ${styles.mobileSecondary}`}
                  onClick={toggleSuiviRythme}
                  aria-pressed={suiviRythme}
                  title={
                    suiviRythme
                      ? 'Masquer la prévision à date et l’écart au rythme'
                      : `Comparer le réalisé à la prévision ramenée au ${dateRepere}`
                  }
                >
                  <Gauge size={14} aria-hidden="true" />
                  Suivre le rythme
                </button>
              </div>
              <div className={styles.toolbarActions}>
                <div className={styles.dropdown}>
                  <button
                    type="button"
                    className={styles.actionBtn}
                    onClick={() => {
                      setExportMenuOpen((prev) => !prev)
                      setMoreMenuOpen(false)
                    }}
                    title="Exporter"
                  >
                    <Download size={16} />
                    Exporter
                    <ChevronDown size={14} />
                  </button>
                  {exportMenuOpen && (
                    <>
                      <button type="button" className={styles.menuBackdrop} onClick={closeMenus} />
                      <div className={styles.dropdownMenu}>
                        <button
                          type="button"
                          className={styles.menuItem}
                          onClick={() => {
                            closeMenus()
                            handleExportExcel()
                          }}
                          disabled={!selectedYear || exporting === 'excel'}
                        >
                          <Table size={14} />
                          {exporting === 'excel' ? 'Export Excel…' : 'Export Excel'}
                        </button>
                        <button
                          type="button"
                          className={styles.menuItem}
                          onClick={() => {
                            closeMenus()
                            handleExportPDF()
                          }}
                          disabled={!selectedYear || exporting === 'pdf'}
                        >
                          <FileText size={14} />
                          {exporting === 'pdf' ? 'Export PDF…' : 'Export PDF'}
                        </button>
                        {/* Variante annotée : même budget, même chiffres, plus
                            les justifications. Désactivée tant qu'aucune ligne
                            n'est commentée — le PDF serait identique au premier
                            mais en paysage, ce qui n'a aucun intérêt. */}
                        <button
                          type="button"
                          className={styles.menuItem}
                          onClick={() => {
                            closeMenus()
                            handleExportPDF(true)
                          }}
                          disabled={!selectedYear || exporting === 'pdf' || commentairesByCode.size === 0}
                          title={
                            commentairesByCode.size === 0
                              ? 'Aucune ligne commentée sur cet exercice'
                              : 'Format paysage : commentaires par ligne et comparaison N-1'
                          }
                        >
                          <MessageSquare size={14} />
                          Export PDF annoté (paysage)
                        </button>
                        <button
                          type="button"
                          className={styles.menuItem}
                          onClick={() => {
                            closeMenus()
                            handleExportServiceExcel()
                          }}
                          disabled={!selectedYear || !selectedServiceId || exporting === 'excel'}
                          title={!selectedServiceId ? 'Sélectionnez un service' : undefined}
                        >
                          <Table size={14} />
                          Export Excel (par service)
                        </button>
                        <button
                          type="button"
                          className={styles.menuItem}
                          onClick={() => {
                            closeMenus()
                            handlePrintServiceReport()
                          }}
                          disabled={!selectedYear || !selectedServiceId}
                          title={!selectedServiceId ? 'Sélectionnez un service' : undefined}
                        >
                          <FileText size={14} />
                          Export PDF (par service)
                        </button>
                      </div>
                    </>
                  )}
                </div>
                <div className={styles.dropdown}>
                  <button
                    type="button"
                    className={styles.iconAction}
                    onClick={() => {
                      setMoreMenuOpen((prev) => !prev)
                      setExportMenuOpen(false)
                    }}
                    title="Plus d'actions"
                  >
                    <MoreVertical size={18} />
                  </button>
                  {moreMenuOpen && (
                    <>
                      <button type="button" className={styles.menuBackdrop} onClick={closeMenus} />
                      <div className={styles.dropdownMenu}>
                        <button
                          type="button"
                          className={styles.menuItem}
                          onClick={() => {
                            closeMenus()
                            handleCloseExercise()
                          }}
                          disabled={!hasSelectedExercise || isClosed || closing || isFutureExercise || !peutValider}
                        >
                          {closing ? 'Clôture…' : 'Clôturer l’année'}
                        </button>
                        <button
                          type="button"
                          className={styles.menuItem}
                          onClick={() => {
                            closeMenus()
                            handleReopenExercise()
                          }}
                          disabled={!selectedYear || !isClosed || reopening || !peutValider}
                        >
                          {reopening ? 'Déverrouillage…' : 'Déverrouiller'}
                        </button>
                        <button
                          type="button"
                          className={styles.menuItem}
                          onClick={() => {
                            closeMenus()
                            handleReporterCreances()
                          }}
                          disabled={!selectedYear || !isClosed || reportingCreances || !peutValider}
                          title="Pour un exercice clôturé avant le report automatique des créances"
                        >
                          {reportingCreances ? 'Report…' : 'Reporter les créances en arriérés'}
                        </button>
                        <button
                          type="button"
                          className={styles.menuItem}
                          onClick={() => {
                            closeMenus()
                            handleOpenInit()
                          }}
                          disabled={!hasActiveEditableExercise || !peutCreer || initLoading}
                        >
                          Initialiser année suivante
                        </button>
                        <button
                          type="button"
                          className={styles.menuItem}
                          onClick={() => {
                            if (filter === 'TOUT') {
                              notifyError('Import impossible', 'Choisis un type (Dépenses ou Recettes) avant l’import.')
                              return
                            }
                            closeMenus()
                            setImportOpen(true)
                          }}
                          disabled={!canImport}
                        >
                          Importer Excel
                        </button>
                        <button
                          type="button"
                          className={styles.menuItemDanger}
                          onClick={() => {
                            closeMenus()
                            handleDeleteSelection()
                          }}
                          disabled={verrouExercice || !peutSupprimer || selectedLeafIds.size === 0}
                        >
                          Supprimer sélection ({selectedLeafIds.size})
                        </button>
                      </div>
                    </>
                  )}
                </div>
              </div>
            </div>
          </div>
        }
      />

      {/* La synthese suit strictement la vue courante. Melanger ici les
          recettes et les depenses de tout l'exercice rendait notamment la
          vue « Depenses » ambigue, alors que ses totaux sont deja filtres. */}
      <section className={styles.statBand}>
        <div className={styles.statBandHeader}>
          <span>Synthèse · {isRecetteView ? 'Recettes' : 'Dépenses'}</span>
          <span>
            Exercice {budgetSummary?.annee ?? selectedYear ?? '—'}
            {periodeActive ? ` · du ${formatDateFr(debutEffectif, selectedYear, 'debut')} au ${formatDateFr(finEffective, selectedYear, 'fin')}` : ''}
            {summaryLoading ? ' · synthèse en cours…' : ''}
          </span>
        </div>
        <div className={styles.summary}>
          <div className={`${styles.summaryCard} ${styles.summaryCardStrong}`}>
            <span>Prévision</span>
            <strong>{formatAmount(rootTotals.prevu)}</strong>
          </div>
          {isRecetteView ? (
            <>
              <div className={`${styles.summaryCard} ${styles.summaryCardStrong}`}>
                <span>Réalisation</span>
                <strong>{formatAmount(rootTotals.paye)}</strong>
              </div>
              <div className={`${styles.summaryCard} ${styles.summaryCardStrong}`}>
                <span>Solde budgétaire</span>
                <strong>{formatAmount(rootTotals.paye - rootTotals.prevu)}</strong>
              </div>
            </>
          ) : (
            <>
              <div className={`${styles.summaryCard} ${styles.summaryCardStrong}`}>
                <span>Engagé</span>
                <strong>{formatAmount(rootTotals.engage)}</strong>
              </div>
              <div className={`${styles.summaryCard} ${styles.summaryCardStrong}`}>
                <span>Réalisé</span>
                <strong>{formatAmount(rootTotals.paye)}</strong>
              </div>
              <div className={`${styles.summaryCard} ${styles.summaryCardStrong}`}>
                <span>Solde budgétaire</span>
                <strong>{formatAmount(rootTotals.disponible)}</strong>
              </div>
            </>
          )}
        </div>
      </section>

      {exerciceEnCours && !surExerciceEnCours && (
        <div className={styles.exerciceRappel} role="status">
          <strong>Exercice {selectedYear}{statut ? ` · ${statut}` : ''}.</strong>{' '}
          Ces montants ne sont pas ceux de l'exercice en cours ({exerciceEnCours.annee}
          {exerciceEnCours.statut ? ` · ${exerciceEnCours.statut}` : ''}).
          {isFutureExercise ? ' Exercice à venir : la saisie y reste ouverte.' : ''}
          <button
            type="button"
            className={styles.exerciceRetour}
            onClick={() => setSelectedYear(exerciceEnCours.annee)}
          >
            Revenir à {exerciceEnCours.annee}
          </button>
        </div>
      )}

      <div className={styles.infoBar}>
        {isRecetteView ? (
          <span>
            Les recettes sont des objectifs à atteindre ou dépasser.
            {selectedService ? ` Filtre service : ${selectedService.code}.` : ''}
            {!hasSelectedExercise ? ` ${selectionHint}` : ''}
            {consultationSeule ? ' Consultation seule : vos droits ne permettent pas de modifier le budget.' : ''}
            {prevYearLoading ? ' Comparaison N-1 en cours…' : ''}
          </span>
        ) : (
          <span>
            Les dépenses sont des plafonds à ne pas dépasser.
            {selectedService ? ` Filtre service : ${selectedService.code}.` : ''}
            {!hasSelectedExercise ? ` ${selectionHint}` : ''}
            {isClosed ? ' Exercice clôturé (lecture seule).' : ''}
            {consultationSeule ? ' Consultation seule : vos droits ne permettent pas de modifier le budget.' : ''}
            {isOlderYearLocked ? ' Exercice antérieur verrouillé.' : ''}
            {isFutureExercise ? ' Exercice à venir : en préparation.' : ''}
            {prevYearLoading ? ' Comparaison N-1 en cours…' : ''}
          </span>
        )}
      </div>

      {!loading && !error && !hasSelectedExercise && (
        <section className={styles.emptyState}>
          <h3>Aucun exercice budgétaire actif</h3>
          <p>{emptyStateMessage}</p>
          {peutCreer && (
          <div className={styles.emptyStateActions}>
            <button type="button" className={styles.primaryAction} onClick={handleOpenCreateExercise}>
              Créer un exercice budgétaire
            </button>
          </div>
          )}
        </section>
      )}

      {loading && <div className={styles.state}>Chargement du budget…</div>}
      {error && <div className={styles.error}>{error}</div>}

      {!loading && !error && hasSelectedExercise && (
        <div
          className={`${styles.tableWrapper} ${openMenuId !== null ? styles.tableWrapperMenuOpen : ''}`}
          data-tree-scroll
        >
          <table className={`${styles.table} ${compareN1 ? styles.tableCompare : ''} ${!isRecetteView ? styles.tableEngagement : ''}`}>
            <thead>
              <tr>
                <th className={styles.colCode}>Code</th>
                <th className={styles.colLabel}>Poste budgétaire</th>
                <th className={styles.colAmount}>Prévision</th>
                {compareN1 && (
                  <>
                    {/* Libelle generique : l'exercice compare se deduit de
                        l'annee selectionnee, l'afficher en dur ferait doublon
                        avec le selecteur d'exercice juste au-dessus. */}
                    <th className={styles.colPrevYear}>Budget N-1</th>
                    {/* Ecart de prevision entre l'exercice et le precedent :
                        l'intitule « Solde budgetaire » etait deja celui de la
                        colonne Disponible, deux colonnes plus loin. */}
                    <th className={styles.colDelta} title="Écart de prévision avec l'exercice précédent">Écart N-1</th>
                  </>
                )}
                {/* Indicateurs d'engagement, avec les mêmes définitions que
                    l'export Excel. Absents en vue recette,
                    où un poste n'a pas de circuit d'engagement — `montant_engage`
                    y porte le réalisé, et ces colonnes ne feraient que
                    répéter les deux voisines. */}
                {!isRecetteView && <th className={styles.colEngage}>Engagé</th>}
                <th className={styles.colReal} title={periodeActive ? 'Réalisé sur la période choisie' : undefined}>
                  Réalisé
                </th>
                {afficheCumul && (
                  <th
                    className={styles.colReal}
                    title="Réalisé depuis l'ouverture de l'exercice jusqu'à la fin de la période"
                  >
                    Réalisé cumulé
                  </th>
                )}
                {suiviRythme && (
                  <>
                    <th
                      className={styles.colAmount}
                      title={`Prévision ramenée aux jours écoulés au ${dateRepere} (prorata temporis) : prévision × jours écoulés ÷ jours de l'année`}
                    >
                      Prévision à date
                    </th>
                    <th
                      className={styles.colDelta}
                      title={isRecetteView
                        ? 'Réalisé cumulé moins prévision à date : positif, les recettes sont en avance sur le rythme ; négatif, en retard'
                        : 'Réalisé cumulé moins prévision à date : positif, la dépense va plus vite que le rythme prévu'}
                    >
                      {isRecetteView ? 'Avance / retard' : 'Écart au rythme'}
                    </th>
                  </>
                )}
                <th
                  className={styles.colAvailable}
                  title={isRecetteView ? 'Réalisé moins prévision : négatif, il manque à l’objectif' : undefined}
                >
                  Solde budgétaire
                </th>
                {!isRecetteView && <th className={styles.colTauxEngagement}>Taux d'engagement</th>}
                <th className={styles.colProgress}>{isRecetteView ? 'Statut' : 'Taux de réalisation'}</th>
                <th className={styles.colActions}>Actions</th>
                <th className={`${styles.colSelect} ${styles.selectHeader}`} title="Sélection de sous-postes">Sél.</th>
              </tr>
            </thead>
            <tbody>
              {renderRows(lines)}
            </tbody>
          </table>
          {hasSelectedExercise && lines.length === 0 && (
            <div className={styles.state}>
              Aucun poste budgétaire disponible pour cet exercice. Vous pouvez créer un poste ou importer un fichier Excel.
            </div>
          )}
        </div>
      )}

      {/* Commentaire général : sous le tableau à l'écran comme sur les
          documents, pour que la saisie se fasse à la place exacte où le lecteur
          le trouvera. Un texte par vue — la bascule dépenses/recettes change le
          contenu du champ. */}
      {!loading && !error && hasSelectedExercise && (
        <section className={styles.generalComment}>
          <header className={styles.generalCommentHeader}>
            <h3>
              <MessageSquare size={15} />
              Commentaire général — {isRecetteView ? 'Recettes' : 'Dépenses'} {selectedYear}
            </h3>
            <span className={styles.commentHint}>
              Repris sous le tableau dans tous les exports PDF et Excel de cette vue.
            </span>
          </header>
          <textarea
            className={styles.generalCommentInput}
            value={commentGeneralDraft}
            onChange={(e) => setCommentGeneralDraft(e.target.value)}
            disabled={!commentGeneralModifiable || !peutModifier || commentGeneralSaving}
            rows={4}
            placeholder={
              !peutModifier
                ? 'Aucun commentaire général.'
                : commentGeneralModifiable
                ? "Cadrage de l'exercice, hypothèses retenues, arbitrages… Ce texte accompagne le budget exporté."
                : 'Exercice clôturé : le commentaire général est figé.'
            }
          />
          <div className={styles.generalCommentActions}>
            {!commentGeneralModifiable && (
              <span className={styles.commentHint}>
                Exercice clôturé : lecture seule.
              </span>
            )}
            {commentGeneralModifiable && !peutModifier && (
              <span className={styles.commentHint}>
                Consultation seule : vos droits ne permettent pas de commenter le budget.
              </span>
            )}
            {commentGeneralModifiable && peutModifier && (
              <>
                <button
                  type="button"
                  className={styles.secondaryAction}
                  onClick={() => setCommentGeneralDraft(commentGeneralTexte)}
                  disabled={!commentGeneralDirty || commentGeneralSaving}
                >
                  Annuler
                </button>
                <button
                  type="button"
                  className={styles.primaryAction}
                  onClick={handleSaveCommentGeneral}
                  disabled={!commentGeneralDirty || commentGeneralSaving}
                >
                  {commentGeneralSaving ? 'Enregistrement…' : 'Enregistrer'}
                </button>
              </>
            )}
          </div>
        </section>
      )}

      {commentPanelCode && (
        <div className={styles.commentOverlay} onClick={() => setCommentPanelCode(null)}>
          <aside
            className={styles.commentPanel}
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-label={`Commentaires du poste ${commentPanelCode}`}
          >
            <header className={styles.commentPanelHeader}>
              <div>
                <span className={styles.commentPanelCode}>{commentPanelCode}</span>
                <h3>{commentPanelLibelle || 'Poste budgétaire'}</h3>
              </div>
              <button
                type="button"
                className={styles.commentPanelClose}
                onClick={() => setCommentPanelCode(null)}
                aria-label="Fermer"
              >
                <X size={18} />
              </button>
            </header>

            <div className={styles.commentThread}>
              {commentairesDuPoste(commentPanelCode).length === 0 && (
                <p className={styles.commentEmpty}>
                  Aucun commentaire sur cette ligne.
                </p>
              )}
              {commentairesDuPoste(commentPanelCode).map((c) => (
                <article key={c.id} className={styles.commentItem}>
                  <div className={styles.commentMeta}>
                    <strong>{c.auteur_nom || 'Auteur inconnu'}</strong>
                    <span>
                      {new Date(c.created_at).toLocaleString('fr-FR', {
                        day: '2-digit',
                        month: '2-digit',
                        year: 'numeric',
                        hour: '2-digit',
                        minute: '2-digit',
                      })}
                    </span>
                    {/* Le statut figé à l'écriture : une demande de rallonge notée
                        en brouillon ne se lit pas comme une note d'exécution. */}
                    {c.statut_budget && (
                      <span className={styles.commentStatut}>{c.statut_budget}</span>
                    )}
                    {/* Une retouche muette laisserait croire à la rédaction
                        d'origine : elle est signalée, avec sa date au survol. */}
                    {c.updated_at && (
                      <span
                        className={styles.commentEdited}
                        title={`Modifié le ${new Date(c.updated_at).toLocaleString('fr-FR')}`}
                      >
                        modifié
                      </span>
                    )}
                  </div>
                  {commentEditingId === c.id ? (
                    <div className={styles.commentEditBox}>
                      <textarea
                        value={commentEditDraft}
                        onChange={(e) => setCommentEditDraft(e.target.value)}
                        rows={3}
                        disabled={commentSaving}
                      />
                      <div className={styles.commentEditActions}>
                        <button
                          type="button"
                          className={styles.secondaryAction}
                          onClick={() => setCommentEditingId(null)}
                          disabled={commentSaving}
                        >
                          Annuler
                        </button>
                        <button
                          type="button"
                          className={styles.primaryAction}
                          onClick={() => handleUpdateCommentaire(c.id)}
                          disabled={commentSaving || !commentEditDraft.trim()}
                        >
                          {commentSaving ? 'Enregistrement…' : 'Enregistrer'}
                        </button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <p>{c.texte}</p>
                      {c.modifiable && peutModifier && (
                        <button
                          type="button"
                          className={styles.commentEditLink}
                          onClick={() => {
                            setCommentEditingId(c.id)
                            setCommentEditDraft(c.texte)
                          }}
                        >
                          Modifier
                        </button>
                      )}
                    </>
                  )}
                </article>
              ))}
            </div>

            {!peutModifier ? (
              <p className={styles.commentHint}>
                Consultation seule : vos droits ne permettent pas de commenter le budget.
              </p>
            ) : (
            <div className={styles.commentComposer}>
              <textarea
                value={commentDraft}
                onChange={(e) => setCommentDraft(e.target.value)}
                placeholder="Ajouter un commentaire…"
                rows={3}
                disabled={commentSaving}
              />
              <div className={styles.commentComposerActions}>
                {/* La règle change au vote : tant que le budget se travaille, un
                    commentaire est une note corrigeable ; une fois voté, il est
                    versé au dossier et seul l'ajout reste possible. */}
                <span className={styles.commentHint}>
                  {isBrouillon
                    ? 'Budget au brouillon : tu peux encore modifier tes propres commentaires.'
                    : 'Budget voté : les commentaires sont figés, ajoute-en un nouveau.'}
                </span>
                <button
                  type="button"
                  className={styles.primaryAction}
                  onClick={handleAddCommentaire}
                  disabled={commentSaving || !commentDraft.trim()}
                >
                  {commentSaving ? 'Envoi…' : 'Commenter'}
                </button>
              </div>
            </div>
            )}
          </aside>
        </div>
      )}

      {createExerciseOpen && (
        <div className={styles.modal} onClick={() => !createExerciseLoading && setCreateExerciseOpen(false)}>
          <div className={styles.modalCard} onClick={(e) => e.stopPropagation()}>
            <h3>Créer un exercice budgétaire</h3>
            <div className={styles.formGrid}>
              <label className={styles.fieldNarrow}>
                Année
                <input
                  type="number"
                  value={createExerciseYear}
                  onChange={(e) => setCreateExerciseYear(Number(e.target.value))}
                  disabled={createExerciseLoading}
                />
              </label>
            </div>
            <div className={styles.modalActions}>
              <button
                className={styles.secondaryAction}
                onClick={() => setCreateExerciseOpen(false)}
                disabled={createExerciseLoading}
              >
                Annuler
              </button>
              <button className={styles.primaryAction} onClick={handleCreateExercise} disabled={createExerciseLoading}>
                {createExerciseLoading ? 'Création...' : 'Créer'}
              </button>
            </div>
          </div>
        </div>
      )}

      {initOpen && (
        <div className={styles.modal} onClick={() => !initLoading && setInitOpen(false)}>
          <div className={styles.modalCard} onClick={(e) => e.stopPropagation()}>
            <h3>Initialiser un nouvel exercice</h3>
            <div className={styles.formGrid}>
              <label className={styles.fieldNarrow}>
                Année source
                <input type="number" value={selectedYear ?? ''} disabled />
              </label>
              <label className={styles.fieldNarrow}>
                Année cible
                <input
                  type="number"
                  value={initTargetYear ?? ''}
                  onChange={(e) => setInitTargetYear(Number(e.target.value))}
                  disabled={initLoading}
                />
              </label>
              <label className={styles.fieldNarrow}>
                Coefficient (ex: 0.05 pour +5%)
                <input
                  type="number"
                  step="0.01"
                  value={initCoefficient}
                  onChange={(e) => setInitCoefficient(Number(e.target.value))}
                  disabled={initLoading}
                />
              </label>
              <label className={styles.fieldNarrow}>
                Écraser si existe
                <select
                  value={initOverwrite ? 'oui' : 'non'}
                  onChange={(e) => setInitOverwrite(e.target.value === 'oui')}
                  disabled={initLoading}
                >
                  <option value="non">Non</option>
                  <option value="oui">Oui</option>
                </select>
              </label>
            </div>
            <div className={styles.modalActions}>
              <button className={styles.secondaryAction} onClick={() => setInitOpen(false)} disabled={initLoading}>
                Annuler
              </button>
              <button className={styles.primaryAction} onClick={handleInitialize} disabled={initLoading}>
                {initLoading ? 'Initialisation...' : 'Créer'}
              </button>
            </div>
          </div>
        </div>
      )}

      {clotureOpen && selectedYear && (
        <ClotureBudgetDialog
          annee={selectedYear}
          peutDesigner={peutModifier}
          enCours={closing}
          onConfirm={handleConfirmCloture}
          onClose={() => setClotureOpen(false)}
        />
      )}

      {arrieresLine && (
        <div className={styles.modal} onClick={() => !arrieresSaving && setArrieresLine(null)}>
          <div className={styles.modalCard} onClick={(e) => e.stopPropagation()}>
            <h3>Poste d’arriérés</h3>
            <p>
              À la clôture, ce qui reste dû sur <strong>{arrieresLine.code} {arrieresLine.libelle}</strong> passe
              sur ce poste de l’exercice suivant. Un poste d’arriérés se désigne lui-même.
            </p>
            <div className={styles.formGrid}>
              <label className={styles.fieldNarrow}>
                Code du poste
                <input
                  list="budget-codes-recette"
                  value={arrieresCode}
                  onChange={(e) => setArrieresCode(e.target.value)}
                  placeholder="Aucun"
                  disabled={arrieresSaving}
                  autoFocus
                />
                <datalist id="budget-codes-recette">
                  {flatLines
                    .filter((l) => (l.type || '').toUpperCase() === 'RECETTE')
                    .map((l) => (
                      <option key={l.id} value={l.code}>
                        {l.libelle}
                      </option>
                    ))}
                </datalist>
              </label>
            </div>
            <div className={styles.modalActions}>
              <button className={styles.secondaryAction} onClick={() => setArrieresLine(null)} disabled={arrieresSaving}>
                Annuler
              </button>
              <button className={styles.primaryAction} onClick={handleSaveArrieres} disabled={arrieresSaving}>
                {arrieresSaving ? 'Enregistrement...' : 'Enregistrer'}
              </button>
            </div>
          </div>
        </div>
      )}

      {importOpen && selectedYear && filter !== 'TOUT' && (
        <Suspense fallback={null}>
          <ImportBudgetPostes
            annee={selectedYear}
            type={filter}
            onClose={() => setImportOpen(false)}
            onSuccess={() => {
              loadBudget()
              loadCommentaires()
            }}
          />
        </Suspense>
      )}

      {subOpen && subParent && (
        <div className={styles.modal} onClick={() => !subSaving && setSubOpen(false)}>
          <div className={styles.modalCard} onClick={(e) => e.stopPropagation()}>
            <h3>Ajouter un sous-poste</h3>
            <div className={styles.formGrid}>
              <label>
                Parent
                <input type="text" value={`${subParent.code} - ${subParent.libelle}`} disabled />
              </label>
              <label className={styles.fieldNarrow}>
                Code
                <input
                  type="text"
                  value={subCode}
                  onChange={(e) => setSubCode(e.target.value)}
                  disabled={subSaving}
                />
              </label>
              <label>
                Libellé
                <input
                  type="text"
                  value={subLibelle}
                  onChange={(e) => setSubLibelle(e.target.value)}
                  disabled={subSaving}
                />
              </label>
              <label className={styles.fieldNarrow}>
                Prévision
                <input
                  type="number"
                  step="0.01"
                  value={subPrevu}
                  onChange={(e) => setSubPrevu(Number(e.target.value))}
                  disabled={subSaving}
                />
              </label>
            </div>
            <div className={styles.modalActions}>
              <button className={styles.secondaryAction} onClick={() => setSubOpen(false)} disabled={subSaving}>
                Annuler
              </button>
              <button className={styles.primaryAction} onClick={handleCreateSubRubrique} disabled={subSaving}>
                {subSaving ? 'Création...' : 'Créer'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

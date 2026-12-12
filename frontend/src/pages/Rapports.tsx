import { Suspense, useEffect, useMemo, useState } from 'react'
import { lazyWithRetry } from '../utils/lazyWithRetry'
import { CheckCircle2, Circle, FileSpreadsheet, FileText, List, Send } from 'lucide-react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Navigate, NavLink, useParams, useSearchParams } from 'react-router-dom'
import { format } from 'date-fns'
import { apiRequest } from '../lib/apiClient'
import { listCaisses, type Caisse } from '../api/caisses'
import { useAuth } from '../contexts/AuthContext'
import { useOrganisationSettings } from '../contexts/OrganisationSettingsContext'
import { usePermissions } from '../hooks/usePermissions'
import styles from './Rapports.module.css'
import { useToast } from '../hooks/useToast'
import type { ReportSummaryResponse } from '../types/reports'
import type { ReportJournalResponse } from '../types/reports'
import { toNumber } from '../utils/amount'
import { libelleJournalComplet } from '../utils/journalLibelle'
import { alerteAValoir, bilanAValoir, libelleAvecAValoir, tonAValoir, tonAlerteAValoir } from '../utils/journalAValoir'
import { getStatusMeta } from '../utils/statusMapper'
import type { Money } from '../types'
import { getTypeSortieLabel } from '../utils/sortieFondsHelpers'
import {
  createReportListSheet,
  createReportSummarySheet,
  jourExcel,
  telechargerClasseur,
  type ReportSummaryItem,
} from '../utils/reportExcelStyles'
// jsPDF/jspdf-autotable sont lourds : chargement dynamique au moment de l'export.
type PdfGeneratorModule = typeof import('../utils/pdfGenerator')
let _pdfGeneratorModulePromise: Promise<PdfGeneratorModule> | null = null
function loadPdfGeneratorModule(): Promise<PdfGeneratorModule> {
  if (!_pdfGeneratorModulePromise) _pdfGeneratorModulePromise = import('../utils/pdfGenerator')
  return _pdfGeneratorModulePromise
}
type XlsxModule = typeof import('xlsx')
async function loadXlsxModule(): Promise<XlsxModule> {
  const importedModule = await import('xlsx')
  const compatibleModule = importedModule as XlsxModule & { default?: XlsxModule }
  return compatibleModule.utils ? compatibleModule : compatibleModule.default || compatibleModule
}
const generateGlobalReportPDF: PdfGeneratorModule['generateGlobalReportPDF'] = async (...args) => {
  const mod = await loadPdfGeneratorModule()
  return mod.generateGlobalReportPDF(...args)
}
type PdfJournalGeneratorModule = typeof import('../utils/pdfJournalGenerator')
let _pdfJournalGeneratorModulePromise: Promise<PdfJournalGeneratorModule> | null = null
function loadPdfJournalGeneratorModule(): Promise<PdfJournalGeneratorModule> {
  if (!_pdfJournalGeneratorModulePromise) _pdfJournalGeneratorModulePromise = import('../utils/pdfJournalGenerator')
  return _pdfJournalGeneratorModulePromise
}
const generateJournalPDF: PdfJournalGeneratorModule['generateJournalPDF'] = async (...args) => {
  const mod = await loadPdfJournalGeneratorModule()
  return mod.generateJournalPDF(...args)
}
// recharts est lourd : chargé dynamiquement, seulement quand l'onglet "Synthèse
// annuelle" affiche effectivement le graphique.
const AnnualBarChart = lazyWithRetry(() => import('../components/rapports/AnnualBarChart'))
const RapportProjets = lazyWithRetry(() => import('../components/rapports/RapportProjets'))
const EnvoiRapportDialog = lazyWithRetry(() => import('../components/rapports/EnvoiRapportDialog'))
import { useAnnualReport } from '../hooks/useAnnualReport'
import TopExpenses from '../components/TopExpenses'
import AccessDeniedState from '../components/AccessDeniedState'

function buildQuery(params: Record<string, any>) {
  const sp = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v === undefined || v === null || v === '') return
    sp.set(k, String(v))
  })
  const qs = sp.toString()
  return qs ? `?${qs}` : ''
}

const toLocalDate = (value: string | null | undefined) => {
  if (!value) return null
  const raw = String(value)
  const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(raw)
  const parsed = dateOnly ? new Date(`${raw}T00:00:00`) : new Date(raw)
  return Number.isNaN(parsed.getTime()) ? null : parsed
}

const formatReportDate = (value: string | null | undefined, pattern = 'dd/MM/yyyy') => {
  const parsed = toLocalDate(value)
  return parsed ? format(parsed, pattern) : '-'
}

const getSortieModeLabel = (mode?: string | null) => {
  if (mode === 'cash') return 'Cash'
  if (mode === 'mobile_money') return 'Mobile Money'
  if (mode === 'card') return 'Carte (Visa)'
  if (mode === 'virement') return 'Opération bancaire'
  return mode || '-'
}

function formatRapportError(error: any): string {
  const status = typeof error?.status === 'number' ? `HTTP ${error.status}` : null
  const detail = error?.payload?.detail || error?.payload?.message || error?.message || null
  const parts = [status, detail].filter(Boolean).join(' - ')
  return parts
    ? `Impossible de charger les rapports. (${parts})`
    : "Impossible de charger les rapports. Vérifie ton accès ou le serveur API."
}

// Sous-menus du rapport : une page par usage, plutôt qu'un long défilement où
// le journal du caissier côtoyait la synthèse annuelle de la direction. La
// période et les données chargées sont partagées : passer d'un onglet à l'autre
// ne recharge rien et garde les filtres.
const SECTIONS = [
  { key: 'synthese', label: "Vue d'ensemble", description: 'Indicateurs, détail par devise et graphiques de la période.' },
  { key: 'journal', label: 'Journal de trésorerie', description: 'Grand livre avec solde progressif par canal et devise.' },
  { key: 'encaissements', label: 'Encaissements', description: 'Détail des encaissements de la période.' },
  { key: 'sorties', label: 'Sorties de fonds', description: 'Détail des sorties et des retours en trésorerie de la période.' },
  { key: 'requisitions', label: 'Réquisitions', description: 'Réquisitions créées sur la période.' },
  { key: 'annuel', label: 'Synthèse annuelle', description: 'Comparaison mensuelle des flux de trésorerie.' },
  { key: 'projets', label: 'Projets & activités', description: 'Entrées et sorties rattachées à chaque projet ou activité.' },
] as const
type SectionKey = (typeof SECTIONS)[number]['key']
const jourFr = (iso: string) => (iso ? format(new Date(`${iso}T00:00:00`), 'dd/MM/yyyy') : '')
const SECTIONS_DETAIL: SectionKey[] = ['encaissements', 'sorties', 'requisitions']

export default function Rapports() {
  const { section: sectionParam } = useParams<{ section: string }>()
  const [searchParams] = useSearchParams()
  const contextCanal = (searchParams.get('canal') || '').toUpperCase() as '' | 'CAISSE' | 'BANQUE'
  const contextCompteId = searchParams.get('compte_bancaire_id') || ''
  const contextCaisseId = searchParams.get('caisse_id') || ''
  const sectionCourante = SECTIONS.find((s) => s.key === sectionParam)
  const section: SectionKey = sectionCourante?.key ?? 'synthese'
  const estSectionRapport = section !== 'journal' && section !== 'annuel' && section !== 'projets'
  const { notifyError, notifySuccess } = useToast()
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const { settings: orgSettings } = useOrganisationSettings()
  const aiEnabled = Boolean(orgSettings?.is_ai_enabled)
  const { hasPermission, loading: permissionsLoading } = usePermissions()
  const [dateDebut, setDateDebut] = useState(format(new Date(), 'yyyy-MM-dd'))
  const [dateFin, setDateFin] = useState(format(new Date(), 'yyyy-MM-dd'))
  const [reportCanal, setReportCanal] = useState<'ALL' | 'BANQUE' | 'CAISSE'>('ALL')
  // Défaut USD et non « Toutes » : une carte libellée $ qui cumulerait du CDF
  // est pire qu'une vue mono-devise, la table par devise restant là pour
  // signaler ce qui se passe dans l'autre.
  const [reportDevise, setReportDevise] = useState<'USD' | 'CDF' | 'ALL'>('USD')
  // Rapport à transmettre au Bureau : renseigné à l'ouverture de la fenêtre d'envoi.
  const [envoiBureau, setEnvoiBureau] = useState<{
    titre: string
    resume: string[]
    genererPdf: () => Promise<{ blob: Blob; nom: string }>
  } | null>(null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [emptyMessage, setEmptyMessage] = useState<string | null>(null)
  const [sortiesWarning, setSortiesWarning] = useState<string | null>(null)
  const [detailsLoading, setDetailsLoading] = useState(false)
  const [detailsLoaded, setDetailsLoaded] = useState(false)
  const [detailsError, setDetailsError] = useState<string | null>(null)
  const [hasReportingAccess, setHasReportingAccess] = useState(false)
  const [checkingAccess, setCheckingAccess] = useState(true)
  const [journalCanal, setJournalCanal] = useState<'CAISSE' | 'BANQUE'>(contextCanal || 'CAISSE')
  const [journalDevise, setJournalDevise] = useState<'USD' | 'CDF'>('USD')
  const [journalCompteId, setJournalCompteId] = useState<number | ''>(contextCompteId ? Number(contextCompteId) : '')
  // Canal caisse : le journal d'une caisse précise (elle tient USD et CDF).
  const [journalCaisseId, setJournalCaisseId] = useState<number | ''>(contextCaisseId ? Number(contextCaisseId) : '')
  const [journalCaisses, setJournalCaisses] = useState<Caisse[]>([])
  useEffect(() => {
    if (section !== 'journal') return
    let actif = true
    listCaisses()
      .then((items) => {
        if (!actif) return
        setJournalCaisses(items)
        setJournalCaisseId((prev) => prev || (items.find((c) => c.is_default)?.id ?? items[0]?.id ?? ''))
      })
      .catch(() => {})
    return () => {
      actif = false
    }
  }, [section])
  const journalCaisse = journalCaisses.find((c) => c.id === journalCaisseId) || null
  const [journalLoading, setJournalLoading] = useState(false)
  const [journalTableLoading, setJournalTableLoading] = useState(false)
  const [journalData, setJournalData] = useState<ReportJournalResponse | null>(null)
  const [showUnreconciledOnly, setShowUnreconciledOnly] = useState(false)
  const [journalRecherche, setJournalRecherche] = useState('')
  const [reconcileDraft, setReconcileDraft] = useState<
    Record<string, { transaction_type: 'encaissement' | 'sortie'; transaction_id: string; is_reconciled: boolean }>
  >({})
  const [reconcileLoading, setReconcileLoading] = useState(false)
  const [annualYear, setAnnualYear] = useState(new Date().getFullYear())
  const [annualDevise, setAnnualDevise] = useState<'USD' | 'CDF'>('USD')
  const [annualCanal, setAnnualCanal] = useState<'ALL' | 'CAISSE' | 'BANQUE'>('ALL')
  const [annualPrefsReady, setAnnualPrefsReady] = useState(false)
  const { data: annualData, loading: annualLoading, refetch: loadAnnualSynthese } = useAnnualReport({
    year: annualYear,
    devise: annualDevise,
    canal: annualCanal,
    auto: annualPrefsReady,
  })
  const [topExpenses, setTopExpenses] = useState<{ motif: string; total: number | string }[]>([])
  const [topExpensesLoading, setTopExpensesLoading] = useState(false)
  const [topExpensesPeriod, setTopExpensesPeriod] = useState<'current' | 'previous'>('current')
  const [comptesBancaires, setComptesBancaires] = useState<any[]>([])

  const bankAccounts = useMemo(
    () => comptesBancaires.filter((c) => String(c.account_type || 'BANK').toUpperCase() === 'BANK'),
    [comptesBancaires]
  )
  const selectedCompte = useMemo(() => {
    if (!journalCompteId) return null
    return comptesBancaires.find((c) => Number(c.id) === Number(journalCompteId)) || null
  }, [journalCompteId, comptesBancaires])

  const journalDeviseEffective = (
    (journalCanal === 'BANQUE' ? selectedCompte?.devise || journalDevise : journalDevise) || 'USD'
  ) as 'USD' | 'CDF'

  // Recherche sur ce que le comptable connaît d'une opération : le nom de celui
  // qui a payé ou reçu, le libellé, la référence ou le numéro de note.
  const visibleJournalLines = useMemo(() => {
    if (!journalData?.lignes) return []
    const terme = journalRecherche.trim().toLocaleLowerCase('fr')
    return journalData.lignes.filter((line) => {
      if (showUnreconciledOnly && line.is_reconciled !== false) return false
      if (!terme) return true
      return [line.libelle, line.tiers, line.reference]
        .filter(Boolean)
        .join(' ')
        .toLocaleLowerCase('fr')
        .includes(terme)
    })
  }, [journalData, showUnreconciledOnly, journalRecherche])
  const showCompteColumn = useMemo(
    () => visibleJournalLines.some((line) => Boolean(line.compte_label)),
    [visibleJournalLines]
  )

  const pendingReconcileItems = useMemo(() => Object.values(reconcileDraft), [reconcileDraft])

  const monthLabels = ['Jan', 'Fév', 'Mar', 'Avr', 'Mai', 'Juin', 'Juil', 'Août', 'Sep', 'Oct', 'Nov', 'Déc']

  const annualChartData = useMemo(() => {
    if (!annualData?.months) return []
    return annualData.months.map((m) => ({
      mois: monthLabels[m.mois - 1] || String(m.mois),
      entrees: toNumber(m.total_entrees),
      sorties: toNumber(m.total_sorties),
      solde: toNumber(m.solde),
    }))
  }, [annualData])

  const annualTotals = useMemo(() => {
    if (!annualData) return null
    const totalEntrees = toNumber(annualData.total_entrees)
    const totalSorties = toNumber(annualData.total_sorties)
    const soldeNet = toNumber(annualData.solde_net)
    const coverageRate = annualData.coverage_rate !== undefined && annualData.coverage_rate !== null
      ? Number(annualData.coverage_rate)
      : null
    const criticalMonthLabel =
      annualData.critical_month && annualData.critical_month >= 1
        ? monthLabels[annualData.critical_month - 1]
        : null
    const encCaisse = toNumber(annualData.encaissements_par_canal?.caisse ?? 0)
    const encBanque = toNumber(annualData.encaissements_par_canal?.banque ?? 0)
    const sortCaisse = toNumber(annualData.sorties_par_canal?.caisse ?? 0)
    const sortBanque = toNumber(annualData.sorties_par_canal?.banque ?? 0)
    const encTotalCanal = encCaisse + encBanque
    const sortTotalCanal = sortCaisse + sortBanque
    return {
      totalEntrees,
      totalSorties,
      soldeNet,
      coverageRate,
      criticalMonthLabel,
      encShareCaisse: encTotalCanal > 0 ? Math.round((encCaisse / encTotalCanal) * 100) : 0,
      encShareBanque: encTotalCanal > 0 ? Math.round((encBanque / encTotalCanal) * 100) : 0,
      sortShareCaisse: sortTotalCanal > 0 ? Math.round((sortCaisse / sortTotalCanal) * 100) : 0,
      sortShareBanque: sortTotalCanal > 0 ? Math.round((sortBanque / sortTotalCanal) * 100) : 0,
    }
  }, [annualData])

  const loadTopExpenses = async () => {
    setTopExpensesLoading(true)
    try {
      const baseDate = new Date(dateDebut || new Date())
      const monthStart = new Date(baseDate.getFullYear(), baseDate.getMonth(), 1)
      const periodStart =
        topExpensesPeriod === 'previous'
          ? new Date(monthStart.getFullYear(), monthStart.getMonth() - 1, 1)
          : monthStart
      const periodEnd = new Date(periodStart.getFullYear(), periodStart.getMonth() + 1, 0)
      const params: Record<string, any> = {
        date_debut: periodStart.toISOString().slice(0, 10),
        date_fin: periodEnd.toISOString().slice(0, 10),
        limit: 5,
        devise: annualDevise,
      }
      if (annualCanal !== 'ALL') {
        params.canal = annualCanal
      }
      const data = await apiRequest<any[]>('GET', '/reports/top-depenses', { params })
      setTopExpenses(Array.isArray(data) ? data : [])
    } catch (error) {
      setTopExpenses([])
    } finally {
      setTopExpensesLoading(false)
    }
  }

  // Le journal tel que le PDF le présente : partagé par le téléchargement et
  // par l'envoi au Bureau, pour que les deux disent la même chose.
  const construireJournalPdf = async (telecharger: boolean) => {
    const params: Record<string, any> = {
      canal: journalCanal,
      devise: journalDeviseEffective,
      date_debut: dateDebut,
      date_fin: dateFin,
    }
    if (journalCanal === 'BANQUE' && journalCompteId) {
      params.compte_bancaire_id = journalCompteId
    }
    if (journalCanal === 'CAISSE' && journalCaisseId) {
      params.caisse_id = journalCaisseId
    }
    const data = await apiRequest<ReportJournalResponse>('GET', '/reports/journal-tresorerie', { params })
    const nomCompte =
      journalCanal === 'CAISSE' && journalCaisse
        ? `${journalCaisse.nom} (${journalDeviseEffective})`
        : journalCanal === 'CAISSE'
          ? `Caisse ${journalDeviseEffective}`
        : selectedCompte
          ? `${selectedCompte.banque?.nom || 'Banque'} - ${selectedCompte.intitule}`
          : 'Compte bancaire'
    const userName = user ? `${user.prenom} ${user.nom}`.trim() : ''
    const pdf = await generateJournalPDF(data.lignes || [], {
      nom_compte: nomCompte,
      date_debut: dateDebut,
      date_fin: dateFin,
      devise: journalDeviseEffective,
      solde_initial: data.solde_initial,
      total_entrees: data.total_entrees,
      total_sorties: data.total_sorties,
      solde_final: data.solde_final,
      user_name: userName,
    }, { telecharger })
    return { data, nomCompte, pdf }
  }

  const handleJournalPDF = async () => {
    // La caisse est unique par tenant (table caisse_centrale) : elle n'a pas de
    // ligne dans comptes_bancaires, donc aucun compte à choisir. Le backend
    // accepte d'ailleurs compte_bancaire_id absent pour le canal CAISSE.
    if (journalCanal === 'BANQUE' && !journalCompteId) {
      notifyError('Journal', 'Veuillez sélectionner un compte bancaire.')
      return
    }
    setJournalLoading(true)
    try {
      await construireJournalPdf(true)
      notifySuccess('Journal', 'PDF généré avec succès.')
    } catch (error: any) {
      notifyError('Journal', error?.payload?.detail || error?.message || 'Impossible de générer le journal.')
    } finally {
      setJournalLoading(false)
    }
  }

  // Envoi au Bureau du journal : les chiffres sont lus avant d'ouvrir la
  // fenêtre, le PDF n'est rendu qu'au moment d'envoyer.
  const ouvrirEnvoiJournal = async () => {
    if (journalCanal === 'BANQUE' && !journalCompteId) {
      notifyError('Journal', 'Veuillez sélectionner un compte bancaire.')
      return
    }
    setJournalLoading(true)
    try {
      const { data, nomCompte } = await construireJournalPdf(false)
      const d = journalDeviseEffective
      const montant = (v: Money | null | undefined) => `${formatMoneyDevise(v ?? 0, d)}`
      setEnvoiBureau({
        titre: `Journal de trésorerie - ${nomCompte}`,
        resume: [
          `Solde au ${jourFr(dateDebut)} : ${montant(data.solde_initial)}`,
          `Entrées : ${montant(data.total_entrees)}`,
          `Sorties : ${montant(data.total_sorties)}`,
          `Solde au ${jourFr(dateFin)} : ${montant(data.solde_final)}`,
        ],
        genererPdf: async () => {
          const { pdf } = await construireJournalPdf(false)
          return { blob: pdf.blob as Blob, nom: pdf.nom }
        },
      })
    } catch (error: any) {
      notifyError('Journal', error?.payload?.detail || error?.message || 'Impossible de préparer le journal.')
    } finally {
      setJournalLoading(false)
    }
  }

  const handleJournalTable = async () => {
    // La caisse est unique par tenant (table caisse_centrale) : elle n'a pas de
    // ligne dans comptes_bancaires, donc aucun compte à choisir. Le backend
    // accepte d'ailleurs compte_bancaire_id absent pour le canal CAISSE.
    if (journalCanal === 'BANQUE' && !journalCompteId) {
      notifyError('Journal', 'Veuillez sélectionner un compte bancaire.')
      return
    }
    setJournalTableLoading(true)
    try {
      const params: Record<string, any> = {
        canal: journalCanal,
        devise: journalDeviseEffective,
        date_debut: dateDebut,
        date_fin: dateFin,
      }
      if (journalCanal === 'BANQUE' && journalCompteId) {
        params.compte_bancaire_id = journalCompteId
      }
      if (journalCanal === 'CAISSE' && journalCaisseId) {
        params.caisse_id = journalCaisseId
      }
      const data = await apiRequest<ReportJournalResponse>('GET', '/reports/journal-tresorerie', { params })
      setJournalData(data)
      notifySuccess('Journal', 'Journal chargé.')
    } catch (error: any) {
      notifyError('Journal', error?.payload?.detail || error?.message || 'Impossible de charger le journal.')
    } finally {
      setJournalTableLoading(false)
    }
  }

  const getReconcileType = (line: ReportJournalResponse['lignes'][number]) => {
    if (line.transaction_type === 'ENCAISSEMENT') return 'encaissement'
    if (line.transaction_type === 'SORTIE') return 'sortie'
    return null
  }

  const getReconcileKey = (line: ReportJournalResponse['lignes'][number]) => {
    if (!line.transaction_id || !line.transaction_type) return null
    return `${line.transaction_type}:${line.transaction_id}`
  }

  const getLineReconcileValue = (line: ReportJournalResponse['lignes'][number]) => {
    const key = getReconcileKey(line)
    if (key && reconcileDraft[key]) return reconcileDraft[key].is_reconciled
    return Boolean(line.is_reconciled)
  }

  const toggleReconcileDraft = (line: ReportJournalResponse['lignes'][number]) => {
    const reconcileType = getReconcileType(line)
    const key = getReconcileKey(line)
    if (!reconcileType || !key || !line.transaction_id) return
    const transactionId = line.transaction_id

    setReconcileDraft((prev) => {
      const baseValue = Boolean(line.is_reconciled)
      const currentValue = prev[key]?.is_reconciled ?? baseValue
      const nextValue = !currentValue
      if (nextValue === baseValue) {
        const { [key]: _, ...rest } = prev
        return rest
      }
      return {
        ...prev,
        [key]: {
          transaction_type: reconcileType,
          transaction_id: transactionId,
          is_reconciled: nextValue,
        },
      }
    })
  }

  const handleReconcileBatch = async () => {
    if (!pendingReconcileItems.length) return
    setReconcileLoading(true)
    try {
      const res = await apiRequest<{ items: any[] }>('POST', '/reconciliation/batch', {
        body: { items: pendingReconcileItems },
      })
      const updatedItems = Array.isArray(res?.items) ? res.items : []
      if (updatedItems.length && journalData) {
        const updates = new Map(
          updatedItems.map((item) => [`${String(item.transaction_type).toUpperCase()}:${item.transaction_id}`, item])
        )
        setJournalData({
          ...journalData,
          lignes: journalData.lignes.map((line) => {
            const key = getReconcileKey(line)
            if (!key || !updates.has(key)) return line
            const next = updates.get(key)
            return {
              ...line,
              is_reconciled: Boolean(next.is_reconciled),
              reconciled_at: next.reconciled_at || null,
              bank_statement_ref: next.bank_statement_ref || null,
            }
          }),
        })
      }
      setReconcileDraft({})
      notifySuccess('Pointage', `Rapprochement effectué (${updatedItems.length}).`)
    } catch (error: any) {
      notifyError('Pointage', error?.payload?.detail || error?.message || 'Impossible de rapprocher les transactions.')
    } finally {
      setReconcileLoading(false)
    }
  }

  const handleAnnualLoad = async () => {
    try {
      await loadAnnualSynthese()
      notifySuccess('Synthèse annuelle', 'Données chargées.')
    } catch (error: any) {
      notifyError('Synthèse annuelle', error?.payload?.detail || error?.message || 'Impossible de charger la synthèse.')
    }
  }

  const exportJournalToExcel = async () => {
    if (!journalData) return
    const XLSX = await loadXlsxModule()
    const nomCompte =
      journalCanal === 'CAISSE' && selectedCompte
        ? `${selectedCompte.intitule || 'Caisse'} (${journalDeviseEffective})`
        : journalCanal === 'CAISSE'
          ? `Caisse ${journalDeviseEffective}`
        : selectedCompte
          ? `${selectedCompte.banque?.nom || 'Banque'} - ${selectedCompte.intitule}`
          : 'Compte bancaire'
    const totalEntreesJournal = journalData.lignes.reduce((total, line) => total + toNumber(line.entree), 0)
    const totalSortiesJournal = journalData.lignes.reduce((total, line) => total + toNumber(line.sortie), 0)
    const soldeInitialJournal = toNumber(journalData.solde_initial)
    const soldeFinalJournal = toNumber(journalData.solde_final)
    const journalGeneratedAt = format(new Date(), "dd/MM/yyyy 'à' HH:mm")
    const bilanJournal = bilanAValoir(journalData.lignes)
    const rows = journalData.lignes.map((line) => [
      jourExcel(line.date),
      libelleAvecAValoir(line, libelleJournalComplet(line)),
      toNumber(line.entree),
      toNumber(line.sortie),
      toNumber(line.solde),
    ])
    const sheet = createReportListSheet(XLSX, {
      title: `JOURNAL DE TRÉSORERIE — ${nomCompte}`,
      organisation: user?.organisation_name || user?.organisation_slug || 'ONEC',
      subtitle: `${periodeLabel} | Canal : ${journalCanal} | Devise : ${journalDeviseEffective} | Généré le ${journalGeneratedAt}`,
      headers: ['Date', 'Libellé', 'Entrée', 'Sortie', 'Solde'],
      rows,
      widths: [16, 58, 18, 18, 18],
      moneyColumns: [2, 3, 4],
      summaryCards: [
        { label: 'Solde initial', value: soldeInitialJournal, format: 'money' },
        { label: 'Total entrées', value: totalEntreesJournal, tone: 'positive', format: 'money' },
        { label: 'Total sorties', value: totalSortiesJournal, tone: 'warning', format: 'money' },
        {
          label: 'Solde final',
          value: soldeFinalJournal,
          tone: soldeFinalJournal < 0 ? 'negative' : 'positive',
          format: 'money',
        },
        // Cinq cartouches au plus : s'il y a des avances à valoir, ce qui en
        // reste dehors importe plus aux autorités que le nombre de lignes, que
        // la colonne N° donne déjà.
        bilanJournal.nombre
          ? { label: `À valoir (${bilanJournal.nombre})`, value: bilanJournal.reste, tone: 'bordeaux', format: 'money' }
          : { label: 'Mouvements', value: rows.length, format: 'integer' },
      ],
      notice: { text: alerteAValoir(bilanJournal, journalDeviseEffective), tone: tonAlerteAValoir(bilanJournal) },
      rowTone: (_row, rowIndex) => tonAValoir(journalData.lignes[rowIndex]),
      // Note sur le libellé : qui doit justifier, pour quand, combien reste dehors
      // (pour un retour : sur quelle avance, et ce qu'il laisse dehors).
      cellComment: (rowIndex, columnIndex) =>
        columnIndex === 1 ? journalData.lignes[rowIndex]?.a_valoir_alerte : undefined,
      footerRow: ['TOTAL MOUVEMENTS', '', totalEntreesJournal, totalSortiesJournal, soldeFinalJournal],
      wrapColumns: [1],
      dateColumns: [0],
    })
    const wb = XLSX.utils.book_new()
    wb.Props = {
      Title: `Journal de trésorerie — ${nomCompte}`,
      Subject: periodeLabel,
      Author: user?.organisation_name || 'ONEC',
      Company: user?.organisation_name || 'ONEC',
    }
    XLSX.utils.book_append_sheet(wb, sheet, 'Journal')
    telechargerClasseur(XLSX, wb, `Journal_${nomCompte}_${dateFin}.xlsx`)
  }

  const fetchWithLog = async (label: string, url: string) => {
    console.log(`[Rapports] ${label} -> ${url}`)
    const res = await apiRequest('GET', url)
    console.log(`[Rapports] ${label} <- OK`, Array.isArray(res) ? `items=${res.length}` : res)
    return res
  }

  const checkReportingAccess = () => {
    setHasReportingAccess(hasPermission('rapports'))
    setCheckingAccess(false)
  }

  useEffect(() => {
    checkReportingAccess()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user, hasPermission])

  useEffect(() => {
    try {
      const raw = localStorage.getItem('annualSynthesePrefs')
      if (!raw) return
      const prefs = JSON.parse(raw)
      if (typeof prefs.year === 'number') setAnnualYear(prefs.year)
      if (prefs.devise === 'USD' || prefs.devise === 'CDF') setAnnualDevise(prefs.devise)
      if (prefs.canal === 'ALL' || prefs.canal === 'CAISSE' || prefs.canal === 'BANQUE') setAnnualCanal(prefs.canal)
    } catch {
      // ignore
    }
    setAnnualPrefsReady(true)
  }, [])

  useEffect(() => {
    try {
      localStorage.setItem(
        'annualSynthesePrefs',
        JSON.stringify({ year: annualYear, devise: annualDevise, canal: annualCanal })
      )
    } catch {
      // ignore
    }
  }, [annualYear, annualDevise, annualCanal])

  useEffect(() => {
    if (!annualPrefsReady) return
    loadTopExpenses().catch(() => undefined)
  }, [annualPrefsReady, dateDebut, dateFin, annualDevise, annualCanal, topExpensesPeriod])

  useEffect(() => {
    const loadComptes = async () => {
      try {
        const res = await apiRequest('GET', '/comptes-bancaires', { params: { active: true } })
        const items = Array.isArray(res) ? res : []
        setComptesBancaires(items)
      } catch (error) {
        setComptesBancaires([])
      }
    }
    loadComptes()
  }, [])

  useEffect(() => {
    setJournalData(null)
    setShowUnreconciledOnly(false)
    setReconcileDraft({})
  }, [journalCanal, journalDevise, journalCompteId, journalCaisseId, dateDebut, dateFin])

  useEffect(() => {
    setReconcileDraft({})
  }, [journalData?.compte_bancaire_id, journalData?.period?.start, journalData?.period?.end])

  // Canal caisse : la caisse se choisit à part (`journalCaisseId`), aucun
  // compte n'est envoyé — les anciens comptes CASH ne tiennent pas l'argent.
  useEffect(() => {
    if (journalCanal === 'CAISSE' && journalCompteId) setJournalCompteId('')
  }, [journalCanal, journalCompteId])

  useEffect(() => {
    if (journalCanal !== 'BANQUE') return
    if (!bankAccounts.length) {
      setJournalCompteId('')
      return
    }
    if (!journalCompteId || !bankAccounts.find((c) => Number(c.id) === Number(journalCompteId))) {
      setJournalCompteId(Number(bankAccounts[0].id))
    }
  }, [journalCanal, bankAccounts, journalCompteId])

  const rapportQueryKey = ['rapports-summary', dateDebut, dateFin, reportCanal, reportDevise] as const

  const rapportQuery = useQuery({
    queryKey: rapportQueryKey,
    enabled: false,
    queryFn: async () => {
      const summaryUrl = '/reports/summary' + buildQuery({
        date_debut: dateDebut,
        date_fin: dateFin,
        canal: reportCanal === 'ALL' ? undefined : reportCanal,
        devise: reportDevise === 'ALL' ? undefined : reportDevise,
      })
      let lastEndpoints = [summaryUrl]

      let nextRapport: any | null = null

      const normalizeReportSummary = (raw: any): ReportSummaryResponse | null => {
        if (raw?.stats && raw?.stats?.totals && raw?.stats?.breakdowns) {
          return raw as ReportSummaryResponse
        }

        if (raw?.totals && raw?.breakdowns) {
          // TODO(remove-legacy-report-shape): supprimer ce fallback après migration complète.
          return {
            stats: {
              totals: raw.totals,
              breakdowns: raw.breakdowns,
              availability: raw.availability ?? { encaissements: true, sorties: true, requisitions: true },
            },
            daily_stats: raw.breakdowns?.par_jour || [],
            period: raw.period ?? null,
          }
        }

        return null
      }

      try {
      try {
        const summaryRaw = await fetchWithLog('reports-summary', summaryUrl)
        const summary = normalizeReportSummary(summaryRaw)
        if (!summary) {
          throw new Error('Réponse reports/summary invalide')
        }

        const totals = summary.stats?.totals || {}
        const breakdowns = summary.stats?.breakdowns || {}
        const availability = summary.stats?.availability || {}

        if (availability.sorties === false) {
          setSortiesWarning('Sorties indisponibles.')
        }

        const parStatutPaiement = Array.isArray(breakdowns.par_statut_paiement)
          ? breakdowns.par_statut_paiement
          : []
        const parModeEnc = breakdowns.par_mode_paiement?.encaissements || []
        const parModeSorties = breakdowns.par_mode_paiement?.sorties || []
        const parPosteBudgetaire = Array.isArray(breakdowns.par_poste_budgetaire)
          ? breakdowns.par_poste_budgetaire
          : []
        const parStatutRequisition = Array.isArray(breakdowns.par_statut_requisition)
          ? breakdowns.par_statut_requisition
          : []

        const totalEncaissements = toNumber(totals.encaissements_total ?? 0)
        const totalSorties = toNumber(totals.sorties_total ?? 0)
        const transfertsInternes = toNumber(totals.transferts_internes ?? 0)
        const depensesReelles = toNumber(totals.depenses_reelles ?? (totalSorties - transfertsInternes))
        const entreesInternes = toNumber(totals.entrees_internes ?? 0)
        const retoursCaisse = toNumber(totals.retours_total ?? 0)
        const sortiesNettes = toNumber(totals.sorties_nettes ?? (totalSorties - retoursCaisse))
        // Entrés en trésorerie sans être des recettes (fonds de tiers, hors
        // budget à régulariser) : dans le solde, hors « Total encaissements ».
        const encaissementsHorsBudget = toNumber(totals.encaissements_hors_budget ?? 0)
        const fluxPeriode = toNumber(
          totals.flux_periode
            ?? totalEncaissements + encaissementsHorsBudget + entreesInternes + retoursCaisse - totalSorties
        )
        const dailyStats = (Array.isArray(summary.daily_stats) ? summary.daily_stats : [])
          .map((row: any) => {
            const encaissements = toNumber(row.encaissements ?? 0)
            const sorties = toNumber(row.sorties ?? 0)
            const retours = toNumber(row.retours ?? 0)
            const entrees = toNumber(row.entrees_internes ?? 0)
            return {
              date: String(row.date || ''),
              encaissements,
              sorties,
              retours,
              sortiesNettes: toNumber(row.sorties_nettes ?? sorties - retours),
              transfertsInternes: toNumber(row.transferts_internes ?? 0),
              entreesInternes: entrees,
              // `solde` est le contrat historique. Le repli garde les anciens
              // serveurs compatibles, sans adopter le renommage de main.
              flux: toNumber(row.solde ?? encaissements + entrees + retours - sorties),
            }
          })
          // Le serveur sert un point par jour de la période : on ne garde que
          // les jours mouvementés, sinon un rapport annuel noie ses flux sous
          // des centaines de lignes à zéro.
          .filter(
            (row: any) =>
              row.date &&
              (row.encaissements !== 0 || row.sorties !== 0 || row.retours !== 0 || row.entreesInternes !== 0)
          )
          .sort((a: any, b: any) => a.date.localeCompare(b.date))
        // Ventilation sans conversion : seule vue exacte dès qu'USD et CDF
        // coexistent, les champs plats les additionnant tels quels.
        const parDevise = (Array.isArray(totals.par_devise) ? totals.par_devise : []).map(
          (ligne: any) => ({
            devise: String(ligne.devise || '').toUpperCase() || 'USD',
            encaissements: toNumber(ligne.encaissements_total ?? 0),
            sorties: toNumber(ligne.sorties_total ?? 0),
            depensesReelles: toNumber(ligne.depenses_reelles ?? 0),
            transfertsInternes: toNumber(ligne.transferts_internes ?? 0),
            entreesInternes: toNumber(ligne.entrees_internes ?? 0),
            encaissementsHorsBudget: toNumber(ligne.encaissements_hors_budget ?? 0),
            retoursCaisse: toNumber(ligne.retours_total ?? 0),
            sortiesNettes: toNumber(
              ligne.sorties_nettes
                ?? toNumber(ligne.sorties_total ?? 0) - toNumber(ligne.retours_total ?? 0)
            ),
            fluxPeriode: toNumber(
              ligne.flux_periode
                ?? toNumber(ligne.encaissements_total ?? 0)
                  + toNumber(ligne.encaissements_hors_budget ?? 0)
                  + toNumber(ligne.entrees_internes ?? 0)
                  + toNumber(ligne.retours_total ?? 0)
                  - toNumber(ligne.sorties_total ?? 0)
            ),
            soldeInitial: toNumber(ligne.solde_initial ?? 0),
            solde: toNumber(ligne.solde ?? 0),
          })
        )
        const soldeInitial = toNumber(totals.solde_initial ?? 0)
        const solde = toNumber(totals.solde ?? soldeInitial + fluxPeriode)
        const soldeFinal = toNumber(totals.solde_final ?? solde)

        const nombreEncaissements = parStatutPaiement.reduce(
          (sum: number, row: any) => sum + (Number(row.count) || 0),
          0
        )
        const nombreSorties = parModeSorties.reduce(
          (sum: number, row: any) => sum + (Number(row.count) || 0),
          0
        )
        const nombreRequisitions = Number(breakdowns.requisitions?.total ?? 0)

        const encaissementsParType = parPosteBudgetaire.reduce((acc: Record<string, number>, row: any) => {
          const key = row.key || 'Non renseigné'
          const val = toNumber(row.total ?? 0)
          acc[key] = (acc[key] || 0) + (Number.isFinite(val) ? val : 0)
          return acc
        }, {})

        const encaissementsParStatut = parStatutPaiement.reduce((acc: Record<string, number>, row: any) => {
          const statut = row.key || row.statut || 'complet'
          acc[statut] = (acc[statut] || 0) + (Number(row.count) || 0)
          return acc
        }, {})

        const encaissementsParMode = parModeEnc.reduce((acc: Record<string, number>, row: any) => {
          const mode = row.key || row.mode || 'cash'
          const val = toNumber(row.total ?? 0)
          acc[mode] = (acc[mode] || 0) + (Number.isFinite(val) ? val : 0)
          return acc
        }, {})

        const sortiesParMode = parModeSorties.reduce((acc: Record<string, number>, row: any) => {
          const mode = row.key || row.mode || 'cash'
          const val = toNumber(row.total ?? 0)
          acc[mode] = (acc[mode] || 0) + (Number.isFinite(val) ? val : 0)
          return acc
        }, {})

        const requisitionsParStatut = parStatutRequisition.reduce((acc: Record<string, number>, row: any) => {
          const statut = normalizeStatut(row.key || row.statut || 'EN_ATTENTE_COMMISSION')
          acc[statut] = (acc[statut] || 0) + (Number(row.count) || 0)
          return acc
        }, {})

        nextRapport = {
          totalEncaissements,
          totalSorties,
          depensesReelles,
          transfertsInternes,
          entreesInternes,
          encaissementsHorsBudget,
          retoursCaisse,
          sortiesNettes,
          fluxPeriode,
          dailyStats,
          parDevise,
          soldeInitial,
          solde,
          soldeFinal,
          nombreEncaissements,
          nombreSorties,
          nombreRequisitions,
          encaissements: [],
          sorties: [],
          requisitions: [],
          encaissementsParType,
          encaissementsParStatut,
          encaissementsParMode,
          sortiesParMode,
          requisitionsParStatut,
        }
      } catch (summaryError) {
        console.warn('[Rapports] Summary failed, fallback to legacy endpoints', summaryError)
        const encUrl =
          '/encaissements' + buildQuery({
            date_debut: dateDebut,
            date_fin: dateFin,
            canal: reportCanal === 'ALL' ? undefined : reportCanal,
            limit: 1000,
          })
        const sortUrl =
          '/sorties-fonds' + buildQuery({
            date_debut: dateDebut,
            date_fin: dateFin,
            canal: reportCanal === 'ALL' ? undefined : reportCanal,
            limit: 1000,
          })
        const reqUrl =
          '/requisitions' + buildQuery({ date_debut: dateDebut, date_fin: dateFin, limit: 1000 })

        lastEndpoints = [summaryUrl, encUrl, sortUrl, reqUrl]

        const [encaissements, sorties, requisitions] = await Promise.all([
          fetchWithLog('encaissements', encUrl),
          fetchWithLog('sorties-fonds', sortUrl).catch((err) => {
            console.error('[Rapports] Sorties indisponibles (fallback)', err)
            setSortiesWarning('Sorties indisponibles.')
            return []
          }),
          fetchWithLog('requisitions', reqUrl),
        ])

        // Repli sur les endpoints de liste : ils n'ont pas de filtre devise,
        // on l'applique ici pour ne pas retomber dans le cumul USD+CDF.
        const enc = filtrerParDevise(
          Array.isArray(encaissements) ? encaissements : [],
          'devise_perception'
        )
        const sor = filtrerParDevise(Array.isArray(sorties) ? sorties : [], 'devise')
        const req = Array.isArray(requisitions) ? requisitions : []

        const totalEncaissements =
          enc.reduce((sum: number, e: any) => {
            const val = montantEncaissement(e)
            return sum + (Number.isFinite(val) ? val : 0)
          }, 0) || 0

        const totalSorties =
          sor.reduce((sum: number, s: any) => {
            const val = toNumber(s.montant_paye ?? 0)
            return sum + (Number.isFinite(val) ? val : 0)
          }, 0) || 0

        const encaissementsParType = enc.reduce((acc: Record<string, number>, e: any) => {
          const key = e.budget_poste_code
            ? `${e.budget_poste_code}${e.budget_poste_libelle ? ` - ${e.budget_poste_libelle}` : ''}`
            : 'Non classé'
          const val = montantEncaissement(e)
          acc[key] = (acc[key] || 0) + (Number.isFinite(val) ? val : 0)
          return acc
        }, {})

        const encaissementsParStatut = enc.reduce((acc: Record<string, number>, e: any) => {
          const statut = e.statut_paiement || 'complet'
          acc[statut] = (acc[statut] || 0) + 1
          return acc
        }, {})

        const encaissementsParMode = enc.reduce((acc: Record<string, number>, e: any) => {
          const mode = e.mode_paiement || 'cash'
          const val = montantEncaissement(e)
          acc[mode] = (acc[mode] || 0) + (Number.isFinite(val) ? val : 0)
          return acc
        }, {})

        const sortiesParMode = sor.reduce((acc: Record<string, number>, s: any) => {
          const mode = s.mode_paiement || 'cash'
          const val = toNumber(s.montant_paye ?? 0)
          acc[mode] = (acc[mode] || 0) + (Number.isFinite(val) ? val : 0)
          return acc
        }, {})

        const requisitionsParStatut = req.reduce((acc: Record<string, number>, r: any) => {
          const statut = normalizeStatut(r.statut || r.status || 'EN_ATTENTE_COMMISSION')
          acc[statut] = (acc[statut] || 0) + 1
          return acc
        }, {})

        nextRapport = {
          totalEncaissements,
          totalSorties,
          depensesReelles: totalSorties,
          transfertsInternes: 0,
          entreesInternes: 0,
          encaissementsHorsBudget: 0,
          retoursCaisse: 0,
          sortiesNettes: totalSorties,
          fluxPeriode: totalEncaissements - totalSorties,
          dailyStats: [],
          parDevise: [],
          soldeInitial: 0,
          solde: totalEncaissements - totalSorties,
          soldeFinal: totalEncaissements - totalSorties,
          nombreEncaissements: enc.length,
          nombreSorties: sor.length,
          nombreRequisitions: req.length,
          encaissements: enc,
          sorties: sor,
          requisitions: req,
          encaissementsParType,
          encaissementsParStatut,
          encaissementsParMode,
          sortiesParMode,
          requisitionsParStatut,
        }
      }

      const hasData =
        !!nextRapport &&
        (nextRapport.nombreEncaissements > 0 ||
          nextRapport.nombreSorties > 0 ||
          nextRapport.nombreRequisitions > 0 ||
          toNumber(nextRapport.retoursCaisse ?? 0) !== 0 ||
          toNumber(nextRapport.fluxPeriode ?? 0) !== 0)

      return { rapport: nextRapport, emptyMessage: hasData ? null : 'Aucune donnée trouvée pour la période sélectionnée.' }
    } catch (error: any) {
      console.error('Error loading rapport:', error)
      if (lastEndpoints.length) {
        console.log('[Rapports] Last endpoints', lastEndpoints)
      }
      throw error
    }
    },
  })

  const rapport = rapportQuery.data?.rapport ?? null
  const loading = rapportQuery.isFetching
  const dailyStats = rapport?.dailyStats ?? []
  // Colonnes du détail par devise qui n'apparaissent que si elles portent un
  // montant : le tableau garde sa forme habituelle tant qu'il n'y a ni retour
  // ni encaissement hors budget.
  const parDeviseRetours = (rapport?.parDevise ?? []).some((l: any) => toNumber(l.retoursCaisse) !== 0)
  const parDeviseHorsBudget = (rapport?.parDevise ?? []).some(
    (l: any) => toNumber(l.encaissementsHorsBudget) !== 0
  )
  const dailyMaxAbs = useMemo(
    () => dailyStats.reduce(
      (max: number, day: any) => Math.max(max, Math.abs(toNumber(day?.flux ?? 0))),
      1
    ),
    [dailyStats]
  )

  const loadRapport = () => {
    setErrorMessage(null)
    setEmptyMessage(null)
    setSortiesWarning(null)
    setDetailsLoaded(false)
    setDetailsError(null)
    rapportQuery.refetch()
  }

  useEffect(() => {
    if (rapportQuery.data) {
      setEmptyMessage(rapportQuery.data.emptyMessage)
    }
  }, [rapportQuery.data])

  useEffect(() => {
    if (rapportQuery.error) {
      setErrorMessage(formatRapportError(rapportQuery.error))
    }
  }, [rapportQuery.error])

  // Les endpoints de liste (/encaissements, /sorties-fonds) n'ont pas de filtre
  // devise : on le pose ici, sur les lignes reçues, pour que le détail affiché
  // corresponde aux totaux du résumé (eux filtrés côté SQL).
  const filtrerParDevise = <T,>(rows: T[], champ: 'devise' | 'devise_perception'): T[] => {
    if (reportDevise === 'ALL') return rows
    return rows.filter(
      (row: any) => String(row?.[champ] || 'USD').toUpperCase() === reportDevise
    )
  }

  // Montant d'un encaissement dans la devise regardée : `montant_paye` est le
  // pivot USD, `montant_percu` le montant réellement encaissé. En vue CDF, le
  // premier afficherait des dollars sous un total en francs.
  // « Acompte (1/2) », « Solde (2/2) »… : ce que le versement représentait
  // pour sa note le jour où il est entré.
  const libelleVersement = (e: any) =>
    e?.nature_versement
      ? `${e.nature_versement} (${e.rang ?? 1}/${e.nombre_versements ?? 1})`
      : ''

  const montantEncaissement = (e: any) =>
    reportDevise === 'CDF'
      ? toNumber(e?.montant_percu ?? 0)
      : toNumber(e?.montant_paye ?? e?.montant_total ?? e?.montant ?? 0)

  // Transferts internes du périmètre : leur ligne `sorties_fonds` porte le canal
  // OPPOSÉ à celui qui les reçoit (un versement reçu en banque est une sortie de
  // caisse), donc un filtre `canal` les manquerait. On filtre sur le type.
  // Vue consolidée : les deux types, car les deux jambes concernent le périmètre.
  // Elles réapparaissent dans le détail des sorties, mais avec un autre rôle —
  // sortantes là-bas, entrantes ici — d'où la colonne « Sens ».
  const SENS_TRANSFERT: Record<string, string> = {
    versement_banque: 'Caisse → Banque',
    approvisionnement_caisse: 'Banque → Caisse',
  }

  const estTransfertInterne = (s: any) =>
    Boolean(SENS_TRANSFERT[String(s?.type_sortie || '').toLowerCase()])

  const fetchTransfertsRecus = async (): Promise<any[]> => {
    const types =
      reportCanal === 'BANQUE'
        ? ['versement_banque']
        : reportCanal === 'CAISSE'
        ? ['approvisionnement_caisse']
        : ['versement_banque', 'approvisionnement_caisse']
    try {
      const lots = await Promise.all(
        types.map(async (type_sortie) => {
          const url =
            '/sorties-fonds' +
            buildQuery({ date_debut: dateDebut, date_fin: dateFin, type_sortie, limit: 5000 })
          const res = await apiRequest('GET', url)
          return Array.isArray(res) ? res : []
        })
      )
      return filtrerParDevise(lots.flat(), 'devise').map((t: any) => ({
        ...t,
        _sens: SENS_TRANSFERT[t.type_sortie] || '',
      }))
    } catch (err) {
      console.error('[Rapports] Transferts internes indisponibles', err)
      return []
    }
  }

  // Détail des encaissements : une ligne par VERSEMENT, à la date où l'argent
  // est entré — le périmètre exact du total du résumé. La liste des notes
  // (/encaissements) filtrait sur la date de la note avec son cumul payé : le
  // complément versé des jours après l'acompte n'apparaissait pas à son jour,
  // et le jour de l'acompte montrait de l'argent pas encore reçu. Le filtre
  // devise est posé côté serveur, comme pour le résumé.
  const versementsUrl = () =>
    '/reports/versements' +
    buildQuery({
      date_debut: dateDebut,
      date_fin: dateFin,
      canal: reportCanal === 'ALL' ? undefined : reportCanal,
      devise: reportDevise === 'ALL' ? undefined : reportDevise,
    })

  const encaissementsFallbackUrl = () =>
    '/encaissements' +
    buildQuery({
      date_debut: dateDebut,
      date_fin: dateFin,
      canal: reportCanal === 'ALL' ? undefined : reportCanal,
      include: 'expert_comptable',
      limit: 5000,
    })

  const fetchEncaissementsDetails = async (): Promise<any[]> => {
    try {
      const response = await fetchWithLog('versements-details', versementsUrl())
      return Array.isArray(response) ? response : []
    } catch (error: any) {
      if (error?.status !== 404) throw error
      // Compatibilité avec un backend qui n'expose pas encore la route dédiée
      // par versement. L'export reste disponible avec la liste historique.
      console.warn('[Rapports] /reports/versements indisponible, repli sur /encaissements')
      const response = await fetchWithLog('encaissements-details-fallback', encaissementsFallbackUrl())
      return Array.isArray(response) ? response : []
    }
  }

  // Retours en trésorerie de la période, une ligne par retour à SA date. La
  // sortie d'origine reste à la sienne, intacte : la ligne la rappelle. Le
  // résumé comptait déjà ces retours ; aucune liste ne les montrait.
  const fetchRetoursDetails = async (): Promise<any[]> => {
    try {
      const response = await apiRequest(
        'GET',
        '/reports/retours' +
          buildQuery({
            date_debut: dateDebut,
            date_fin: dateFin,
            canal: reportCanal === 'ALL' ? undefined : reportCanal,
            devise: reportDevise === 'ALL' ? undefined : reportDevise,
          }),
      )
      return Array.isArray(response) ? response : []
    } catch (error) {
      console.error('[Rapports] Retours en trésorerie indisponibles', error)
      return []
    }
  }

  const loadDetails = async () => {
    if (!rapport) return
    setDetailsLoading(true)
    setDetailsError(null)
    setSortiesWarning(null)
    try {
      const sortUrl =
        '/sorties-fonds' +
        buildQuery({
          date_debut: dateDebut,
          date_fin: dateFin,
          canal: reportCanal === 'ALL' ? undefined : reportCanal,
          include: 'requisition',
          limit: 5000,
        })
      const reqUrl =
        '/requisitions' + buildQuery({ date_debut: dateDebut, date_fin: dateFin, limit: 5000 })

      const encPromise = fetchEncaissementsDetails()
      const reqPromise = fetchWithLog('requisitions-details', reqUrl)
      const sortPromise = fetchWithLog('sorties-fonds-details', sortUrl).catch((err) => {
        console.error('[Rapports] Sorties indisponibles (détails)', err)
        setSortiesWarning('Sorties indisponibles.')
        return []
      })

      const [encaissements, sorties, requisitions, transfertsRecus, retours] = await Promise.all([
        encPromise,
        sortPromise,
        reqPromise,
        fetchTransfertsRecus(),
        fetchRetoursDetails(),
      ])

      const enc = filtrerParDevise(
        Array.isArray(encaissements) ? encaissements : [],
        'devise_perception'
      )
      const sor = filtrerParDevise(Array.isArray(sorties) ? sorties : [], 'devise')
      const req = Array.isArray(requisitions) ? requisitions : []

      queryClient.setQueryData(rapportQueryKey, (prev: any) => prev && {
        ...prev,
        rapport: {
          ...prev.rapport,
          encaissements: enc,
          sorties: sor,
          requisitions: req,
          transfertsRecus,
          retours,
        },
      })
      setDetailsLoaded(true)
    } catch (error: any) {
      console.error('Error loading details:', error)
      const status = typeof error?.status === 'number' ? `HTTP ${error.status}` : null
      const detail = error?.payload?.detail || error?.payload?.message || error?.message || null
      const parts = [status, detail].filter(Boolean).join(' - ')
      setDetailsError(
        parts
          ? `Impossible de charger les détails. (${parts})`
          : "Impossible de charger les détails. Vérifie ton accès ou le serveur API."
      )
    } finally {
      setDetailsLoading(false)
    }
  }

  useEffect(() => {
    if (hasReportingAccess) loadRapport()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasReportingAccess])

  useEffect(() => {
    setDetailsLoaded(false)
    setDetailsError(null)
    setSortiesWarning(null)
    setEmptyMessage(null)
    setErrorMessage(null)
  }, [dateDebut, dateFin, reportCanal, reportDevise])

  // Les onglets de détail n'ont de sens qu'avec leurs lignes : on les charge à
  // l'ouverture plutôt que d'attendre un clic sur « Charger détails ».
  useEffect(() => {
    if (!SECTIONS_DETAIL.includes(section)) return
    if (!rapport || detailsLoaded || detailsLoading || detailsError) return
    void loadDetails()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [section, rapport, detailsLoaded, detailsLoading, detailsError])

  // Formatage dans la devise de la ligne : les totaux par devise ne sont pas
  // convertis, les afficher tous en $ les rendrait faux.
  const formatMoneyDevise = (amount: Money, devise: string) => {
    const code = (devise || 'USD').toUpperCase()
    try {
      return new Intl.NumberFormat('fr-FR', { style: 'currency', currency: code }).format(
        toNumber(amount)
      )
    } catch {
      // Devise inconnue d'Intl : on garde le code brut plutôt que d'échouer.
      return `${new Intl.NumberFormat('fr-FR', { minimumFractionDigits: 2 }).format(
        toNumber(amount)
      )} ${code}`
    }
  }

  // Tous les chiffres de l'écran sont désormais cadrés par le filtre Devise :
  // les libeller dans cette devise est donc exact. En vue « Toutes », ce sont
  // des cumuls inter-devises : on retire le symbole plutôt que d'afficher un $
  // qui serait faux, la table par devise donnant le détail juste en dessous.
  const formatCurrency = (amount: Money) => {
    if (reportDevise === 'ALL') {
      return new Intl.NumberFormat('fr-FR', {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      }).format(toNumber(amount))
    }
    return formatMoneyDevise(amount, reportDevise)
  }

  const normalizeRubrique = (value: any) => {
    const raw = String(value || '').replace(/\s+/g, ' ').trim()
    if (!raw) return ''
    return raw
      .replace(/\b([A-ZÉÈÊÀÙÂÎÔÛÇ]{4,})\s+MENT\b/g, '$1MENT')
      .replace(/\b([A-ZÉÈÊÀÙÂÎÔÛÇ]{4,})\s+TION\b/g, '$1TION')
      .replace(/\b([A-ZÉÈÊÀÙÂÎÔÛÇ]{4,})\s+TIONS\b/g, '$1TIONS')
      .replace(/\b([A-ZÉÈÊÀÙÂÎÔÛÇ]{4,})\s+TE\b/g, '$1TE')
  }

  const normalizeStatut = (value: any) => {
    const raw = String(value || '').trim().toLowerCase()
    if (!raw) return 'EN_ATTENTE_COMMISSION'
    if (raw.includes('rejet')) return 'REJETEE'
    if (raw.includes('pay')) return 'PAYEE'
    if (raw.includes('validation 2') || raw.includes('visa')) return 'APPROUVEE'
    if (raw.includes('attente')) return 'EN_ATTENTE'
    if (raw.includes('validation 1') || raw.includes('autorise') || raw.includes('valide')) return 'AUTORISEE'
    if (raw.includes('commission') || raw.includes('sign')) return 'EN_ATTENTE_COMMISSION'
    if (raw.includes('attente') || raw.includes('brouillon') || raw.includes('a_valider')) {
      return 'EN_ATTENTE_COMMISSION'
    }
    return String(value || '').toUpperCase()
  }

  const getStatutLabel = (value: any) => {
    const statut = normalizeStatut(value)
    return getStatusMeta(statut).label
  }

  const getStatutTone = (value: any) => {
    const statut = normalizeStatut(value)
    if (statut === 'PAYEE') return styles.statusOk
    if (statut === 'REJETEE') return styles.statusBad
    if (statut === 'AUTORISEE' || statut === 'APPROUVEE') return styles.statusWarn
    return styles.statusNeutral
  }

  const periodeLabel = useMemo(() => {
    return `du ${format(new Date(dateDebut), 'dd/MM/yyyy')} au ${format(new Date(dateFin), 'dd/MM/yyyy')}`
  }, [dateDebut, dateFin])

  const devisesPresentes: string[] = useMemo(
    () => (rapport?.parDevise || []).map((ligne: any) => ligne.devise),
    [rapport]
  )
  const multiDevises = devisesPresentes.length > 1

  const transfertsRecusHint = useMemo(() => {
    if (reportCanal === 'BANQUE') return 'Versements de la caisse — hors recettes, inclus dans le solde'
    if (reportCanal === 'CAISSE') {
      return 'Approvisionnements depuis la banque — hors recettes, inclus dans le solde'
    }
    return "Contrepartie des transferts internes : s'annule avec les sorties, solde inchangé"
  }, [reportCanal])

  // Détail des lignes de la période, pour les exports. Ils ne peuvent pas se
  // reposer sur `rapport.encaissements`/`.sorties` : ces listes ne sont remplies
  // que si l'utilisateur a déplié le détail à l'écran.
  const fetchExportDetails = async (): Promise<{ enc: any[]; sor: any[] }> => {
    const sortUrl =
      '/sorties-fonds' +
      buildQuery({
        date_debut: dateDebut,
        date_fin: dateFin,
        canal: reportCanal === 'ALL' ? undefined : reportCanal,
        include: 'requisition',
        limit: 5000,
      })
    const [encaissements, sorties] = await Promise.all([
      fetchEncaissementsDetails(),
      apiRequest('GET', sortUrl),
    ])
    return {
      enc: filtrerParDevise(Array.isArray(encaissements) ? encaissements : [], 'devise_perception'),
      sor: filtrerParDevise(Array.isArray(sorties) ? sorties : [], 'devise'),
    }
  }

  const exportToExcel = async () => {
    try {
      if (!rapport) {
        notifyError("Filtre requis", "Cliquez d'abord sur Générer rapport pour la période sélectionnée.")
        return
      }

      const [{ enc, sor }, transfertsRecus, retours, XLSX] = await Promise.all([
        fetchExportDetails(),
        fetchTransfertsRecus(),
        fetchRetoursDetails(),
        loadXlsxModule(),
      ])

      const wb = XLSX.utils.book_new()
      const organisationExport = user?.organisation_name || user?.organisation_slug || 'ONEC'
      const canalExport = reportCanal === 'ALL' ? 'Tous canaux' : reportCanal
      const deviseExport = reportDevise === 'ALL' ? 'Toutes (non converties)' : reportDevise
      const generatedAt = format(new Date(), "dd/MM/yyyy 'à' HH:mm")
      const exportSubtitle = `${periodeLabel} | Canal : ${canalExport} | Devise : ${deviseExport} | Généré le ${generatedAt}`
      wb.Props = {
        Title: 'Rapport financier',
        Subject: exportSubtitle,
        Author: organisationExport,
        Company: organisationExport,
      }

      const totalEncaissements = toNumber(rapport.totalEncaissements)
      const totalSorties = toNumber(rapport.totalSorties)
      const sortiesNettes = toNumber(rapport.sortiesNettes ?? rapport.totalSorties)
      const fluxPeriode = toNumber(rapport.fluxPeriode ?? 0)
      const soldeInitial = toNumber(rapport.soldeInitial ?? 0)
      const soldeFinal = toNumber(rapport.soldeFinal ?? rapport.solde)
      const summaryItems: ReportSummaryItem[] = [
        { label: 'Encaissements', value: totalEncaissements, tone: 'positive', format: 'money' },
        { label: 'Sorties brutes', value: totalSorties, tone: 'warning', format: 'money' },
        { label: 'Sorties nettes', value: sortiesNettes, tone: 'warning', format: 'money' },
        {
          label: 'Flux net',
          value: fluxPeriode,
          tone: fluxPeriode < 0 ? 'negative' : 'positive',
          format: 'money',
        },
        { label: `Solde au ${dateDebut}`, value: soldeInitial, format: 'money' },
        {
          label: 'Solde final',
          value: soldeFinal,
          tone: soldeFinal < 0 ? 'negative' : 'positive',
          format: 'money',
        },
        { label: 'Réquisitions', value: rapport.nombreRequisitions, tone: 'accent', format: 'integer' },
      ]
      const summarySheet = createReportSummarySheet(XLSX, {
        title: 'RAPPORT FINANCIER',
        organisation: organisationExport,
        subtitle: exportSubtitle,
        items: summaryItems,
        detailTitle: 'DÉTAIL PAR DEVISE (montants non convertis)',
        detailHeaders: (rapport.parDevise?.length ?? 0) > 0
          ? [
              'Devise',
              'Solde initial',
              'Encaissements',
              'Encaissements hors budget',
              'Transferts reçus',
              'Sorties',
              'dont dépenses réelles',
              'Retours en trésorerie',
              'Sorties nettes',
              'Flux net de la période',
              'Solde',
            ]
          : [],
        // Valeurs numériques conservées pour les calculs et tris dans Excel.
        detailRows: (rapport.parDevise || []).map((ligne: any) => [
          ligne.devise,
          toNumber(ligne.soldeInitial),
          toNumber(ligne.encaissements),
          toNumber(ligne.encaissementsHorsBudget),
          toNumber(ligne.entreesInternes),
          toNumber(ligne.sorties),
          toNumber(ligne.depensesReelles),
          toNumber(ligne.retoursCaisse),
          toNumber(ligne.sortiesNettes),
          toNumber(ligne.fluxPeriode),
          toNumber(ligne.solde),
        ]),
        detailMoneyColumns: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
        detailWidths: [12, 18, 18, 24, 20, 18, 22, 22, 18, 22, 18],
        detailCenterColumns: [0],
        detailCellTone: (value, _rowIndex, columnIndex) => {
          if (columnIndex !== 9 && columnIndex !== 10) return undefined
          const numericValue = typeof value === 'number' || typeof value === 'string' ? toNumber(value) : 0
          return numericValue < 0 ? 'negative' : 'positive'
        },
        notice: reportDevise === 'ALL'
          ? 'ATTENTION — Les devises ne sont pas converties. Le détail par devise ci-dessous fait foi.'
          : undefined,
      })
      XLSX.utils.book_append_sheet(wb, summarySheet, 'Résumé')

      // Une ligne = un VERSEMENT (GET /reports/versements). « Date » est celle
      // où l'argent est entré, « Montant Payé » le montant de ce versement dans
      // la devise regardée ; « Montant Total » reste la note, en pivot USD.
      const encaissementsHeaders = [
        'Date',
        'N° Note de débit',
        'Date de la note',
        'Client',
        'Poste budgétaire',
        'Nature budgétaire',
        'Description',
        'Nature du versement',
        'Montant Total (USD)',
        `Montant Payé${reportDevise === 'ALL' ? '' : ` (${reportDevise})`}`,
        'Reste après versement',
        'Devise perçue',
        'Statut',
        'Mode de paiement',
      ]
      const libelleStatut = (e: any) => {
        // Statut AU JOUR du versement : un acompte depuis complété reste
        // « Partiel » sur sa ligne, sinon la ligne contredirait son propre reste.
        if (e.reste_apres != null) return toNumber(e.reste_apres) > 0.01 ? 'Partiel' : 'Payé'
        return e.statut_paiement === 'non_paye'
          ? 'Non payé'
          : e.statut_paiement === 'partiel'
          ? 'Partiel'
          : e.statut_paiement === 'avance'
          ? 'Avance'
          : 'Payé'
      }
      const encaissementsData = enc.map((e: any) => {
        const montantTotal = toNumber(e.montant_total ?? e.montant ?? 0)
        const montantPaye = montantEncaissement(e)
        const poste = e.budget_poste_code
          ? `${e.budget_poste_code}${e.budget_poste_libelle ? ` - ${e.budget_poste_libelle}` : ''}`
          : ''
        const reste = toNumber(e.reste_apres ?? 0)
        return [
          jourExcel(e.date_versement ?? e.date_encaissement),
          e.numero_recu,
          jourExcel(e.date_encaissement),
          e.expert_comptable?.nom_denomination || e.client_nom || '',
          poste,
          e.nature_budgetaire || 'Budgétaire',
          e.description || '',
          libelleVersement(e),
          Number.isFinite(montantTotal) ? montantTotal : 0,
          Number.isFinite(montantPaye) ? montantPaye : 0,
          Number.isFinite(reste) ? reste : 0,
          String(e.devise_perception || 'USD').toUpperCase(),
          libelleStatut(e),
          e.mode_paiement || '',
        ]
      })
      // Sommer « Montant Total » par ligne compterait une note autant de fois
      // qu'elle a de versements dans la période : on ne le totalise pas.
      const totalEncaisse = enc.reduce((total: number, e: any) => total + montantEncaissement(e), 0)
      const totalHorsRecettes = enc
        .filter((e: any) => e.est_recette === false)
        .reduce((total: number, e: any) => total + montantEncaissement(e), 0)
      const notesConcernees = new Set(enc.map((e: any) => e.encaissement_id ?? e.id)).size
      const versementsSuivants = enc.filter((e: any) => toNumber(e.rang ?? 1) > 1).length
      const encaissementCards: ReportSummaryItem[] = reportDevise === 'ALL'
        ? [
            { label: 'Versements', value: encaissementsData.length, format: 'integer' },
            { label: 'Notes concernées', value: notesConcernees, format: 'integer' },
            { label: 'Compléments et soldes', value: versementsSuivants, tone: 'accent', format: 'integer' },
            { label: 'Devises', value: 'Non converties', tone: 'warning' },
          ]
        : [
            { label: `Montant encaissé (${reportDevise})`, value: totalEncaisse, tone: 'positive', format: 'money' },
            // Ces deux cartes retombent sur « Encaissements » et « hors budget » du Résumé.
            { label: 'dont recettes', value: totalEncaisse - totalHorsRecettes, tone: 'positive', format: 'money' },
            { label: 'dont hors budget / tiers', value: totalHorsRecettes, tone: 'warning', format: 'money' },
            { label: 'Versements', value: encaissementsData.length, format: 'integer' },
            { label: 'Compléments et soldes', value: versementsSuivants, tone: 'accent', format: 'integer' },
          ]
      const encaissementsSheet = createReportListSheet(XLSX, {
        title: 'ENCAISSEMENTS',
        organisation: organisationExport,
        subtitle: `${exportSubtitle} | Une ligne par versement, à sa date`,
        headers: encaissementsHeaders,
        rows: encaissementsData,
        widths: [13, 20, 13, 32, 34, 16, 40, 22, 18, 18, 18, 12, 12, 18],
        moneyColumns: [8, 9, 10],
        dateColumns: [0, 2],
        summaryCards: encaissementCards,
        footerRow: reportDevise === 'ALL'
          ? undefined
          : ['TOTAL', '', '', '', '', '', '', '', '', totalEncaisse, '', '', '', ''],
        wrapColumns: [3, 4, 6],
        centerColumns: [1, 5, 7, 11, 12, 13],
        cellTone: (value, _rowIndex, columnIndex) => {
          if (columnIndex === 5) return value && value !== 'Budgétaire' ? 'warning' : undefined
          if (columnIndex === 7) {
            const nature = String(value || '')
            if (nature.startsWith('Acompte')) return 'warning'
            if (nature.startsWith('Complément')) return 'accent'
            return nature.startsWith('Solde') ? 'positive' : undefined
          }
          if (columnIndex !== 12) return undefined
          if (value === 'Payé') return 'positive'
          if (value === 'Partiel') return 'warning'
          if (value === 'Avance') return 'accent'
          return value === 'Non payé' ? 'negative' : undefined
        },
      })
      XLSX.utils.book_append_sheet(wb, encaissementsSheet, 'Encaissements')

      // Une requête par RÉQUISITION, pas par sortie : une réquisition payée en
      // dix tranches demandait dix fois les mêmes lignes.
      const postesParRequisition = new Map<string, Promise<string>>()
      const postesDeLaRequisition = (requisitionId: string) => {
        let postes = postesParRequisition.get(requisitionId)
        if (!postes) {
          const lignesUrl = '/lignes-requisition' + buildQuery({ requisition_id: requisitionId })
          postes = apiRequest('GET', lignesUrl).then((lignesRes: any) => {
            const lignes = Array.isArray(lignesRes) ? lignesRes : []
            return lignes.length ? [...new Set(lignes.map((l: any) => l.rubrique))].join(', ') : ''
          })
          postesParRequisition.set(requisitionId, postes)
        }
        return postes
      }
      const sortiesDataWithPostes = await Promise.all(
        sor.map(async (s: any) => {
          const posteBudgetaire = s.requisition_id ? await postesDeLaRequisition(String(s.requisition_id)) : ''

          return [
            jourExcel(s.date_paiement),
            s.reference || '',
            // Sans le type, un versement ou un approvisionnement se confond ici
            // avec une dépense ordinaire.
            getTypeSortieLabel(s.type_sortie),
            s.requisition?.numero_requisition || '',
            s.requisition?.objet || '',
            posteBudgetaire,
            toNumber(s.montant_paye ?? 0),
            String(s.devise || 'USD').toUpperCase(),
            // Même règle que l'export du module Sorties : un transfert interne
            // n'a pas de mode de décaissement, il se nomme lui-même.
            estTransfertInterne(s) ? 'Transfert interne' : s.mode_paiement || '',
          ]
        })
      )
      const totalSortiesDetail = sortiesDataWithPostes.reduce(
        (total, row) => total + toNumber(row[6] as Money),
        0,
      )
      const nombreTransferts = sor.filter((sortie: any) => estTransfertInterne(sortie)).length
      const nombreRequisitions = new Set(
        sor.map((sortie: any) => sortie.requisition_id).filter(Boolean),
      ).size
      const sortieCards: ReportSummaryItem[] = reportDevise === 'ALL'
        ? [
            { label: 'Opérations', value: sortiesDataWithPostes.length, format: 'integer' },
            { label: 'Réquisitions', value: nombreRequisitions, format: 'integer' },
            { label: 'Transferts internes', value: nombreTransferts, tone: 'accent', format: 'integer' },
            { label: 'Devises', value: 'Non converties', tone: 'warning' },
          ]
        : [
            { label: `Montant exporté (${reportDevise})`, value: totalSortiesDetail, tone: 'warning', format: 'money' },
            { label: 'Opérations', value: sortiesDataWithPostes.length, format: 'integer' },
            { label: 'Réquisitions', value: nombreRequisitions, format: 'integer' },
            { label: 'Transferts internes', value: nombreTransferts, tone: 'accent', format: 'integer' },
          ]

      const sortiesSheet = createReportListSheet(XLSX, {
        title: 'SORTIES DE FONDS',
        organisation: organisationExport,
        subtitle: exportSubtitle,
        headers: ['Date', 'Référence', 'Type', 'N° Réquisition', 'Objet', 'Poste budgétaire', 'Montant', 'Devise', 'Mode de paiement'],
        rows: sortiesDataWithPostes,
        widths: [14, 22, 24, 22, 42, 34, 18, 14, 22],
        moneyColumns: [6],
        summaryCards: sortieCards,
        footerRow: reportDevise === 'ALL'
          ? undefined
          : ['TOTAL', '', '', '', '', '', totalSortiesDetail, '', ''],
        wrapColumns: [4, 5],
        dateColumns: [0],
        centerColumns: [1, 2, 3, 7, 8],
        rowTone: (_row, rowIndex) => estTransfertInterne(sor[rowIndex]) ? 'accent' : undefined,
      })
      XLSX.utils.book_append_sheet(wb, sortiesSheet, 'Sorties de Fonds')

      // Retours en trésorerie : chacun à SA date, avec la sortie qu'il corrige.
      // La sortie, elle, reste dans la feuille précédente à sa date d'origine.
      if (retours.length) {
        const retoursData = retours.map((r: any) => [
          jourExcel(r.date_retour),
          r.reference_numero || '',
          r.type_retour || '',
          r.motif || '',
          r.sortie_reference || '',
          jourExcel(r.sortie_date),
          r.sortie_beneficiaire || '',
          r.numero_requisition || '',
          toNumber(r.sortie_montant ?? 0),
          toNumber(r.montant ?? 0),
          toNumber(r.reste_a_justifier_apres ?? 0),
          String(r.devise || 'USD').toUpperCase(),
          getSortieModeLabel(r.mode),
        ])
        const totalRendu = retours.reduce((total: number, r: any) => total + toNumber(r.montant ?? 0), 0)
        // Retour sur une sortie d'avant la période : c'est le cas que la
        // feuille Sorties ne peut pas montrer à côté.
        const surSortiesAnterieures = retours.filter(
          (r: any) => r.sortie_date && String(r.sortie_date).slice(0, 10) < dateDebut,
        ).length
        const sortiesConcernees = new Set(retours.map((r: any) => r.sortie_fonds_id)).size
        const retourCards: ReportSummaryItem[] = [
          ...(reportDevise === 'ALL'
            ? [{ label: 'Devises', value: 'Non converties', tone: 'warning' } as ReportSummaryItem]
            : [{ label: `Montant rendu (${reportDevise})`, value: totalRendu, tone: 'positive', format: 'money' } as ReportSummaryItem]),
          { label: 'Retours', value: retoursData.length, format: 'integer' },
          { label: 'Sorties concernées', value: sortiesConcernees, format: 'integer' },
          { label: 'Sur sorties antérieures', value: surSortiesAnterieures, tone: 'accent', format: 'integer' },
        ]
        const retoursSheet = createReportListSheet(XLSX, {
          title: 'RETOURS EN TRÉSORERIE',
          organisation: organisationExport,
          subtitle: `${exportSubtitle} | Une ligne par retour, à sa date ; la sortie d'origine n'est pas modifiée`,
          headers: [
            'Date',
            'Référence',
            'Type de retour',
            'Motif',
            "Sortie d'origine",
            'Date de la sortie',
            'Bénéficiaire',
            'N° Réquisition',
            'Montant décaissé',
            'Montant rendu',
            'Reste à justifier',
            'Devise',
            'Mode de paiement',
          ],
          rows: retoursData,
          widths: [13, 18, 18, 36, 18, 13, 28, 18, 18, 18, 18, 10, 18],
          moneyColumns: [8, 9, 10],
          dateColumns: [0, 5],
          summaryCards: retourCards,
          footerRow: reportDevise === 'ALL'
            ? undefined
            : ['TOTAL', '', '', '', '', '', '', '', '', totalRendu, '', '', ''],
          wrapColumns: [3, 6],
          centerColumns: [1, 2, 4, 7, 11, 12],
          cellTone: (_value, rowIndex, columnIndex) =>
            columnIndex === 5 && String(retours[rowIndex]?.sortie_date || '').slice(0, 10) < dateDebut
              ? 'accent'
              : undefined,
        })
        XLSX.utils.book_append_sheet(wb, retoursSheet, 'Retours')
      }

      // Détail des transferts internes. Feuille dédiée même en canal « Tous » :
      // la feuille Sorties ne les montre que comme sortantes du canal d'origine,
      // jamais comme entrantes du canal d'arrivée.
      if (transfertsRecus.length) {
        const transfertsData = transfertsRecus.map((t: any) => [
          jourExcel(t.date_paiement),
          t.reference_numero || t.reference || '',
          t._sens || '',
          t.motif || '',
          t.beneficiaire || '',
          toNumber(t.montant_paye ?? 0),
          t.devise || '',
        ])
        const totalTransferts = transfertsData.reduce((total, row) => total + toNumber(row[5] as Money), 0)
        const transfertCards: ReportSummaryItem[] = reportDevise === 'ALL'
          ? [
              { label: 'Opérations', value: transfertsData.length, format: 'integer' },
              { label: 'Sens représentés', value: new Set(transfertsData.map((row) => row[2])).size, format: 'integer' },
              { label: 'Nature', value: 'Mouvements internes', tone: 'accent' },
              { label: 'Devises', value: 'Non converties', tone: 'warning' },
            ]
          : [
              { label: `Montant transféré (${reportDevise})`, value: totalTransferts, tone: 'accent', format: 'money' },
              { label: 'Opérations', value: transfertsData.length, format: 'integer' },
              { label: 'Sens représentés', value: new Set(transfertsData.map((row) => row[2])).size, format: 'integer' },
              { label: 'Nature', value: 'Mouvements internes', tone: 'accent' },
            ]
        const transfertsSheet = createReportListSheet(XLSX, {
          title: 'TRANSFERTS INTERNES',
          organisation: organisationExport,
          subtitle: exportSubtitle,
          headers: ['Date', 'Référence', 'Sens', 'Motif', 'Bénéficiaire', 'Montant', 'Devise'],
          rows: transfertsData,
          widths: [14, 22, 22, 40, 30, 18, 14],
          moneyColumns: [5],
          summaryCards: transfertCards,
          footerRow: reportDevise === 'ALL'
            ? undefined
            : ['TOTAL', '', '', '', '', totalTransferts, ''],
          wrapColumns: [3, 4],
          dateColumns: [0],
          centerColumns: [1, 2, 6],
          cellTone: (_value, _rowIndex, columnIndex) => columnIndex === 2 ? 'accent' : undefined,
        })
        XLSX.utils.book_append_sheet(wb, transfertsSheet, 'Transferts internes')
      }

      telechargerClasseur(XLSX, wb, `rapport_${dateDebut}_${dateFin}.xlsx`)
      notifySuccess('Export Excel', 'Le fichier a été téléchargé.')
    } catch (error: any) {
      console.error('Error exporting to Excel:', error)
      const detail = error?.payload?.detail || error?.payload?.message || error?.message
      notifyError(
        "Erreur d'export",
        detail
          ? `Impossible de générer le fichier Excel : ${detail}`
          : "Une erreur est survenue lors de l'export vers Excel.",
      )
    }
  }

  // Le PDF du rapport, téléchargé ou rendu pour l'envoi au Bureau.
  const construirePdfRapport = async (telecharger: boolean) => {
    if (!rapport) return null
    // `loadDetails` n'a pas forcément été déclenché : sans ce chargement le PDF
    // perdrait les transferts reçus, et son résumé étiquetterait « USD » des
    // totaux dont il ne connaît pas les devises (cf. pdfGenerator).
    const [{ enc, sor }, transfertsRecus, retours] = await Promise.all([
      detailsLoaded
        ? Promise.resolve({ enc: rapport.encaissements || [], sor: rapport.sorties || [] })
        : fetchExportDetails(),
      rapport.transfertsRecus?.length
        ? Promise.resolve(rapport.transfertsRecus)
        : fetchTransfertsRecus(),
      detailsLoaded && Array.isArray(rapport.retours)
        ? Promise.resolve(rapport.retours)
        : fetchRetoursDetails(),
    ])
    return generateGlobalReportPDF(
      {
        ...rapport,
        encaissements: enc,
        sorties: sor,
        transfertsRecus,
        retours,
        canal: reportCanal,
        devise: reportDevise,
      },
      dateDebut,
      dateFin,
      { telecharger },
    )
  }

  const exportToPDF = async () => {
    if (!rapport) {
      notifyError("Filtre requis", "Cliquez d'abord sur Générer rapport pour la période sélectionnée.")
      return
    }
    await construirePdfRapport(true)
  }

  const ouvrirEnvoiRapport = () => {
    if (!rapport) return
    const filtres = [
      reportCanal === 'ALL' ? null : reportCanal === 'BANQUE' ? 'Banque' : 'Caisse',
      reportDevise === 'ALL' ? 'toutes devises cumulées' : reportDevise,
    ].filter(Boolean).join(', ')
    const montant = (v: Money | null | undefined) => formatCurrency(v ?? 0) + (reportDevise === 'ALL' ? '' : '')
    const pluriel = (n: number, mot: string) => `${n} ${mot}${n > 1 ? 's' : ''}`
    setEnvoiBureau({
      titre: `Rapport de trésorerie (${filtres})`,
      resume: [
        `Encaissements : ${montant(rapport.totalEncaissements)} (${pluriel(rapport.nombreEncaissements || 0, 'opération')})`,
        `Sorties : ${montant(rapport.totalSorties)} (${pluriel(rapport.nombreSorties || 0, 'paiement')})`,
        `Solde final : ${montant(rapport.soldeFinal ?? rapport.solde)}`,
        `Réquisitions : ${rapport.nombreRequisitions || 0}`,
      ],
      genererPdf: async () => {
        const pdf = await construirePdfRapport(false)
        if (!pdf?.blob) throw new Error('Le rapport doit être généré avant l’envoi.')
        return { blob: pdf.blob, nom: pdf.nom }
      },
    })
  }



  if (checkingAccess || permissionsLoading) {
    return (
      <div className={styles.container}>
        <div className={styles.header}>
          <h1>Vérification des accès...</h1>
        </div>
      </div>
    )
  }

  if (!hasReportingAccess) {
    return (
      <div className={styles.container}>
        <AccessDeniedState message="Vous n'avez pas les privilèges nécessaires pour accéder aux rapports. Contactez un administrateur." />
      </div>
    )
  }

  return (
    <div className={styles.container}>
      {sectionParam && !sectionCourante && <Navigate to="/rapports/synthese" replace />}
      <div className={styles.header}>
        <div>
          <h1>Rapports d’activités financières</h1>
          <p>{SECTIONS.find((s) => s.key === section)?.description}</p>
        </div>
      </div>

      <nav className={styles.sectionTabs} aria-label="Sections des rapports">
        {SECTIONS.map((s) => (
          <NavLink
            key={s.key}
            to={`/rapports/${s.key}`}
            className={({ isActive }) => (isActive ? `${styles.sectionTab} ${styles.sectionTabActive}` : styles.sectionTab)}
          >
            {s.label}
          </NavLink>
        ))}
      </nav>

      {/* La période est commune à tous les onglets sauf la synthèse annuelle,
          qui raisonne par exercice. Le journal n'en garde que les dates : canal
          et devise s'y choisissent compte par compte. */}
      {/* Les projets gardent leur propre période (l'exercice en cours) et
          leurs propres filtres : voir RapportProjets. */}
      {section !== 'annuel' && section !== 'projets' && (
      <div className={styles.filters}>
        <div className={styles.field}>
          <label>Date début</label>
          <input
            type="date"
            value={dateDebut}
            onChange={(e) => setDateDebut(e.target.value)}
          />
        </div>

        <div className={styles.field}>
          <label>Date fin</label>
          <input
            type="date"
            value={dateFin}
            onChange={(e) => setDateFin(e.target.value)}
          />
        </div>

        {estSectionRapport && (
        <>
        <div className={styles.field}>
          <label>Canal</label>
          <select
            value={reportCanal}
            onChange={(e) => setReportCanal(e.target.value as 'ALL' | 'BANQUE' | 'CAISSE')}
          >
            <option value="ALL">Tous</option>
            <option value="BANQUE">Banque</option>
            <option value="CAISSE">Caisse</option>
          </select>
        </div>

        <div className={styles.field}>
          <label>Devise</label>
          <select
            value={reportDevise}
            onChange={(e) => setReportDevise(e.target.value as 'USD' | 'CDF' | 'ALL')}
          >
            <option value="USD">USD</option>
            <option value="CDF">CDF</option>
            <option value="ALL">Toutes (cumulées)</option>
          </select>
        </div>

        <button onClick={loadRapport} className={styles.primaryBtn} disabled={loading}>
          {loading ? 'Chargement...' : 'Générer rapport'}
        </button>

        {rapport && (
          <>
            <button onClick={exportToExcel} className={styles.exportBtn}>
              <FileSpreadsheet size={16} aria-hidden="true" /> Excel
            </button>
            <button onClick={exportToPDF} className={styles.exportBtn}>
              <FileText size={16} aria-hidden="true" /> PDF
            </button>
            <button onClick={ouvrirEnvoiRapport} className={`${styles.exportBtn} ${styles.sendBtn}`}>
              <Send size={16} aria-hidden="true" /> Envoyer au Bureau
            </button>
            {section === 'synthese' && (
              <button
                onClick={loadDetails}
                className={styles.exportBtn}
                disabled={detailsLoading || detailsLoaded}
              >
                <List size={16} aria-hidden="true" />
                {detailsLoading ? 'Chargement...' : detailsLoaded ? 'Détails chargés' : 'Charger détails'}
              </button>
            )}
          </>
        )}
        </>
        )}
      </div>
      )}

      {section === 'projets' && (
        <Suspense fallback={<div>Chargement…</div>}>
          <RapportProjets />
        </Suspense>
      )}

      {section === 'annuel' && (
      <div className={styles.annualCard}>
        <div className={styles.annualHeader}>
          <div>
            <h2>Synthèse annuelle</h2>
            <p>Comparaison mensuelle des flux de trésorerie.</p>
          </div>
          <div className={styles.annualControls}>
            <div className={styles.field}>
              <label>Année</label>
              <input
                type="number"
                min={2020}
                max={2100}
                value={annualYear}
                onChange={(e) => setAnnualYear(Number(e.target.value || new Date().getFullYear()))}
              />
            </div>
            <div className={styles.field}>
              <label>Devise</label>
              <select value={annualDevise} onChange={(e) => setAnnualDevise(e.target.value as 'USD' | 'CDF')}>
                <option value="USD">USD</option>
                <option value="CDF">CDF</option>
              </select>
            </div>
            <div className={styles.field}>
              <label>Canal</label>
              <select value={annualCanal} onChange={(e) => setAnnualCanal(e.target.value as any)}>
                <option value="ALL">Tous</option>
                <option value="CAISSE">Caisse</option>
                <option value="BANQUE">Banque</option>
              </select>
            </div>
            <button onClick={handleAnnualLoad} className={styles.primaryBtn} disabled={annualLoading}>
              {annualLoading ? 'Chargement...' : 'Rafraîchir'}
            </button>
          </div>
        </div>

        {annualData && (
          <>
            <div className={styles.annualContent}>
              <div className={styles.annualChart}>
                <Suspense fallback={<div style={{ height: 360 }} />}>
                  <AnnualBarChart data={annualChartData} />
                </Suspense>
              </div>
              <div className={styles.topExpensesWrap}>
                <div className={styles.topExpensesHeader}>
                  <div>
                    <h4>Top 5 Dépenses</h4>
                    <p>{topExpensesPeriod === 'current' ? 'Ce mois' : 'Mois précédent'}</p>
                  </div>
                  <div className={styles.toggleGroup}>
                    <button
                      type="button"
                      className={topExpensesPeriod === 'current' ? styles.toggleActive : styles.toggleBtn}
                      onClick={() => setTopExpensesPeriod('current')}
                    >
                      Ce mois
                    </button>
                    <button
                      type="button"
                      className={topExpensesPeriod === 'previous' ? styles.toggleActive : styles.toggleBtn}
                      onClick={() => setTopExpensesPeriod('previous')}
                    >
                      Mois précédent
                    </button>
                  </div>
                </div>
                <TopExpenses expenses={topExpenses} devise={annualDevise} />
                {topExpensesLoading && (
                  <div className={styles.annualLoading}>Chargement des top dépenses…</div>
                )}
              </div>
            </div>

            {annualTotals && (
              <div className={styles.annualKpis}>
                <div className={styles.kpiCard}>
                  <span>Total annuel entrées</span>
                  <strong>{annualTotals.totalEntrees.toLocaleString('fr-FR')} {annualDevise}</strong>
                </div>
                <div className={styles.kpiCard}>
                  <span>Total annuel sorties</span>
                  <strong>{annualTotals.totalSorties.toLocaleString('fr-FR')} {annualDevise}</strong>
                </div>
                <div className={styles.kpiCard}>
                  <span>Excédent / Déficit</span>
                  <strong className={annualTotals.soldeNet >= 0 ? styles.kpiPositive : styles.kpiNegative}>
                    {annualTotals.soldeNet >= 0 ? '+' : ''}{annualTotals.soldeNet.toLocaleString('fr-FR')} {annualDevise}
                  </strong>
                </div>
                <div className={styles.kpiCard}>
                  <span>Taux de couverture</span>
                  <strong>
                    {annualTotals.coverageRate !== null ? `${(annualTotals.coverageRate * 100).toFixed(1)}%` : '—'}
                  </strong>
                </div>
                <div className={styles.kpiCard}>
                  <span>Mois le plus critique</span>
                  <strong>{annualTotals.criticalMonthLabel || '—'}</strong>
                </div>
                <div className={styles.kpiCard}>
                  <span>Répartition encaissements</span>
                  <strong>{annualTotals.encShareCaisse}% Caisse · {annualTotals.encShareBanque}% Banque</strong>
                </div>
                <div className={styles.kpiCard}>
                  <span>Répartition sorties</span>
                  <strong>{annualTotals.sortShareCaisse}% Caisse · {annualTotals.sortShareBanque}% Banque</strong>
                </div>
              </div>
            )}
          </>
        )}
        {annualLoading && (
          <div className={styles.annualLoading}>
            Chargement de la synthèse annuelle…
          </div>
        )}
      </div>

      )}

      {section === 'journal' && (
      <>
      <div className={styles.journalCard}>
        <div>
          <h3>Journal de trésorerie</h3>
          <p>Grand livre avec solde progressif par canal et devise.</p>
        </div>
        <div className={styles.journalGrid}>
          <div className={styles.field}>
            <label>Canal</label>
            <select
              value={journalCanal}
              onChange={(e) => {
                const next = e.target.value as 'CAISSE' | 'BANQUE'
                setJournalCanal(next)
                setJournalCompteId('')
              }}
            >
              <option value="CAISSE">Caisse</option>
              <option value="BANQUE">Banque</option>
            </select>
          </div>

          <div className={styles.field}>
            <label>{journalCanal === 'BANQUE' ? 'Compte bancaire' : 'Compte caisse'}</label>
            {journalCanal === 'BANQUE' ? (
              <select
                value={journalCompteId}
                onChange={(e) => setJournalCompteId(e.target.value ? Number(e.target.value) : '')}
              >
                <option value="">Sélectionner...</option>
                {bankAccounts.map((compte) => (
                  <option key={compte.id} value={compte.id}>
                    {`${compte.banque?.nom || 'Banque'} - ${compte.intitule} (${compte.devise})`}
                  </option>
                ))}
              </select>
            ) : (
              <select
                value={journalCaisseId}
                onChange={(e) => setJournalCaisseId(e.target.value ? Number(e.target.value) : '')}
              >
                {journalCaisses.map((caisse) => (
                  <option key={caisse.id} value={caisse.id}>{caisse.nom}</option>
                ))}
              </select>
            )}
          </div>

          <div className={styles.field}>
            <label>Devise</label>
            <select
              value={journalDeviseEffective}
              onChange={(e) => setJournalDevise(e.target.value as 'USD' | 'CDF')}
              disabled={journalCanal === 'BANQUE'}
            >
              <option value="USD">USD</option>
              <option value="CDF">CDF</option>
            </select>
          </div>

          <button
            onClick={handleJournalPDF}
            className={styles.primaryBtn}
            disabled={journalLoading || (journalCanal === 'BANQUE' && !journalCompteId)}
          >
            <FileText size={16} aria-hidden="true" />
            {journalLoading ? 'Génération...' : 'Générer le journal PDF'}
          </button>
          <button
            onClick={() => void ouvrirEnvoiJournal()}
            className={`${styles.exportBtn} ${styles.sendBtn}`}
            disabled={journalLoading || (journalCanal === 'BANQUE' && !journalCompteId)}
          >
            <Send size={16} aria-hidden="true" /> Envoyer au Bureau
          </button>
          <button
            onClick={handleJournalTable}
            className={styles.exportBtn}
            disabled={journalTableLoading || (journalCanal === 'BANQUE' && !journalCompteId)}
          >
            <List size={16} aria-hidden="true" />
            {journalTableLoading ? 'Chargement...' : 'Afficher le journal'}
          </button>
        </div>
      </div>

      {estSectionRapport && errorMessage && (
        <div className={styles.alert} role="alert">
          <div>{errorMessage}</div>
          <button onClick={loadRapport} className={styles.retryBtn} disabled={loading}>
            Réessayer
          </button>
        </div>
      )}

      {journalData && (
        <div className={styles.journalTableWrap}>
          <div className={styles.journalHeader}>
            <div>
              <h3>Journal — {journalData.canal} {journalData.devise}</h3>
              <p>
                Solde initial: {toNumber(journalData.solde_initial).toLocaleString('fr-FR', { minimumFractionDigits: 2 })} ·
                Solde final: {toNumber(journalData.solde_final).toLocaleString('fr-FR', { minimumFractionDigits: 2 })}
              </p>
              <div className={styles.journalFilters}>
                <label className={styles.reconcileToggle}>
                  <input
                    type="checkbox"
                    checked={showUnreconciledOnly}
                    onChange={(e) => setShowUnreconciledOnly(e.target.checked)}
                  />
                  <span>Afficher uniquement les non-pointés</span>
                </label>
                <input
                  type="search"
                  className={styles.journalSearch}
                  value={journalRecherche}
                  onChange={(e) => setJournalRecherche(e.target.value)}
                  placeholder="Rechercher un nom, une référence, une note…"
                  aria-label="Rechercher dans le journal"
                />
              </div>
            </div>
            <div className={styles.journalActions}>
              <button
                className={styles.primaryBtn}
                onClick={handleReconcileBatch}
                disabled={reconcileLoading || pendingReconcileItems.length === 0}
              >
                {reconcileLoading
                  ? 'Pointage...'
                  : `Clôturer le rapprochement${pendingReconcileItems.length ? ` (${pendingReconcileItems.length})` : ''}`}
              </button>
              <button className={styles.exportBtn} onClick={exportJournalToExcel}>
                <FileSpreadsheet size={16} aria-hidden="true" /> Excel
              </button>
              <button className={styles.secondaryBtn} onClick={() => setJournalData(null)}>
                Fermer
              </button>
            </div>
          </div>
          <div className={`${styles.tableWrapperScrollable} ${styles.tableRows10}`}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Libellé / Référence</th>
                  {showCompteColumn && <th>Compte</th>}
                  <th className={styles.numericCell}>Entrée</th>
                  <th className={styles.numericCell}>Sortie</th>
                  <th className={styles.numericCell}>Solde</th>
                  <th className={styles.reconcileHeader}>Pointé</th>
                </tr>
              </thead>
              <tbody>
                <tr className={styles.journalInitialRow}>
                  <td>{journalData.period?.start ? formatReportDate(journalData.period.start) : '-'}</td>
                  <td>Solde initial</td>
                  {showCompteColumn && <td>-</td>}
                  <td className={`${styles.numericCell} ${styles.amountCell}`}>-</td>
                  <td className={`${styles.numericCell} ${styles.amountCell}`}>-</td>
                  <td className={`${styles.numericCell} ${styles.amountCell}`}>
                    {toNumber(journalData.solde_initial).toLocaleString('fr-FR', { minimumFractionDigits: 2 })}
                  </td>
                  <td className={styles.reconcileCell}>-</td>
                </tr>
                {visibleJournalLines.length === 0 && (
                  <tr>
                    <td colSpan={showCompteColumn ? 7 : 6} className={styles.emptyCell}>
                      {journalRecherche.trim() ? 'Aucun mouvement ne correspond à la recherche.' : 'Aucun mouvement sur la période.'}
                    </td>
                  </tr>
                )}
                {visibleJournalLines.map((line, index) => {
                  const canReconcile = line.transaction_id && (line.transaction_type === 'ENCAISSEMENT' || line.transaction_type === 'SORTIE')
                  const currentReconcile = getLineReconcileValue(line)
                  return (
                  <tr
                    key={`${line.date}-${index}`}
                    className={
                      line.a_valoir
                        ? styles.journalAValoirRow
                        : line.retour_a_valoir
                          ? styles.journalRetourAValoirRow
                          : undefined
                    }
                    title={line.a_valoir_alerte || undefined}
                  >
                    <td>{formatReportDate(line.date)}</td>
                    <td>
                      {line.a_valoir && (
                        <span className={styles.aValoirBadge}>
                          À valoir{line.a_valoir_statut === 'EN_RETARD' ? ' · en retard' : ''}
                        </span>
                      )}
                      {line.retour_a_valoir && (
                        <span className={styles.retourAValoirBadge}>Retour à valoir</span>
                      )}
                      {line.precision ? (
                        <>
                          <div className={styles.journalLibelle}>{(line.libelle_base || '').trim() || '—'}</div>
                          <div className={styles.journalPrecision}>({line.precision})</div>
                        </>
                      ) : (
                        <div className={styles.journalLibelle}>{(line.libelle || '').trim()}</div>
                      )}
                      {line.reference && <span className={styles.journalReference}>Réf. {line.reference}</span>}
                    </td>
                    {showCompteColumn && <td>{line.compte_label || '-'}</td>}
                    <td className={`${styles.numericCell} ${styles.amountCell}`}>
                      {toNumber(line.entree) > 0 ? toNumber(line.entree).toLocaleString('fr-FR', { minimumFractionDigits: 2 }) : '-'}
                    </td>
                    <td className={`${styles.numericCell} ${styles.amountCell}`}>
                      {toNumber(line.sortie) > 0 ? toNumber(line.sortie).toLocaleString('fr-FR', { minimumFractionDigits: 2 }) : '-'}
                    </td>
                    <td className={`${styles.numericCell} ${styles.amountCell}`}>
                      {toNumber(line.solde).toLocaleString('fr-FR', { minimumFractionDigits: 2 })}
                    </td>
                    <td className={styles.reconcileCell}>
                      {canReconcile ? (
                        <label className={styles.reconcileToggle}>
                          <input
                            type="checkbox"
                            checked={currentReconcile}
                            onChange={() => toggleReconcileDraft(line)}
                          />
                          <span>{currentReconcile ? <CheckCircle2 size={14} /> : <Circle size={14} />}</span>
                        </label>
                      ) : (
                        <span className={styles.reconcileMuted}>—</span>
                      )}
                    </td>
                  </tr>
                  )
                })}
                {visibleJournalLines.length > 0 && (
                  <tr className={styles.journalFinalRow}>
                    <td>{journalData.period?.end ? formatReportDate(journalData.period.end) : '-'}</td>
                    <td>Solde final</td>
                    {showCompteColumn && <td>-</td>}
                    <td className={`${styles.numericCell} ${styles.amountCell}`}>-</td>
                    <td className={`${styles.numericCell} ${styles.amountCell}`}>-</td>
                    <td className={`${styles.numericCell} ${styles.amountCell}`}>
                      {toNumber(journalData.solde_final).toLocaleString('fr-FR', { minimumFractionDigits: 2 })}
                    </td>
                    <td className={styles.reconcileCell}>-</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      </>
      )}

      {SECTIONS_DETAIL.includes(section) && detailsLoading && (
        <div className={styles.annualLoading}>Chargement du détail de la période…</div>
      )}

      {SECTIONS_DETAIL.includes(section) && sortiesWarning && !errorMessage && (
        <div className={styles.alert} role="status">
          <div>{sortiesWarning}</div>
          <button onClick={loadRapport} className={styles.retryBtn} disabled={loading}>
            Réessayer
          </button>
        </div>
      )}

      {SECTIONS_DETAIL.includes(section) && detailsError && !errorMessage && (
        <div className={styles.alert} role="alert">
          <div>{detailsError}</div>
          <button onClick={loadDetails} className={styles.retryBtn} disabled={detailsLoading}>
            Réessayer
          </button>
        </div>
      )}

      {estSectionRapport && emptyMessage && !errorMessage && (
        <div className={styles.emptyState}>
          <div className={styles.emptyTitle}>Aucun rapport</div>
          <div className={styles.emptyText}>{emptyMessage}</div>
        </div>
      )}

      {estSectionRapport && rapport && !errorMessage && !emptyMessage && (
        <>
          {section === 'synthese' && (
          <>
          <div className={styles.statsGrid}>
            <div className={styles.statCard}>
              <div className={styles.statLabel}>Total encaissements</div>
              <div className={styles.statValue} style={{ color: '#16a34a' }}>
                {formatCurrency(rapport.totalEncaissements)}
              </div>
              <div className={styles.statSubtext}>{rapport.nombreEncaissements} opérations</div>
              {toNumber(rapport.encaissementsHorsBudget) > 0 && (
                <div style={{ marginTop: '8px', fontSize: '12px', lineHeight: 1.5, color: '#1d4ed8' }}>
                  Encaissements hors budget : <strong>{formatCurrency(rapport.encaissementsHorsBudget)}</strong>
                  <div style={{ color: '#6b7280' }}>
                    Fonds de tiers et hors budget à régulariser : comptés dans le solde, pas dans ce total.
                  </div>
                </div>
              )}
              {toNumber(rapport.entreesInternes) > 0 && (
                <div style={{ marginTop: '8px', fontSize: '12px', lineHeight: 1.5, color: '#1d4ed8' }}>
                  Transferts internes reçus : <strong>{formatCurrency(rapport.entreesInternes)}</strong>
                  <div style={{ color: '#6b7280' }}>{transfertsRecusHint}</div>
                </div>
              )}
            </div>

            <div className={styles.statCard}>
              <div className={styles.statLabel}>Total sorties</div>
              <div className={styles.statValue} style={{ color: '#dc2626' }}>
                {formatCurrency(rapport.totalSorties)}
              </div>
              <div className={styles.statSubtext}>{rapport.nombreSorties} paiements</div>
              {toNumber(rapport.retoursCaisse) > 0 && (
                <div style={{ marginTop: '8px', fontSize: '12px', lineHeight: 1.5 }}>
                  <div style={{ color: '#15803d' }}>
                    Retours en trésorerie : <strong>{formatCurrency(rapport.retoursCaisse)}</strong>
                  </div>
                  <div style={{ color: '#b91c1c' }}>
                    Sorties nettes : <strong>{formatCurrency(rapport.sortiesNettes)}</strong>
                  </div>
                </div>
              )}
              {toNumber(rapport.transfertsInternes) > 0 && (
                <div style={{ marginTop: '8px', fontSize: '12px', lineHeight: 1.5 }}>
                  <div style={{ color: '#b91c1c' }}>
                    Dépenses réelles : <strong>{formatCurrency(rapport.depensesReelles)}</strong>
                  </div>
                  <div style={{ color: '#1d4ed8' }}>
                    Transferts internes : <strong>{formatCurrency(rapport.transfertsInternes)}</strong>
                  </div>
                </div>
              )}
            </div>

            <div className={styles.statCard}>
              <div className={styles.statLabel}>Solde final</div>
              <div className={styles.statValue} style={{ color: '#2563eb' }}>
                {formatCurrency(rapport.soldeFinal ?? rapport.solde)}
              </div>
              <div className={styles.statSubtext}>
                Solde au {dateDebut} : {formatCurrency(rapport.soldeInitial ?? 0)}
              </div>
              <div className={styles.statSubtext}>
                Flux net de la période : <strong>{formatCurrency(rapport.fluxPeriode ?? 0)}</strong>
              </div>
              <div className={styles.statBadge}>Solde initial inclus</div>
              <div className={styles.statSubtext}>
                {(rapport.soldeFinal ?? rapport.solde) >= 0 ? 'Excédent' : 'Déficit'}
              </div>
            </div>

            <div className={styles.statCard}>
              <div className={styles.statLabel}>Réquisitions</div>
              <div className={styles.statValue} style={{ color: '#f59e0b' }}>
                {rapport.nombreRequisitions}
              </div>
              <div className={styles.statSubtext}>demandes créées</div>
            </div>
          </div>

          {/* Les cartes ci-dessus additionnent les devises (héritage) : cette
              ventilation est la seule lecture exacte en environnement bi-devise.
              Affichée dès qu'une devise est connue, mise en avant si plusieurs. */}
          {(rapport.parDevise?.length ?? 0) > 0 && (
            <div className={styles.tableSection}>
              <h3>
                Détail par devise{multiDevises ? ' (montants non convertis)' : ''}
                {reportDevise !== 'ALL' && multiDevises ? ' — toutes devises, hors filtre' : ''}
              </h3>
              <div className={styles.tableWrapper}>
                <table className={styles.table}>
                  <thead>
                    <tr>
                      <th>Devise</th>
                      <th>Solde initial</th>
                      <th>Encaissements</th>
                      {parDeviseHorsBudget && <th>Encaissements hors budget</th>}
                      <th>Transferts reçus</th>
                      <th>Sorties</th>
                      <th>dont dépenses réelles</th>
                      {parDeviseRetours && <th>Retours en trésorerie</th>}
                      {parDeviseRetours && <th>Sorties nettes</th>}
                      <th>Flux net de la période</th>
                      <th>Solde</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rapport.parDevise.map((ligne: any) => (
                      <tr key={ligne.devise}>
                        <td><strong>{ligne.devise}</strong></td>
                        <td>{formatMoneyDevise(ligne.soldeInitial, ligne.devise)}</td>
                        <td>{formatMoneyDevise(ligne.encaissements, ligne.devise)}</td>
                        {parDeviseHorsBudget && (
                          <td>{formatMoneyDevise(ligne.encaissementsHorsBudget, ligne.devise)}</td>
                        )}
                        <td>{formatMoneyDevise(ligne.entreesInternes, ligne.devise)}</td>
                        <td>{formatMoneyDevise(ligne.sorties, ligne.devise)}</td>
                        <td>{formatMoneyDevise(ligne.depensesReelles, ligne.devise)}</td>
                        {parDeviseRetours && (
                          <td>{formatMoneyDevise(ligne.retoursCaisse, ligne.devise)}</td>
                        )}
                        {parDeviseRetours && (
                          <td>{formatMoneyDevise(ligne.sortiesNettes, ligne.devise)}</td>
                        )}
                        <td>{formatMoneyDevise(ligne.fluxPeriode, ligne.devise)}</td>
                        <td>
                          <strong>{formatMoneyDevise(ligne.solde, ligne.devise)}</strong>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {multiDevises && (
                <p style={{ marginTop: '8px', fontSize: '12px', color: '#6b7280' }}>
                  {reportDevise === 'ALL'
                    ? `Les totaux affichés plus haut cumulent ${devisesPresentes.join(
                        ' et '
                      )} sans conversion : s'y référer devise par devise.`
                    : `Vue ${reportDevise} : les totaux et graphiques ci-dessus ne comptent que cette devise. Les mouvements ${devisesPresentes
                        .filter((d) => d !== reportDevise)
                        .join(' et ')} figurent dans ce tableau uniquement.`}
                </p>
              )}
            </div>
          )}

          <div className={styles.chartsGrid}>
            <div className={`${styles.chartCard} ${styles.dailyChartCard}`}>
              <h3>Flux journaliers</h3>
              <p className={styles.dailyFormula}>
                Encaissements (hors budget compris) + transferts reçus + retours en trésorerie − sorties
              </p>
              <div className={styles.dailyChart}>
                {dailyStats.length === 0 && (
                  <div className={styles.dailyEmpty}>Aucune donnée journalière</div>
                )}
                {dailyStats.map((day: any) => {
                  const value = toNumber(day.flux ?? 0)
                  const width = Math.min(100, Math.round((Math.abs(value) / dailyMaxAbs) * 100))
                  return (
                    <div key={day.date} className={styles.dailyRow}>
                      <div className={styles.dailyDate}>{formatReportDate(day.date, 'dd/MM')}</div>
                      <div className={styles.dailyBarWrap}>
                        <div
                          className={`${styles.dailyBar} ${
                            value >= 0 ? styles.dailyBarPositive : styles.dailyBarNegative
                          }`}
                          style={{ width: `${width}%` }}
                        />
                      </div>
                      <div className={styles.dailyValue}>{formatCurrency(value)}</div>
                    </div>
                  )
                })}
              </div>
            </div>

            <div className={styles.chartCard}>
              <h3>Encaissements par poste budgétaire</h3>
              <div className={`${styles.chartContent} ${styles.chartContentScrollable} ${styles.chartRows5}`}>
                {Object.entries(rapport.encaissementsParType || {}).map(([type, montant]: any) => (
                  <div key={type} className={styles.chartItem}>
                    <div className={styles.chartLabel}>{type}</div>
                    <div className={styles.chartValue}>{formatCurrency(montant)}</div>
                  </div>
                ))}
              </div>
            </div>

            <div className={styles.chartCard}>
              <h3>Encaissements par statut</h3>
              <div className={styles.chartContent}>
                {Object.entries(rapport.encaissementsParStatut || {}).map(([statut, count]: any) => (
                  <div key={statut} className={styles.chartItem}>
                    <div className={styles.chartLabel}>
                      {statut === 'non_paye' ? 'Non payé' :
                       statut === 'partiel' ? 'Partiel' :
                       statut === 'complet' ? 'Complet' : 'Avance'}
                    </div>
                    <div className={styles.chartValue}>{count}</div>
                  </div>
                ))}
              </div>
            </div>

            <div className={styles.chartCard}>
              <h3>Encaissements par mode</h3>
              <div className={styles.chartContent}>
                {Object.entries(rapport.encaissementsParMode || {}).map(([mode, montant]: any) => (
                  <div key={mode} className={styles.chartItem}>
                    <div className={styles.chartLabel}>
                      {mode === 'cash' ? 'Cash' : mode === 'mobile_money' ? 'Mobile Money' : 'Opération bancaire'}
                    </div>
                    <div className={styles.chartValue}>{formatCurrency(montant)}</div>
                  </div>
                ))}
              </div>
            </div>

            <div className={styles.chartCard}>
              <h3>Sorties par mode de paiement</h3>
              <div className={styles.chartContent}>
                {Object.entries(rapport.sortiesParMode || {}).map(([mode, montant]: any) => (
                  <div key={mode} className={styles.chartItem}>
                    <div className={styles.chartLabel}>
                      {getSortieModeLabel(mode)}
                    </div>
                    <div className={styles.chartValue}>{formatCurrency(montant)}</div>
                  </div>
                ))}
              </div>
            </div>

            <div className={styles.chartCard}>
              <h3>Réquisitions par statut</h3>
              <div className={styles.chartContent}>
                {Object.entries(rapport.requisitionsParStatut || {}).map(([statut, count]: any) => (
                  <div key={statut} className={styles.chartItem}>
                    <div className={styles.chartLabel}>{statut}</div>
                    <div className={styles.chartValue}>{count}</div>
                  </div>
                ))}
              </div>
            </div>
          </div>

          </>
          )}

          {section === 'encaissements' && (
          <div className={styles.tableSection}>
            <h3>Encaissements</h3>
            <div className={`${styles.tableWrapper} ${styles.tableWrapperScrollable} ${styles.tableRows10}`}>
              <table className={styles.table}>
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>N° Note de débit</th>
                    <th>Client</th>
                    <th>Poste budgétaire</th>
                    <th>Nature du versement</th>
                    <th>Montant payé</th>
                    <th>Reste après versement</th>
                  </tr>
                </thead>
                <tbody>
                  {(rapport.encaissements || []).map((e: any) => (
                    <tr key={e.id}>
                      <td>{formatReportDate(e.date_versement ?? e.date_encaissement)}</td>
                      <td title={e.date_encaissement ? `Note du ${formatReportDate(e.date_encaissement)}` : undefined}>
                        {e.numero_recu}
                      </td>
                      <td>{e.expert_comptable?.nom_denomination || e.client_nom || '-'}</td>
                      <td>{[e.budget_poste_code, e.budget_poste_libelle].filter(Boolean).join(' - ') || '-'}</td>
                      <td>{libelleVersement(e) || '-'}</td>
                      <td>{formatCurrency(montantEncaissement(e))}</td>
                      <td>{e.reste_apres != null ? formatCurrency(toNumber(e.reste_apres)) : '-'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          )}

          {section === 'sorties' && (
          <>
          <div className={styles.tableSection}>
            <h3>Sorties de fonds</h3>
            <div className={`${styles.tableWrapper} ${styles.tableWrapperScrollable} ${styles.tableRows10}`}>
              <table className={styles.table}>
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Référence</th>
                    <th>Réquisition</th>
                    <th>Montant</th>
                    <th>Mode</th>
                  </tr>
                </thead>
                <tbody>
                  {(rapport.sorties || []).map((s: any) => {
                    // Teinte turquoise + libellé explicite : la couleur seule ne
                    // survit ni à l'impression N&B ni au daltonisme.
                    const transfert = estTransfertInterne(s)
                    return (
                      <tr
                        key={s.id}
                        className={transfert ? styles.rowTransfertInterne : undefined}
                        title={transfert ? SENS_TRANSFERT[s.type_sortie] : undefined}
                      >
                        <td>{formatReportDate(s.date_paiement)}</td>
                        <td>{s.reference || '-'}</td>
                        <td>{s.requisition?.numero_requisition || s.requisition_id || '-'}</td>
                        <td>{formatCurrency(s.montant_paye ?? 0)}</td>
                        <td>
                          {transfert ? 'Transfert interne' : getSortieModeLabel(s.mode_paiement)}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </div>

          {(rapport.retours || []).length > 0 && (
            <div className={styles.tableSection}>
              <h3>Retours en trésorerie</h3>
              <div className={`${styles.tableWrapper} ${styles.tableWrapperScrollable} ${styles.tableRows10}`}>
                <table className={styles.table}>
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Référence</th>
                      <th>Motif</th>
                      <th>Sortie d'origine</th>
                      <th>Montant rendu</th>
                      <th>Reste à justifier</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(rapport.retours || []).map((r: any) => (
                      <tr key={r.id}>
                        <td>{formatReportDate(r.date_retour)}</td>
                        <td>{r.reference_numero || '-'}</td>
                        <td>{r.motif || r.type_retour || '-'}</td>
                        <td title={r.sortie_beneficiaire || undefined}>
                          {r.sortie_reference || '-'}
                          {r.sortie_date ? ` du ${formatReportDate(r.sortie_date)}` : ''}
                        </td>
                        <td>{formatCurrency(r.montant ?? 0)}</td>
                        <td>{formatCurrency(r.reste_a_justifier_apres ?? 0)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          </>
          )}

          {section === 'requisitions' && (
          <div className={styles.tableSection}>
            <h3>Réquisitions</h3>
            {aiEnabled ? (
              <div className={styles.docIntelCard}>
                <div className={styles.docHeader}>
                  <div>
                    <div className={styles.docTitle}>RAPPORT DES RÉQUISITIONS DE FONDS</div>
                    <div className={styles.docSub}>Vue intelligence documentaire</div>
                  </div>
                  <div className={styles.docMeta}>
                    {dateDebut} → {dateFin}
                  </div>
                </div>

                {(() => {
                  const items = Array.isArray(rapport.requisitions) ? rapport.requisitions : []
                  const totalMontant = items.reduce((sum: number, r: any) => sum + toNumber(r.montant_total || 0), 0)
                  const totalPayee = items
                    .filter((r: any) => normalizeStatut(r.statut || r.status) === 'PAYEE')
                    .reduce((sum: number, r: any) => sum + toNumber(r.montant_total || 0), 0)
                  const totalRejete = items
                    .filter((r: any) => normalizeStatut(r.statut || r.status) === 'REJETEE')
                    .reduce((sum: number, r: any) => sum + toNumber(r.montant_total || 0), 0)
                  const totalPending = Math.max(0, totalMontant - totalPayee - totalRejete)

                  const rubriqueTotals = new Map<string, number>()
                  items.forEach((r: any) => {
                    const rub = normalizeRubrique(r.poste_budgetaire || '')
                    const key = rub || 'Non classé'
                    rubriqueTotals.set(key, (rubriqueTotals.get(key) || 0) + toNumber(r.montant_total || 0))
                  })
                  const topRubriques = Array.from(rubriqueTotals.entries())
                    .sort((a, b) => b[1] - a[1])
                    .slice(0, 4)

                  const totalSafe = totalMontant || 1
                  const paidPct = (totalPayee / totalSafe) * 100
                  const pendingPct = (totalPending / totalSafe) * 100
                  const rejectedPct = (totalRejete / totalSafe) * 100

                  return (
                    <>
                      <div className={styles.kpiRow}>
                        <div className={styles.kpiCard}>
                          <div className={styles.kpiLabel}>Total</div>
                          <div className={styles.kpiValue}>{formatCurrency(totalMontant)}</div>
                        </div>
                        <div className={styles.kpiCard}>
                          <div className={styles.kpiLabel}>Payé</div>
                          <div className={styles.kpiValue}>{formatCurrency(totalPayee)}</div>
                        </div>
                        <div className={styles.kpiCard}>
                          <div className={styles.kpiLabel}>En attente</div>
                          <div className={styles.kpiValue}>{formatCurrency(totalPending)}</div>
                        </div>
                        <div className={styles.kpiCard}>
                          <div className={styles.kpiLabel}>Rejeté</div>
                          <div className={styles.kpiValue}>{formatCurrency(totalRejete)}</div>
                        </div>
                      </div>

                      <div className={styles.tensionBar}>
                        <div className={styles.tensionPaid} style={{ width: `${paidPct}%` }} />
                        <div className={styles.tensionPending} style={{ width: `${pendingPct}%` }} />
                        <div className={styles.tensionRejected} style={{ width: `${rejectedPct}%` }} />
                      </div>

                      <div className={styles.rubriqueRow}>
                        {topRubriques.map(([label, total]) => (
                          <div key={label} className={styles.rubriqueChip}>
                            <span>{label}</span>
                            <strong>{formatCurrency(total)}</strong>
                          </div>
                        ))}
                      </div>

                      <div className={`${styles.smartList} ${styles.smartListScrollable}`}>
                        {items.map((r: any) => (
                          <div key={r.id} className={styles.smartItem}>
                            <div>
                              <div className={styles.smartTitle}>{r.objet || r.numero_requisition}</div>
                              <div className={styles.smartMeta}>
                                {r.numero_requisition} · {normalizeRubrique(r.poste_budgetaire || 'Non classé')}
                              </div>
                            </div>
                            <div className={styles.smartRight}>
                              <span className={`${styles.statusBadge} ${getStatutTone(r.statut || r.status)}`}>
                                {getStatutLabel(r.statut || r.status)}
                              </span>
                              <div className={styles.smartAmount}>{formatCurrency(r.montant_total || 0)}</div>
                            </div>
                          </div>
                        ))}
                      </div>
                    </>
                  )
                })()}
              </div>
            ) : (
              <div className={styles.alert} role="status">
                Le module IA est désactivé pour cette organisation. Activez-le depuis le cockpit super admin pour
                accéder à la vue intelligente des réquisitions.
              </div>
            )}
            <div className={`${styles.tableWrapper} ${styles.tableWrapperScrollable} ${styles.tableRows10}`}>
              <table className={styles.table}>
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>N° Réquisition</th>
                    <th>Statut</th>
                    <th>Montant</th>
                  </tr>
                </thead>
                <tbody>
                  {(rapport.requisitions || []).map((r: any) => (
                    <tr key={r.id}>
                      <td>{format(new Date(r.created_at), 'dd/MM/yyyy')}</td>
                      <td>{r.numero_requisition}</td>
                      <td>{r.statut || r.status}</td>
                      <td>{formatCurrency(r.montant_total ?? 0)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
          )}
        </>
      )}
      {envoiBureau && (
        <Suspense fallback={null}>
          <EnvoiRapportDialog
            titre={envoiBureau.titre}
            periode={`du ${jourFr(dateDebut)} au ${jourFr(dateFin)}`}
            resume={envoiBureau.resume}
            genererPdf={envoiBureau.genererPdf}
            onClose={() => setEnvoiBureau(null)}
          />
        </Suspense>
      )}
    </div>
  )
}

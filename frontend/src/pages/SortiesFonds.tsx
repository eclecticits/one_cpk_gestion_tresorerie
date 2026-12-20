import { Fragment, useMemo, useState, useEffect, useCallback, useRef } from 'react'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { Search, Printer, Undo2, Ban, Lock, Paperclip, Pencil, Target, FileCheck, FileSpreadsheet, FileText } from 'lucide-react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { apiRequest } from '../lib/apiClient'
import { getBudgetPostes } from '../api/budget'
import { getServicesActifsEnCache } from '../api/services'
import { listComptesBancairesActifsEnCache } from '../api/banques'
import { getPrintSettingsEnCache } from '../api/settings'
import { useAuth } from '../contexts/AuthContext'
import { usePermissions } from '../hooks/usePermissions'
import { useTreeBranchReveal } from '../hooks/useTreeBranchReveal'
import { toNumber } from '../utils/amount'
import { compareBudgetCodes } from '../utils/budgetCode'
import { buildUploadUrl, openUploadUrl } from '../utils/uploads'
import { SortieFonds, ModePaiement, TypeSortieFonds, Service, Requisition, OrdreDecaissement } from '../types'
import { listOrdresDecaissement } from '../api/ordresDecaissement'
import { format } from 'date-fns'
import { downloadExcel } from '../utils/download'
import styles from './SortiesFonds.module.css'
import SortieFondsNotification from '../components/SortieFondsNotification'
import AffecterBudgetModal from '../components/AffecterBudgetModal'
import NatureMouvementBadge from '../components/NatureMouvementBadge'
import ExportAnnulationsToggle from '../components/ExportAnnulationsToggle'
import { estAffectable, libelleFiltreNature, listFondsTiers, type FondsTiersOperation } from '../api/mouvementsHorsBudget'
import { CATEGORIES_SORTIE, natureDuTypeSortie, getTypeSortieLabel, getBeneficiairePlaceholder, getMotifPlaceholder } from '../utils/sortieFondsHelpers'
// jsPDF/jspdf-autotable sont lourds : chargement dynamique au moment de l'action.
type PdfGeneratorSortieModule = typeof import('../utils/pdfGeneratorSortie')
let _pdfGeneratorSortieModulePromise: Promise<PdfGeneratorSortieModule> | null = null
function loadPdfGeneratorSortieModule(): Promise<PdfGeneratorSortieModule> {
  if (!_pdfGeneratorSortieModulePromise) _pdfGeneratorSortieModulePromise = import('../utils/pdfGeneratorSortie')
  return _pdfGeneratorSortieModulePromise
}
const generateSortieFondsPDF: PdfGeneratorSortieModule['generateSortieFondsPDF'] = async (...args) => {
  const mod = await loadPdfGeneratorSortieModule()
  return mod.generateSortieFondsPDF(...args)
}

type PdfGeneratorOrdreDirectModule = typeof import('../utils/pdfGeneratorOrdreDirect')
let _pdfGeneratorOrdreDirectModulePromise: Promise<PdfGeneratorOrdreDirectModule> | null = null
function loadPdfGeneratorOrdreDirectModule(): Promise<PdfGeneratorOrdreDirectModule> {
  if (!_pdfGeneratorOrdreDirectModulePromise) _pdfGeneratorOrdreDirectModulePromise = import('../utils/pdfGeneratorOrdreDirect')
  return _pdfGeneratorOrdreDirectModulePromise
}
const generateOrdreDirectPDF: PdfGeneratorOrdreDirectModule['generateOrdreDirectPDF'] = async (...args) => {
  const mod = await loadPdfGeneratorOrdreDirectModule()
  return mod.generateOrdreDirectPDF(...args)
}
// pdfGeneratorReports tire jspdf (135 ko gz) : import statique ici, c'etait
// 82 % du poids du chunk de cette route pour une action que l'utilisateur ne
// declenche peut-etre jamais. Meme patron que pages/Requisitions.tsx.
type PdfGeneratorReportsModule = typeof import('../utils/pdfGeneratorReports')
let _pdfGeneratorReportsModulePromise: Promise<PdfGeneratorReportsModule> | null = null
function loadPdfGeneratorReportsModule(): Promise<PdfGeneratorReportsModule> {
  if (!_pdfGeneratorReportsModulePromise) _pdfGeneratorReportsModulePromise = import('../utils/pdfGeneratorReports')
  return _pdfGeneratorReportsModulePromise
}
const generateSortiesReportPDF: PdfGeneratorReportsModule['generateSortiesReportPDF'] = async (...args) => {
  const mod = await loadPdfGeneratorReportsModule()
  return mod.generateSortiesReportPDF(...args)
}
import { useToast } from '../hooks/useToast'
import { useConfirm, useConfirmWithInput } from '../contexts/ConfirmContext'
import { useTreasuryLock } from '../hooks/useTreasuryLock'
import { useDebouncedValue } from '../hooks/useDebouncedValue'
import { libelleCompteBancaire } from '../utils/compteBancaire'
import { filtreEspacePdf } from '../utils/espaceTresoreriePdf'
import { useContexteTresorerie } from '../hooks/useContexteTresorerie'
import PageHeader from '../components/PageHeader'
import CaisseSessionBanner from '../components/CaisseSessionBanner'
import { listCaissesEnCache, type Caisse } from '../api/caisses'
import RetourCaisseModal, { RetourSortieSource } from '../components/RetourCaisseModal'
import BeneficiaireIdentification, { BENEFICIAIRE_VIDE, payloadBeneficiaire, saisieDepuis, type BeneficiaireSaisie } from '../components/BeneficiaireIdentification'
import JustificatifModal, { JustificatifBadge, justificatifAttendu, justificatifConsultable } from '../components/JustificatifModal'
import JustificatifsEnAttente from '../components/JustificatifsEnAttente'
import { listerJustificatifsEnAttente, regleJustificatif } from '../api/justificatifs'
import justifStyles from '../components/Justificatif.module.css'
import ProjetActiviteSelect from '../components/ProjetActiviteSelect'
import {
  SortieSection,
  SortieSectionNav,
  SortieSummaryPanel,
} from '../components/sorties/SortieFondsUi'

interface SortiesFondsProps {
  /** Intégrée à l'espace Trésorerie : ni en-tête ni bandeau de session, que l'espace porte. */
  embedded?: boolean
}

export default function SortiesFonds({ embedded = false }: SortiesFondsProps = {}) {
  const { user } = useAuth()
  // Antidater une opération de caisse revient à en réécrire la chronologie :
  // réservé au super administrateur, le serveur applique la même règle.
  const peutAntidater = (user?.role || '').toLowerCase() === 'super_admin'
  const { hasPermission, loading: permissionsLoading } = usePermissions()
  // La caisse ne voit que ce qui sort de la caisse : sans cette permission,
  // aucune sortie par banque, ni approvisionnement (il débite la banque). Le
  // serveur applique la même règle ; ici on n'offre pas ce qu'il refuserait.
  const voitLaBanque = hasPermission('sorties_fonds_banque')
  const { notifyError, notifySuccess, notifyWarning, notifyInfo } = useToast()
  const confirm = useConfirm()
  const confirmWithInput = useConfirmWithInput()
  const location = useLocation()
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const isCreatePage = location.pathname.endsWith('/nouvelle')
  // Dans l'espace Trésorerie (/tresorerie/caisse ou /banque), la liste est
  // l'espace lui-même et la création s'ouvre sous lui : on y revient ensuite.
  const dansEspace = location.pathname.startsWith('/tresorerie/')
  // Liste : /tresorerie/caisse/1/sorties ; création : la même suivie de /nouvelle.
  const listPath = dansEspace
    ? location.pathname.replace(/\/nouvelle$/, '')
    : '/sorties-fonds'
  const createPath = `${listPath}/nouvelle`
  // Raccourci vers une sortie d'un type donné, dans le contexte courant.
  const lienNouvelleSortie = (type: string) => {
    const params = new URLSearchParams(location.search)
    params.set('type_sortie', type)
    return `${createPath}?${params.toString()}`
  }
  // Posé par le tableau de bord (« À régulariser ») : un encours n'a pas de
  // période, la liste l'affiche donc sans borne de dates tant qu'il est actif.
  const natureParam = (searchParams.get('nature_mouvement') || '').toUpperCase()
  // Espace Caisse : une caisse précise ; espace Banque : un compte précis.
  const {
    canal: workspaceCanal,
    compteId: workspaceCompteId,
    caisseId: workspaceCaisseId,
    tous: vueEnsemble,
  } = useContexteTresorerie()
  // Les types de sortie se lisent depuis la poche d'où sort l'argent : un
  // versement à la banque sort de la caisse, un approvisionnement de la caisse
  // sort de la banque. Dans un espace, on ne propose que ce qui en sort.
  const typeOffert = (type: { value: string }) => {
    if (type.value === 'approvisionnement_caisse') return voitLaBanque && workspaceCanal !== 'CAISSE'
    if (type.value === 'versement_banque') return workspaceCanal !== 'BANQUE'
    return true
  }
  // D'où une sortie peut partir ici : la poche de l'espace ouvert (caisse ou
  // compte bancaire), sinon la caisse pour qui ne voit pas la banque. Une
  // réquisition ou une tranche réglée ailleurs ne se paie pas depuis cet
  // espace : sans cela, son règlement imposé faisait basculer la sortie, et
  // l'espace Banque payait une réquisition en espèces (et inversement).
  const canalAutorise: 'CAISSE' | 'BANQUE' | null =
    workspaceCanal === 'CAISSE' || workspaceCanal === 'BANQUE' ? workspaceCanal : voitLaBanque ? null : 'CAISSE'
  const compteAutorise = workspaceCanal === 'BANQUE' && workspaceCompteId ? String(workspaceCompteId) : null
  // Déclaré au serveur avec chaque sortie : il refuse ce qui débiterait une autre poche.
  const espaceDeclare = {
    espace_canal: workspaceCanal === 'CAISSE' || workspaceCanal === 'BANQUE' ? workspaceCanal : null,
    espace_compte_bancaire_id: compteAutorise ? Number(compteAutorise) : null,
    espace_caisse_id: workspaceCanal === 'CAISSE' && workspaceCaisseId ? Number(workspaceCaisseId) : null,
  }
  const reglementPayableIci = (canal: string, compteBancaireId?: number | string | null) => {
    if (!canalAutorise) return true
    if (canal !== canalAutorise) return false
    if (canal === 'BANQUE' && compteAutorise && compteBancaireId != null && String(compteBancaireId) !== compteAutorise) {
      return false
    }
    return true
  }
  const serviceParam = searchParams.get('service_id')
  const typeSortieParam = searchParams.get('type_sortie')
  const fondsTiersOperationParam = searchParams.get('fonds_tiers_operation_id')
  const queryClient = useQueryClient()
  const [showForm, setShowForm] = useState(false)
  // Bon non payé qu'on reprend : son identifiant tant que le formulaire sert à
  // le corriger, `null` quand il sert à créer une sortie.
  const [brouillonEnEdition, setBrouillonEnEdition] = useState<string | null>(null)
  const [budgetLines, setBudgetPostes] = useState<any[]>([])
  const [submitting, setSubmitting] = useState(false)
  const idempotencyAttempt = useRef<{ key: string; fingerprint: string } | null>(null)
  // Un export bascule en asynchrone (202) peut demander plusieurs dizaines de
  // secondes. Sans cet état, le bouton reste identique pendant toute l'attente
  // et l'utilisateur reclique : le serveur refuse au sixième job actif (429)
  // après en avoir créé cinq pour un seul fichier voulu.
  const [exportExcelEnCours, setExportExcelEnCours] = useState(false)
  const [showSuccessNotification, setShowSuccessNotification] = useState(false)
  const [lastCreatedSortie, setLastCreatedSortie] = useState<any>(null)
  const [retourModalSortie, setRetourModalSortie] = useState<RetourSortieSource | null>(null)
  const [printSettings, setPrintSettings] = useState<any | null>(null)
  const [pageSize, setPageSize] = useState(50)
  const [page, setPage] = useState(1)

  const today = useMemo(() => format(new Date(), 'yyyy-MM-dd'), [])
  // Par défaut, la liste couvre le mois en cours (du 1er au jour même) pour que
  // l'historique récent soit visible d'emblée.
  const startOfMonth = useMemo(() => {
    const d = new Date()
    return format(new Date(d.getFullYear(), d.getMonth(), 1), 'yyyy-MM-dd')
  }, [])
  const [dateDebut, setDateDebut] = useState(startOfMonth)
  const [dateFin, setDateFin] = useState(today)
  const [pendingDateDebut, setPendingDateDebut] = useState(startOfMonth)
  const [pendingDateFin, setPendingDateFin] = useState(today)

  const applyDateFilters = useCallback(() => {
    setDateDebut(pendingDateDebut)
    setDateFin(pendingDateFin)
    setPage(1)
  }, [pendingDateDebut, pendingDateFin])

  const hasPendingDateFilters = pendingDateDebut !== dateDebut || pendingDateFin !== dateFin
  
  const [filterType, setFilterType] = useState<string>('')
  const [filterModePaiement, setFilterModePaiement] = useState<string>('')
  const [filterStatut, setFilterStatut] = useState<string>('')
  // Les sorties et retours annulés restent dans le classeur pour la trace,
  // hors totaux ; décoché, l'export ne porte que les validés.
  const [exportAvecAnnulations, setExportAvecAnnulations] = useState(true)
  const [filterNumeroRequisition, setFilterNumeroRequisition] = useState('')
  // N° de sortie (PAY-…) ou de retour, ou référence externe. Une sortie et ses
  // retours se trouvent ensemble.
  const [filterNumero, setFilterNumero] = useState('')
  const numeroSaisi = useDebouncedValue(filterNumero.trim())
  const numeroRecherche = numeroSaisi.length >= 3 ? numeroSaisi : ''
  const numeroTropCourt = filterNumero.trim().length > 0 && filterNumero.trim().length < 3
  // Un numéro désigne une pièce précise : la chercher dans la seule période
  // affichée (le mois en cours par défaut) la rendrait introuvable dès le
  // mois suivant. Pendant une recherche par numéro, les dates ne bornent rien.
  const periodeDebut = numeroRecherche ? '' : dateDebut
  const periodeFin = numeroRecherche ? '' : dateFin
  const [budgetSearch, setBudgetSearch] = useState('')
  const [showBudgetDropdown, setShowBudgetDropdown] = useState(false)
  const [expandedBudgetIds, setExpandedBudgetIds] = useState<Set<number>>(() => new Set())
  const [rubriqueLocked, setRubriqueLocked] = useState(false)
  const [rubriqueLockMessage, setRubriqueLockMessage] = useState('')
  // Nombre de postes budgétaires distincts portés par la réquisition sélectionnée.
  // Au-delà de 1, l'imputation est répartie par le serveur au prorata des lignes :
  // la caisse n'a aucun poste à choisir.
  const [requisitionPostesCount, setRequisitionPostesCount] = useState(0)
  const [serviceLocked, setServiceLocked] = useState(false)
  const [serviceLockMessage, setServiceLockMessage] = useState('')
  // La caisse d'où sort l'argent (ou qui reçoit l'approvisionnement) : imposée
  // par l'espace Caisse, sinon choisie, la caisse par défaut d'abord.
  const [caisses, setCaisses] = useState<Caisse[]>([])
  // Un approvisionnement ouvert par la fenêtre Transfert nomme la caisse qui reçoit.
  const [caisseChoisie, setCaisseChoisie] = useState<string>(
    () => workspaceCaisseId || (typeSortieParam === 'approvisionnement_caisse' ? searchParams.get('caisse_destination_id') || '' : ''),
  )
  useEffect(() => {
    let actif = true
    listCaissesEnCache()
      .then((items) => {
        if (!actif) return
        setCaisses(items)
        setCaisseChoisie((prev) => prev || String(items.find((c) => c.is_default)?.id ?? items[0]?.id ?? ''))
      })
      .catch(() => {})
    return () => {
      actif = false
    }
  }, [])
  const { isCaisseClosed: isCashClosed } = useTreasuryLock(caisseChoisie ? Number(caisseChoisie) : null)
  const [comptesBancaires, setComptesBancaires] = useState<any[]>([])
  const [filteredComptes, setFilteredComptes] = useState<any[]>([])
  const [annexesModal, setAnnexesModal] = useState<
    null | { title: string; items: { label: string; url: string }[] }
  >(null)

  const [ordresAutorises, setOrdresAutorises] = useState<OrdreDecaissement[]>([])
  const [loadingOrdres, setLoadingOrdres] = useState(false)
  const [ordresDirects, setOrdresDirects] = useState<OrdreDecaissement[]>([])
  const [loadingOrdresDirects, setLoadingOrdresDirects] = useState(false)
  // Projet facultatif d'une sortie sans réquisition ('' = aucun). Une sortie
  // qui paie une réquisition suit le projet de la réquisition.
  const [projetActiviteId, setProjetActiviteId] = useState('')
  const [formData, setFormData] = useState({
    type_sortie: 'requisition' as TypeSortieFonds,
    requisition_id: '',
    ordre_decaissement_id: '',
    montant_paye: '',
    date_paiement: format(new Date(), 'yyyy-MM-dd'),
    mode_paiement: 'cash' as ModePaiement,
    reference: '',
    devise: 'USD',
    canal: 'CAISSE',
    compte_bancaire_id: '',
    commentaire: '',
    motif: '',
    rubrique_code: '',
    budget_poste_id: '',
    service_id: '',
    beneficiaire: '',
    piece_justificative: '',
    fonds_tiers_operation_id: '',
  })

  // Le contexte de l'espace Trésorerie fixe la source de la nouvelle sortie.
  // Les anciennes URL sans contexte gardent le parcours historique.
  useEffect(() => {
    if (!workspaceCanal) return
    setFormData((prev) => ({
      ...prev,
      canal: workspaceCanal,
      compte_bancaire_id: workspaceCompteId,
      mode_paiement: workspaceCanal === 'BANQUE' && prev.mode_paiement === 'cash' ? 'virement' : workspaceCanal === 'CAISSE' ? 'cash' : prev.mode_paiement,
    }))
  }, [workspaceCanal, workspaceCompteId])
  const [justificatifFiles, setJustificatifFiles] = useState<File[]>([])
  // Qui reçoit l'argent et comment le joindre : il est prévenu de la remise.
  const [beneficiaireSaisie, setBeneficiaireSaisie] = useState<BeneficiaireSaisie>(BENEFICIAIRE_VIDE)
  // Le caissier dit, au paiement, si une pièce doit être rapportée sous 48 h.
  // La case est proposée cochée pour les postes désignés dans les paramètres ;
  // dès qu'il y touche, sa décision n'est plus recalculée.
  const [justificatifRequis, setJustificatifRequis] = useState(false)
  const [justificatifTouche, setJustificatifTouche] = useState(false)
  const [justificatifSortie, setJustificatifSortie] = useState<SortieFonds | null>(null)
  const [attenteOuverte, setAttenteOuverte] = useState(false)
  // Fonds encore à reverser : chargés à la demande, quand on choisit ce type.
  const [fondsTiersOuverts, setFondsTiersOuverts] = useState<FondsTiersOperation[]>([])
  const [chargementFondsTiers, setChargementFondsTiers] = useState(false)
  // Une liste vide et une liste qu'on n'a pas pu lire ne disent pas la même
  // chose : la première demande d'enregistrer l'encaissement, la seconde de
  // regarder les droits ou le réseau. Les confondre envoyait la caissière
  // chercher une saisie déjà faite.
  const [erreurFondsTiers, setErreurFondsTiers] = useState<string | null>(null)
  // Sortie payée hors budget dont on décide l'imputation.
  const [affectationSortie, setAffectationSortie] = useState<SortieFonds | null>(null)

  const resolveSelectableCompteId = useCallback(
    (accounts: any[], canal: string, currentId: string) => {
      const current = accounts.find((compte) => String(compte.id) === String(currentId))
      if (current) return String(current.id)
      if (String(canal).toUpperCase() === 'CAISSE') {
        return accounts.length > 0 ? String(accounts[0].id) : ''
      }
      return accounts.length === 1 ? String(accounts[0].id) : ''
    },
    []
  )

  const userServiceIds = useMemo(() => {
    if (user?.service_ids && user.service_ids.length > 0) return user.service_ids
    if (user?.service_id) return [user.service_id]
    return []
  }, [user?.service_ids, user?.service_id])

  const isServiceUser = useMemo(() => {
    return userServiceIds.length > 0 && user?.role !== 'admin' && user?.role !== 'super_admin'
  }, [userServiceIds, user?.role])
  const defaultServiceId = useMemo(() => {
    if (serviceParam) return serviceParam
    if (isServiceUser && userServiceIds.length === 1) return String(userServiceIds[0])
    return ''
  }, [serviceParam, isServiceUser, userServiceIds])
  const isServiceLockedByContext = Boolean(serviceParam) || (isServiceUser && userServiceIds.length === 1)

  const openAnnexesModal = (items: { label: string; url: string }[], title: string) => {
    if (!items || items.length === 0) {
      notifyWarning('Justificatifs', 'Aucun justificatif trouvé pour cette sortie.')
      return
    }
    setAnnexesModal({ title, items })
  }

  const getAnnexesList = (sortie: any): string[] => {
    const annexes = sortie?.annexes
    // Les justificatifs rapportés après le paiement se consultent avec les
    // annexes : c'est là qu'on cherche les pièces d'une sortie.
    const justificatifs: string[] = Array.isArray(sortie?.justificatif_pieces) ? sortie.justificatif_pieces : []
    if (Array.isArray(annexes)) {
      return [...annexes, ...justificatifs]
    }
    if (typeof annexes === 'string' && annexes.trim()) {
      return [annexes, ...justificatifs]
    }
    return justificatifs
  }

  const openAnnexesForSortie = async (sortie: any) => {
    const annexes = getAnnexesList(sortie)
    if (annexes.length > 0) {
      const items = annexes.map((file) => {
        const name = file.split(/[\\/]/).pop() || file
        const normalized = file.startsWith('/uploads/')
          ? file
          : `/uploads/sorties-fonds/annexes/${name}`
        return {
          label: name,
          url: buildUploadUrl(normalized)
        }
      })
      openAnnexesModal(items, 'Justificatifs de la sortie')
      return
    }

    if (!sortie?.requisition_id) {
      notifyWarning('Justificatifs', 'Aucun justificatif trouvé pour cette sortie.')
      return
    }

    try {
      const annexesRes = await apiRequest<any[]>(
        'GET',
        `/requisitions/${sortie.requisition_id}/annexes`
      )
      const items = (annexesRes || []).map((annexe: any) => {
        const filePath = annexe?.file_path || annexe?.filename || 'annexe'
        const label = annexe?.filename || filePath
        const normalized = filePath.startsWith('/uploads/') ? filePath : `/uploads/${filePath}`
        return {
          label,
          url: buildUploadUrl(normalized)
        }
      })
      openAnnexesModal(items, 'Justificatifs de la réquisition')
    } catch (error) {
      console.error('Error loading requisition annexes:', error)
      notifyError('Erreur', 'Impossible de charger les justificatifs de la réquisition.')
    }
  }

  const sortiesFondsQueryKey = [
    'sorties-fonds',
    periodeDebut,
    periodeFin,
    filterType,
    filterModePaiement,
    filterStatut,
    filterNumeroRequisition,
    numeroRecherche,
    natureParam,
    pageSize,
    page,
    workspaceCanal,
    workspaceCompteId,
    workspaceCaisseId,
  ] as const

  const sortiesQuery = useQuery({
    queryKey: sortiesFondsQueryKey,
    queryFn: async () => {
      const [sortiesRes, reqRes, servicesRes] = await Promise.all([
        apiRequest<any>('GET', '/sorties-fonds', {
          params: {
            include: 'requisition',
            date_debut: natureParam ? undefined : periodeDebut || undefined,
            date_fin: natureParam ? undefined : periodeFin || undefined,
            type_sortie: filterType,
            mode_paiement: filterModePaiement,
            canal: workspaceCanal || undefined,
            compte_bancaire_id: workspaceCompteId || undefined,
            caisse_id: workspaceCaisseId || undefined,
            statut: filterStatut,
            requisition_numero: filterNumeroRequisition,
            numero: numeroRecherche || undefined,
            nature_mouvement: natureParam || undefined,
            order: 'created_at.desc',
            limit: pageSize,
            offset: (page - 1) * pageSize,
            include_summary: true,
          }
        }),
        apiRequest('GET', '/requisitions', {
          params: {
            status_in: 'APPROUVEE,EN_DECAISSEMENT',
            include: 'demandeur,validateur,approbateur,examinateur',
            limit: 300
          }
        }),
        getServicesActifsEnCache(),
      ])

      const sortiesItems = (Array.isArray(sortiesRes) ? sortiesRes : (sortiesRes?.items ?? [])) as SortieFonds[]
      const totalCount = typeof sortiesRes?.total === 'number' ? sortiesRes.total : sortiesItems.length
      const totalMontantSorties = sortiesRes?.total_montant_paye !== undefined
        ? toNumber(sortiesRes.total_montant_paye ?? 0)
        : sortiesItems.reduce((sum, s) => sum + toNumber(s.montant_paye || 0), 0)

      const transfertTypes = ['versement_banque', 'approvisionnement_caisse']
      let totalDepensesReelles: number
      let totalTransfertsInternes: number
      // Net signé des transferts, positif quand l'argent est allé de la caisse
      // vers la banque. Un versement contre-passé compte deux mouvements : le
      // volume vaut le double, le net vaut zéro. C'est le net qui dit que la
      // trésorerie n'a pas bougé.
      let netTransfertsInternes: number
      if (sortiesRes?.total_depenses_reelles !== undefined) {
        totalDepensesReelles = toNumber(sortiesRes.total_depenses_reelles ?? 0)
        totalTransfertsInternes = toNumber(sortiesRes.total_transferts_internes ?? 0)
        netTransfertsInternes = toNumber(sortiesRes.total_transferts_internes_net ?? 0)
      } else {
        totalTransfertsInternes = sortiesItems
          .filter((s) => transfertTypes.includes(String((s as any).type_sortie)))
          .reduce((sum, s) => sum + toNumber(s.montant_paye || 0), 0)
        totalDepensesReelles = sortiesItems
          .filter((s) => !transfertTypes.includes(String((s as any).type_sortie)))
          .reduce((sum, s) => sum + toNumber(s.montant_paye || 0), 0)
        netTransfertsInternes = sortiesItems.reduce((sum, s) => {
          const type = String((s as any).type_sortie)
          if (type === 'versement_banque') return sum + toNumber(s.montant_paye || 0)
          if (type === 'approvisionnement_caisse') return sum - toNumber(s.montant_paye || 0)
          return sum
        }, 0)
      }

      const requisitionsItems = Array.isArray(reqRes) ? reqRes : (reqRes as any)?.items ?? []
      const allowedStatuses = new Set(['APPROUVEE', 'EN_DECAISSEMENT'])
      const cancelledRequisitionIds = new Set(
        (sortiesItems as any[])
          .filter((s) => String((s as any)?.statut || '').toUpperCase() === 'ANNULEE' && (s as any)?.requisition_id)
          .map((s) => String((s as any).requisition_id))
      )
      const requisitionsApprouvees = (requisitionsItems as any[]).filter((r) => {
        const statusValue = (r as any).status ?? (r as any).statut
        if (!statusValue || !allowedStatuses.has(String(statusValue))) return false
        // Les réquisitions à décaissement progressif restent payables tranche
        // par tranche, même si une sortie liée a été annulée.
        if ((r as any).decaissement_progressif) return true
        const reqId = (r as any)?.id ? String((r as any).id) : ''
        return reqId ? !cancelledRequisitionIds.has(reqId) : true
      }) as Requisition[]

      // Retours en caisse : ils viennent en diminution de la dépense. L'API les
      // expose à part pour que l'écran affiche brut / retours / net et se
      // rapproche de l'export Excel, dont le total est net.
      const totalRetoursCaisse = toNumber(sortiesRes?.total_retours_caisse ?? 0)
      const totalDepensesNettes = sortiesRes?.total_depenses_nettes !== undefined
        ? toNumber(sortiesRes.total_depenses_nettes ?? 0)
        : totalDepensesReelles - totalRetoursCaisse

      return {
        sorties: sortiesItems,
        requisitionsApprouvees,
        services: (Array.isArray(servicesRes) ? servicesRes : []) as Service[],
        totalCount,
        totalMontantSorties,
        totalDepensesReelles,
        totalTransfertsInternes,
        netTransfertsInternes,
        totalRetoursCaisse,
        totalDepensesNettes,
      }
    },
  })

  const sorties = sortiesQuery.data?.sorties ?? []
  const requisitionsApprouvees = sortiesQuery.data?.requisitionsApprouvees ?? []
  const services = sortiesQuery.data?.services ?? []
  // Le squelette pleine page ne couvre que le PREMIER chargement d'une clé.
  // Branché sur isFetching, il remplaçait la page à chaque rechargement — à
  // l'ouverture de « Nouvelle sortie » dès que le cache avait 30 s, après une
  // reconnexion réseau, après une invalidation — et démontait au passage le
  // formulaire en cours de saisie, dont le contenu était perdu. Les
  // rechargements se font désormais en arrière-plan, sur les données en cache.
  const loading = sortiesQuery.isPending
  const totalCount = sortiesQuery.data?.totalCount ?? 0
  const totalMontantSorties = sortiesQuery.data?.totalMontantSorties ?? 0
  const totalDepensesReelles = sortiesQuery.data?.totalDepensesReelles ?? 0
  const totalTransfertsInternes = sortiesQuery.data?.totalTransfertsInternes ?? 0
  const netTransfertsInternes = sortiesQuery.data?.netTransfertsInternes ?? 0
  const totalRetoursCaisse = sortiesQuery.data?.totalRetoursCaisse ?? 0
  const totalDepensesNettes = sortiesQuery.data?.totalDepensesNettes ?? 0

  // Retours en trésorerie de la période, chacun à SA date. Ils vivent dans une
  // autre table que les sorties : le tableau n'en montrait que le total, alors
  // que l'export Excel les listait. La sortie d'origine n'est pas modifiée ;
  // la ligne de retour la rappelle. Même règle d'application que le total
  // renvoyé par /sorties-fonds : un filtre propre aux sorties (type, mode,
  // statut autre que validé) ne s'applique pas à un retour.
  const retoursApplicables =
    !filterType && !filterModePaiement && (!filterStatut || ['VALIDE', 'ALL'].includes(String(filterStatut).toUpperCase()))
  const retoursQuery = useQuery({
    queryKey: ['sorties-fonds', 'retours', periodeDebut, periodeFin, numeroRecherche, retoursApplicables],
    enabled: retoursApplicables,
    queryFn: async () => {
      const res = await apiRequest<any>('GET', '/reports/retours', {
        params: {
          date_debut: periodeDebut || undefined,
          date_fin: periodeFin || undefined,
          numero: numeroRecherche || undefined,
        },
      })
      return (Array.isArray(res) ? res : []) as any[]
    },
  })
  const retoursPeriode = retoursApplicables ? retoursQuery.data ?? [] : []

  const invalidateSortiesFonds = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: ['sorties-fonds'] })
  }, [queryClient])

  // Même racine de clé que la liste : toute invalidation des sorties la recharge.
  const attenteQuery = useQuery({
    queryKey: ['sorties-fonds', 'justificatifs-en-attente'],
    queryFn: listerJustificatifsEnAttente,
    enabled: !isCreatePage,
  })
  const justificatifsEnAttente = attenteQuery.data ?? []
  const justificatifsEnRetard = justificatifsEnAttente.filter((s) => s.justificatif_statut === 'EN_RETARD').length

  useEffect(() => {
    const loadComptes = async () => {
      try {
        const res = await listComptesBancairesActifsEnCache()
        setComptesBancaires(Array.isArray(res) ? res : [])
      } catch {
        setComptesBancaires([])
      }
    }
    loadComptes()
  }, [])

  // Réglages « workflow budgétaire » : ils décident si un dépassement est
  // bloquant et pour qui (cf. _can_force_budget_overrun côté API).
  useEffect(() => {
    getPrintSettingsEnCache()
      .then(setPrintSettings)
      .catch(() => setPrintSettings(null))
  }, [])

  const canForceBudgetOverrun = useMemo(() => {
    if (!printSettings) return false
    if (!printSettings.budget_block_overrun) return true
    const roles = String(printSettings.budget_force_roles || '')
      .split(',')
      .map((r) => r.trim().toLowerCase())
      .filter(Boolean)
    return Boolean(user?.role) && roles.includes(String(user?.role).toLowerCase())
  }, [printSettings, user?.role])

  // Ordre exécuté par cette sortie (tranche progressive ou sortie directe) : il
  // porte la décision ferme du volet, donc aussi le compte d'où l'argent part.
  const selectedOrdre = useMemo(() => {
    const oid = formData.ordre_decaissement_id
    if (!oid) return null
    return (
      ordresDirects.find((o) => String(o.id) === String(oid)) ||
      ordresAutorises.find((o) => String(o.id) === String(oid)) ||
      null
    )
  }, [formData.ordre_decaissement_id, ordresDirects, ordresAutorises])
  const compteImposeParOrdre =
    selectedOrdre?.compte_bancaire_id != null ? String(selectedOrdre.compte_bancaire_id) : ''
  // La caisse désignée par l'ordre s'impose, comme son compte bancaire.
  const caisseImposeeParOrdre =
    selectedOrdre?.caisse_id != null && String(selectedOrdre.canal || 'CAISSE').toUpperCase() === 'CAISSE'
      ? String(selectedOrdre.caisse_id)
      : ''
  useEffect(() => {
    if (caisseImposeeParOrdre) setCaisseChoisie(caisseImposeeParOrdre)
  }, [caisseImposeeParOrdre])
  // Sortie directe programmée : le projet choisi à la programmation est
  // proposé, la caisse peut encore le changer. Ne se rejoue qu'au changement
  // d'ordre, pour ne pas écraser un choix fait ensuite.
  const projetOrdreDirect = formData.type_sortie === 'sortie_directe' ? selectedOrdre?.project_activity_id : undefined
  const projetHeriteDeLOrdre = Boolean(
    selectedOrdre && String(projetOrdreDirect ?? '') === projetActiviteId,
  )
  useEffect(() => {
    if (formData.type_sortie !== 'sortie_directe' || !selectedOrdre) return
    setProjetActiviteId(projetOrdreDirect != null ? String(projetOrdreDirect) : '')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedOrdre?.id, projetOrdreDirect])
  const compteBancaireLabel = useCallback(
    (compteId: unknown) => {
      const compte = comptesBancaires.find((c) => String(c.id) === String(compteId))
      if (!compte) return `Compte #${compteId}`
      const source = String(compte.account_type || 'BANK').toUpperCase() === 'CASH'
        ? 'Caisse'
        : compte.banque?.nom || 'Banque'
      return `${source} - ${compte.intitule} (${compte.devise})`
    },
    [comptesBancaires]
  )

  useEffect(() => {
    const devise = String(formData.devise || 'USD').toUpperCase()
    // Approvisionnement caisse : c'est le compte bancaire source qui impose la
    // devise (une même banque peut avoir un compte USD et un compte CDF), on ne
    // filtre donc pas la liste sur la devise du formulaire.
    const filtreDevise = formData.type_sortie === 'approvisionnement_caisse'
      ? () => true
      : (compte: any) => String(compte.devise || '').toUpperCase() === devise
    const banqueComptes = comptesBancaires.filter(
      (compte) =>
        filtreDevise(compte) &&
        String(compte.account_type || 'BANK').toUpperCase() === 'BANK'
    )
    const caisseComptes = comptesBancaires.filter(
      (compte) =>
        filtreDevise(compte) &&
        String(compte.account_type || 'BANK').toUpperCase() === 'CASH'
    )
    // Versement à la banque : la caisse est la source, le compte sélectionné
    // est la banque de destination (type BANK).
    const wantBanque = formData.canal === 'BANQUE' || formData.type_sortie === 'versement_banque'
    const next = wantBanque ? banqueComptes : caisseComptes
    setFilteredComptes(next)
    // Compte verrouillé par l'ordre : il n'est pas « choisi » parmi une liste,
    // il est subi. Le recalcul automatique n'a donc pas à y toucher.
    if (compteImposeParOrdre) return
    const canalForPick = formData.type_sortie === 'versement_banque' ? 'BANQUE' : formData.canal
    const nextCompteId = workspaceCompteId || resolveSelectableCompteId(next, canalForPick, formData.compte_bancaire_id)
    if (String(nextCompteId) !== String(formData.compte_bancaire_id || '')) {
      setFormData((prev) => ({
        ...prev,
        compte_bancaire_id: nextCompteId,
      }))
    }
  }, [formData.devise, formData.canal, formData.type_sortie, formData.compte_bancaire_id, comptesBancaires, resolveSelectableCompteId, compteImposeParOrdre, workspaceCompteId])

  // Approvisionnement caisse : la devise de la sortie suit celle du compte
  // bancaire source retenu (retrait d'espèces sur ce compte précis).
  useEffect(() => {
    if (formData.type_sortie !== 'approvisionnement_caisse') return
    if (!formData.compte_bancaire_id) return
    const compte = comptesBancaires.find(
      (c) => String(c.id) === String(formData.compte_bancaire_id)
    )
    const deviseCompte = String(compte?.devise || '').toUpperCase()
    if (deviseCompte && deviseCompte !== String(formData.devise || '').toUpperCase()) {
      setFormData((prev) => ({ ...prev, devise: deviseCompte }))
    }
  }, [formData.type_sortie, formData.compte_bancaire_id, formData.devise, comptesBancaires])

  useEffect(() => {
    // Les transferts caisse/banque restent en espèces : ne pas basculer. Sans
    // la banque, rien vers quoi basculer : la caisse fermée bloque la sortie.
    if (
      voitLaBanque &&
      isCashClosed &&
      formData.mode_paiement === 'cash' &&
      formData.type_sortie !== 'versement_banque' &&
      formData.type_sortie !== 'approvisionnement_caisse'
    ) {
      setFormData((prev) => ({ ...prev, mode_paiement: 'virement' }))
    }
  }, [voitLaBanque, isCashClosed, formData.mode_paiement, formData.type_sortie])

  const loadBudgetLines = useCallback(async (serviceId: number | null) => {
    if (isServiceUser && !serviceId) {
      setBudgetPostes([])
      return
    }
    if (isServiceUser || serviceId) {
      const res = await apiRequest<any>('GET', '/budget/lines/autorisees', {
        params: {
          type: 'DEPENSE',
          active: true,
          service_id: serviceId ?? undefined,
        },
      })
      setBudgetPostes(res?.lignes ?? [])
      return
    }
    const budgetRes = await getBudgetPostes({ type: 'DEPENSE', active: true })
    setBudgetPostes(budgetRes?.postes ?? [])
  }, [isServiceUser])

  useEffect(() => {
    if (defaultServiceId && !formData.service_id) {
      setFormData((prev) => ({ ...prev, service_id: defaultServiceId }))
    }
  }, [defaultServiceId, formData.service_id])

  useEffect(() => {
    if (serviceParam && formData.service_id !== serviceParam) {
      setFormData((prev) => ({ ...prev, service_id: serviceParam }))
    }
  }, [serviceParam, formData.service_id])

  useEffect(() => {
    const resolvedServiceId = formData.service_id ? Number(formData.service_id) : null
    const serviceIdForBudget = isServiceUser
      ? resolvedServiceId ?? (userServiceIds.length === 1 ? userServiceIds[0] : null)
      : resolvedServiceId
    loadBudgetLines(serviceIdForBudget)
    setFormData((prev) => (prev.budget_poste_id ? { ...prev, budget_poste_id: '' } : prev))
    setBudgetSearch((prev) => (prev ? '' : prev))
  }, [formData.service_id, isServiceUser, userServiceIds, loadBudgetLines])

  useEffect(() => {
    setPage(1)
  }, [dateDebut, dateFin, filterType, filterModePaiement, filterStatut, filterNumeroRequisition, numeroRecherche, pageSize])

  const totalPages = Math.max(1, Math.ceil(totalCount / pageSize))
  const safePage = Math.min(page, totalPages)

  useEffect(() => {
    if (page > totalPages) {
      setPage(totalPages)
    }
  }, [page, totalPages])

  const sortiesList = Array.isArray(sorties) ? sorties : []
  // Seules les réquisitions réglées depuis cette poche : par la caisse dans
  // l'espace Caisse, par ce compte dans l'espace Banque. « Mixte » reste : ses
  // ordres disent chacun d'où ils sortent, et sont filtrés à leur tour.
  const requisitionsApprouveesList = (Array.isArray(requisitionsApprouvees) ? requisitionsApprouvees : []).filter(
    (req) => {
      const mode = String(req?.mode_paiement || '').toLowerCase()
      if (mode === 'mixte') return true
      return reglementPayableIci(mode === '' || mode === 'cash' ? 'CAISSE' : 'BANQUE', (req as any)?.compte_bancaire_id)
    }
  )
  const requisitionsBudgetaires = requisitionsApprouveesList.filter(
    (req) =>
      req?.type_requisition !== 'remboursement_transport' &&
      String((req as any)?.nature_requisition || 'BUDGETAIRE').toUpperCase() === 'BUDGETAIRE'
  )
  const requisitionsHorsBudget = requisitionsApprouveesList.filter(
    (req) => String((req as any)?.nature_requisition || '').toUpperCase() === 'HORS_BUDGET'
  )
  const requisitionsFondsTiers = requisitionsApprouveesList.filter(
    (req) => String((req as any)?.nature_requisition || '').toUpperCase() === 'FONDS_DE_TIERS'
  )
  const requisitionsRemboursement = requisitionsApprouveesList.filter(
    (req) => req?.type_requisition === 'remboursement_transport'
  )
  const requisitionsRecettesAIdentifier = requisitionsApprouveesList.filter(
    (req) => String((req as any)?.nature_requisition || '').toUpperCase() === 'RECETTE_A_IDENTIFIER'
  )
  const requiresApprovedRequisition =
    formData.type_sortie === 'requisition' ||
    formData.type_sortie === 'remboursement' ||
    formData.type_sortie === 'depense_hors_budget' ||
    formData.type_sortie === 'remboursement_fonds_tiers' ||
    formData.type_sortie === 'remboursement_recette_a_identifier'
  const approvedRequisitionsForType = formData.type_sortie === 'remboursement'
    ? requisitionsRemboursement
    : formData.type_sortie === 'depense_hors_budget'
      ? requisitionsHorsBudget
      : formData.type_sortie === 'remboursement_fonds_tiers'
        ? requisitionsFondsTiers
        : formData.type_sortie === 'remboursement_recette_a_identifier'
          ? requisitionsRecettesAIdentifier
          : requisitionsBudgetaires
  const noApprovedRequisitionAvailable =
    requiresApprovedRequisition && approvedRequisitionsForType.length === 0
  const budgetLinesList = Array.isArray(budgetLines) ? budgetLines : []
  const servicesList = Array.isArray(services) ? services : []
  const serviceLabel = useMemo(() => {
    if (!formData.service_id) return ''
    const serviceId = Number(formData.service_id)
    if (!Number.isFinite(serviceId)) return ''
    const service = servicesList.find((s) => s.id === serviceId)
    return service ? `${service.code} - ${service.libelle}` : `Service #${serviceId}`
  }, [formData.service_id, servicesList])
  const selectedRequisition = useMemo(() => {
    if (!formData.requisition_id) return null
    return requisitionsApprouveesList.find((req) => String(req.id) === String(formData.requisition_id)) || null
  }, [formData.requisition_id, requisitionsApprouveesList])
  const resetSortieForm = useCallback(() => {
    setOrdresAutorises([])
    setRequisitionPostesCount(0)
    setRubriqueLocked(false)
    setRubriqueLockMessage('')
    setServiceLocked(false)
    setServiceLockMessage('')
    setBudgetSearch('')
    setProjetActiviteId('')
    setFormData({
      type_sortie: 'requisition',
      requisition_id: '',
      ordre_decaissement_id: '',
      montant_paye: '',
      date_paiement: format(new Date(), 'yyyy-MM-dd'),
      mode_paiement: 'cash',
      reference: '',
      devise: 'USD',
      canal: 'CAISSE',
      compte_bancaire_id: '',
      commentaire: '',
      motif: '',
      rubrique_code: '',
      budget_poste_id: '',
      service_id: defaultServiceId,
      beneficiaire: '',
      piece_justificative: '',
      fonds_tiers_operation_id: '',
    })
    setJustificatifFiles([])
  }, [defaultServiceId])
  const closeCreationForm = useCallback(() => {
    setShowForm(false)
    setBrouillonEnEdition(null)
    setJustificatifFiles([])
    if (isCreatePage) {
      navigate(`${listPath}${location.search}`)
    }
  }, [isCreatePage, location.search, navigate])

  /**
   * Rouvre un bon encore en brouillon.
   *
   * Il n'a débité aucune caisse ni imputé aucun poste : le corriger ne défait
   * rien, c'est la même pièce qu'on finit d'écrire. Le bénéficiaire, souvent
   * inconnu au moment où le bon s'établit, s'y renseigne sans qu'il faille
   * jeter le bon et le ressaisir.
   */
  const ouvrirBrouillon = useCallback((sortie: SortieFonds) => {
    const brut = sortie as any
    setBrouillonEnEdition(String(sortie.id))
    setFormData({
      type_sortie: (sortie.type_sortie || 'requisition') as TypeSortieFonds,
      requisition_id: brut.requisition_id ? String(brut.requisition_id) : '',
      ordre_decaissement_id: brut.ordre_decaissement_id ? String(brut.ordre_decaissement_id) : '',
      montant_paye: brut.montant_paye != null ? String(brut.montant_paye) : '',
      date_paiement: brut.date_paiement
        ? format(new Date(brut.date_paiement), 'yyyy-MM-dd')
        : format(new Date(), 'yyyy-MM-dd'),
      mode_paiement: (brut.mode_paiement || 'cash') as ModePaiement,
      reference: brut.reference || '',
      devise: brut.devise || 'USD',
      canal: brut.canal || 'CAISSE',
      compte_bancaire_id: brut.compte_bancaire_id ? String(brut.compte_bancaire_id) : '',
      commentaire: brut.commentaire || '',
      motif: brut.motif || '',
      rubrique_code: brut.rubrique_code || '',
      budget_poste_id: brut.budget_poste_id ? String(brut.budget_poste_id) : '',
      service_id: brut.service_id ? String(brut.service_id) : '',
      beneficiaire: brut.beneficiaire || '',
      piece_justificative: brut.piece_justificative || '',
      fonds_tiers_operation_id: brut.fonds_tiers_operation_id
        ? String(brut.fonds_tiers_operation_id)
        : '',
    })
    setJustificatifFiles([])
    setShowForm(true)
  }, [])
  const isRequisitionBound =
    requiresApprovedRequisition &&
    !!formData.requisition_id
  const isProgressif = !!(selectedRequisition as any)?.decaissement_progressif
  const approvedAmount = selectedRequisition ? toNumber((selectedRequisition as any).montant_total) : 0
  const alreadyPaidAmount = useMemo(() => {
    if (!selectedRequisition) return 0
    const explicit =
      (selectedRequisition as any).montant_deja_paye ??
      (selectedRequisition as any).montant_paye ??
      (selectedRequisition as any).montant_paye_total
    if (explicit !== undefined && explicit !== null) return toNumber(explicit)
    return sortiesList
      .filter((sortie: any) =>
        String(sortie.requisition_id || sortie.requisition?.id || '') === String(selectedRequisition.id) &&
        String(sortie.statut || '').toUpperCase() !== 'ANNULEE'
      )
      .reduce((sum: number, sortie: any) => sum + toNumber(sortie.montant_paye), 0)
  }, [selectedRequisition, sortiesList])
  const currentPaymentAmount = toNumber(formData.montant_paye)
  const remainingBeforePayment = Math.max(0, approvedAmount - alreadyPaidAmount)
  const remainingAfterPayment = Math.max(0, remainingBeforePayment - currentPaymentAmount)
  const amountExceedsRemaining =
    Boolean(selectedRequisition && currentPaymentAmount > 0) &&
    currentPaymentAmount > remainingBeforePayment
  // Même règle que pour la réquisition : un ordre se paie depuis la poche qu'il désigne.
  const ordresPayablesIci = useCallback(
    (ordres: OrdreDecaissement[]) =>
      ordres.filter((o) => {
        const mode = String(o.mode_paiement || '').toLowerCase()
        return reglementPayableIci(
          String(o.canal || (mode === 'cash' ? 'CAISSE' : 'BANQUE')).toUpperCase(),
          o.compte_bancaire_id,
        )
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [canalAutorise, compteAutorise]
  )
  const loadOrdresAutorises = useCallback(async (reqId: string) => {
    if (!reqId) {
      setOrdresAutorises([])
      return
    }
    setLoadingOrdres(true)
    try {
      const res = await listOrdresDecaissement({ requisition_id: reqId, statut: 'AUTORISE', limit: 200 })
      setOrdresAutorises(ordresPayablesIci(res.items || []))
    } catch (err) {
      console.error('Error loading ordres de décaissement:', err)
      setOrdresAutorises([])
    } finally {
      setLoadingOrdres(false)
    }
  }, [ordresPayablesIci])
  const loadOrdresDirects = useCallback(async () => {
    setLoadingOrdresDirects(true)
    try {
      // Uniquement les vraies sorties directes (sans réquisition) : les tranches
      // de réquisitions progressives se paient par le chemin « réquisition ».
      const res = await listOrdresDecaissement({ sans_requisition: true, statut: 'AUTORISE', limit: 200 })
      setOrdresDirects(ordresPayablesIci(res.items || []))
    } catch (err) {
      console.error('Error loading ordres de sortie directe:', err)
      setOrdresDirects([])
    } finally {
      setLoadingOrdresDirects(false)
    }
  }, [ordresPayablesIci])
  const isSortieDirecte = formData.type_sortie === 'sortie_directe'
  // Versement à la banque : simple transfert caisse -> banque, sans service,
  // sans bénéficiaire externe et sans imputation budgétaire.
  const isVersementBanque = formData.type_sortie === 'versement_banque'
  // Approvisionnement caisse : transfert inverse banque -> caisse (retrait
  // d'espèces pour alimenter la caisse).
  const isApproCaisse = formData.type_sortie === 'approvisionnement_caisse'
  const isTransfertInterne = isVersementBanque || isApproCaisse
  // Deux sorties bien réelles de trésorerie qui ne consomment aucun budget :
  // reverser à un tiers l'argent qu'on gardait pour lui, et payer une dépense
  // dont l'imputation reste à décider.
  const isRemboursementFondsTiers = formData.type_sortie === 'remboursement_fonds_tiers'
  // La réquisition n'impose le bénéficiaire que si elle en désigne un. Un
  // remboursement transport n'en porte pas (il paie plusieurs participants) :
  // la caisse nomme alors la personne qui reçoit l'argent et signe la décharge.
  const beneficiaireDeLaRequisition = String(
    (selectedRequisition as any)?.beneficiaire || (selectedRequisition as any)?.instance_beneficiaire || ''
  ).trim()
  const beneficiaireASaisir = isRequisitionBound && !isProgressif && !beneficiaireDeLaRequisition
  const beneficiaireVerrouille =
    !isRemboursementFondsTiers &&
    !beneficiaireASaisir &&
    (isRequisitionBound || isProgressif || isSortieDirecte)
  // Le bénéficiaire est désigné en amont (réquisition, ordre) ; la caisse ne le
  // nomme elle-même que lorsque la source n'en désigne pas — remboursement de
  // transport — ou pour un reversement de fonds de tiers.
  const beneficiaireCaisseDefinit = isRemboursementFondsTiers || beneficiaireASaisir || !beneficiaireVerrouille
  // Pièce d'où vient l'identification affichée : l'ordre s'il en porte une,
  // sinon la réquisition.
  const sourceBeneficiaire = (selectedOrdre as any)?.beneficiaire_type
    ? selectedOrdre
    : (selectedRequisition as any)?.beneficiaire_type
      ? selectedRequisition
      : null
  const natureMouvement = natureDuTypeSortie(formData.type_sortie)
  const sansImpactBudgetaire = natureMouvement !== 'BUDGETAIRE'

  // Les fonds encore à reverser ne sont chargés que si on en a besoin : la
  // liste est courte, mais inutile sur tous les autres types de sortie.
  useEffect(() => {
    if (!isRemboursementFondsTiers) return
    let annule = false
    setChargementFondsTiers(true)
    setErreurFondsTiers(null)
    listFondsTiers()
      .then((ops) => {
        if (annule) return
        setFondsTiersOuverts(ops.filter((op) => op.statut === 'OUVERT' || op.statut === 'PARTIELLEMENT_REMBOURSE'))
      })
      .catch((error) => {
        if (annule) return
        setFondsTiersOuverts([])
        setErreurFondsTiers(
          error instanceof Error && error.message
            ? error.message
            : 'Impossible de charger les fonds de tiers.',
        )
      })
      .finally(() => {
        if (!annule) setChargementFondsTiers(false)
      })
    return () => {
      annule = true
    }
  }, [isRemboursementFondsTiers])

  useEffect(() => {
    if (!isCreatePage || typeSortieParam !== 'remboursement_fonds_tiers') return
    setShowForm(true)
    setFormData((prev) => ({
      ...prev,
      type_sortie: 'remboursement_fonds_tiers',
      requisition_id: '',
      ordre_decaissement_id: '',
      budget_poste_id: '',
      rubrique_code: '',
      fonds_tiers_operation_id: fondsTiersOperationParam || prev.fonds_tiers_operation_id,
    }))
  }, [fondsTiersOperationParam, isCreatePage, typeSortieParam])

  // Depuis « Recettes à identifier » : la sortie rembourse une recette dont la
  // réquisition approuvée se choisit ensuite dans la liste.
  useEffect(() => {
    if (!isCreatePage || typeSortieParam !== 'remboursement_recette_a_identifier') return
    setShowForm(true)
    setFormData((prev) => ({
      ...prev,
      type_sortie: 'remboursement_recette_a_identifier',
      requisition_id: '',
      ordre_decaissement_id: '',
      budget_poste_id: '',
      rubrique_code: '',
    }))
  }, [isCreatePage, typeSortieParam])

  // Depuis la fenêtre « Transfert » de Trésorerie : caisse → banque est un
  // versement, banque → caisse un approvisionnement. Ils gardent ce formulaire
  // (bordereau, bon PDF, rapports, clôture) ; la fenêtre l'ouvre rempli. Pour
  // un versement, la banque de destination arrive par `compte_destination_id`
  // (`compte_bancaire_id` désignerait l'espace Banque, qui verrouille le compte).
  const compteDestinationParam = searchParams.get('compte_destination_id') || ''
  const montantParam = searchParams.get('montant') || ''
  const deviseParam = (searchParams.get('devise') || '').toUpperCase()
  const referenceParam = searchParams.get('reference') || ''
  useEffect(() => {
    if (!isCreatePage) return
    const versement = typeSortieParam === 'versement_banque'
    const appro = typeSortieParam === 'approvisionnement_caisse' && voitLaBanque
    if (!versement && !appro) return
    setShowForm(true)
    setFormData((prev) => ({
      ...prev,
      type_sortie: versement ? 'versement_banque' : 'approvisionnement_caisse',
      requisition_id: '',
      ordre_decaissement_id: '',
      budget_poste_id: '',
      rubrique_code: '',
      beneficiaire: '',
      motif: versement
        ? 'Dépôt des recettes journalières à la banque'
        : 'Approvisionnement de la caisse depuis la banque',
      canal: versement ? 'CAISSE' : 'BANQUE',
      mode_paiement: 'cash',
      montant_paye: montantParam || prev.montant_paye,
      devise: deviseParam === 'USD' || deviseParam === 'CDF' ? deviseParam : prev.devise,
      reference: referenceParam || prev.reference,
    }))
  }, [deviseParam, isCreatePage, montantParam, referenceParam, typeSortieParam, voitLaBanque])

  // La banque de destination ne se pose qu'une fois la liste des comptes
  // chargée : avant, le choix automatique du compte la viderait.
  const compteDestinationApplique = useRef(false)
  useEffect(() => {
    if (!isCreatePage || typeSortieParam !== 'versement_banque' || !compteDestinationParam) return
    if (compteDestinationApplique.current) return
    if (!comptesBancaires.some((c) => String(c.id) === compteDestinationParam)) return
    compteDestinationApplique.current = true
    setFormData((prev) => ({ ...prev, compte_bancaire_id: compteDestinationParam }))
  }, [comptesBancaires, compteDestinationParam, isCreatePage, typeSortieParam])

  const fondsTiersSelectionne = useMemo(
    () => fondsTiersOuverts.find((op) => String(op.id) === String(formData.fonds_tiers_operation_id)) || null,
    [fondsTiersOuverts, formData.fonds_tiers_operation_id],
  )
  // Versement groupé : la réquisition approuvée nomme déjà ses fonds et la
  // part de chacun. La caisse n'a rien à choisir, le serveur répartit.
  const fondsTiersDeRequisition = useMemo(
    () => (isRemboursementFondsTiers ? selectedRequisition?.fonds_tiers_lignes ?? [] : []),
    [isRemboursementFondsTiers, selectedRequisition],
  )
  const versementGroupe = fondsTiersDeRequisition.length > 0

  useEffect(() => {
    if (!versementGroupe) return
    const devise = String(selectedRequisition?.devise || '').toUpperCase()
    setFormData((prev) => {
      const next = { ...prev, fonds_tiers_operation_id: '' }
      if (devise) next.devise = devise
      return prev.fonds_tiers_operation_id === '' && (!devise || prev.devise === devise) ? prev : next
    })
  }, [versementGroupe, selectedRequisition?.devise])

  useEffect(() => {
    if (!fondsTiersSelectionne || !isRemboursementFondsTiers) return
    setFormData((prev) => ({
      ...prev,
      // Seule la devise descend des fonds : elle est imposée par
      // l'encaissement d'origine. Le bénéficiaire, lui, n'est pas le tiers
      // créancier mais la personne venue chercher l'argent — le préremplir
      // avec le nom du tiers faisait signer la décharge à une personne morale.
      devise: fondsTiersSelectionne.devise,
    }))
  }, [fondsTiersSelectionne, isRemboursementFondsTiers])
  const showCompteSourceSelector = formData.canal === 'BANQUE' || isVersementBanque
  const showCaisseDebitInfo = formData.canal === 'CAISSE' && !isVersementBanque
  // Règlement de la sortie : il est décidé en amont, jamais ici. L'ordre de
  // décaissement porte la décision ferme du volet ; à défaut d'ordre, c'est la
  // réquisition elle-même qui l'impose. Une réquisition à règlement mixte
  // n'impose rien : chacun de ses volets est arbitré par son propre ordre.
  const reglementImpose = useMemo(() => {
    const ordreMode = String(selectedOrdre?.mode_paiement || '').toLowerCase()
    if (selectedOrdre && ordreMode) {
      return {
        origine: 'ordre' as const,
        mode: ordreMode as ModePaiement,
        canal: String(selectedOrdre.canal || (ordreMode === 'cash' ? 'CAISSE' : 'BANQUE')).toUpperCase(),
        compteBancaireId: selectedOrdre.compte_bancaire_id ?? null,
      }
    }
    if (!isRequisitionBound || !selectedRequisition) return null
    const reqMode = String(selectedRequisition.mode_paiement || '').toLowerCase()
    if (!reqMode || reqMode === 'mixte') return null
    return {
      origine: 'requisition' as const,
      mode: reqMode as ModePaiement,
      canal: reqMode === 'cash' ? 'CAISSE' : 'BANQUE',
      compteBancaireId: (selectedRequisition as any).compte_bancaire_id ?? null,
    }
  }, [selectedOrdre, isRequisitionBound, selectedRequisition])
  // Réquisition dont les lignes ne s'accordent pas : tant qu'aucun ordre n'est
  // choisi, aucun canal ne peut être déduit — la caissière doit d'abord dire
  // quel volet elle paie.
  const isRequisitionMixte =
    isRequisitionBound && String(selectedRequisition?.mode_paiement || '').toLowerCase() === 'mixte'
  const reglementVerrouille = !!reglementImpose
  // Garde-fou : une source réglée ailleurs arrivée quand même ici (lien direct,
  // paramètre d'adresse) ne fait pas basculer la sortie ; elle la bloque.
  const reglementHorsEspace = reglementImpose
    ? !reglementPayableIci(reglementImpose.canal, reglementImpose.compteBancaireId)
    : false
  const messageHorsEspace = reglementHorsEspace && reglementImpose
    ? reglementImpose.canal === 'CAISSE'
      ? `Cette ${reglementImpose.origine === 'ordre' ? 'tranche' : 'réquisition'} se paie par la caisse : enregistrez la sortie depuis l'espace Caisse.`
      : canalAutorise === 'BANQUE'
        ? `Cette ${reglementImpose.origine === 'ordre' ? 'tranche' : 'réquisition'} se paie depuis un autre compte bancaire : enregistrez la sortie depuis l'espace de ce compte.`
        : `Cette ${reglementImpose.origine === 'ordre' ? 'tranche' : 'réquisition'} se paie par la banque : enregistrez la sortie depuis l'espace Banque.`
    : ''
  // Poste(s) budgétaire(s) définis EN AMONT par la source (réquisition / ordre de
  // décaissement). La caissière exécute : elle n'a pas à (re)saisir le poste.
  const ordrePostes = useMemo(() => {
    const lignes = Array.isArray((selectedOrdre as any)?.lignes) ? (selectedOrdre as any).lignes : []
    const map = new Map<number, number>()
    for (const l of lignes) {
      const pid = Number(l?.budget_poste_id)
      if (!Number.isFinite(pid)) continue
      map.set(pid, (map.get(pid) || 0) + toNumber(l?.montant ?? l?.montant_total))
    }
    return Array.from(map.entries()).map(([id, montant]) => ({ id, montant }))
  }, [selectedOrdre])
  const posteSourceMulti = ordrePostes.length > 1 || requisitionPostesCount > 1
  // La sortie est liée à une source (réquisition ou ordre) : le(s) poste(s) sont
  // définis en amont, la caissière ne les ressaisit jamais.
  const hasSourceBinding =
    isRequisitionBound || isProgressif || (isSortieDirecte && !!formData.ordre_decaissement_id)
  // Poste unique connu : verrouillé par la réquisition (budget_poste_id) OU porté
  // par l'unique ligne de l'ordre (tranche progressive ne visant qu'un poste).
  const posteSourceMono =
    !posteSourceMulti && hasSourceBinding && (!!formData.budget_poste_id || ordrePostes.length === 1)
  const posteDefiniParSource = posteSourceMono || posteSourceMulti
  // Poste unique retenu pour l'affichage / l'envoi (soit celui verrouillé, soit
  // celui de l'ordre mono-poste).
  const posteMonoId = formData.budget_poste_id
    ? Number(formData.budget_poste_id)
    : ordrePostes.length === 1
      ? ordrePostes[0].id
      : null

  // Une autre source, un autre bénéficiaire : l'identification et la décision
  // sur le justificatif repartent de zéro.
  useEffect(() => {
    setBeneficiaireSaisie(BENEFICIAIRE_VIDE)
    setJustificatifTouche(false)
  }, [formData.type_sortie, formData.requisition_id, formData.ordre_decaissement_id])

  const posteIdsJustificatif = useMemo(() => {
    const ids = new Set<number>()
    if (posteMonoId) ids.add(posteMonoId)
    ordrePostes.forEach((p) => ids.add(p.id))
    return Array.from(ids).sort((a, b) => a - b)
  }, [posteMonoId, ordrePostes])
  const posteIdsCle = posteIdsJustificatif.join(',')

  // Proposition seulement : la case est cochée d'avance pour un poste désigné
  // dans les paramètres. Le caissier tranche.
  useEffect(() => {
    if (justificatifTouche) return
    if (isTransfertInterne || (!posteIdsCle && !formData.requisition_id)) {
      setJustificatifRequis(false)
      return
    }
    let actif = true
    regleJustificatif({ posteIds: posteIdsJustificatif, requisitionId: formData.requisition_id || null })
      .then((r) => {
        if (actif) setJustificatifRequis(r.requis)
      })
      .catch(() => {
        if (actif) setJustificatifRequis(false)
      })
    return () => {
      actif = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [posteIdsCle, formData.requisition_id, isTransfertInterne, justificatifTouche])
  // La caissière exécute : dès qu'un règlement est imposé en amont, le canal, le
  // mode et le compte source de la sortie recopient cette décision plutôt que
  // d'attendre une saisie qui ne pourrait que la contredire.
  useEffect(() => {
    if (!reglementImpose || reglementHorsEspace) return
    setFormData((prev) => {
      const compte = reglementImpose.compteBancaireId != null
        ? String(reglementImpose.compteBancaireId)
        : prev.compte_bancaire_id
      if (
        prev.canal === reglementImpose.canal &&
        prev.mode_paiement === reglementImpose.mode &&
        prev.compte_bancaire_id === compte
      ) {
        return prev
      }
      return { ...prev, canal: reglementImpose.canal, mode_paiement: reglementImpose.mode, compte_bancaire_id: compte }
    })
  }, [reglementImpose, reglementHorsEspace])

  useEffect(() => {
    if (isSortieDirecte) loadOrdresDirects()
  }, [isSortieDirecte, loadOrdresDirects])
  // Impression du bon de sortie directe depuis la caisse (avant paiement).
  const handlePrintOrdreDirect = useCallback(async () => {
    const ordre = ordresDirects.find((o) => String(o.id) === String(formData.ordre_decaissement_id))
    if (!ordre) return
    try {
      const ordreServiceId = Number((ordre as any).service_id)
      const service = Number.isFinite(ordreServiceId)
        ? services.find((s: any) => s.id === ordreServiceId)
        : undefined
      const posteLabels = new Map<number, string>()
      ;(Array.isArray(budgetLines) ? budgetLines : []).forEach((line: any) => {
        posteLabels.set(Number(line.id), `${line.code} - ${line.libelle}`)
      })
      await generateOrdreDirectPDF(ordre, {
        serviceLabel: service ? `${(service as any).code} — ${(service as any).libelle}` : undefined,
        posteLabels,
      })
    } catch (err: any) {
      notifyError('Erreur', err?.message || 'Impossible de générer le bon de sortie directe.')
    }
  }, [ordresDirects, formData.ordre_decaissement_id, services, budgetLines, notifyError])
  // Sortie directe programmée : le poste budgétaire défini à la programmation
  // est repris et verrouillé (comme une réquisition mono-poste). Cet effet se
  // ré-applique après le nettoyage automatique déclenché par le changement de
  // service.
  useEffect(() => {
    if (!isSortieDirecte || !formData.ordre_decaissement_id) return
    const ordre = ordresDirects.find((o) => String(o.id) === String(formData.ordre_decaissement_id))
    if (!ordre) return
    const lignesOrdre = Array.isArray((ordre as any).lignes) ? (ordre as any).lignes : []
    const ids = Array.from(
      new Set(
        lignesOrdre
          .map((l: any) => Number(l?.budget_poste_id))
          .filter((v: any) => Number.isFinite(v))
      )
    )
    if (ids.length === 1) {
      const budgetId = String(ids[0])
      if (String(formData.budget_poste_id) !== budgetId) {
        setFormData((prev) => ({ ...prev, budget_poste_id: budgetId }))
      }
      const selected = (Array.isArray(budgetLines) ? budgetLines : []).find(
        (b: any) => String(b.id) === budgetId
      )
      setBudgetSearch(selected ? `${selected.code} - ${selected.libelle}` : '')
      setRubriqueLocked(true)
      setRubriqueLockMessage('Poste budgétaire verrouillé par la sortie directe programmée')
    } else if (ids.length > 1) {
      setRubriqueLocked(false)
      setRubriqueLockMessage('Sortie programmée multi-postes : sélection manuelle requise')
    } else {
      setRubriqueLocked(false)
      setRubriqueLockMessage('Poste budgétaire non défini à la programmation : sélection manuelle requise')
    }
  }, [
    isSortieDirecte,
    formData.ordre_decaissement_id,
    formData.budget_poste_id,
    ordresDirects,
    budgetLines,
  ])
  const isServiceLockedByRequisition = isRequisitionBound && !!selectedRequisition?.service_id

  const isPaymentRejectable = useCallback((req: Requisition | null | undefined) => {
    if (!req) return false
    const statusValue = String(req.status ?? req.statut ?? '').toUpperCase()
    return statusValue === 'APPROUVEE' && !req.payee_par && !req.payee_le
  }, [])

  const getPaymentDocumentLabel = useCallback((req: Requisition | null | undefined) => {
    if (!req) return 'ce dossier'
    return String(req.type_requisition || '').toLowerCase() === 'remboursement_transport'
      ? 'ce remboursement transport'
      : 'cette réquisition'
  }, [])
  const budgetTree = useMemo(() => {
    const nodes = new Map<number, any>()
    const roots: any[] = []

    budgetLinesList.forEach((line: any) => {
      nodes.set(line.id, { ...line, children: [] })
    })

    budgetLinesList.forEach((line: any) => {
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
  }, [budgetLinesList])

  const filteredBudgetTree = useMemo(() => {
    const query = budgetSearch.trim().toLowerCase()
    if (!query) return budgetTree

    const matches = (node: any) => {
      const code = String(node.code || '').toLowerCase()
      const libelle = String(node.libelle || '').toLowerCase()
      return code.includes(query) || libelle.includes(query)
    }

    const filterNodes = (nodes: any[]): any[] => {
      return nodes
        .map((node) => {
          const children = filterNodes(node.children || [])
          if (matches(node) || children.length > 0) {
            return { ...node, children }
          }
          return null
        })
        .filter(Boolean)
    }

    return filterNodes(budgetTree)
  }, [budgetTree, budgetSearch])

  const selectBudgetPoste = (line: any) => {
    if ((line.children?.length || 0) > 0 || rubriqueLocked) return
    setFormData({ ...formData, budget_poste_id: String(line.id) })
    setBudgetSearch(`${line.code} - ${line.libelle}`)
    setShowBudgetDropdown(false)
  }

  const revealBudgetBranch = useTreeBranchReveal()

  const toggleBudgetNode = (id: number, row?: HTMLElement | null) => {
    setExpandedBudgetIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) {
        next.delete(id)
      } else {
        next.add(id)
      }
      return next
    })
    // Recentrage seulement à l'ouverture : replier n'a rien à montrer.
    if (!expandedBudgetIds.has(id)) revealBudgetBranch(row ?? null)
  }

  const forceExpandBudgetTree = budgetSearch.trim().length > 0

  const BudgetDropdownNode = ({
    node,
    depth,
    expandedIds,
    onToggle,
    onSelect,
  }: {
    node: any
    depth: number
    expandedIds: Set<number>
    onToggle: (id: number, row?: HTMLElement | null) => void
    onSelect: (line: any) => void
  }) => {
    const hasChildren = (node.children || []).length > 0
    const isExpanded = forceExpandBudgetTree || expandedIds.has(node.id)
    return (
      <>
        <div
          className={`${styles.dropdownItem} ${hasChildren ? styles.parentItem : ''}`}
          style={{ paddingLeft: `${10 + depth * 16}px` }}
          data-tree-node={hasChildren ? node.id : undefined}
          onClick={(event) => {
            if (hasChildren) {
              onToggle(node.id, event.currentTarget)
            } else {
              onSelect(node)
            }
          }}
        >
          {hasChildren && (
            <span className={`${styles.treeToggle} ${isExpanded ? styles.treeToggleOpen : ''}`} />
          )}
          <strong>{node.code}</strong> - {node.libelle}
          {hasChildren && <span className={styles.parentBadge}>Parent</span>}
        </div>
        {hasChildren && isExpanded && (
          <div className={styles.treeBranch} data-tree-branch={node.id}>
            {node.children.map((child: any) => (
              <BudgetDropdownNode
                key={child.id}
                node={child}
                depth={depth + 1}
                expandedIds={expandedIds}
                onToggle={onToggle}
                onSelect={onSelect}
              />
            ))}
          </div>
        )}
      </>
    )
  }
  const canUpdateStatut = hasPermission('cancel_sortie_fonds')
  // Un retour en caisse n'a de sens que sur une vraie dépense valide (pas un
  // transfert interne). La permission de paiement est vérifiée côté backend.
  /** Une dépense payée hors budget attend encore sa décision d'imputation.
   *  Le droit demandé est celui de modifier le budget : c'est lui qu'on vient consommer. */
  const peutAffecterAuBudget = (sortie: SortieFonds): boolean =>
    hasPermission('treso.budget.update') && estAffectable(sortie)

  /** Reste à imputer : le montant payé moins ce qu'une régularisation partielle
   *  a déjà affecté. Le serveur retranche le même déjà-affecté et tranche. */
  const resteAAffecterSortie = (sortie: SortieFonds): number => {
    const paye = toNumber(sortie.montant_paye || 0)
    const dejaAffecte = toNumber(sortie.montant_affecte_budget || 0)
    return Math.max(0, Math.round((paye - dejaAffecte + Number.EPSILON) * 100) / 100)
  }

  const canRetournerCaisse = (sortie: SortieFonds): boolean => {
    const statut = String((sortie as any)?.statut || 'VALIDE').toUpperCase()
    const type = String((sortie as any)?.type_sortie || '').toLowerCase()
    return (
      hasPermission('sorties_fonds') &&
      statut === 'VALIDE' &&
      type !== 'versement_banque' &&
      type !== 'approvisionnement_caisse'
    )
  }

  /** Objet du dossier, suivi de l'objet de la tranche quand il y en a une.
   *  L'objet de la réquisition couvre le dossier entier : sur un paiement
   *  fractionné, il ne dit pas ce que CETTE sortie a payé. */
  const objetAvecTranche = (sortie: any): string => {
    const objet = String(sortie?.requisition?.objet || '').trim()
    const objetTranche = String(sortie?.tranche?.objet || '').trim()
    if (!objet) return objetTranche || '—'
    return objetTranche ? `${objet} (${objetTranche})` : objet
  }

  const budgetLineMap = useMemo(() => {
    return new Map(budgetLinesList.map((line: any) => [String(line.id), line]))
  }, [budgetLinesList])

  // Libellé du poste pour le bon de sortie. Une sortie multi-postes n'a ni
  // budget_poste_id ni budget_poste_code (l'imputation est répartie) : seul
  // budget_poste_libelle est renseigné, avec « Réparti sur N postes ». Il faut donc
  // accepter le libellé seul, sans exiger le code.
  const formatBudgetLabel = useCallback((sortie: any): string => {
    if (!sortie) return ''
    const code = sortie.budget_poste_code
    const libelle = sortie.budget_poste_libelle
    if (code && libelle) return `${code} - ${libelle}`
    if (libelle) return libelle
    if (sortie.budget_poste_id) {
      const line = budgetLineMap.get(String(sortie.budget_poste_id))
      if (line) return `${line.code} - ${line.libelle}`
    }
    return sortie.rubrique_code || ''
  }, [budgetLineMap])

  const handlePrintBonCaisse = async (sortie: SortieFonds, opts: { silent?: boolean } = {}) => {
    const budgetLabel = formatBudgetLabel(sortie)
    const reqDetails = sortie?.requisition_id
      ? requisitionsApprouveesList.find((r: any) => String(r.id) === String(sortie.requisition_id))
      : null
    if (sortie?.requisition_id) {
      const statusValue = String(reqDetails?.status ?? reqDetails?.statut ?? sortie?.requisition?.status ?? sortie?.requisition?.statut ?? '')
      const normalized = statusValue.toUpperCase()
      // Tout statut postérieur à la validation finale autorise le bon. Une
      // réquisition à décaissement progressif passe EN_DECAISSEMENT dès la
      // première tranche payée : le bon de cette tranche doit rester imprimable.
      // Le message ne dit pas « 2/2 » : quand le circuit n'a pas de visa, la
      // 1re validation est la validation finale.
      if (normalized && !['APPROUVEE', 'EN_DECAISSEMENT', 'PAYEE'].includes(normalized)) {
        if (!opts.silent) notifyWarning('Validation requise', 'La réquisition doit avoir reçu sa validation finale avant impression du bon.')
        return
      }
    }
    const mergedSortie = reqDetails
      ? { ...sortie, requisition: { ...(sortie as any).requisition, ...reqDetails } }
      : sortie
    const ref = mergedSortie?.reference_numero || mergedSortie?.reference || mergedSortie?.id || 'N/A'
    try {
      // Cumul des retours de cette sortie, pour l'imprimer sur le bon d'origine.
      let retourInfo: { totalRetourne: number; resteAJustifier: number } | undefined
      try {
        const summary = await apiRequest<any>('GET', '/retours-caisse', {
          params: { sortie_fonds_id: mergedSortie.id, include_summary: true, limit: 1 },
        })
        const tr = toNumber(summary?.total_retourne || 0)
        if (tr > 0) {
          const rj =
            summary?.reste_a_justifier != null
              ? toNumber(summary.reste_a_justifier)
              : Math.max(0, toNumber(mergedSortie?.montant_paye || 0) - tr)
          retourInfo = { totalRetourne: tr, resteAJustifier: rj }
        }
      } catch {
        /* pas de bloc retour si le résumé est indisponible */
      }
      const pdfBlob = await generateSortieFondsPDF(mergedSortie, budgetLabel, 'blob', retourInfo)
      if (pdfBlob) {
        const formData = new FormData()
        formData.append(
          'file',
          new File([pdfBlob], `Bon_Caisse_${String(ref).slice(0, 16)}.pdf`, { type: 'application/pdf' })
        )
        apiRequest('POST', `/sorties-fonds/${mergedSortie.id}/pdf`, {
          params: { notify: false },
          body: formData,
        }).catch(() => {
          notifyWarning('Archivage incomplet', 'Le bon de caisse a été généré, mais son archivage a échoué.')
        })

        if (!opts.silent) {
          const url = URL.createObjectURL(pdfBlob)
          const link = document.createElement('a')
          link.href = url
          link.download = `Sortie_Fonds_${String(ref).slice(0, 16)}.pdf`
          document.body.appendChild(link)
          link.click()
          link.remove()
          URL.revokeObjectURL(url)
        }
        return
      }
      if (!opts.silent) await generateSortieFondsPDF(mergedSortie, budgetLabel)
    } catch (error: any) {
      console.error('Erreur génération bon de caisse:', error)
      notifyError('Erreur', error?.message || "Impossible de générer le bon de caisse.")
    }
  }

  const updateSortieStatut = async (sortie: SortieFonds, statut: 'VALIDE' | 'ANNULEE') => {
    try {
      let motif_annulation: string | undefined
      if (statut === 'ANNULEE') {
        const alreadyCancelled = String((sortie as any)?.statut || '').toUpperCase() === 'ANNULEE'
        if (alreadyCancelled && !canEditAnnulationMotif(sortie)) {
          notifyWarning('Motif verrouillé', 'Le motif d’annulation n’est plus modifiable après 5 minutes.')
          return
        }
        const existingMotif = (sortie as any).motif_annulation || ''
        const contrepassation = estContrepassable(sortie)
        const result = await confirmWithInput({
          title: contrepassation ? 'Contre-passer ce transfert ?' : 'Annuler cette sortie ?',
          description: contrepassation
            // Dire la vérité : l'opération n'est pas effacée. Un caissier qui
            // croit annuler et retrouve les deux lignes pense à un bug.
            ? 'L’opération restera dans les livres ; un transfert inverse daté d’aujourd’hui viendra la compenser.'
            : existingMotif
              ? `Motif actuel : ${existingMotif}`
              : 'Cette action sera visible sur le QR de vérification.',
          confirmText: contrepassation ? 'Contre-passer' : 'Annuler',
          variant: 'danger',
          inputLabel: 'Motif (obligatoire)',
          inputPlaceholder: 'Ex: Paiement saisi en double',
          inputRequired: true,
          inputMultiline: true,
          inputRows: 3,
          inputInitialValue: existingMotif,
        })
        if (!result.confirmed) return
        if (!result.value) {
          notifyWarning('Motif requis', 'Veuillez saisir un motif d’annulation/remboursement.')
          return
        }
        motif_annulation = result.value
      }

      await apiRequest('PATCH', `/sorties-fonds/${sortie.id}/statut`, { statut, motif_annulation })
      invalidateSortiesFonds()
      const contrepassee = statut === 'ANNULEE' && estContrepassable(sortie)
      notifySuccess(
        statut === 'VALIDE' ? 'Sortie validée' : contrepassee ? 'Transfert contre-passé' : 'Sortie annulée',
        statut === 'VALIDE'
          ? 'La sortie de fonds est maintenant valide.'
          : contrepassee
            ? 'Un transfert inverse a été enregistré ; les deux lignes restent visibles.'
            : 'La sortie de fonds est maintenant annulée.'
      )
    } catch (error: any) {
      console.error('Erreur mise à jour statut sortie:', error)
      notifyError('Erreur', error?.payload?.detail || "Impossible de mettre à jour le statut.")
    }
  }

  const rejectAtPayment = async (req: Requisition | null) => {
    if (!req) return
    if (!isPaymentRejectable(req)) {
      notifyWarning('Rejet impossible', "Seuls les dossiers approuvés et non payés peuvent être rejetés à la sortie de fonds.")
      return
    }

    const result = await confirmWithInput({
      title: `Rejeter ${getPaymentDocumentLabel(req)} ?`,
      description: 'Le motif de rejet sera conservé dans le dossier et visible dans le workflow.',
      confirmText: 'Rejeter',
      variant: 'danger',
      inputLabel: 'Motif de rejet (obligatoire)',
      inputPlaceholder: 'Ex: pièces insuffisantes pour exécuter le paiement',
      inputRequired: true,
      inputMultiline: true,
      inputRows: 3,
      inputInitialValue: req.motif_rejet || '',
    })
    if (!result.confirmed) return
    if (!result.value?.trim()) {
      notifyWarning('Motif requis', 'Veuillez saisir un motif de rejet.')
      return
    }

    try {
      await apiRequest('POST', `/sorties-fonds/requisitions/${req.id}/reject`, {
        motif_rejet: result.value.trim(),
      })

      if (String(formData.requisition_id) === String(req.id)) {
        setFormData((prev) => ({
          ...prev,
          requisition_id: '',
          ordre_decaissement_id: '',
          montant_paye: '',
          mode_paiement: 'cash',
          motif: '',
          beneficiaire: '',
          rubrique_code: '',
          budget_poste_id: '',
          commentaire: '',
          piece_justificative: '',
          service_id: isServiceLockedByContext ? defaultServiceId : '',
        }))
        setRubriqueLocked(false)
        setRubriqueLockMessage('')
        setServiceLocked(false)
        setServiceLockMessage('')
      }

      notifySuccess(
        'Dossier rejeté',
        `${String(req.type_requisition || '').toLowerCase() === 'remboursement_transport' ? 'Le remboursement transport' : 'La réquisition'} a été rejeté${String(req.type_requisition || '').toLowerCase() === 'remboursement_transport' ? '' : 'e'} à l’étape de sortie de fonds.`
      )
      invalidateSortiesFonds()
    } catch (error: any) {
      notifyError('Erreur', error?.payload?.detail || error?.message || "Impossible de rejeter ce dossier.")
    }
  }

  const renderStatutBadge = (statutValue?: string, motif?: string | null) => {
    const statut = (statutValue || 'VALIDE').toUpperCase()
    if (statut === 'ANNULEE') {
      return (
        <span
          className={`${styles.statusBadge} ${styles.statusCancelled}`}
          title={motif ? `Motif : ${motif}` : undefined}
        >
          Annulée
        </span>
      )
    }
    // Une contre-passation n'est pas une annulation : l'opération reste dans les
    // totaux, corrigée par une ligne inverse qui figure dans la même liste.
    // Afficher « Annulée » ferait chercher une ligne disparue qui est toujours là.
    if (statut === 'CONTREPASSE') {
      return (
        <span
          className={`${styles.statusBadge} ${styles.statusCancelled}`}
          title={motif ? `Contre-passée — motif : ${motif}` : 'Contre-passée par un transfert inverse'}
        >
          Contre-passée
        </span>
      )
    }
    if (statut === 'REMBOURSEE') {
      return (
        <span
          className={`${styles.statusBadge} ${styles.statusRefunded}`}
          title={motif ? `Motif : ${motif}` : undefined}
        >
          Remboursée
        </span>
      )
    }
    if (statut === 'BROUILLON') {
      return <span className={`${styles.statusBadge} ${styles.statusPending}`}>Brouillon</span>
    }
    return <span className={`${styles.statusBadge} ${styles.statusValid}`}>Validée</span>
  }

  const applyRequisitionRubrique = async (reqId: string) => {
    if (!reqId) {
      setRubriqueLocked(false)
      setRubriqueLockMessage('')
      setRequisitionPostesCount(0)
      return
    }
    setRubriqueLocked(true)
    try {
      const lignesRes: any = await apiRequest('GET', '/lignes-requisition', { params: { requisition_id: reqId } })
      const lignes = Array.isArray(lignesRes) ? lignesRes : (lignesRes as any)?.items ?? (lignesRes as any)?.data ?? []
      const ids = Array.from(
        new Set(lignes.map((l: any) => Number(l.budget_poste_id)).filter((v: any) => Number.isFinite(v)))
      )
      setRequisitionPostesCount(ids.length)
      if (ids.length === 1) {
        const budgetId = String(ids[0])
        setFormData((prev) => ({ ...prev, budget_poste_id: budgetId }))
        const selected = budgetLinesList.find((b: any) => String(b.id) === budgetId)
        if (selected) {
          setBudgetSearch(`${selected.code} - ${selected.libelle}`)
        } else {
          setBudgetSearch('')
        }
        setRubriqueLocked(true)
        setRubriqueLockMessage('Poste budgétaire verrouillé par la source')
      } else if (ids.length > 1) {
        // Les postes viennent de la réquisition : le serveur répartit le montant payé
        // au prorata des lignes. Rien à saisir ici.
        setFormData((prev) => ({ ...prev, budget_poste_id: '' }))
        setBudgetSearch('')
        setRubriqueLocked(true)
        setRubriqueLockMessage(`Réparti sur ${ids.length} postes définis par la réquisition`)
      } else {
        setFormData((prev) => ({ ...prev, budget_poste_id: '' }))
        setBudgetSearch('')
        setRubriqueLocked(false)
        setRubriqueLockMessage('Poste budgétaire non défini: sélection manuelle requise')
      }
    } catch (error) {
      console.error('Error loading lignes requisition:', error)
      setRequisitionPostesCount(0)
      setRubriqueLocked(false)
      setRubriqueLockMessage('Impossible de charger le poste budgétaire lié')
    }
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()

    if (submitting) return

    // Une sortie directe exécute un ordre déjà autorisé : son motif fait foi.
    // Ne pas dépendre de la copie d'affichage dans formData, qui peut être
    // momentanément vide alors que le champ est verrouillé dans le formulaire.
    const motifEffectif = String(
      isSortieDirecte ? (selectedOrdre?.motif || formData.motif) : formData.motif
    ).trim()

    if (reglementHorsEspace) {
      notifyWarning('Paiement depuis un autre espace', messageHorsEspace)
      return
    }

    if (!formData.montant_paye) {
      notifyWarning('Montant requis', 'Veuillez saisir le montant.')
      return
    }

    if (amountExceedsRemaining) {
      notifyWarning(
        'Montant supérieur au solde',
        `Reste à payer: ${formatCurrency(remainingBeforePayment)} · Saisi: ${formatCurrency(formData.montant_paye)}`
      )
      return
    }

    if ((formData.type_sortie === 'requisition' || formData.type_sortie === 'remboursement') && !formData.requisition_id) {
      notifyWarning('Réquisition requise', 'Veuillez sélectionner une réquisition approuvée.')
      return
    }

    if (isProgressif && !formData.ordre_decaissement_id) {
      notifyWarning(
        'Ordre de décaissement requis',
        'Cette réquisition est à décaissement progressif : sélectionnez un ordre autorisé par le demandeur.'
      )
      return
    }

    if (!isTransfertInterne && !formData.service_id) {
      notifyWarning('Service requis', 'Veuillez sélectionner un service / commission.')
      return
    }

    if (formData.type_sortie === 'sortie_directe' && !formData.ordre_decaissement_id) {
      notifyWarning(
        'Ordre requis',
        'La caisse exécute uniquement une sortie directe programmée par un utilisateur habilité.'
      )
      return
    }

    if (
      formData.type_sortie === 'sortie_directe' &&
      (formData.devise || 'USD').toUpperCase() === 'USD' &&
      parseFloat(formData.montant_paye) > 100
    ) {
      notifyWarning(
        'Montant maximum dépassé',
        'Les sorties directes sont limitées à 100 $. Pour les montants supérieurs, créez une réquisition.'
      )
      return
    }

    if (!motifEffectif) {
      notifyWarning('Motif requis', 'Le motif est obligatoire pour toutes les sorties.')
      return
    }

    if (!isTransfertInterne && !formData.beneficiaire.trim()) {
      notifyWarning('Bénéficiaire requis', 'Le bénéficiaire est obligatoire pour toutes les sorties.')
      return
    }

    if (isRemboursementFondsTiers && !versementGroupe && !formData.fonds_tiers_operation_id) {
      notifyWarning('Fonds de tiers requis', 'Indiquez quels fonds sont reversés.')
      return
    }

    if (isRemboursementFondsTiers && fondsTiersSelectionne) {
      const solde = toNumber(fondsTiersSelectionne.solde_restant)
      if (parseFloat(formData.montant_paye) > solde) {
        notifyWarning(
          'Montant supérieur au solde',
          `Il ne reste que ${solde.toFixed(2)} ${fondsTiersSelectionne.devise} à reverser sur ces fonds.`,
        )
        return
      }
    }

    // Le poste n'est jamais ressaisi quand il est défini par la source (réquisition
    // / ordre) : la caissière exécute. On ne l'exige que pour une sortie libre —
    // et jamais pour une sortie sans impact budgétaire, qui n'impute rien.
    if (!isTransfertInterne && !sansImpactBudgetaire && !posteDefiniParSource && !formData.budget_poste_id) {
      notifyWarning('Poste requis', 'Le poste budgétaire est obligatoire.')
      return
    }

    const selectedBudget = isTransfertInterne || sansImpactBudgetaire
      ? null
      : budgetLinesList.find((b: any) => String(b.id) === String(formData.budget_poste_id))
    if (selectedBudget) {
      const plafond = toNumber(selectedBudget.montant_prevu)
      const dejaPaye = toNumber(selectedBudget.montant_paye)
      const reste = plafond - dejaPaye
      if (parseFloat(formData.montant_paye) > reste) {
        // Le dépassement n'est bloquant que si les réglages l'exigent : sinon
        // on avertit et on laisse l'opérateur confirmer (l'API tranche aussi).
        if (!canForceBudgetOverrun) {
          notifyWarning(
            'Dépassement budgétaire',
            `Disponible: ${formatCurrency(reste)} · Demandé: ${formatCurrency(formData.montant_paye)}`
          )
          return
        }
        const confirmed = await confirm({
          title: 'Dépassement budgétaire',
          description: `Disponible: ${formatCurrency(reste)} · Demandé: ${formatCurrency(formData.montant_paye)}\n\nLe dépassement est autorisé par les réglages. Confirmer la sortie ?`,
          confirmText: 'Confirmer',
          cancelText: 'Annuler',
          variant: 'danger',
        })
        if (!confirmed) return
      }
    }

    if ((formData.mode_paiement === 'mobile_money' || formData.mode_paiement === 'virement') && !formData.reference) {
      notifyWarning('Référence requise', 'La référence est obligatoire pour Mobile Money ou Opération bancaire.')
      return
    }

    if (formData.canal === 'BANQUE' && !formData.compte_bancaire_id) {
      notifyWarning(
        isApproCaisse ? 'Banque source requise' : 'Compte bancaire requis',
        isApproCaisse
          ? 'Veuillez sélectionner la banque source du retrait.'
          : 'Veuillez sélectionner le compte bancaire à débiter.'
      )
      return
    }
    if (isVersementBanque && !formData.compte_bancaire_id) {
      notifyWarning('Banque requise', 'Veuillez sélectionner la banque de destination du versement.')
      return
    }

    setSubmitting(true)
    try {
      const selectedReq = requiresApprovedRequisition
        ? requisitionsApprouvees.find(r => String(r.id) === String(formData.requisition_id))
        : null
      const serviceId = isTransfertInterne ? null : Number(formData.service_id)
      if (!isTransfertInterne && !Number.isFinite(serviceId as number)) {
        notifyWarning('Service requis', 'Veuillez sélectionner un service / commission valide.')
        setSubmitting(false)
        return
      }

      // Versement banque : le « bénéficiaire » est la banque de destination.
      const compteDestination = isVersementBanque
        ? comptesBancaires.find((c) => String(c.id) === String(formData.compte_bancaire_id))
        : null
      // Appro caisse : on retire des espèces sur un compte précis, la devise de
      // la sortie est forcément celle de ce compte.
      const compteSourceAppro = isApproCaisse
        ? comptesBancaires.find((c) => String(c.id) === String(formData.compte_bancaire_id))
        : null
      const deviseFinale = (
        compteSourceAppro?.devise || formData.devise || 'USD'
      ).toUpperCase()
      // Plusieurs caisses : l'approvisionnement nomme celle qui reçoit.
      const caisseAppro = caisses.length > 1 ? caisses.find((c) => String(c.id) === String(caisseChoisie)) : undefined
      const beneficiaireFinal = isVersementBanque
        ? `${compteDestination?.banque?.nom || 'Banque'} - ${compteDestination?.intitule || ''}`.trim()
        : isApproCaisse
          ? caisseAppro?.nom || 'Caisse centrale'
          : formData.beneficiaire

      const sortieInsert: any = {
        ...espaceDeclare,
        type_sortie: formData.type_sortie,
        service_id: serviceId,
        montant_paye: parseFloat(formData.montant_paye),
        date_paiement: formData.date_paiement,
        mode_paiement: formData.mode_paiement,
        reference: formData.reference || null,
        devise: deviseFinale,
        canal: formData.canal,
        compte_bancaire_id: formData.compte_bancaire_id ? Number(formData.compte_bancaire_id) : null,
        caisse_id: (formData.canal === 'CAISSE' || isApproCaisse) && caisseChoisie ? Number(caisseChoisie) : null,
        motif: motifEffectif,
        beneficiaire: beneficiaireFinal,
        ...(isTransfertInterne || !beneficiaireCaisseDefinit ? {} : payloadBeneficiaire(beneficiaireSaisie)),
        justificatif_requis: isTransfertInterne ? false : justificatifRequis,
        piece_justificative: formData.piece_justificative || null,
        commentaire: formData.commentaire || null,
        created_by: user?.id,
      }

      if (!requiresApprovedRequisition && !isTransfertInterne && projetActiviteId) {
        sortieInsert.project_activity_id = Number(projetActiviteId)
      }

      if (requiresApprovedRequisition) {
        sortieInsert.requisition_id = formData.requisition_id
        if (isProgressif && formData.ordre_decaissement_id) {
          sortieInsert.ordre_decaissement_id = formData.ordre_decaissement_id
        }
      } else if (formData.type_sortie === 'sortie_directe' && formData.ordre_decaissement_id) {
        sortieInsert.ordre_decaissement_id = formData.ordre_decaissement_id
      }

      sortieInsert.nature_mouvement = natureMouvement === 'TRANSFERT_INTERNE' ? 'BUDGETAIRE' : natureMouvement
      if (isRemboursementFondsTiers) {
        sortieInsert.fonds_tiers_operation_id = versementGroupe ? null : formData.fonds_tiers_operation_id || null
      }

      if (!isTransfertInterne && !sansImpactBudgetaire) {
        if (posteDefiniParSource) {
          // Poste(s) défini(s) par la source : le backend impute via la réquisition
          // ou les lignes de l'ordre. On envoie le poste mono si connu, sinon null.
          sortieInsert.budget_poste_id = posteSourceMulti ? null : posteMonoId
        } else {
          const budgetPosteId = formData.budget_poste_id ? Number(formData.budget_poste_id) : null
          if (!budgetPosteId || !Number.isFinite(budgetPosteId)) {
            notifyWarning('Poste requis', 'Veuillez sélectionner un poste budgétaire valide.')
            setSubmitting(false)
            return
          }
          sortieInsert.budget_poste_id = budgetPosteId
        }
      }

      const fingerprint = JSON.stringify(sortieInsert, Object.keys(sortieInsert).sort())
      const previousAttempt = idempotencyAttempt.current
      const idempotencyKey = previousAttempt?.fingerprint === fingerprint
        ? previousAttempt.key
        : crypto.randomUUID()
      idempotencyAttempt.current = { key: idempotencyKey, fingerprint }
      const sortieRes: any = await apiRequest('POST', '/sorties-fonds', {
        body: sortieInsert,
        headers: { 'Idempotency-Key': idempotencyKey },
      })
      // Après succès, la prochaine opération volontaire reçoit une nouvelle clé.
      // En cas d'erreur réseau, la clé reste disponible pour un rejeu idempotent.
      idempotencyAttempt.current = null

      // On lit la réponse du serveur plutôt que le formulaire : en multi-postes le
      // champ local est vide, alors que la sortie créée porte « Réparti sur N postes ».
      const budgetLabel = formatBudgetLabel(sortieRes) || (formData.rubrique_code || '')
      const selectedOrdreDirect =
        formData.type_sortie === 'sortie_directe' && formData.ordre_decaissement_id
          ? ordresDirects.find((o) => String(o.id) === String(formData.ordre_decaissement_id))
          : null
      // « Autorisé par » : le vrai autorisateur de la tranche/ordre (auto).
      const autoUser = (selectedOrdre as any)?.autorise_par_user
      const autorisateurTranche = autoUser
        ? `${autoUser.prenom || ''} ${autoUser.nom || ''}`.trim()
        : ''
      const pdfSortieBase = selectedReq
        ? { ...sortieRes, requisition: { ...(sortieRes?.requisition || {}), ...selectedReq } }
        : selectedOrdreDirect
          ? { ...sortieRes, ordre_numero: selectedOrdreDirect.numero_ordre }
          : { ...sortieRes }
      const pdfSortie = autorisateurTranche
        ? { ...pdfSortieBase, autorisateur_tranche: autorisateurTranche }
        : pdfSortieBase

      try {
        const pdfBlob = await generateSortieFondsPDF(pdfSortie, budgetLabel, 'blob')
        if (pdfBlob && sortieRes?.id) {
          const pdfForm = new FormData()
          pdfForm.append(
            'file',
            pdfBlob,
            `sortie_${sortieRes.reference_numero || sortieRes.id}.pdf`
          )
          justificatifFiles.forEach((file) => {
            pdfForm.append('attachments', file, file.name)
          })
          await apiRequest('POST', `/sorties-fonds/${sortieRes.id}/pdf`, { params: { notify: true }, body: pdfForm })
        }
      } catch (pdfError) {
        console.error('Error uploading sortie PDF:', pdfError)
      }

      // Le panneau de succès (récapitulatif + impression du bon) est rendu par cette
      // page. Or Layout.tsx enveloppe l'Outlet dans un <div key={location.pathname}> :
      // changer d'URL démonte la page et détruit son état. Sur /sorties-fonds/nouvelle,
      // il faut donc différer le retour à la liste jusqu'à la fermeture du panneau,
      // sinon celui-ci est détruit avant d'avoir été peint.
      const showsSuccessPanel =
        formData.type_sortie === 'requisition'
        || formData.type_sortie === 'remboursement'
        || formData.type_sortie === 'sortie_directe'

      if (formData.type_sortie === 'requisition' || formData.type_sortie === 'remboursement') {
        // Aucun appel de statut ici : POST /sorties-fonds met déjà la réquisition à
        // jour dans la même transaction (statut PAYEE + payee_par/payee_le quand le
        // cumul des sorties VALIDES atteint le montant total, EN_DECAISSEMENT pour un
        // paiement partiel), et enregistre l'historique — cas progressif comme
        // classique. Le PUT /requisitions qui se trouvait ici faisait doublon et était
        // systématiquement rejeté en 409 par le verrou historique
        // (ensure_requisition_editable), la réquisition étant par construction déjà
        // dans un statut final à cet instant.

        const isRemboursementSortie = formData.type_sortie === 'remboursement'
        const transportRef =
          (selectedReq as any)?.remboursement_transport?.reference_numero ||
          (selectedReq as any)?.remboursement_transport?.numero_remboursement ||
          (sortieRes as any)?.requisition?.remboursement_transport?.reference_numero ||
          (sortieRes as any)?.requisition?.remboursement_transport?.numero_remboursement
        setLastCreatedSortie({
          requisition: selectedReq,
          sortie: {
            type_sortie: formData.type_sortie,
            document_label: isRemboursementSortie ? 'Remboursement transport' : 'Réquisition',
            document_reference: isRemboursementSortie
              ? transportRef || selectedReq?.numero_requisition || ''
              : selectedReq?.numero_requisition || '',
            montant_paye: parseFloat(formData.montant_paye),
            mode_paiement: formData.mode_paiement,
            date_paiement: formData.date_paiement,
            reference: formData.reference
          },
          // Permet le bouton « Imprimer le bon de sortie » dans le panneau de succès,
          // à remettre au bénéficiaire pour signature.
          pdfSortie,
          budgetLabel,
        })
        setShowSuccessNotification(true)
      } else if (formData.type_sortie === 'sortie_directe') {
        // Sortie directe : proposer immédiatement l'impression du bon de
        // sortie à la caisse, comme pour une réquisition.
        setLastCreatedSortie({
          requisition: {
            numero_requisition: selectedOrdreDirect?.numero_ordre || sortieRes?.reference_numero || '',
            objet: formData.motif,
            montant_total: parseFloat(formData.montant_paye),
          },
          sortie: {
            type_sortie: formData.type_sortie,
            document_label: 'Sortie directe',
            document_reference: selectedOrdreDirect?.numero_ordre || sortieRes?.reference_numero || '',
            montant_paye: parseFloat(formData.montant_paye),
            mode_paiement: formData.mode_paiement,
            date_paiement: formData.date_paiement,
            reference: formData.reference || sortieRes?.reference_numero || ''
          },
          pdfSortie,
          budgetLabel,
        })
        setShowSuccessNotification(true)
      } else {
        notifySuccess(
          'Sortie enregistrée',
          `${getTypeSortieLabel(formData.type_sortie)} · ${parseFloat(formData.montant_paye).toFixed(2)} $ · ${formData.beneficiaire}`
        )
      }

      setShowForm(false)
      if (isCreatePage && !showsSuccessPanel) {
        navigate(`${listPath}${location.search}`)
      }
      setOrdresAutorises([])
      setFormData({
        type_sortie: 'requisition',
        requisition_id: '',
        ordre_decaissement_id: '',
        montant_paye: '',
        date_paiement: format(new Date(), 'yyyy-MM-dd'),
        mode_paiement: workspaceCanal === 'BANQUE' ? 'virement' : 'cash',
        reference: '',
        devise: 'USD',
        canal: workspaceCanal || 'CAISSE',
        compte_bancaire_id: workspaceCompteId,
        commentaire: '',
        motif: '',
        rubrique_code: '',
        budget_poste_id: '',
        service_id: defaultServiceId,
        beneficiaire: '',
        piece_justificative: '',
        fonds_tiers_operation_id: '',
      })
      setJustificatifFiles([])
      setBeneficiaireSaisie(BENEFICIAIRE_VIDE)
      setJustificatifTouche(false)
      invalidateSortiesFonds()
      window.dispatchEvent(new Event('dashboard-refresh'))
    } catch (error: any) {
      console.error('Error creating sortie:', error)
      let errorMessage = error?.message || 'Erreur inconnue'
      if (typeof errorMessage === 'string') {
        if (errorMessage.includes('Fonds insuffisants en caisse')) {
          errorMessage = 'Solde insuffisant en caisse. Approvisionnez la caisse ou choisissez un compte bancaire.'
        } else if (errorMessage.includes('Fonds insuffisants sur le compte')) {
          errorMessage = 'Solde insuffisant sur le compte sélectionné. Choisissez un autre compte ou approvisionnez-le.'
        }
      }
      notifyError("Erreur d'enregistrement", errorMessage)
    } finally {
      setSubmitting(false)
    }
  }

  const handleSaveDraft = async () => {
    if (submitting) return
    setSubmitting(true)
    try {
      const corps = {
        ...espaceDeclare,
        type_sortie: formData.type_sortie,
        requisition_id: formData.requisition_id || null,
        ordre_decaissement_id: formData.ordre_decaissement_id || null,
        rubrique_code: formData.rubrique_code || null,
        budget_poste_id: formData.budget_poste_id ? Number(formData.budget_poste_id) : null,
        service_id: formData.service_id ? Number(formData.service_id) : null,
        montant_paye: formData.montant_paye ? parseFloat(formData.montant_paye) : 0,
        date_paiement: formData.date_paiement || null,
        mode_paiement: formData.mode_paiement || 'cash',
        reference: formData.reference || null,
        devise: formData.devise || 'USD',
        canal: formData.canal || 'CAISSE',
        compte_bancaire_id: formData.compte_bancaire_id ? Number(formData.compte_bancaire_id) : null,
        caisse_id:
          ((formData.canal || 'CAISSE') === 'CAISSE' || formData.type_sortie === 'approvisionnement_caisse') && caisseChoisie
            ? Number(caisseChoisie)
            : null,
        motif: formData.motif || null,
        beneficiaire: formData.beneficiaire || null,
        piece_justificative: formData.piece_justificative || null,
        commentaire: formData.commentaire || null,
      }
      if (brouillonEnEdition) {
        await apiRequest('PUT', `/sorties-fonds/${brouillonEnEdition}/brouillon`, corps)
        notifySuccess('Brouillon corrigé', "Le bon a été mis à jour ; il n'est toujours pas payé.")
      } else {
        await apiRequest('POST', '/sorties-fonds/drafts', corps)
        notifySuccess('Brouillon enregistré', 'La sortie de fonds a été enregistrée en brouillon.')
      }
      invalidateSortiesFonds()
      setFilterStatut('BROUILLON')
      setPage(1)
      if (isCreatePage) {
        navigate(`${listPath}${location.search}`)
      } else {
        setShowForm(false)
      }
      setBrouillonEnEdition(null)
      resetSortieForm()
    } catch (error: any) {
      notifyError("Erreur d'enregistrement", error?.message || "Impossible d'enregistrer le brouillon.")
    } finally {
      setSubmitting(false)
    }
  }

  const formatCurrency = (amount: string | number | null | undefined) => {
    return new Intl.NumberFormat('fr-FR', {
      style: 'currency',
      currency: 'USD',
    }).format(toNumber(amount))
  }

  // La sortie se libelle dans sa propre devise ; la pièce autorisée, dans la
  // sienne. Formater l'approuvé dans la devise du paiement afficherait un
  // montant USD sous le symbole CDF.
  const formatAmountIn = (amount: string | number | null | undefined, devise?: string | null) => {
    const currency = String(devise || 'USD').toUpperCase()
    return new Intl.NumberFormat('fr-FR', {
      style: 'currency',
      currency,
      maximumFractionDigits: currency === 'CDF' ? 0 : 2,
    }).format(toNumber(amount))
  }

  const canCreate = hasPermission('sorties_fonds')
  const canExecutePayment = hasPermission('can_execute_payment')

  const filteredSorties = sortiesList

  // Les retours s'intercalent dans la page 1 à leur date : chacun avant la
  // première sortie payée avant lui (l'ordre des sorties ne change pas). Ceux
  // qui sont plus anciens que toute la page se rangent en fin de page 1.
  const { retoursAvantSortie, retoursSansSortie } = useMemo(() => {
    const avant = new Map<number, any[]>()
    const reste: any[] = []
    if (page !== 1) return { retoursAvantSortie: avant, retoursSansSortie: reste }
    const dateDe = (value: any) => new Date(value || 0).getTime()
    ;[...retoursPeriode]
      .sort((a, b) => dateDe(b.date_retour) - dateDe(a.date_retour))
      .forEach((retour) => {
        const index = filteredSorties.findIndex(
          (sortie) => dateDe((sortie as any).date_paiement) < dateDe(retour.date_retour),
        )
        if (index === -1) reste.push(retour)
        else avant.set(index, [...(avant.get(index) || []), retour])
      })
    return { retoursAvantSortie: avant, retoursSansSortie: reste }
  }, [retoursPeriode, filteredSorties, page])

  const renderRetourRow = (retour: any) => (
    <tr key={`retour-${retour.id}`} className={styles.rowRetour} title="Retour en trésorerie : la sortie d'origine n'est pas modifiée">
      <td>
        <div className={styles.cellStack}>
          <strong className={styles.cellPrimary}>{format(new Date(retour.date_retour), 'dd/MM/yyyy')}</strong>
          {retour.reference_numero && <span className={styles.cellSecondary}>{retour.reference_numero}</span>}
        </div>
      </td>
      <td>
        <div className={styles.cellStack}>
          <span className={styles.retourBadge}>↩ Retour</span>
          <span className={styles.senseHint}>{retour.type_retour}</span>
        </div>
      </td>
      <td>
        <div className={styles.cellStack}>
          <span className={styles.cellPrimary}>
            Sur {retour.sortie_reference || 'sortie'}
            {retour.sortie_date ? ` du ${format(new Date(retour.sortie_date), 'dd/MM/yyyy')}` : ''}
          </span>
          {retour.numero_requisition && <span className={styles.cellSecondary}>{retour.numero_requisition}</span>}
        </div>
      </td>
      <td>
        <div className={styles.cellStack}>
          <span className={styles.cellPrimary}>{retour.motif || 'Reliquat rendu'}</span>
          {retour.sortie_beneficiaire && <span className={styles.cellSecondary}>{retour.sortie_beneficiaire}</span>}
        </div>
      </td>
      <td>
        <span className={styles.cellPrimary}>
          {[retour.budget_poste_code, retour.budget_poste_libelle].filter(Boolean).join(' - ') || '-'}
        </span>
      </td>
      <td>
        <div className={styles.cellStack}>
          <strong className={styles.amountRetour}>−{formatCurrency(retour.montant)}</strong>
          <span className={styles.cellSecondary}>
            Reste à justifier : {formatCurrency(retour.reste_a_justifier_apres)}
          </span>
        </div>
      </td>
      <td>
        <span className={styles.cellPrimary}>{getModePaiementLabel(retour.mode)}</span>
      </td>
      <td>{renderStatutBadge('VALIDE')}</td>
      <td />
    </tr>
  )
  const totalSorties = totalMontantSorties
  const hasActiveFilters = Boolean(
    dateDebut || dateFin || filterType || filterModePaiement || filterStatut || filterNumeroRequisition || filterNumero
  )

  const retirerFiltreNature = useCallback(() => {
    const next = new URLSearchParams(searchParams)
    next.delete('nature_mouvement')
    setSearchParams(next, { replace: true })
    setPage(1)
  }, [searchParams, setSearchParams])

  const resetFilters = useCallback(() => {
    if (natureParam) retirerFiltreNature()
    setDateDebut(today)
    setDateFin(today)
    setPendingDateDebut(today)
    setPendingDateFin(today)
    setFilterType('')
    setFilterModePaiement('')
    setFilterStatut('')
    setFilterNumeroRequisition('')
    setFilterNumero('')
    setPage(1)
  }, [today, natureParam, retirerFiltreNature])

  const isCancelable = (sortie: SortieFonds) => {
    // Ligne du moteur dédié : « annuler » y crée un transfert inverse daté du
    // jour au lieu de réécrire la période d'origine. La fenêtre de 30 minutes
    // n'a donc rien à protéger — et l'appliquer laisserait une erreur ancienne
    // sans correction possible. Une ligne déjà contre-passée, elle, l'est
    // définitivement : corriger la correction est un nouveau transfert.
    if ((sortie as any)?.origine === 'transfert_interne') {
      return String((sortie as any)?.statut || '').toUpperCase() !== 'CONTREPASSE'
    }
    const reference = sortie.created_at || sortie.date_paiement
    if (!reference) return true
    const refDate = new Date(reference)
    if (Number.isNaN(refDate.getTime())) return true
    const diffMs = Date.now() - refDate.getTime()
    return diffMs <= 30 * 60 * 1000
  }

  // Passé 30 minutes, qui a le droit d'annuler le peut encore (motif
  // obligatoire, annulation marquée tardive dans l'audit) : le backend applique
  // la même règle.
  const peutAnnuler = (sortie: SortieFonds) => isCancelable(sortie) || canUpdateStatut

  const canEditAnnulationMotif = (sortie: SortieFonds) => {
    const statut = String((sortie as any)?.statut || '').toUpperCase()
    if (statut !== 'ANNULEE') return true
    const annuleeLe = (sortie as any)?.annulee_le
    if (!annuleeLe) return true
    const annuleeDate = new Date(annuleeLe)
    if (Number.isNaN(annuleeDate.getTime())) return true
    const diffMs = Date.now() - annuleeDate.getTime()
    return diffMs <= 5 * 60 * 1000
  }

  /** La ligne vient-elle du moteur dédié, où « annuler » veut dire « contre-passer » ? */
  const estContrepassable = (sortie: SortieFonds) =>
    (sortie as any)?.origine === 'transfert_interne'

  const statutActionDisabled = (sortie: SortieFonds) => {
    const statut = String((sortie as any)?.statut || '').toUpperCase()
    if (estContrepassable(sortie)) return statut === 'CONTREPASSE'
    return statut === 'ANNULEE'
      ? !peutAnnuler(sortie) || !canEditAnnulationMotif(sortie)
      : !peutAnnuler(sortie)
  }

  const statutActionTitle = (sortie: SortieFonds) => {
    const statut = String((sortie as any)?.statut || '').toUpperCase()
    if (estContrepassable(sortie)) {
      return statut === 'CONTREPASSE'
        ? 'Déjà contre-passée : corriger une correction demande un nouveau transfert'
        : 'Contre-passer : l’opération reste, un transfert inverse la compense'
    }
    if (statut === 'ANNULEE') {
      if (!peutAnnuler(sortie)) return 'Annulation impossible après 30 minutes'
      if (!canEditAnnulationMotif(sortie)) return 'Motif non modifiable après 5 minutes'
      return 'Modifier le motif'
    }
    if (!peutAnnuler(sortie)) return 'Annulation impossible après 30 minutes'
    return isCancelable(sortie) ? 'Annuler' : 'Annuler hors délai (motif obligatoire)'
  }

  const getTypeBadgeClass = (typeSortie: string) => {
    switch (typeSortie) {
      case 'requisition':
        return `${styles.typeBadge} ${styles.typeBadgeRequisition}`
      case 'remboursement':
        return `${styles.typeBadge} ${styles.typeBadgeRefund}`
      case 'versement_banque':
        return `${styles.typeBadge} ${styles.typeBadgeTransfer}`
      case 'approvisionnement_caisse':
        return `${styles.typeBadge} ${styles.typeBadgeAppro}`
      default:
        return `${styles.typeBadge} ${styles.typeBadgeDirect}`
    }
  }

  const getTypeLabel = (typeSortie: string) => {
    if (typeSortie === 'requisition') return 'Réquisition'
    if (typeSortie === 'remboursement') return 'Remboursement'
    if (typeSortie === 'versement_banque') return 'Versement'
    if (typeSortie === 'approvisionnement_caisse') return 'Approvisionnement'
    return 'Sortie directe'
  }

  const getModePaiementLabel = (modePaiement: string) => {
    if (modePaiement === 'cash') return 'Cash'
    if (modePaiement === 'mobile_money') return 'Mobile Money'
    if (modePaiement === 'card') return 'Carte (Visa)'
    return 'Opération bancaire'
  }

  const exportToExcel = async () => {
    if (exportExcelEnCours) return
    const suffix = numeroRecherche
      ? numeroRecherche.replace(/[^\w.-]+/g, '-')
      : `${dateDebut || 'debut'}_${dateFin || 'fin'}`
    // Sans ce catch, un échec d'export partait en rejet de promesse non traité :
    // l'utilisateur cliquait, rien ne se passait, aucun message. C'est
    // précisément le refus d'export trop volumineux qui doit se voir.
    setExportExcelEnCours(true)
    try {
      await downloadExcel('/exports/sorties-fonds', {
        date_debut: periodeDebut,
        date_fin: periodeFin,
        canal: workspaceCanal || undefined,
        compte_bancaire_id: workspaceCompteId || undefined,
        caisse_id: workspaceCaisseId || undefined,
        type_sortie: filterType,
        mode_paiement: filterModePaiement,
        statut: filterStatut,
        requisition_numero: filterNumeroRequisition,
        numero: numeroRecherche,
        avec_annulations: exportAvecAnnulations,
      }, `sorties_fonds_${suffix}.xlsx`, {
        // Le serveur a répondu 202 : la génération dure et le bouton désactivé
        // ne dit pas pourquoi. Sans ce message, l'attente est indiscernable
        // d'une interface bloquée.
        onMiseEnFile: () =>
          notifyInfo(
            'Export en préparation',
            "Cet export est généré en arrière-plan. Laissez cette page ouverte : le téléchargement démarrera automatiquement dès que le fichier sera prêt.",
          ),
      })
    } catch (error: any) {
      notifyError('Export Excel impossible', error?.message || "Impossible d'exporter les sorties de fonds.")
    } finally {
      setExportExcelEnCours(false)
    }
  }

  const exportToPDF = async () => {
    try {
      const sortiesRes = await apiRequest<any>('GET', '/sorties-fonds', {
        params: {
          include: 'requisition',
          date_debut: periodeDebut,
          date_fin: periodeFin,
          canal: workspaceCanal || undefined,
          compte_bancaire_id: workspaceCompteId || undefined,
          caisse_id: workspaceCaisseId || undefined,
          type_sortie: filterType,
          mode_paiement: filterModePaiement,
          statut: filterStatut,
          requisition_numero: filterNumeroRequisition,
          numero: numeroRecherche || undefined,
          order: 'created_at.desc',
          limit: 5000,
          offset: 0,
        },
      })
      const sortiesForPdf = Array.isArray(sortiesRes) ? sortiesRes : (sortiesRes?.items ?? [])
      // Retours en caisse de la période (lignes négatives). On les omet si l'on
      // filtre sur un type/mode/statut spécifique de sortie, que les retours ne portent pas.
      const includeRetours =
        !filterType && !filterModePaiement && (!filterStatut || filterStatut === 'ALL' || filterStatut === 'VALIDE')
      let retours: any[] = []
      if (includeRetours) {
        try {
          const res = await apiRequest<any>('GET', '/retours-caisse', {
            params: {
              date_debut: periodeDebut,
              date_fin: periodeFin,
              canal: workspaceCanal || undefined,
              compte_bancaire_id: workspaceCompteId || undefined,
              caisse_id: workspaceCaisseId || undefined,
              numero: numeroRecherche || undefined,
              statut: 'VALIDE',
              limit: 5000,
            },
          })
          retours = Array.isArray(res) ? res : res?.items || []
        } catch {
          retours = []
        }
      }
      await generateSortiesReportPDF(sortiesForPdf as any[], {
        dateDebut: periodeDebut,
        dateFin: periodeFin,
        retours,
        filters: [
          filtreEspacePdf({
            canal: workspaceCanal,
            caisseId: workspaceCaisseId,
            compteId: workspaceCompteId,
            tous: vueEnsemble,
            caisses,
            comptes: comptesBancaires,
          }),
          filterType ? { label: 'Type', value: getTypeLabel(filterType) } : null,
          filterModePaiement ? { label: 'Mode', value: getModePaiementLabel(filterModePaiement) } : null,
          filterStatut ? { label: 'Statut', value: filterStatut === 'ALL' ? 'Tous' : filterStatut } : null,
          filterNumeroRequisition ? { label: 'N° Réquisition', value: filterNumeroRequisition } : null,
          numeroRecherche ? { label: 'N° sortie / retour', value: numeroRecherche } : null,
        ],
      })
    } catch (error: any) {
      console.error('Erreur export PDF sorties:', error)
      notifyError('Erreur', error?.message || "Impossible de générer le rapport PDF.")
    }
  }

  const sourceComplete = isSortieDirecte
    ? Boolean(formData.ordre_decaissement_id)
    : requiresApprovedRequisition
      ? Boolean(formData.requisition_id && (!isProgressif || formData.ordre_decaissement_id))
      : true
  const beneficiaryComplete = isTransfertInterne || Boolean(formData.beneficiaire.trim())
  const imputationComplete = isTransfertInterne || sansImpactBudgetaire || posteDefiniParSource || Boolean(formData.budget_poste_id)
  const paymentComplete = Boolean(
    currentPaymentAmount > 0 &&
    formData.date_paiement &&
    (!showCompteSourceSelector || compteImposeParOrdre || formData.compte_bancaire_id) &&
    (!['mobile_money', 'virement'].includes(formData.mode_paiement) || formData.reference.trim())
  )
  const verificationComplete = Boolean(
    sourceComplete &&
    beneficiaryComplete &&
    imputationComplete &&
    paymentComplete &&
    formData.motif.trim() &&
    !amountExceedsRemaining
  )
  const devisePieceAutorisee = (selectedRequisition as any)?.devise || 'USD'
  const summarySource = selectedRequisition?.numero_requisition
    || selectedOrdre?.numero_ordre
    || getTypeSortieLabel(formData.type_sortie)
  const summaryPayment = isTransfertInterne
    ? isVersementBanque
      ? 'Transfert · Caisse vers banque'
      : 'Transfert · Banque vers caisse'
    : `${getModePaiementLabel(formData.mode_paiement)} · ${formData.canal === 'CAISSE' ? 'Caisse' : 'Banque'}`
  const summaryStatus = brouillonEnEdition
    ? 'Brouillon en correction'
    : verificationComplete
      ? 'Prête à valider'
      : 'En préparation'

  if (loading || permissionsLoading) {
    return (
      <div className={styles.loading}>
        <div className={styles.skeletonGrid}>
          {Array.from({ length: 4 }).map((_, idx) => (
            <div key={`sortie-skel-${idx}`} className={styles.skeletonCard}>
              <div className={styles.skeletonLine} />
              <div className={styles.skeletonLineShort} />
              <div className={styles.skeletonLine} />
            </div>
          ))}
        </div>
      </div>
    )
  }

  return (
    <div className={styles.container}>
      {!embedded && (
        <PageHeader
          title={isCreatePage ? 'Nouvelle sortie de fonds' : 'Sorties de fonds'}
          subtitle={isCreatePage ? "Enregistrez le paiement d'une réquisition approuvée" : 'Enregistrement des paiements effectués'}
          actions={
            isCreatePage ? (
              <div className={styles.headerActions}>
                <Link to="/" className={styles.breadcrumbLink}>Accueil</Link>
                <span className={styles.breadcrumbSeparator}>›</span>
                <Link to={`${listPath}${location.search}`} className={styles.breadcrumbLink}>{dansEspace ? 'Trésorerie' : 'Sorties de fonds'}</Link>
                <span className={styles.breadcrumbSeparator}>›</span>
                <span className={styles.breadcrumbCurrent}>Nouvelle sortie</span>
                <Link to={`${listPath}${location.search}`} className={styles.secondaryBtn}>
                  Retour à la liste
                </Link>
                <button
                  type="submit"
                  form="sortie-fonds-form"
                  className={styles.primaryBtn}
                  disabled={submitting || noApprovedRequisitionAvailable || amountExceedsRemaining || (isCashClosed && formData.mode_paiement === 'cash')}
                >
                  {submitting ? 'Enregistrement...' : 'Enregistrer la sortie'}
                </button>
              </div>
            ) : canCreate && (
              <div className={styles.headerActions}>
                <Link to="/clients" className={styles.secondaryBtn}>
                  Gérer les clients
                </Link>
                <Link to="/cloture-caisse" className={styles.secondaryBtn}>
                  {isCashClosed ? 'Ouvrir la caisse' : 'Clôture de la journée'}
                </Link>
                <button type="button" className={styles.secondaryBtn} onClick={() => setAttenteOuverte(true)}>
                  Justificatifs en attente ({justificatifsEnAttente.length}
                  {justificatifsEnRetard > 0 ? `, dont ${justificatifsEnRetard} en retard` : ''})
                </button>
                <Link to={`${createPath}${location.search}`} className={styles.primaryBtn}>
                  + Nouvelle sortie
                </Link>
              </div>
            )
          }
        />
      )}
      {embedded && !isCreatePage && (
        <div className={styles.embeddedToolbar}>
          {canCreate && !vueEnsemble && (
            <div className={styles.headerActions}>
              <Link to="/clients" className={styles.secondaryBtn}>
                Gérer les clients
              </Link>
              {/* La clôture se fait depuis le bandeau de l'espace, pour la caisse choisie. */}
              <button type="button" className={styles.secondaryBtn} onClick={() => setAttenteOuverte(true)}>
                Justificatifs en attente ({justificatifsEnAttente.length}
                {justificatifsEnRetard > 0 ? `, dont ${justificatifsEnRetard} en retard` : ''})
              </button>
              {workspaceCanal === 'CAISSE' && (
                <Link to={lienNouvelleSortie('versement_banque')} className={styles.secondaryBtn}>
                  Verser à la banque
                </Link>
              )}
              {workspaceCanal === 'BANQUE' && voitLaBanque && (
                <Link to={lienNouvelleSortie('approvisionnement_caisse')} className={styles.secondaryBtn}>
                  Approvisionner une caisse
                </Link>
              )}
              <Link to={`${createPath}${location.search}`} className={styles.primaryBtn}>
                + Nouvelle sortie
              </Link>
            </div>
          )}
        </div>
      )}

      {!embedded && <CaisseSessionBanner caisseId={caisseChoisie ? Number(caisseChoisie) : null} />}

      {!isCreatePage && canCreate && requisitionsApprouveesList.length > 0 && (
        <div className={styles.infoBox}>
          {requisitionsApprouveesList.length > 0 && (
            <p className={styles.infoBoxText}>
              <strong>{requisitionsApprouveesList.length}</strong> réquisition{requisitionsApprouveesList.length > 1 ? 's' : ''} en attente{requisitionsApprouveesList.length > 1 ? 's' : ''} de traitement
            </p>
          )}
        </div>
      )}

      {!isCreatePage && <div className={styles.filtersSection}>
        <div className={styles.filtersHeader}>
          <h3 className={styles.filtersTitle}>Filtres</h3>
          <span className={styles.filtersMeta}>
            {totalCount} opération{totalCount > 1 ? 's' : ''}
          </span>
        </div>

        {natureParam && (
          <div className={styles.filtreNature}>
            <span>
              <strong>{libelleFiltreNature(natureParam)}</strong> · toutes périodes, les dates ci-dessous sont ignorées
            </span>
            <button type="button" onClick={retirerFiltreNature} aria-label="Retirer ce filtre">
              Retirer ×
            </button>
          </div>
        )}

        <div className={styles.filtersGrid}>
          <div className={styles.filterGroup}>
            <label>Type de sortie</label>
            <select
              value={filterType}
              onChange={(e) => setFilterType(e.target.value)}
            >
              <option value="">Tous les types</option>
              <option value="requisition">Réquisition</option>
              <option value="remboursement">Remboursement transport</option>
              <option value="versement_banque">Versement banque</option>
              {voitLaBanque && <option value="approvisionnement_caisse">Approvisionnement caisse</option>}
              <option value="sortie_directe">Sortie directe / tranche programmée</option>
            </select>
          </div>

          <div className={styles.filterGroup}>
            <label>Mode de paiement</label>
            <select
              value={filterModePaiement}
              onChange={(e) => setFilterModePaiement(e.target.value)}
            >
              <option value="">Tous les modes</option>
              <option value="cash">Cash</option>
              <option value="mobile_money">Mobile Money</option>
              <option value="virement">Opération bancaire</option>
            </select>
          </div>

          <div className={styles.filterGroup}>
            <label>Statut</label>
            <select
              value={filterStatut}
              onChange={(e) => setFilterStatut(e.target.value)}
            >
              <option value="">Actifs</option>
              <option value="BROUILLON">Brouillon</option>
              <option value="VALIDE">Validée</option>
              <option value="ANNULEE">Annulée</option>
              {/* Un transfert du moteur dédié n'est jamais « annulé » : il est
                  compensé par un transfert inverse, et reste dans les totaux. */}
              <option value="CONTREPASSE">Contre-passée</option>
              {hasPermission('view_cancelled_financial_operations') && <option value="ALL">Tous</option>}
            </select>
          </div>

          <div className={`${styles.filterGroup} ${styles.operationSearch}`}>
            <label htmlFor="filtre-numero-sortie">N° sortie / retour</label>
            <input
              id="filtre-numero-sortie"
              type="search"
              value={filterNumero}
              onChange={(e) => setFilterNumero(e.target.value)}
              placeholder="Ex. PAY-ADM-2026-00239"
              title="N° de sortie (PAY-…), n° de retour ou référence (chèque, virement). Cherche sur toutes les dates."
              aria-describedby="filtre-numero-aide"
            />
            {numeroTropCourt && <small id="filtre-numero-aide" className={styles.filterHint}>Saisissez au moins 3 caractères</small>}
            {numeroRecherche && <small id="filtre-numero-aide" className={styles.filterScope}>Recherche dans toutes les périodes</small>}
          </div>

          <div className={styles.filterGroup}>
            <label>N° Réquisition</label>
            <input
              type="text"
              value={filterNumeroRequisition}
              onChange={(e) => setFilterNumeroRequisition(e.target.value)}
              placeholder="Rechercher..."
            />
          </div>

          <div className={styles.filterGroup}>
            <label>Date début</label>
            <input
              type="date"
              value={pendingDateDebut}
              onChange={(e) => setPendingDateDebut(e.target.value)}
              disabled={Boolean(numeroRecherche)}
              title={numeroRecherche ? 'Les dates sont ignorées pendant une recherche par numéro.' : undefined}
            />
          </div>

          <div className={styles.filterGroup}>
            <label>Date fin</label>
            <input
              type="date"
              value={pendingDateFin}
              onChange={(e) => setPendingDateFin(e.target.value)}
              disabled={Boolean(numeroRecherche)}
              title={numeroRecherche ? 'Les dates sont ignorées pendant une recherche par numéro.' : undefined}
            />
          </div>
        </div>

        <div className={styles.filtersActions}>
          <div className={styles.pageSize}>
            <label>Affichage</label>
            <select value={String(pageSize)} onChange={(e) => setPageSize(Number(e.target.value))}>
              <option value="20">20 / page</option>
              <option value="50">50 / page</option>
              <option value="100">100 / page</option>
            </select>
          </div>
          <button
            type="button"
            onClick={applyDateFilters}
            className={styles.applyBtn}
            disabled={!hasPendingDateFilters || Boolean(numeroRecherche)}
          >
            Appliquer la période
          </button>
          {hasActiveFilters && (
            <button
              onClick={resetFilters}
              className={styles.resetBtn}
            >
              Réinitialiser
            </button>
          )}
          {totalCount > 0 && hasPermission('view_cancelled_financial_operations') && (
            <ExportAnnulationsToggle
              checked={exportAvecAnnulations}
              onChange={setExportAvecAnnulations}
            />
          )}
          {totalCount > 0 && (
            <button
              onClick={exportToExcel}
              className={styles.exportBtn}
              disabled={exportExcelEnCours}
            >
              <FileSpreadsheet size="1em" style={{ verticalAlign: '-0.125em' }} aria-hidden="true" /> {exportExcelEnCours ? 'Export en cours…' : 'Exporter Excel'}
            </button>
          )}
          {filteredSorties.length > 0 && (
            <button
              onClick={exportToPDF}
              className={styles.exportBtn}
            >
              <FileText size="1em" style={{ verticalAlign: '-0.125em' }} aria-hidden="true" /> Exporter PDF
            </button>
          )}
        </div>

        <div className={styles.summaryBox}>
          <div className={styles.summaryContent}>
            <div>
              <div className={styles.summaryLabel}>Total des sorties sur la période</div>
              <div className={styles.summaryCount}>
                {totalCount} opération{totalCount > 1 ? 's' : ''} • Montant total
              </div>
            </div>
            <div className={styles.summaryValue}>{formatCurrency(totalSorties)}</div>
          </div>
          {(totalTransfertsInternes > 0 || totalRetoursCaisse > 0) && (
            <div
              style={{
                display: 'flex',
                gap: '24px',
                flexWrap: 'wrap',
                marginTop: '10px',
                paddingTop: '10px',
                borderTop: '1px solid rgba(0,0,0,0.08)',
              }}
            >
              <div>
                <div style={{ fontSize: '12px', color: '#6b7280' }}>
                  Dépenses réelles{totalRetoursCaisse > 0 ? ' (brut)' : ''}
                </div>
                <div style={{ fontWeight: 700, color: '#b91c1c' }}>
                  {formatCurrency(totalDepensesReelles)}
                </div>
              </div>
              {totalRetoursCaisse > 0 && (
                <>
                  <div>
                    <div style={{ fontSize: '12px', color: '#6b7280' }}>Retours en trésorerie</div>
                    <div style={{ fontWeight: 700, color: '#047857' }}>
                      −{formatCurrency(totalRetoursCaisse)}
                    </div>
                  </div>
                  <div>
                    <div style={{ fontSize: '12px', color: '#6b7280' }}>Dépenses nettes</div>
                    <div style={{ fontWeight: 700, color: '#b91c1c' }}>
                      {formatCurrency(totalDepensesNettes)}
                    </div>
                  </div>
                </>
              )}
              {totalTransfertsInternes > 0 && (
                <div>
                  <div style={{ fontSize: '12px', color: '#6b7280' }}>
                    Transferts internes — volume (caisse ↔ banque)
                  </div>
                  <div style={{ fontWeight: 700, color: '#1d4ed8' }}>
                    {formatCurrency(totalTransfertsInternes)}
                  </div>
                  {/* Le volume compte les mouvements, le net dit ce qui a
                      réellement changé de poche. Un versement contre-passé
                      affiche le double en volume et zéro en net : sans cette
                      seconde ligne, le lecteur conclut que le double est sorti. */}
                  <div style={{ fontSize: '11px', color: '#6b7280', marginTop: '2px' }}>
                    dont net caisse → banque{' '}
                    <strong style={{ color: netTransfertsInternes === 0 ? '#047857' : '#1d4ed8' }}>
                      {netTransfertsInternes < 0 ? '−' : ''}
                      {formatCurrency(Math.abs(netTransfertsInternes))}
                    </strong>
                    {netTransfertsInternes === 0 && ' — la trésorerie n’a pas bougé'}
                  </div>
                </div>
              )}
              {totalRetoursCaisse > 0 && (
                <div>
                  <div style={{ fontSize: '12px', color: '#6b7280' }}>
                    Total net = export Excel
                  </div>
                  <div style={{ fontWeight: 700, color: '#111827' }}>
                    {formatCurrency(totalMontantSorties - totalRetoursCaisse)}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>}

      {!isCreatePage && totalCount > 0 && (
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

      {(showForm || isCreatePage) && (
        <div className={isCreatePage ? styles.createPageShell : styles.modal}>
          <div className={isCreatePage ? styles.createPageContent : styles.modalContent}>
            {!isCreatePage && (
              <div className={styles.modalHeader}>
                <h2>{brouillonEnEdition ? 'Corriger le bon (brouillon)' : 'Nouvelle sortie de fonds'}</h2>
                <button onClick={closeCreationForm} className={styles.closeBtn}>×</button>
              </div>
            )}

            <form id="sortie-fonds-form" onSubmit={handleSubmit} className={`${styles.form} ${isCreatePage ? styles.createForm : ''}`}>
              {isCreatePage && (
                <SortieSectionNav
                  items={[
                    { id: 'sortie-section-source', label: 'Source', complete: sourceComplete && Boolean(formData.motif.trim()) },
                    ...(!isTransfertInterne
                      ? [
                          { id: 'sortie-section-beneficiaire', label: 'Bénéficiaire', complete: beneficiaryComplete },
                          { id: 'sortie-section-imputation', label: 'Imputation', complete: imputationComplete },
                        ]
                      : []),
                    { id: 'sortie-section-paiement', label: 'Paiement', complete: paymentComplete },
                    {
                      id: 'sortie-section-justificatifs',
                      label: 'Justificatifs',
                      complete: Boolean(formData.piece_justificative.trim() || justificatifFiles.length > 0),
                      optional: true,
                    },
                    { id: 'sortie-section-verification', label: 'Vérification', complete: verificationComplete },
                  ]}
                />
              )}
              <div className={isCreatePage ? styles.createLayout : undefined}>
                <div className={styles.createMain}>
              <SortieSection
                id="sortie-section-source"
                number={1}
                title="Source et autorisation"
                description="Identifiez la pièce autorisée, le service et le motif avant d’exécuter le paiement."
              >
              <div className={styles.sectionGrid}>
              <div className={styles.field}>
                <label>Type de sortie *</label>
                <select
                  value={formData.type_sortie}
                  onChange={(e) => {
                    const nextType = e.target.value as TypeSortieFonds
                    const versement = nextType === 'versement_banque'
                    const appro = nextType === 'approvisionnement_caisse'
                    setFormData({
                      ...formData,
                      type_sortie: nextType,
                      requisition_id: '',
                      ordre_decaissement_id: '',
                      montant_paye: '',
                      motif: versement
                        ? 'Dépôt des recettes journalières à la banque'
                        : appro
                          ? 'Approvisionnement de la caisse depuis la banque'
                          : '',
                      rubrique_code: '',
                      beneficiaire: '',
                      budget_poste_id: '',
                      // Versement : caisse -> banque. Approvisionnement :
                      // banque -> caisse. Le canal indique d'où sort l'argent.
                      canal: versement ? 'CAISSE' : appro ? 'BANQUE' : formData.canal,
                      mode_paiement: versement || appro ? 'cash' : formData.mode_paiement,
                      compte_bancaire_id: versement || appro ? '' : formData.compte_bancaire_id
                    })
                    setOrdresAutorises([])
                    setRubriqueLocked(false)
                    setRubriqueLockMessage('')
                    setServiceLocked(false)
                    setServiceLockMessage('')
                  }}
                  required
                >
                  {CATEGORIES_SORTIE.map((categorie) => (
                    <optgroup key={categorie.label} label={categorie.label}>
                      {categorie.types.filter(typeOffert).map((type) => (
                        <option key={type.value} value={type.value}>
                          {type.label}
                        </option>
                      ))}
                    </optgroup>
                  ))}
                </select>
              </div>

              {requiresApprovedRequisition && (() => {
                const isRemboursementSortie = formData.type_sortie === 'remboursement'
                const requisitionsSource = approvedRequisitionsForType
                return (
                <div className={`${styles.field} ${styles.wideField}`}>
                  <label>
                    {isRemboursementSortie
                      ? 'Remboursement transport approuvé *'
                      : 'Réquisition approuvée *'}
                  </label>
                  <select
                    value={formData.requisition_id}
                    onChange={async (e) => {
                      const selectedId = e.target.value
                      const req = requisitionsSource.find(r => String(r.id) === String(selectedId))
                      const reqBeneficiaire = String((req as any)?.beneficiaire || (req as any)?.instance_beneficiaire || '')
                      const reqDevise = String((req as any)?.devise || 'USD').toUpperCase()
                      // Le mode porté par la réquisition n'impose une trésorerie que si
                      // ses lignes s'accordent : « mixte » ne désigne aucun canal, c'est
                      // l'ordre de décaissement choisi ensuite qui tranchera.
                      const reqMode = String(req?.mode_paiement || '').toLowerCase()
                      const modeImpose = reqMode && reqMode !== 'mixte' ? (reqMode as ModePaiement) : null
                      const enforcedCanal = modeImpose
                        ? (modeImpose === 'cash' ? 'CAISSE' : 'BANQUE')
                        : formData.canal
                      const requisitionAccount = comptesBancaires.find(
                        (compte) => String(compte.id) === String(req?.compte_bancaire_id || '')
                      )
                      const nextDevise = reqDevise || requisitionAccount?.devise || formData.devise
                      const matchingAccounts = comptesBancaires.filter(
                        (compte) =>
                          String(compte.account_type || 'BANK').toUpperCase() === (enforcedCanal === 'CAISSE' ? 'CASH' : 'BANK') &&
                          String(compte.devise || '').toUpperCase() === String(nextDevise || 'USD')
                      )
                      const nextCompteId = resolveSelectableCompteId(
                        matchingAccounts,
                        enforcedCanal,
                        requisitionAccount ? String(requisitionAccount.id) : formData.compte_bancaire_id
                      )
                      const reqProgressif = !!(req as any)?.decaissement_progressif
                      setFormData({
                        ...formData,
                        requisition_id: selectedId,
                        ordre_decaissement_id: '',
                        montant_paye: req ? (reqProgressif ? '' : req.montant_total.toString()) : '',
                        beneficiaire: reqBeneficiaire,
                        motif: req ? req.objet : '',
                        mode_paiement: modeImpose || formData.mode_paiement,
                        devise: nextDevise,
                        service_id: req?.service_id ? String(req.service_id) : formData.service_id,
                        canal: enforcedCanal,
                        compte_bancaire_id: nextCompteId
                      })
                      if (reqProgressif) {
                        loadOrdresAutorises(selectedId)
                      } else {
                        setOrdresAutorises([])
                      }
                      if (req?.service_id) {
                        setServiceLocked(true)
                        setServiceLockMessage('Service verrouillé par la réquisition')
                      } else {
                        setServiceLocked(false)
                        setServiceLockMessage('')
                      }
                      await applyRequisitionRubrique(selectedId)
                      // Réquisition classique déjà partiellement payée : pré-remplir
                      // le montant avec le reste dû (source serveur fiable) pour un
                      // complément en un clic. Réquisition neuve : le total est conservé.
                      if (req && !reqProgressif) {
                        try {
                          const solde = await apiRequest<any>('GET', `/sorties-fonds/requisitions/${selectedId}/solde`)
                          const reste = Number(solde?.reste)
                          if (Number.isFinite(reste) && reste > 0 && reste < toNumber(req.montant_total)) {
                            setFormData(prev => ({ ...prev, montant_paye: String(reste) }))
                          }
                        } catch {
                          /* silencieux : on conserve le total pré-rempli */
                        }
                      }
                    }}
                    disabled={requisitionsSource.length === 0}
                    required
                  >
                    <option value="">
                      {isRemboursementSortie
                        ? 'Sélectionner un remboursement...'
                        : 'Sélectionner une réquisition...'}
                    </option>
                    {requisitionsSource.length === 0 && (
                      <option value="" disabled>
                        {isRemboursementSortie
                          ? 'Aucun remboursement transport approuvé'
                          : 'Aucune réquisition approuvée'}
                      </option>
                    )}
                    {requisitionsSource.map(req => (
                      <option key={req.id} value={req.id}>
                        {req.numero_requisition} - {req.objet} ({formatCurrency(req.montant_total)})
                      </option>
                    ))}
                  </select>
                  {requisitionsSource.length === 0 && (
                    <small style={{ color: '#b91c1c', fontSize: '12px', display: 'block', marginTop: '6px' }}>
                      {isRemboursementSortie
                        ? 'Aucun remboursement transport approuvé disponible.'
                        : 'Aucune réquisition approuvée disponible.'}
                    </small>
                  )}
                  {selectedRequisition && (
                    <div className={styles.inlineActions}>
                      <div className={styles.selectionHint}>
                        {String(selectedRequisition.type_requisition || '').toLowerCase() === 'remboursement_transport'
                          ? 'Remboursement transport sélectionné'
                          : 'Réquisition sélectionnée'} :
                        {' '}
                        <strong>{selectedRequisition.numero_requisition}</strong>
                      </div>
                      {isPaymentRejectable(selectedRequisition) && !isProgressif && (
                        <button
                          type="button"
                          className={styles.dangerBtn}
                          onClick={() => rejectAtPayment(selectedRequisition)}
                        >
                          Rejeter à la sortie de fonds
                        </button>
                      )}
                      {isProgressif && (
                        <small style={{ color: '#6b7280', fontSize: '12px', display: 'block' }}>
                          Réquisition à décaissement progressif : le rejet global n'est pas possible ici.
                          L'annulation se fait <strong>tranche par tranche (ordre de décaissement)</strong> par
                          le demandeur, dans le Plan de décaissement de la réquisition.
                        </small>
                      )}
                    </div>
                  )}
                </div>
                )
              })()}

              {isSortieDirecte && (
                <div className={`${styles.field} ${styles.wideField}`}>
                  <label>Ordre de sortie directe à payer *</label>
                  <select
                    value={formData.ordre_decaissement_id}
                    onChange={(e) => {
                      const oid = e.target.value
                      const ordre = ordresDirects.find((o) => String(o.id) === String(oid))
                      const ordreServiceId = (ordre as any)?.service_id
                      setFormData({
                        ...formData,
                        ordre_decaissement_id: oid,
                        montant_paye: ordre ? String(toNumber(ordre.montant)) : '',
                        beneficiaire: ordre ? ordre.beneficiaire : '',
                        devise: ordre?.devise ? String(ordre.devise) : formData.devise,
                        motif: ordre?.motif ? String(ordre.motif) : formData.motif,
                        service_id: ordreServiceId ? String(ordreServiceId) : formData.service_id,
                      })
                      if (ordreServiceId) {
                        setServiceLocked(true)
                        setServiceLockMessage('Service verrouillé par la sortie directe programmée')
                      } else {
                        setServiceLocked(false)
                        setServiceLockMessage('')
                      }
                      if (!ordre) {
                        setRubriqueLocked(false)
                        setRubriqueLockMessage('')
                      }
                    }}
                    required
                    disabled={loadingOrdresDirects || ordresDirects.length === 0}
                  >
                    <option value="">
                      {loadingOrdresDirects
                        ? 'Chargement…'
                        : ordresDirects.length === 0
                          ? 'Aucune sortie directe autorisée en attente de paiement'
                          : 'Sélectionner une sortie directe à payer…'}
                    </option>
                    {ordresDirects.map((o) => (
                      <option key={o.id} value={o.id}>
                        {o.numero_ordre} — {o.beneficiaire} ({toNumber(o.montant).toFixed(2)} {o.devise})
                      </option>
                    ))}
                  </select>
                  <small style={{ color: '#92400e', fontSize: '12px', display: 'block', marginTop: '6px' }}>
                    Sorties directes autorisées (sans réquisition) : montant et bénéficiaire sont
                    verrouillés. Les tranches de réquisitions progressives se paient via le mode
                    « Réquisition ».
                  </small>
                  {formData.ordre_decaissement_id && (
                    <button
                      type="button"
                      onClick={handlePrintOrdreDirect}
                      style={{
                        marginTop: '8px',
                        background: 'transparent',
                        color: '#1d4ed8',
                        border: '1px solid #93c5fd',
                        borderRadius: '6px',
                        padding: '6px 12px',
                        fontSize: '12px',
                        fontWeight: 600,
                        cursor: 'pointer',
                      }}
                    >
                      <Printer size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />Imprimer le bon de sortie directe
                    </button>
                  )}
                </div>
              )}

              {requiresApprovedRequisition && isProgressif && (
                <div className={`${styles.field} ${styles.wideField}`}>
                  <label>Ordre de décaissement autorisé *</label>
                  <select
                    value={formData.ordre_decaissement_id}
                    onChange={(e) => {
                      const oid = e.target.value
                      const ordre = ordresAutorises.find((o) => String(o.id) === String(oid))
                      setFormData({
                        ...formData,
                        ordre_decaissement_id: oid,
                        montant_paye: ordre ? String(toNumber(ordre.montant)) : '',
                        beneficiaire: ordre ? ordre.beneficiaire : '',
                        devise: ordre?.devise ? String(ordre.devise) : formData.devise,
                      })
                    }}
                    required
                    disabled={loadingOrdres || ordresAutorises.length === 0}
                  >
                    <option value="">
                      {loadingOrdres
                        ? 'Chargement des ordres…'
                        : ordresAutorises.length === 0
                          ? 'Aucun ordre autorisé en attente'
                          : 'Sélectionner un ordre autorisé…'}
                    </option>
                    {ordresAutorises.map((o) => {
                      // Le volet de l'ordre apparaît dès la sélection : c'est lui qui
                      // décidera d'où l'argent sort, la caissière ne le choisira pas.
                      const canalOrdre = String(o.canal || '').toUpperCase()
                      const source = canalOrdre === 'CAISSE'
                        ? 'Caisse'
                        : canalOrdre === 'BANQUE'
                          ? `Banque${o.compte_bancaire_id ? ` — ${compteBancaireLabel(o.compte_bancaire_id)}` : ''}`
                          : ''
                      return (
                        <option key={o.id} value={o.id}>
                          {o.numero_ordre} — {o.beneficiaire} ({formatCurrency(o.montant)}){source ? ` · ${source}` : ''}
                        </option>
                      )
                    })}
                  </select>
                  <small style={{ color: '#4338ca', fontSize: '12px', display: 'block', marginTop: '6px' }}>
                    Réquisition à décaissement progressif : montant, bénéficiaire et volet de
                    règlement (canal et compte source) sont verrouillés par l'ordre autorisé par le
                    demandeur.
                  </small>
                  {isRequisitionMixte && !formData.ordre_decaissement_id && (
                    <small style={{ color: '#92400e', fontSize: '12px', display: 'block', marginTop: '4px' }}>
                      Réquisition à règlement mixte : ses lignes ne sortent pas toutes du même
                      endroit. Choisissez l'ordre à payer — il fixera le canal et, s'il y a lieu, le
                      compte bancaire à débiter.
                    </small>
                  )}
                  {ordresAutorises.length === 0 && !loadingOrdres && (
                    <small style={{ color: '#b91c1c', fontSize: '12px', display: 'block', marginTop: '4px' }}>
                      Aucune tranche autorisée : le demandeur doit d'abord autoriser un ordre de
                      décaissement depuis le détail de la réquisition.
                    </small>
                  )}
                </div>
              )}

              {!isTransfertInterne && (
              <div className={styles.field}>
                <label>Service / Commission *</label>
                {isServiceUser && userServiceIds.length === 1 ? (
                  <>
                    <input type="hidden" value={formData.service_id} />
                    <div className={styles.readonlyField}>{serviceLabel || 'Service assigné'}</div>
                  </>
                ) : (
                  <select
                    value={formData.service_id}
                    onChange={(e) => {
                      setFormData({ ...formData, service_id: e.target.value })
                      setServiceLocked(false)
                      setServiceLockMessage('')
                    }}
                    disabled={noApprovedRequisitionAvailable || serviceLocked || isServiceLockedByRequisition || isServiceLockedByContext}
                    className={(noApprovedRequisitionAvailable || serviceLocked || isServiceLockedByRequisition || isServiceLockedByContext) ? styles.lockedSelect : undefined}
                    required
                  >
                    <option value="">Sélectionner un service...</option>
                    {servicesList
                      .filter((service) => !isServiceUser || userServiceIds.includes(service.id))
                      .map((service) => (
                        <option key={service.id} value={service.id}>
                          {service.code} - {service.libelle}
                        </option>
                      ))}
                  </select>
                )}
                {(serviceLocked || isServiceLockedByRequisition || isServiceLockedByContext) && (
                  <small style={{ color: '#b91c1c', fontSize: '12px', display: 'block', marginTop: '6px' }}>
                    <Lock size={13} style={{ verticalAlign: 'text-bottom', marginRight: 4 }} />{serviceLockMessage || 'Service verrouillé'}
                  </small>
                )}
              </div>
              )}

              {!requiresApprovedRequisition && !isTransfertInterne && (
                <ProjetActiviteSelect
                  id="sortie-projet"
                  value={projetActiviteId}
                  onChange={setProjetActiviteId}
                  className={styles.field}
                  label={selectedOrdre ? (projetHeriteDeLOrdre ? 'Projet programmé' : 'Projet retenu au paiement') : undefined}
                  hint={
                    selectedOrdre
                      ? projetHeriteDeLOrdre
                        ? "Repris de l'ordre programmé ; vous pouvez le corriger avant le paiement."
                        : "Choix du caissier, différent de la programmation d'origine."
                      : undefined
                  }
                />
              )}

              <div className={`${styles.field} ${styles.wideField}`}>
                <label>Motif de la sortie *</label>
                <textarea
                  value={formData.motif}
                  onChange={(e) => setFormData({ ...formData, motif: e.target.value })}
                  rows={3}
                  placeholder={getMotifPlaceholder(formData.type_sortie)}
                  disabled={noApprovedRequisitionAvailable || isRequisitionBound || isSortieDirecte}
                  className={(isRequisitionBound || isSortieDirecte) ? styles.lockedSelect : undefined}
                  required
                  style={{ resize: 'vertical' }}
                />
                <small style={{ color: '#6b7280', fontSize: '12px' }}>
                  {(isRequisitionBound || isSortieDirecte)
                    ? 'Motif verrouillé par la source autorisée.'
                    : 'Soyez descriptif et précis dans votre motif pour faciliter le suivi'}
                </small>
              </div>
              </div>
              </SortieSection>

              {!isTransfertInterne && (
              <SortieSection
                id="sortie-section-beneficiaire"
                number={2}
                title="Bénéficiaire"
                description="Confirmez la personne qui reçoit les fonds et la règle de remise du justificatif."
              >
              <div className={styles.beneficiaryGrid}>
              {!isTransfertInterne && (
              <div className={styles.field}>
                <BeneficiaireIdentification
                  id="sortie-beneficiaire"
                  label="Bénéficiaire"
                  required
                  nom={formData.beneficiaire}
                  onNomChange={(nom) => setFormData((prev) => ({ ...prev, beneficiaire: nom }))}
                  value={beneficiaireCaisseDefinit ? beneficiaireSaisie : saisieDepuis(sourceBeneficiaire, formData.beneficiaire)}
                  onChange={setBeneficiaireSaisie}
                  lectureSeule={!beneficiaireCaisseDefinit}
                  placeholder={getBeneficiairePlaceholder(formData.type_sortie)}
                  disabled={!isRemboursementFondsTiers && noApprovedRequisitionAvailable}
                  inputClassName={!beneficiaireCaisseDefinit ? styles.lockedSelect : undefined}
                  aide={
                    <>
                      {beneficiaireASaisir && (
                        <small style={{ color: '#6b7280', fontSize: '12px' }}>
                          La réquisition ne désigne pas de bénéficiaire : indiquez la personne qui reçoit l'argent et signe la décharge.
                        </small>
                      )}
                      {isRemboursementFondsTiers && (
                        <small style={{ color: '#6b7280', fontSize: '12px' }}>
                          Personne qui a effectivement reçu l'argent et signe la décharge.
                          {fondsTiersSelectionne
                            ? ` Le tiers créancier (${fondsTiersSelectionne.tiers_display_name}) reste identifié par les fonds sélectionnés.`
                            : ''}
                        </small>
                      )}
                    </>
                  }
                />
              </div>
              )}

              {!isTransfertInterne && (
              <div className={styles.field}>
                <label className={justifStyles.caseJustificatif}>
                  <input
                    type="checkbox"
                    checked={justificatifRequis}
                    onChange={(e) => {
                      setJustificatifTouche(true)
                      setJustificatifRequis(e.target.checked)
                    }}
                  />
                  <span className={justifStyles.caseTexte}>
                    <strong>Pièce justificative à rapporter (48 h)</strong>
                    <small>
                      {justificatifRequis
                        ? 'Le message au bénéficiaire lui demandera la pièce sous 48 h. Sans elle au bout de 7 jours, il sera relancé, autorités en copie.'
                        : "Le message confirmera seulement la remise des fonds (taxi, frais sans facture…)."}
                    </small>
                  </span>
                </label>
              </div>
              )}
              </div>
              </SortieSection>
              )}

              {!isTransfertInterne && (
              <SortieSection
                id="sortie-section-imputation"
                number={3}
                title="Imputation"
                description="Vérifiez le poste ou la nature hors budget héritée de la pièce autorisée."
              >
              <div className={styles.sectionStack}>
              {/* Poste(s) défini(s) en amont par la source : lecture seule, la caissière exécute. */}
              {!isTransfertInterne && posteSourceMulti && (
              <div className={styles.field}>
                <label>Postes budgétaires (définis par l'ordre)</label>
                <div style={{ background: '#f0f9ff', border: '1px solid #bae6fd', borderRadius: '8px', padding: '10px' }}>
                  <div style={{ fontSize: '12px', color: '#0369a1', marginBottom: '6px' }}>
                    <Lock size={13} style={{ verticalAlign: 'text-bottom', marginRight: 4 }} />Réparti sur {ordrePostes.length} postes — imputation définie en amont, non modifiable.
                  </div>
                  <div style={{ display: 'grid', gap: '4px' }}>
                    {ordrePostes.map((p) => {
                      const line = budgetLineMap.get(String(p.id))
                      return (
                        <div key={p.id} style={{ display: 'flex', justifyContent: 'space-between', gap: '10px', fontSize: '13px' }}>
                          <span>{line ? `${line.code} - ${line.libelle}` : `Poste #${p.id}`}</span>
                          <strong>{formatCurrency(p.montant)}</strong>
                        </div>
                      )
                    })}
                  </div>
                </div>
              </div>
              )}

              {sansImpactBudgetaire && (
              <div className={styles.field} style={{ gridColumn: '1 / -1' }}>
                <div style={{ background: '#fffbeb', border: '1px solid #fcd34d', borderRadius: '8px', padding: '10px 12px', fontSize: '13px', color: '#92400e' }}>
                  {isRemboursementFondsTiers
                    ? "Cet argent appartient au tiers : il sort de la trésorerie sans consommer aucun poste budgétaire."
                    : "Cette dépense sort de la trésorerie sans imputation. Elle restera « à régulariser » jusqu'à ce qu'un poste lui soit affecté."}
                </div>
              </div>
              )}

              {isRemboursementFondsTiers && versementGroupe && (
              <div className={styles.field} style={{ gridColumn: '1 / -1' }}>
                <label>Fonds de tiers reversés (définis par la réquisition)</label>
                <div style={{ background: '#f0f9ff', border: '1px solid #bae6fd', borderRadius: '8px', padding: '10px' }}>
                  <div style={{ fontSize: '12px', color: '#0369a1', marginBottom: '6px' }}>
                    <Lock size={13} style={{ verticalAlign: 'text-bottom', marginRight: 4 }} />
                    {fondsTiersDeRequisition.length} fonds en un seul versement — le montant payé se répartit dans cet ordre.
                  </div>
                  <div style={{ display: 'grid', gap: '4px' }}>
                    {fondsTiersDeRequisition.map((ligne) => (
                      <div key={ligne.fonds_tiers_operation_id} style={{ display: 'flex', justifyContent: 'space-between', gap: '10px', fontSize: '13px' }}>
                        <span>{ligne.tiers_display_name || 'Fonds de tiers'}</span>
                        <strong>{toNumber(ligne.montant).toFixed(2)} {selectedRequisition?.devise || formData.devise}</strong>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
              )}

              {isRemboursementFondsTiers && !versementGroupe && (
              <div className={styles.field} style={{ gridColumn: '1 / -1' }}>
                <label>Fonds de tiers à rembourser *</label>
                <select
                  value={formData.fonds_tiers_operation_id}
                  onChange={(e) => {
                    const op = fondsTiersOuverts.find((o) => String(o.id) === e.target.value)
                    setFormData((prev) => ({
                      ...prev,
                      fonds_tiers_operation_id: e.target.value,
                      // La devise du reversement suit celle de l'encaissement
                      // d'origine : le serveur refuse toute autre.
                      devise: op ? op.devise : prev.devise,
                    }))
                  }}
                  disabled={chargementFondsTiers}
                >
                  <option value="">
                    {chargementFondsTiers ? 'Chargement…' : '-- Sélectionner les fonds --'}
                  </option>
                  {fondsTiersOuverts.map((op) => (
                    <option key={op.id} value={op.id}>
                      {op.tiers_display_name} — solde {toNumber(op.solde_restant).toFixed(2)} {op.devise}
                    </option>
                  ))}
                </select>
                {!chargementFondsTiers && erreurFondsTiers && (
                  <p style={{ fontSize: '12px', color: '#b91c1c', marginTop: 4 }}>
                    Liste des fonds de tiers indisponible : {erreurFondsTiers}
                  </p>
                )}
                {!chargementFondsTiers && !erreurFondsTiers && fondsTiersOuverts.length === 0 && (
                  <p style={{ fontSize: '12px', color: '#92400e', marginTop: 4 }}>
                    Aucun fonds de tiers en attente de reversement. Enregistrez d'abord l'encaissement correspondant.
                  </p>
                )}
                {fondsTiersSelectionne && (
                  <p style={{ fontSize: '12px', color: '#475569', marginTop: 4 }}>
                    Reçu {toNumber(fondsTiersSelectionne.montant_recu).toFixed(2)} {fondsTiersSelectionne.devise} ·
                    déjà reversé {toNumber(fondsTiersSelectionne.montant_rembourse).toFixed(2)} ·
                    <strong> reste {toNumber(fondsTiersSelectionne.solde_restant).toFixed(2)}</strong>
                  </p>
                )}
              </div>
              )}

              {!isTransfertInterne && !sansImpactBudgetaire && posteSourceMono && (
              <div className={styles.field}>
                <label>Poste budgétaire (défini par la source)</label>
                <div style={{ background: '#f0f9ff', border: '1px solid #bae6fd', borderRadius: '8px', padding: '10px', fontSize: '13px' }}>
                  <span><Lock size={13} style={{ verticalAlign: 'text-bottom', marginRight: 4 }} />{(() => {
                    const line = posteMonoId != null ? budgetLineMap.get(String(posteMonoId)) : null
                    return line ? `${line.code} - ${line.libelle}` : `Poste #${posteMonoId ?? ''}`
                  })()}</span>
                  <div style={{ fontSize: '12px', color: '#0369a1', marginTop: '4px' }}>Défini en amont — non modifiable.</div>
                </div>
              </div>
              )}

              {!isTransfertInterne && !sansImpactBudgetaire && !posteDefiniParSource && (
              <div className={styles.field}>
                <label>Poste budgétaire *</label>
                <div style={{ position: 'relative' }}>
                  <input
                    type="text"
                    value={budgetSearch}
                    onChange={(e) => {
                      setBudgetSearch(e.target.value)
                      setFormData({ ...formData, budget_poste_id: '' })
                      setShowBudgetDropdown(true)
                    }}
                    onFocus={() => setShowBudgetDropdown(true)}
                    onBlur={() => {
                      setTimeout(() => setShowBudgetDropdown(false), 120)
                    }}
                    placeholder="Rechercher par code ou libellé"
                    disabled={noApprovedRequisitionAvailable || rubriqueLocked}
                    className={(noApprovedRequisitionAvailable || rubriqueLocked) ? styles.lockedSelect : undefined}
                  />
                  {showBudgetDropdown && filteredBudgetTree.length > 0 && (
                    <div
                      className={styles.dropdown}
                      data-tree-scroll
                      onMouseDown={(event) => event.preventDefault()}
                    >
                      {filteredBudgetTree.map((node: any) => (
                        <BudgetDropdownNode
                          key={node.id}
                          node={node}
                          depth={0}
                          expandedIds={expandedBudgetIds}
                          onToggle={toggleBudgetNode}
                          onSelect={selectBudgetPoste}
                        />
                      ))}
                    </div>
                  )}
                  {showBudgetDropdown && filteredBudgetTree.length === 0 && (
                    <div
                      className={styles.dropdown}
                      onMouseDown={(event) => event.preventDefault()}
                    >
                      <div className={styles.dropdownItem}>
                        Aucun poste trouvé.
                      </div>
                    </div>
                  )}
                </div>
                <input type="hidden" value={formData.budget_poste_id} required />
                {!rubriqueLocked && rubriqueLockMessage && (
                  <small style={{ color: '#b91c1c', fontSize: '12px', display: 'block', marginTop: '6px' }}>
                    {rubriqueLockMessage}
                  </small>
                )}
                {formData.budget_poste_id && (() => {
                  const selected = budgetLinesList.find((b: any) => String(b.id) === String(formData.budget_poste_id))
                  if (!selected) return null
                  const plafond = toNumber(selected.montant_prevu)
                  const dejaPaye = toNumber(selected.montant_paye)
                  const reste = plafond - dejaPaye
                  return (
                    <small style={{ color: reste < 0 ? '#b91c1c' : '#6b7280', fontSize: '12px' }}>
                      Disponible: {formatCurrency(reste)} · Payé: {formatCurrency(dejaPaye)}
                    </small>
                  )
                })()}
              </div>
              )}
              </div>
              </SortieSection>
              )}

              <SortieSection
                id="sortie-section-paiement"
                number={isTransfertInterne ? 2 : 4}
                title="Paiement"
                description="Confirmez le montant, la trésorerie source et la référence de l’opération."
              >
              {isTransfertInterne && (
                <div className={styles.transferNotice}>
                  {isVersementBanque
                    ? "Versement des espèces de la caisse vers la banque : la caisse est débitée et le compte bancaire choisi est crédité. Aucun service, bénéficiaire ni poste budgétaire n'est requis — ce n'est pas une dépense."
                    : "Approvisionnement de la caisse : retrait d'espèces du compte bancaire choisi (débité) pour alimenter la caisse (créditée). Aucun service, bénéficiaire ni poste budgétaire n'est requis — ce n'est pas une dépense."}
                </div>
              )}

              <div className={styles.paymentGrid}>
                <div className={styles.field}>
                  <label>Devise *</label>
                  <select
                    value={formData.devise}
                    onChange={(e) => {
                      const devise = e.target.value
                      const wantCash = formData.canal === 'CAISSE' && !isVersementBanque
                      const nextAccounts = comptesBancaires.filter(
                        (compte) =>
                          String(compte.account_type || 'BANK').toUpperCase() === (wantCash ? 'CASH' : 'BANK') &&
                          String(compte.devise || '').toUpperCase() === String(devise)
                      )
                      setFormData((prev) => ({
                        ...prev,
                        devise,
                        compte_bancaire_id: resolveSelectableCompteId(
                          nextAccounts,
                          isVersementBanque ? 'BANQUE' : prev.canal,
                          prev.compte_bancaire_id
                        ),
                        }))
                    }}
                    disabled={noApprovedRequisitionAvailable || isApproCaisse || isRequisitionBound || isSortieDirecte}
                    className={(isApproCaisse || isRequisitionBound || isSortieDirecte) ? styles.lockedSelect : undefined}
                    required
                  >
                    <option value="USD">USD</option>
                    <option value="CDF">CDF</option>
                  </select>
                  {isApproCaisse && (
                    <div className={styles.lockedHint}>
                      <Lock size={13} style={{ verticalAlign: 'text-bottom', marginRight: 4 }} />
                      Devise imposée par le compte bancaire source.
                    </div>
                  )}
                </div>
                {!isTransfertInterne && (
                <div className={styles.field}>
                  <label>Canal *</label>
                  <select
                    value={formData.canal}
                    className={(noApprovedRequisitionAvailable || isCashClosed || reglementVerrouille) ? styles.lockedSelect : undefined}
                    onChange={(e) => {
                      const canal = e.target.value
                      const nextAccounts = comptesBancaires.filter(
                        (compte) =>
                          String(compte.account_type || 'BANK').toUpperCase() === (canal === 'CAISSE' ? 'CASH' : 'BANK') &&
                          String(compte.devise || '').toUpperCase() === String(formData.devise || 'USD')
                      )
                      setFormData((prev) => ({
                        ...prev,
                        canal,
                        compte_bancaire_id: resolveSelectableCompteId(nextAccounts, canal, prev.compte_bancaire_id),
                        }))
                    }}
                    disabled={noApprovedRequisitionAvailable || isCashClosed || reglementVerrouille}
                    required
                  >
                    <option value="CAISSE" disabled={isCashClosed}>Caisse</option>
                    {voitLaBanque && <option value="BANQUE">Banque</option>}
                  </select>
                  {isCashClosed && (
                    <div className={styles.lockedHint}>
                      Caisse fermée : ouvrez la caisse pour effectuer des sorties en espèces.
                    </div>
                  )}
                  {reglementVerrouille && (
                    <div className={styles.lockedHint}>
                      <Lock size={13} style={{ verticalAlign: 'text-bottom', marginRight: 4 }} />
                      {reglementImpose?.origine === 'ordre'
                        ? "Canal verrouillé par l'ordre de décaissement : la caisse exécute, elle ne choisit pas d'où l'argent sort."
                        : 'Canal verrouillé par le mode de paiement de la réquisition.'}
                    </div>
                  )}
                  {isRequisitionMixte && !reglementVerrouille && (
                    <div className={styles.lockedHint}>
                      Réquisition à règlement mixte : le canal sera fixé par l'ordre de décaissement
                      sélectionné ci-dessus.
                    </div>
                  )}
                </div>
                )}
                {/* Compte imposé par l'ordre : il n'y a rien à choisir, seulement à
                    constater d'où l'argent part. */}
                {showCompteSourceSelector && compteImposeParOrdre && (
                  <div className={styles.field}>
                    <label>Compte bancaire à débiter</label>
                    <div className={styles.readOnlySourceBox}>
                      {compteBancaireLabel(compteImposeParOrdre)}
                    </div>
                    <div className={styles.lockedHint}>
                      <Lock size={13} style={{ verticalAlign: 'text-bottom', marginRight: 4 }} />
                      Compte source verrouillé par l'ordre de décaissement autorisé.
                    </div>
                  </div>
                )}
                {showCompteSourceSelector && !compteImposeParOrdre && (
                  <div className={styles.field}>
                    <label>
                      {isVersementBanque
                        ? 'Banque de destination *'
                        : isApproCaisse
                          ? 'Banque source (retrait) *'
                          : 'Compte bancaire à débiter *'}
                    </label>
                    <select
                      value={formData.compte_bancaire_id}
                      onChange={(e) => {
                        const compteId = e.target.value
                        // Appro caisse : la devise du retrait est celle du compte choisi.
                        const compte = comptesBancaires.find((c) => String(c.id) === String(compteId))
                        const deviseCompte = String(compte?.devise || '').toUpperCase()
                        setFormData((prev) => ({
                          ...prev,
                          compte_bancaire_id: compteId,
                          devise: isApproCaisse && deviseCompte ? deviseCompte : prev.devise,
                        }))
                      }}
                      disabled={noApprovedRequisitionAvailable}
                      className={noApprovedRequisitionAvailable ? styles.lockedSelect : undefined}
                      required
                    >
                      <option value="">Sélectionner un compte</option>
                      {filteredComptes.map((compte) => (
                        <option key={compte.id} value={compte.id}>
                          {String(compte.account_type || 'BANK').toUpperCase() === 'CASH'
                            ? `Caisse - ${compte.intitule} (${compte.devise})`
                            : libelleCompteBancaire(compte)}
                        </option>
                      ))}
                      {filteredComptes.length === 0 && (
                        <option value="" disabled>
                          {isApproCaisse
                            ? 'Aucun compte bancaire configuré'
                            : `Aucun compte bancaire ${formData.devise} configuré`}
                        </option>
                      )}
                    </select>
                    {reglementVerrouille && (
                      <div className={styles.lockedHint}>
                        Le compte source reste sélectionnable parmi les comptes compatibles.
                      </div>
                    )}
                  </div>
                )}
                {showCaisseDebitInfo && caisses.length <= 1 && (
                  <div className={styles.field}>
                    <label>Caisse à débiter</label>
                    <div className={styles.readOnlySourceBox}>
                      La sortie sera exécutée sur la caisse active. Aucun compte bancaire source n'est requis.
                    </div>
                  </div>
                )}
                {/* Plusieurs caisses : on dit laquelle paie (ou, pour un
                    approvisionnement, laquelle reçoit). Une seule : rien à choisir. */}
                {caisses.length > 1 && (formData.canal === 'CAISSE' || isApproCaisse) && (
                  <div className={styles.field}>
                    <label htmlFor="sortie-caisse">{isApproCaisse ? 'Caisse à approvisionner *' : 'Caisse à débiter *'}</label>
                    <select
                      id="sortie-caisse"
                      value={caisseChoisie}
                      onChange={(e) => setCaisseChoisie(e.target.value)}
                      disabled={Boolean(workspaceCaisseId) || caisseImposeeParOrdre !== ''}
                      className={workspaceCaisseId || caisseImposeeParOrdre ? styles.lockedSelect : undefined}
                      required
                    >
                      {caisses.map((caisse) => (
                        <option key={caisse.id} value={String(caisse.id)}>
                          {caisse.nom}{caisse.est_ouverte ? '' : ' (fermée)'}
                        </option>
                      ))}
                    </select>
                    {caisseImposeeParOrdre && (
                      <div className={styles.lockedHint}>
                        <Lock size={13} style={{ verticalAlign: 'text-bottom', marginRight: 4 }} />
                        Caisse verrouillée par l'ordre de décaissement autorisé.
                      </div>
                    )}
                  </div>
                )}
              </div>

              <div className={styles.paymentGrid}>
                <div className={styles.field}>
                  <label>
                    Montant ({formData.devise}) *
                    {formData.type_sortie === 'sortie_directe' && (
                      <span style={{color: '#dc2626', fontSize: '12px', marginLeft: '8px'}}>
                        (Maximum 100 $)
                      </span>
                    )}
                  </label>
                  <input
                    type="number"
                    inputMode="decimal"
                    step="0.01"
                    value={formData.montant_paye}
                    onChange={(e) => setFormData({ ...formData, montant_paye: e.target.value })}
                    max={formData.type_sortie === 'sortie_directe' ? 100 : undefined}
                    required
                    disabled={noApprovedRequisitionAvailable || isRequisitionBound || isSortieDirecte}
                    className={(noApprovedRequisitionAvailable || isRequisitionBound || isSortieDirecte) ? styles.lockedSelect : undefined}
                  />
                  {selectedRequisition && (
                    <small className={amountExceedsRemaining ? styles.inlineError : styles.inlineHelp}>
                      Approuvé: {formatCurrency(approvedAmount)} · Déjà payé: {formatCurrency(alreadyPaidAmount)} · Reste après cette sortie: {formatCurrency(remainingAfterPayment)}
                    </small>
                  )}
                </div>

                <div className={styles.field}>
                  <label>Date de paiement *</label>
                  <input
                    type="date"
                    value={formData.date_paiement}
                    onChange={(e) => setFormData({ ...formData, date_paiement: e.target.value })}
                    disabled={noApprovedRequisitionAvailable || !peutAntidater}
                    required
                    title={
                      peutAntidater
                        ? 'Super administrateur : vous pouvez régulariser une saisie à une date antérieure'
                        : "L'opération est horodatée par le serveur"
                    }
                  />
                  {!peutAntidater && (
                    <small className={styles.fieldHint}>
                      Horodatage automatique par le serveur.
                    </small>
                  )}
                </div>
              </div>

              <div className={styles.paymentGrid}>
                {!isTransfertInterne && (
                <div className={styles.field}>
                  <label>Mode de paiement *</label>
                  <select
                    value={formData.mode_paiement}
                    className={(noApprovedRequisitionAvailable || isCashClosed || reglementVerrouille) ? styles.lockedSelect : undefined}
                    onChange={(e) => setFormData({ ...formData, mode_paiement: e.target.value as ModePaiement })}
                    disabled={noApprovedRequisitionAvailable || reglementVerrouille}
                    required
                  >
                    <option value="cash" disabled={isCashClosed}>Cash</option>
                    <option value="mobile_money">Mobile Money</option>
                    <option value="virement">Opération bancaire</option>
                    {/* Modes plus rares : jamais proposés à la saisie libre, mais un
                        ordre peut les imposer — l'option doit alors exister pour
                        que le champ verrouillé affiche la bonne valeur. */}
                    {reglementVerrouille && reglementImpose?.mode === 'cheque' && (
                      <option value="cheque">Chèque</option>
                    )}
                    {reglementVerrouille && reglementImpose?.mode === 'card' && (
                      <option value="card">Carte bancaire</option>
                    )}
                  </select>
                  {isCashClosed && (
                    <div className={styles.lockedHint}>
                      Caisse fermée : ouvrez la caisse pour payer en espèces.
                    </div>
                  )}
                  {reglementVerrouille && (
                    <div className={styles.lockedHint}>
                      <Lock size={13} style={{ verticalAlign: 'text-bottom', marginRight: 4 }} />
                      {reglementImpose?.origine === 'ordre'
                        ? "Mode de paiement verrouillé par l'ordre de décaissement autorisé."
                        : 'Mode de paiement verrouillé par la réquisition approuvée.'}
                    </div>
                  )}
                  {isRequisitionMixte && !reglementVerrouille && (
                    <div className={styles.lockedHint}>
                      Règlement mixte : le mode viendra de l'ordre de décaissement sélectionné.
                    </div>
                  )}
                </div>
                )}

                {(formData.mode_paiement === 'mobile_money' || formData.mode_paiement === 'virement') && (
                  <div className={styles.field}>
                    <label>Référence *</label>
                    <input
                      type="text"
                      value={formData.reference}
                      onChange={(e) => setFormData({ ...formData, reference: e.target.value })}
                      placeholder="N° de transaction, opération bancaire, etc."
                      disabled={noApprovedRequisitionAvailable}
                      required
                    />
                  </div>
                )}

                {formData.mode_paiement === 'cash' && (
                  <div className={styles.field}>
                    <label>Référence (optionnel)</label>
                    <input
                      type="text"
                      value={formData.reference}
                      onChange={(e) => setFormData({ ...formData, reference: e.target.value })}
                      placeholder="Ex: Bordereau, note de débit, etc."
                      disabled={noApprovedRequisitionAvailable}
                    />
                  </div>
                )}
              </div>
              </SortieSection>

              <SortieSection
                id="sortie-section-justificatifs"
                number={isTransfertInterne ? 3 : 5}
                title="Justificatifs et observation"
                description="Référencez ou joignez les pièces disponibles au moment du paiement."
                optional
              >
              <div className={styles.documentsGrid}>
              <div className={styles.field}>
                <label>Pièce justificative (optionnel)</label>
                <input
                  type="text"
                  value={formData.piece_justificative}
                  onChange={(e) => setFormData({ ...formData, piece_justificative: e.target.value })}
                  placeholder="Référence de la note de débit, bordereau, etc."
                  disabled={noApprovedRequisitionAvailable}
                />
                <small style={{ color: '#6b7280', fontSize: '12px' }}>
                  Indiquez le numéro ou la référence du document justificatif
                </small>
              </div>

              <div className={styles.field}>
                <label>Justificatifs (fichiers, optionnel)</label>
                <label className={styles.fileDropZone}>
                  <input
                    type="file"
                    multiple
                    accept=".pdf,.jpg,.jpeg,.png"
                    onChange={(e) => setJustificatifFiles(Array.from(e.target.files || []))}
                    disabled={noApprovedRequisitionAvailable}
                  />
                  <span>Glisser-déposer ou choisir un fichier</span>
                  <small>PDF, JPG, PNG · 3 Mo max par fichier</small>
                </label>
                {justificatifFiles.length > 0 && (
                  <div className={styles.selectedFiles}>
                    {justificatifFiles.map((file) => (
                      <span key={`${file.name}-${file.size}`}>
                        {file.name}
                      </span>
                    ))}
                    <button type="button" onClick={() => setJustificatifFiles([])}>
                      Supprimer
                    </button>
                  </div>
                )}
              </div>

              <div className={styles.field}>
                <label>Observation (optionnel)</label>
                <textarea
                  value={formData.commentaire}
                  onChange={(e) => setFormData({ ...formData, commentaire: e.target.value })}
                  rows={2}
                  placeholder="Informations complémentaires..."
                  disabled={noApprovedRequisitionAvailable}
                  style={{ resize: 'vertical' }}
                />
              </div>
              </div>
              </SortieSection>

                </div>
              {isCreatePage && (
                  <SortieSummaryPanel
                    amount={formatAmountIn(currentPaymentAmount, formData.devise)}
                    source={summarySource}
                    type={getTypeSortieLabel(formData.type_sortie)}
                    service={isTransfertInterne ? 'Non requis' : serviceLabel || 'Non défini'}
                    beneficiary={isTransfertInterne
                      ? 'Non requis'
                      : formData.beneficiaire.trim() || 'À désigner avant paiement'}
                    date={formData.date_paiement ? formData.date_paiement.split('-').reverse().join('/') : '—'}
                    payment={summaryPayment}
                    status={summaryStatus}
                    approvedSource={Boolean(selectedRequisition)}
                    approvedAmount={formatAmountIn(approvedAmount, devisePieceAutorisee)}
                    paidAmount={formatAmountIn(alreadyPaidAmount, devisePieceAutorisee)}
                    remainingAmount={formatAmountIn(remainingAfterPayment, devisePieceAutorisee)}
                    warning={amountExceedsRemaining
                      ? `Le montant saisi dépasse le reste à payer (${formatAmountIn(remainingBeforePayment, devisePieceAutorisee)}).`
                      : undefined}
                  />
              )}
              </div>

              {messageHorsEspace && (
                <div className={styles.lockedHint} role="alert">
                  <Lock size={13} style={{ verticalAlign: 'text-bottom', marginRight: 4 }} />
                  {messageHorsEspace}
                </div>
              )}
              <div className={styles.formActions}>
                <button
                  type="button"
                  onClick={closeCreationForm}
                  className={styles.secondaryBtn}
                  disabled={submitting}
                >
                  Annuler
                </button>
                {isCreatePage && !brouillonEnEdition && (
                  <>
                    <button
                      type="button"
                      className={styles.secondaryBtn}
                      disabled={submitting}
                      onClick={resetSortieForm}
                    >
                      Réinitialiser
                    </button>
                    <button
                      type="button"
                      className={styles.secondaryBtn}
                      disabled={submitting}
                      onClick={handleSaveDraft}
                    >
                      {submitting ? 'Enregistrement...' : 'Enregistrer le brouillon'}
                    </button>
                  </>
                )}
                {/* Correction d'un bon : le seul bouton enregistre le brouillon.
                    Le paiement créerait une seconde sortie et laisserait le bon
                    derrière lui — il se déclenche depuis la liste, une fois le
                    bon juste. */}
                {brouillonEnEdition ? (
                  <button
                    type="button"
                    className={styles.primaryBtn}
                    disabled={submitting}
                    onClick={handleSaveDraft}
                  >
                    {submitting ? 'Enregistrement...' : 'Enregistrer les corrections'}
                  </button>
                ) : (
                  <button
                    type="submit"
                    className={styles.primaryBtn}
                    disabled={submitting || noApprovedRequisitionAvailable || amountExceedsRemaining || reglementHorsEspace || (isCashClosed && formData.mode_paiement === 'cash')}
                  >
                    {submitting ? 'Enregistrement en cours...' : isCreatePage ? 'Enregistrer et valider' : 'Enregistrer le paiement'}
                  </button>
                )}
              </div>
            </form>
          </div>
        </div>
      )}

      {!isCreatePage && (
        <>
        <div className={styles.tableContainer}>
          <table className={styles.table}>
          <thead>
            <tr>
              <th>Date</th>
              <th>Type</th>
              <th>N° Réquisition / Motif</th>
              <th>Objet / Bénéficiaire</th>
              <th>Poste budgétaire</th>
              <th>Montant payé</th>
              <th>Paiement</th>
              <th>Statut</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {filteredSorties.length === 0 && retoursSansSortie.length === 0 ? (
              <tr>
                <td colSpan={9} style={{textAlign: 'center', padding: '30px', color: '#9ca3af'}}>
                  {numeroRecherche
                    ? `Aucune sortie ni retour ne porte le numéro « ${numeroRecherche} »`
                    : dateDebut || dateFin ? 'Aucune sortie de fonds trouvée pour cette période' : 'Aucune sortie de fonds enregistrée'}
                </td>
              </tr>
            ) : (
              <>
              {filteredSorties.map((sortie, index) => {
                const sortieWithType = sortie as any
                const typeSortie = sortieWithType.type_sortie || 'requisition'

                return (
                  <Fragment key={sortie.id}>
                  {(retoursAvantSortie.get(index) || []).map(renderRetourRow)}
                  <tr>
                    <td>
                      <div className={styles.cellStack}>
                        <strong className={styles.cellPrimary}>{format(new Date(sortie.date_paiement), 'dd/MM/yyyy')}</strong>
                        {(() => {
                          const u = (sortie as any).programme_par_user
                          if (!u) return null
                          const full = `${u.prenom || ''} ${u.nom || ''}`.trim()
                          const name = full || u.email
                          return name ? <span className={styles.cellSecondary}>par {name}</span> : null
                        })()}
                      </div>
                    </td>
                    <td>
                      <div className={styles.cellStack}>
                        <span className={getTypeBadgeClass(typeSortie)}>
                          {getTypeLabel(typeSortie)}
                        </span>
                        {/* Transferts internes : le sens réel n'est pas lisible
                            depuis le seul mot « sortie ». */}
                        {typeSortie === 'approvisionnement_caisse' && (
                          <span className={styles.senseHint}>Banque → Caisse (entrée caisse)</span>
                        )}
                        {typeSortie === 'versement_banque' && (
                          <span className={styles.senseHint} style={{ color: '#92400e' }}>
                            Caisse → Banque (entrée banque)
                          </span>
                        )}
                      </div>
                    </td>
                    <td>
                      {typeSortie === 'requisition' ? (
                        <div className={styles.cellStack}>
                          <strong className={styles.cellPrimary}>{sortie.requisition?.numero_requisition || '—'}</strong>
                          <span className={styles.cellSecondary}>Dossier validé</span>
                        </div>
                      ) : (
                        <div className={styles.cellStack}>
                          <span className={styles.cellPrimary}>{sortieWithType.motif || '—'}</span>
                          <span className={styles.cellSecondary}>{getTypeLabel(typeSortie)}</span>
                        </div>
                      )}
                    </td>
                    <td>
                      <div className={styles.cellStack}>
                        <span className={styles.cellPrimary}>
                          {typeSortie === 'requisition'
                            ? objetAvecTranche(sortie)
                            : sortieWithType.beneficiaire || '—'}
                        </span>
                        {typeSortie === 'requisition' && sortieWithType.beneficiaire && (
                          <span className={styles.cellSecondary}>{sortieWithType.beneficiaire}</span>
                        )}
                      </div>
                    </td>
                    <td>
                      <div className={styles.cellStack}>
                        <span className={styles.cellPrimary}>
                          {sortieWithType.budget_poste_code && sortieWithType.budget_poste_libelle
                            ? `${sortieWithType.budget_poste_code} - ${sortieWithType.budget_poste_libelle}`
                            : sortieWithType.budget_poste_id
                              ? (() => {
                                  const line = budgetLineMap.get(String(sortieWithType.budget_poste_id))
                                  return line ? `${line.code} - ${line.libelle}` : `#${sortieWithType.budget_poste_id}`
                                })()
                              : sortieWithType.budget_poste_libelle
                                ? sortieWithType.budget_poste_libelle
                                : (sortie.nature_mouvement || 'BUDGETAIRE') === 'BUDGETAIRE'
                                  ? '-'
                                  : ''}
                        </span>
                        {(sortie.nature_mouvement || 'BUDGETAIRE') !== 'BUDGETAIRE' && (
                          <NatureMouvementBadge
                            nature={sortie.nature_mouvement}
                            horsBudgetStatus={sortie.hors_budget_status}
                          />
                        )}
                      </div>
                    </td>
                    <td><strong className={styles.amountValue}>{formatCurrency(sortie.montant_paye)}</strong></td>
                    <td>
                      <div className={styles.cellStack}>
                        <span className={styles.cellPrimary}>{getModePaiementLabel(sortie.mode_paiement)}</span>
                        <span className={`${styles.cellSecondary} ${styles.referenceValue}`}>{(sortie as any).reference_numero || sortie.reference || '—'}</span>
                      </div>
                    </td>
                    <td>
                      {renderStatutBadge((sortie as any).statut, (sortie as any).motif_annulation)}
                      <div><JustificatifBadge sortie={sortie as SortieFonds} /></div>
                    </td>
                    <td>
                      <div className={styles.actions}>
                        {canExecutePayment && String((sortie as any)?.statut || '').toUpperCase() !== 'ANNULEE' && (sortie as any).origine !== 'transfert_interne' && justificatifConsultable(sortie as SortieFonds) && (
                          <button
                            type="button"
                            className={`${styles.actionBtn} ${styles.actionIconBtn}`}
                            onClick={() => setJustificatifSortie(sortie as SortieFonds)}
                            title={justificatifAttendu(sortie as SortieFonds) ? 'Joindre la pièce justificative scannée' : 'Voir la pièce justificative'}
                            aria-label="Justificatif"
                          >
                            <FileCheck size={16} /><span className={styles.printLabel}>Justificatif</span>
                          </button>
                        )}
                        {(() => {
                          const annexes = getAnnexesList(sortie)
                          const canFetchRequisition = Boolean((sortie as any)?.requisition_id)
                          if (annexes.length === 0 && !canFetchRequisition) {
                            return null
                          }
                          return (
                          <button
                            onClick={() => {
                              openAnnexesForSortie(sortie)
                            }}
                            className={`${styles.actionBtn} ${styles.actionIconBtn} ${styles.detailBtn}`}
                            title="Voir détails"
                            aria-label="Voir détails"
                          >
                            <Search size={16} />
                          </button>
                          )
                        })()}
                        <button
                          onClick={() => handlePrintBonCaisse(sortie as SortieFonds)}
                          className={`${styles.actionBtn} ${styles.actionIconBtn} ${styles.printActionBtn}`}
                          title={String((sortie as any)?.statut || '').toUpperCase() === 'ANNULEE' ? 'Imprimer l’opération annulée' : 'Imprimer le bon de caisse'}
                          aria-label={String((sortie as any)?.statut || '').toUpperCase() === 'ANNULEE' ? 'Imprimer l’opération annulée' : 'Imprimer le bon de caisse'}
                        >
                          <Printer size={16} /><span className={styles.printLabel}>Bon</span>
                        </button>
                        {peutAffecterAuBudget(sortie as SortieFonds) && (
                          <button
                            type="button"
                            className={`${styles.actionBtn} ${styles.actionIconBtn}`}
                            onClick={() => setAffectationSortie(sortie as SortieFonds)}
                            title="Affecter cette dépense à un poste budgétaire"
                            aria-label="Affecter au budget"
                          >
                            <Target size={16} /><span className={styles.printLabel}>Affecter</span>
                          </button>
                        )}
                        {canRetournerCaisse(sortie as SortieFonds) && (
                          <button
                            type="button"
                            className={`${styles.actionBtn} ${styles.actionIconBtn}`}
                            onClick={() => setRetourModalSortie(sortie as any)}
                            title="Retour en trésorerie (reliquat d’avance / correction)"
                            aria-label="Retour en trésorerie"
                          >
                            <Undo2 size={16} /><span className={styles.printLabel}>Retour</span>
                          </button>
                        )}
                        {String((sortie as any)?.statut || '').toUpperCase() === 'BROUILLON' && canCreate && (
                          <button
                            type="button"
                            className={`${styles.actionBtn} ${styles.actionIconBtn}`}
                            onClick={() => ouvrirBrouillon(sortie as SortieFonds)}
                            title="Corriger ce bon : il n'est pas payé"
                            aria-label="Corriger le bon"
                          >
                            <Pencil size={16} /><span className={styles.printLabel}>Corriger</span>
                          </button>
                        )}
                        {canUpdateStatut && (
                          <div className={styles.statusActions}>
                            <button
                              type="button"
                              className={`${styles.actionBtn} ${styles.actionIconBtn} ${styles.statusBtnCancel}`}
                              onClick={() => updateSortieStatut(sortie as SortieFonds, 'ANNULEE')}
                              disabled={statutActionDisabled(sortie as SortieFonds)}
                              title={statutActionTitle(sortie as SortieFonds)}
                              aria-label="Annuler"
                            >
                              <Ban size={16} />
                            </button>
                          </div>
                        )}
                      </div>
                    </td>
                  </tr>
                  </Fragment>
                )
              })}
              {retoursSansSortie.map(renderRetourRow)}
              </>
            )}
          </tbody>
          </table>
        </div>

      <div className={styles.mobileCards}>
        {page === 1 && retoursPeriode.map((retour: any) => (
          <div key={`card-retour-${retour.id}`} className={`${styles.card} ${styles.rowRetour}`}>
            <div className={styles.cardHeader}>
              <div>
                <div className={styles.cardTitle}>{format(new Date(retour.date_retour), 'dd/MM/yyyy')}</div>
                <div className={styles.cardSub}>
                  Retour sur {retour.sortie_reference || 'sortie'}
                  {retour.sortie_date ? ` du ${format(new Date(retour.sortie_date), 'dd/MM/yyyy')}` : ''}
                </div>
              </div>
              <div className={`${styles.cardAmountMain} ${styles.amountRetour}`}>+{formatCurrency(retour.montant)}</div>
            </div>
            <div className={styles.cardBody}>
              <div className={styles.retourBadge}>↩ Retour</div>
              <div className={styles.cardGrid}>
                <div>
                  <div className={styles.cardLabel}>Motif</div>
                  <div className={styles.cardValue}>{retour.motif || 'Reliquat rendu'}</div>
                </div>
                <div>
                  <div className={styles.cardLabel}>Reste à justifier</div>
                  <div className={styles.cardValue}>{formatCurrency(retour.reste_a_justifier_apres)}</div>
                </div>
              </div>
            </div>
          </div>
        ))}
        {filteredSorties.length === 0 ? (
          <div className={styles.emptyCards}>
            {numeroRecherche
                    ? `Aucune sortie ni retour ne porte le numéro « ${numeroRecherche} »`
                    : dateDebut || dateFin ? 'Aucune sortie de fonds trouvée pour cette période' : 'Aucune sortie de fonds enregistrée'}
          </div>
        ) : (
          filteredSorties.map((sortie) => {
            const sortieWithType = sortie as any
            const typeSortie = sortieWithType.type_sortie || 'requisition'
            const typeLabel =
              typeSortie === 'requisition'
                ? 'Réquisition'
                : typeSortie === 'remboursement'
                ? 'Remboursement'
                : typeSortie === 'versement_banque'
                ? 'Versement'
                : typeSortie === 'approvisionnement_caisse'
                ? 'Approvisionnement'
                : 'Sortie directe'

            const motif = typeSortie === 'requisition'
              ? sortie.requisition?.numero_requisition
              : sortieWithType.motif || '-'

            const beneficiaire = typeSortie === 'requisition'
              ? objetAvecTranche(sortie)
              : sortieWithType.beneficiaire || '-'

            return (
              <div key={`card-${sortie.id}`} className={styles.card}>
                <div className={styles.cardHeader}>
                  <div>
                    <div className={styles.cardTitle}>{format(new Date(sortie.date_paiement), 'dd/MM/yyyy')}</div>
                    <div className={styles.cardSub}>{typeLabel}</div>
                  </div>
                  <div className={styles.cardAmountMain}>-{formatCurrency(sortie.montant_paye)}</div>
                </div>

                <div className={styles.cardBody}>
                  <div className={getTypeBadgeClass(typeSortie)}>{typeLabel}</div>
                  {typeSortie === 'approvisionnement_caisse' && (
                    <div className={styles.senseHint}>Banque → Caisse (entrée caisse)</div>
                  )}
                  {typeSortie === 'versement_banque' && (
                    <div className={styles.senseHint} style={{ color: '#92400e' }}>
                      Caisse → Banque (entrée banque)
                    </div>
                  )}
                  <div className={styles.cardGrid}>
                    <div>
                      <div className={styles.cardLabel}>Réf</div>
                      <div className={styles.cardValue}>{motif}</div>
                    </div>
                    <div>
                      <div className={styles.cardLabel}>Bénéficiaire</div>
                      <div className={styles.cardValue}>{beneficiaire}</div>
                    </div>
                    <div>
                      <div className={styles.cardLabel}>Mode</div>
                      <div className={styles.cardValue}>{getModePaiementLabel(sortie.mode_paiement)}</div>
                    </div>
                    <div>
                      <div className={styles.cardLabel}>Statut</div>
                      <div className={styles.cardValue}>
                        {renderStatutBadge((sortie as any).statut, (sortie as any).motif_annulation)}
                        <div><JustificatifBadge sortie={sortie as SortieFonds} /></div>
                      </div>
                    </div>
                  </div>
                </div>

                <div className={styles.cardActions}>
                  {canExecutePayment && String((sortie as any)?.statut || '').toUpperCase() !== 'ANNULEE' && (sortie as any).origine !== 'transfert_interne' && justificatifConsultable(sortie as SortieFonds) && (
                    <button
                      type="button"
                      className={styles.cardActionBtn}
                      onClick={() => setJustificatifSortie(sortie as SortieFonds)}
                    >
                      <FileCheck size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />Justificatif
                    </button>
                  )}
                  {(() => {
                    const annexes = getAnnexesList(sortie)
                    const canFetchRequisition = Boolean((sortie as any)?.requisition_id)
                    if (annexes.length === 0 && !canFetchRequisition) {
                      return null
                    }
                    return (
                    <button
                      type="button"
                      className={styles.cardActionBtn}
                      onClick={() => {
                        openAnnexesForSortie(sortie)
                      }}
                      title="Voir détails"
                    >
                      <Paperclip size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />Voir détails
                    </button>
                    )
                  })()}
                  <button
                    onClick={() => handlePrintBonCaisse(sortie as SortieFonds)}
                    className={styles.cardActionBtn}
                  >
                    <Printer size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />Bon de caisse
                  </button>
                  {canRetournerCaisse(sortie as SortieFonds) && (
                    <button
                      type="button"
                      className={styles.cardActionBtn}
                      onClick={() => setRetourModalSortie(sortie as any)}
                    >
                      <Undo2 size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />Retour en trésorerie
                    </button>
                  )}
                  {canUpdateStatut && (
                    <>
                      <button
                        type="button"
                        className={`${styles.cardActionBtn} ${styles.cardActionCancel}`}
                        onClick={() => updateSortieStatut(sortie as SortieFonds, 'ANNULEE')}
                        disabled={statutActionDisabled(sortie as SortieFonds)}
                        title={statutActionTitle(sortie as SortieFonds)}
                      >
                        <Ban size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />Annuler
                      </button>
                    </>
                  )}
                </div>
              </div>
            )
          })
        )}
      </div>
        </>
      )}

      {affectationSortie && (
        <AffecterBudgetModal
          cible="sortie"
          mouvementId={affectationSortie.id}
          resteAAffecter={resteAAffecterSortie(affectationSortie)}
          devise={String((affectationSortie as any).devise || 'USD')}
          libelle={`Sortie ${(affectationSortie as any).reference_numero || affectationSortie.reference || ''}`.trim()}
          onClose={() => setAffectationSortie(null)}
          onSuccess={(message) => {
            notifySuccess('Affectation enregistrée', message)
            invalidateSortiesFonds()
            window.dispatchEvent(new Event('dashboard-refresh'))
          }}
          onError={(title, message) => notifyWarning(title, message)}
        />
      )}

      <JustificatifsEnAttente
        isOpen={attenteOuverte}
        onClose={() => setAttenteOuverte(false)}
        sorties={justificatifsEnAttente}
        chargement={attenteQuery.isLoading}
        onOuvrir={(s) => {
          setAttenteOuverte(false)
          setJustificatifSortie(s)
        }}
      />

      <JustificatifModal
        sortie={justificatifSortie}
        onClose={() => setJustificatifSortie(null)}
        onUpdated={() => invalidateSortiesFonds()}
      />

      <RetourCaisseModal
        isOpen={!!retourModalSortie}
        sortie={retourModalSortie}
        onClose={() => setRetourModalSortie(null)}
        onSuccess={() => {
          invalidateSortiesFonds()
          const target = retourModalSortie
          const full = target ? (sorties as any[]).find((s) => String(s.id) === String(target.id)) : null
          if (full) {
            // Régénère et ré-archive le bon d'origine avec le retour (sans téléchargement).
            handlePrintBonCaisse(full as SortieFonds, { silent: true }).catch(() => {})
          }
        }}
      />

      {annexesModal && (
        <div
          className={styles.modal}
          onClick={() => setAnnexesModal(null)}
        >
          <div
            className={styles.modalContent}
            onClick={(event) => event.stopPropagation()}
          >
            <div className={styles.modalHeader}>
              <h2>{annexesModal.title}</h2>
              <button onClick={() => setAnnexesModal(null)} className={styles.closeBtn}>×</button>
            </div>
            <div className={styles.annexesBody}>
              <div className={styles.annexesActions}>
                <button
                  type="button"
                  className={styles.secondaryBtn}
                  onClick={() => {
                    annexesModal.items.forEach((item, idx) => {
                      if (idx === 0) {
                        openUploadUrl(item.url).catch((error) => {
                          console.error('Error opening annex:', error)
                          notifyError('Erreur', "Impossible d'ouvrir le justificatif.")
                        })
                      } else {
                        setTimeout(() => {
                          openUploadUrl(item.url).catch((error) => {
                            console.error('Error opening annex:', error)
                            notifyError('Erreur', "Impossible d'ouvrir le justificatif.")
                          })
                        }, idx * 300)
                      }
                    })
                  }}
                >
                  Ouvrir tout
                </button>
              </div>
              <ul className={styles.annexesList}>
                {annexesModal.items.map((item, idx) => {
                  return (
                    <li key={`${item.label}-${idx}`} className={styles.annexesItem}>
                      <span className={styles.annexIndex}>{idx + 1}</span>
                      <button
                        type="button"
                        className={styles.annexLink}
                        onClick={() => openUploadUrl(item.url).catch((error) => {
                          console.error('Error opening annex:', error)
                          notifyError('Erreur', "Impossible d'ouvrir le justificatif.")
                        })}
                      >
                        {item.label}
                      </button>
                      <button
                        type="button"
                        className={styles.annexOpen}
                        onClick={() => openUploadUrl(item.url).catch((error) => {
                          console.error('Error opening annex:', error)
                          notifyError('Erreur', "Impossible d'ouvrir le justificatif.")
                        })}
                      >
                        Ouvrir
                      </button>
                    </li>
                  )
                })}
              </ul>
            </div>
          </div>
        </div>
      )}

      {showSuccessNotification && lastCreatedSortie && (
        <SortieFondsNotification
          requisition={lastCreatedSortie.requisition}
          sortie={lastCreatedSortie.sortie}
          userName={`${user?.prenom} ${user?.nom}`}
          onClose={() => {
            setShowSuccessNotification(false)
            // Retour à la liste seulement maintenant : cf. showsSuccessPanel dans
            // handleSubmit (naviguer plus tôt détruisait ce panneau).
            if (isCreatePage) navigate(`${listPath}${location.search}`)
          }}
          onPrintReceipt={
            lastCreatedSortie.pdfSortie
              ? () => {
                  generateSortieFondsPDF(lastCreatedSortie.pdfSortie, lastCreatedSortie.budgetLabel).catch(
                    (err: any) => {
                      console.error('Erreur impression bon de sortie:', err)
                      notifyError('Erreur', "Impossible de générer le bon de sortie.")
                    }
                  )
                }
              : undefined
          }
        />
      )}
    </div>
  )
}

import { useState, useEffect, useMemo, useRef, useCallback, Fragment, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { Link, useLocation, useSearchParams, useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { apiRequest } from '../lib/apiClient'
import { getBudgetPostes } from '../api/budget'
import { listComptesBancaires } from '../api/banques'
import { getPrintSettings } from '../api/settings'
import { getServices } from '../api/services'
import { useAuth } from '../contexts/AuthContext'
import { useConfirm } from '../contexts/ConfirmContext'
import { usePermissions } from '../hooks/usePermissions'
import { useTreeBranchReveal } from '../hooks/useTreeBranchReveal'
import { toNumber } from '../utils/amount'
import BudgetDecisionTable from '../components/BudgetDecisionTable'
import RequisitionEditModal from '../components/RequisitionEditModal'
import ReimputationBudgetaire from '../components/ReimputationBudgetaire'
import RattachementActivite from '../components/RattachementActivite'
import RowActionsMenu, { type ActionLigne as ActionEnTete } from '../components/RowActionsMenu'
import ChangementCanalPaiement from '../components/ChangementCanalPaiement'
import ChangementCompteVolet from '../components/ChangementCompteVolet'
import ReunionsImputees, { ReunionsADecider } from '../components/ReunionsImputees'
import { peutModifierRequisition } from '../utils/requisitionLock'
import { compareBudgetCodes } from '../utils/budgetCode'
import { sousTotalGroupeUsd, trouverGroupeEnDepassement } from '../utils/budgetGroups'
import type { Money } from '../types'
import { Requisition, LigneRequisition, StatutRequisition, ModePaiement, Service } from '../types'
import type { BudgetPosteSummary } from '../types/budget'
import type { CompteBancaire } from '../types/banque'
import FiltresMobileToggle from '../components/FiltresMobileToggle'
import { format, subDays } from 'date-fns'
import { Inbox, CheckCircle2, ReceiptText, Clock, Search, Paperclip, Printer, Download, Send, Trash2, Eye, Pencil, X, MoreHorizontal, Loader2, Copy, RotateCcw, AlertTriangle, ArrowRightLeft, FolderKanban, Landmark } from 'lucide-react'
// jsPDF/jspdf-autotable sont lourds : on charge ../utils/pdfGenerator dynamiquement,
// au moment de l'action (impression/téléchargement), plutôt qu'au chargement de la page.
type PdfGeneratorModule = typeof import('../utils/pdfGenerator')
let _pdfGeneratorModulePromise: Promise<PdfGeneratorModule> | null = null
function loadPdfGeneratorModule(): Promise<PdfGeneratorModule> {
  if (!_pdfGeneratorModulePromise) _pdfGeneratorModulePromise = import('../utils/pdfGenerator')
  return _pdfGeneratorModulePromise
}
const generateSingleRequisitionPDF: PdfGeneratorModule['generateSingleRequisitionPDF'] = async (...args) => {
  const mod = await loadPdfGeneratorModule()
  return mod.generateSingleRequisitionPDF(...args)
}

type PdfGeneratorReportsModule = typeof import('../utils/pdfGeneratorReports')
let _pdfGeneratorReportsModulePromise: Promise<PdfGeneratorReportsModule> | null = null
function loadPdfGeneratorReportsModule(): Promise<PdfGeneratorReportsModule> {
  if (!_pdfGeneratorReportsModulePromise) _pdfGeneratorReportsModulePromise = import('../utils/pdfGeneratorReports')
  return _pdfGeneratorReportsModulePromise
}
const generateRequisitionsReportPDF: PdfGeneratorReportsModule['generateRequisitionsReportPDF'] = async (...args) => {
  const mod = await loadPdfGeneratorReportsModule()
  return mod.generateRequisitionsReportPDF(...args)
}
import { downloadAuthenticatedFile, openAuthenticatedFile, downloadExcel } from '../utils/download'
import { getStatusMeta } from '../utils/statusMapper'
import styles from './Requisitions.module.css'
import PageHeader from '../components/PageHeader'
import PlanDecaissement from '../components/PlanDecaissement'
import ProjetActiviteSelect from '../components/ProjetActiviteSelect'
import { genererRapportDecaissement } from '../utils/pdfRapportDecaissement'
import ExportAnnulationsToggle from '../components/ExportAnnulationsToggle'
import OrganisationAutocomplete from '../components/OrganisationAutocomplete'
import BeneficiaireIdentification, { BENEFICIAIRE_VIDE, payloadBeneficiaire, saisieDepuis, type BeneficiaireSaisie } from '../components/BeneficiaireIdentification'
import { fondsTiersDisponible, listFondsTiers, type FondsTiersOperation } from '../api/mouvementsHorsBudget'
import {
  AttachmentSection,
  BeneficiarySection,
  PaymentSection,
  RequisitionSection,
  RequisitionSectionNav,
  RequisitionSummaryPanel,
} from '../components/requisitions/NewRequisitionUi'
import { aUnePart, erreurPart, montantSaisi, partieAValoir, partLigne, pourcentageLigne, partPayload, saisieDepuisLigne, estAValoir, type SaisiePart } from '../utils/partAValoir'
import RequisitionExpenseEditor from '../components/requisitions/RequisitionExpenseEditor'

// Résumé calculé par le backend quand les lignes ne s'accordent pas sur leur
// règlement. Ce n'est jamais un mode saisissable : il n'apparaît qu'en lecture.
const MODE_PAIEMENT_MIXTE = 'mixte'

const libelleModePaiement = (mode?: string | null) => {
  switch (String(mode || '')) {
    case 'cash':
      return 'Caisse'
    case 'virement':
      return 'Banque'
    case 'mobile_money':
      return 'Mobile Money'
    case 'card':
      return 'Carte (Visa)'
    case 'cheque':
      return 'Chèque'
    case MODE_PAIEMENT_MIXTE:
      return 'Mixte'
    default:
      return '—'
  }
}

// Ligne en cours de saisie. `mode_paiement` à null signifie « suit le règlement
// global de la réquisition » : c'est le cas courant, et le backend applique
// exactement la même règle d'héritage à la création.
type LigneFormulaire = Omit<
  LigneRequisition,
  'id' | 'requisition_id' | 'mode_paiement' | 'compte_bancaire_id' | 'montant_a_valoir' | 'a_valoir_pourcentage'
> & SaisiePart & {
  devise?: 'USD' | 'CDF'
  mode_paiement?: ModePaiement | null
  compte_bancaire_id?: number | null
}

type LigneDepenseDraft = Omit<LigneFormulaire, 'budget_poste_id' | 'rubrique'> & {
  id: string
}

type GroupeDepenseDraft = {
  id: string
  budget_poste_id: number | null
  rubrique: string
  budgetSearch: string
  showBudgetDropdown: boolean
  lignes: LigneDepenseDraft[]
}

const nouvelleLigneDepense = (id: string): LigneDepenseDraft => ({
  id,
  description: '',
  quantite: 1,
  montant_unitaire: 0,
  montant_total: 0,
  devise: 'USD',
  mode_paiement: null,
  compte_bancaire_id: null,
})

const flattenLignes = (groupes: GroupeDepenseDraft[]): LigneFormulaire[] =>
  groupes.flatMap((groupe) =>
    groupe.lignes.map(({ id: _id, ...ligne }) => ({
      ...ligne,
      budget_poste_id: groupe.budget_poste_id,
      rubrique: groupe.rubrique,
    }))
  )

const groupLignesByBudgetPoste = (
  lignes: LigneFormulaire[],
  makeId: (prefix: string) => string,
): GroupeDepenseDraft[] => {
  const groupes = new Map<string, GroupeDepenseDraft>()
  lignes.forEach((ligne) => {
    const key = ligne.budget_poste_id != null ? String(ligne.budget_poste_id) : makeId('poste')
    let groupe = groupes.get(key)
    if (!groupe) {
      groupe = {
        id: key.startsWith('poste-') ? key : makeId('poste'),
        budget_poste_id: ligne.budget_poste_id ?? null,
        rubrique: ligne.rubrique || '',
        budgetSearch: ligne.rubrique || '',
        showBudgetDropdown: false,
        lignes: [],
      }
      groupes.set(key, groupe)
    }
    groupe.lignes.push({
      id: makeId('ligne'),
      description: ligne.description || '',
      quantite: ligne.quantite || 1,
      montant_unitaire: ligne.montant_unitaire || 0,
      montant_total: ligne.montant_total || 0,
      devise: (ligne.devise || 'USD') as 'USD' | 'CDF',
      mode_paiement: ligne.mode_paiement ?? null,
      compte_bancaire_id: ligne.compte_bancaire_id ?? null,
      a_valoir_unite: ligne.a_valoir_unite,
      a_valoir_valeur: ligne.a_valoir_valeur,
    })
  })
  return Array.from(groupes.values())
}

// Un volet = les lignes qui partagent le même couple (mode, compte bancaire).
// C'est l'unité qui sera autorisée puis payée indépendamment des autres.
type VoletSaisie = {
  mode: ModePaiement
  compteId: number | null
  montantUsd: number
  numerosLignes: number[]
}

type ActionLigne = {
  cle: string
  libelle: string
  icone: ReactNode
  onSelect: () => void
  /** Action destructrice : signalée en rouge et séparée des autres. */
  destructive?: boolean
}

/**
 * Menu « … » des actions d'une ligne de tableau.
 *
 * Le panneau est rendu dans un portail sur <body> et positionné en
 * `position: fixed` à partir du rectangle du déclencheur : posé en
 * `position: absolute` dans la ligne, il serait rogné par l'`overflow` et le
 * `max-height` de .tableContainer. Le portail neutralise aussi les `transform`
 * du châssis, qui piègeraient un `fixed` en créant un bloc conteneur.
 */
function MenuActionsLigne({ items, libelle }: { items: ActionLigne[]; libelle: string }) {
  const [ouvert, setOuvert] = useState(false)
  const [position, setPosition] = useState<{ top: number; left: number } | null>(null)
  const [indexActif, setIndexActif] = useState(0)
  const declencheurRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const itemsRef = useRef<(HTMLButtonElement | null)[]>([])

  const fermer = useCallback((rendreLeFocus: boolean) => {
    setOuvert(false)
    if (rendreLeFocus) declencheurRef.current?.focus()
  }, [])

  const ouvrir = () => {
    const rect = declencheurRef.current?.getBoundingClientRect()
    if (!rect) return
    const largeur = 224
    const separateurs = items.some((item) => item.destructive) ? 9 : 0
    const hauteur = items.length * 34 + 8 + separateurs
    // Bascule au-dessus du déclencheur quand le bas de la fenêtre est trop
    // proche : les dernières lignes du tableau sont le cas courant.
    const placeEnDessous = window.innerHeight - rect.bottom > hauteur + 8
    setPosition({
      top: placeEnDessous ? rect.bottom + 4 : Math.max(8, rect.top - hauteur - 4),
      left: Math.max(8, Math.min(rect.right - largeur, window.innerWidth - largeur - 8)),
    })
    setIndexActif(0)
    setOuvert(true)
  }

  // Le panneau est en `fixed` : il ne suit pas le défilement. On le referme
  // plutôt que de le laisser flotter loin de sa ligne. `capture` intercepte
  // aussi le défilement interne de .tableContainer.
  useEffect(() => {
    if (!ouvert) return
    const surClicExterieur = (event: MouseEvent) => {
      const cible = event.target as Node
      if (menuRef.current?.contains(cible) || declencheurRef.current?.contains(cible)) return
      fermer(false)
    }
    const surDefilement = () => fermer(false)
    document.addEventListener('mousedown', surClicExterieur)
    window.addEventListener('scroll', surDefilement, true)
    window.addEventListener('resize', surDefilement)
    return () => {
      document.removeEventListener('mousedown', surClicExterieur)
      window.removeEventListener('scroll', surDefilement, true)
      window.removeEventListener('resize', surDefilement)
    }
  }, [ouvert, fermer])

  // Focus réellement déplacé sur l'entrée active : c'est ce qu'attend un
  // lecteur d'écran d'un role="menu".
  useEffect(() => {
    if (ouvert) itemsRef.current[indexActif]?.focus()
  }, [ouvert, indexActif])

  const surToucheMenu = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault()
      fermer(true)
    } else if (event.key === 'ArrowDown') {
      event.preventDefault()
      setIndexActif((i) => (i + 1) % items.length)
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setIndexActif((i) => (i - 1 + items.length) % items.length)
    } else if (event.key === 'Home') {
      event.preventDefault()
      setIndexActif(0)
    } else if (event.key === 'End') {
      event.preventDefault()
      setIndexActif(items.length - 1)
    } else if (event.key === 'Tab') {
      // On rend la main au déclencheur plutôt que de laisser le focus filer
      // vers un panneau sur le point d'être démonté.
      event.preventDefault()
      fermer(true)
    }
  }

  const surToucheDeclencheur = (event: React.KeyboardEvent<HTMLButtonElement>) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp' || event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      if (!ouvert) ouvrir()
    }
  }

  if (items.length === 0) return null

  return (
    <>
      <button
        type="button"
        ref={declencheurRef}
        className={`${styles.actionBtn} ${styles.actionIconBtn} ${styles.actionMenuBtn}`}
        onClick={() => (ouvert ? fermer(true) : ouvrir())}
        onKeyDown={surToucheDeclencheur}
        aria-haspopup="menu"
        aria-expanded={ouvert}
        title="Autres actions"
        aria-label={libelle}
      >
        <MoreHorizontal size={16} aria-hidden="true" />
      </button>
      {ouvert && position && createPortal(
        <div
          ref={menuRef}
          className={styles.rowMenu}
          role="menu"
          aria-label={libelle}
          style={{ top: position.top, left: position.left }}
          onKeyDown={surToucheMenu}
        >
          {items.map((item, index) => (
            <Fragment key={item.cle}>
              {item.destructive && index > 0 && (
                <div className={styles.rowMenuSeparator} role="separator" />
              )}
              <button
                type="button"
                role="menuitem"
                tabIndex={index === indexActif ? 0 : -1}
                ref={(element) => { itemsRef.current[index] = element }}
                className={`${styles.rowMenuItem} ${item.destructive ? styles.rowMenuDanger : ''}`}
                onClick={() => {
                  fermer(true)
                  item.onSelect()
                }}
                onMouseEnter={() => setIndexActif(index)}
              >
                <span className={styles.rowMenuIcone} aria-hidden="true">{item.icone}</span>
                {item.libelle}
              </button>
            </Fragment>
          ))}
        </div>,
        document.body
      )}
    </>
  )
}

/** Statut sur lequel la liste s'ouvre, et où « Effacer les filtres » la ramène. */
const STATUT_PAR_DEFAUT = ''

export default function Requisitions() {
  const queryClient = useQueryClient()
  const { user } = useAuth()
  const confirm = useConfirm()
  const { hasPermission, isAdmin, loading: permissionsLoading } = usePermissions()
  const [searchParams, setSearchParams] = useSearchParams()
  const serviceParam = searchParams.get('service_id')
  const serviceIds = useMemo(
    () =>
      user?.service_ids && user.service_ids.length > 0
        ? user.service_ids
        : user?.service_id
          ? [user.service_id]
          : [],
    [user?.service_id, user?.service_ids]
  )
  const hasGlobalServiceAccess = hasPermission('requisitions')
  const isServiceUser =
    serviceIds.length > 0 &&
    user?.role !== 'admin' &&
    user?.role !== 'super_admin' &&
    !hasGlobalServiceAccess
  // Un ?service_id= venant d'un autre écran verrouille le champ Service : on ne
  // l'honore que s'il fait partie des services de l'utilisateur, sinon le
  // formulaire proposerait un choix que l'API rejette en 403.
  const effectiveServiceParam = useMemo(() => {
    if (!serviceParam) return ''
    if (isServiceUser && !serviceIds.includes(Number(serviceParam))) return ''
    return serviceParam
  }, [serviceParam, isServiceUser, serviceIds])
  const navigate = useNavigate()
  const location = useLocation()
  // Création en page dédiée (même patron que /encaissements/nouveau et
  // /sorties-fonds/nouvelle) : le formulaire occupe toute la largeur de .main.
  const isCreatePage = location.pathname === '/requisitions/nouvelle'
  const [showDetailModal, setShowDetailModal] = useState(false)
  // Corrections de la fiche ouvertes depuis le menu « Actions » de l'en-tête :
  // chaque composant dit s'il s'applique, le menu ne propose que celles-là.
  type CorrectionFiche = 'poste' | 'activite' | 'canal' | 'compte'
  const [ouvertures, setOuvertures] = useState<Record<CorrectionFiche, number>>({ poste: 0, activite: 0, canal: 0, compte: 0 })
  const [correctionsDisponibles, setCorrectionsDisponibles] = useState<Record<CorrectionFiche, boolean>>({
    poste: false, activite: false, canal: false, compte: false,
  })
  const ouvrirCorrection = (cle: CorrectionFiche) => setOuvertures(prev => ({ ...prev, [cle]: prev[cle] + 1 }))
  const signalerCorrection = useCallback((cle: CorrectionFiche) => (disponible: boolean) => {
    setCorrectionsDisponibles(prev => (prev[cle] === disponible ? prev : { ...prev, [cle]: disponible }))
  }, [])
  const [requisitionAModifier, setRequisitionAModifier] = useState<any | null>(null)
  const [selectedRequisition, setSelectedRequisition] = useState<Requisition | null>(null)
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [selectedLignes, setSelectedLignes] = useState<LigneRequisition[]>([])
  const [budgetLines, setBudgetPostes] = useState<BudgetPosteSummary[]>([])
  const [serviceBudgetLines, setServiceBudgetLines] = useState<BudgetPosteSummary[]>([])
  const [services, setServices] = useState<Service[]>([])
  const [comptesBancaires, setComptesBancaires] = useState<CompteBancaire[]>([])
  const [printSettings, setPrintSettings] = useState<any | null>(null)
  const [selectedRequisitionUsers, setSelectedRequisitionUsers] = useState<{
    demandeur?: { prenom: string; nom: string }
    validateur?: { prenom: string; nom: string }
    approbateur?: { prenom: string; nom: string }
  }>({})
  const [filterBudgetOptions, setFilterBudgetOptions] = useState<BudgetPosteSummary[]>([])
  const [draftDossiers, setDraftDossiers] = useState<Array<{ id: string; reference: string; created_at: string; description?: string | null; status?: string }>>([])
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)

  const [notification, setNotification] = useState<{
    show: boolean
    // 'info' : l'attente d'un export asynchrone n'est ni un succès ni une
    // alerte. NotificationModal gère déjà les quatre types.
    type: 'success' | 'error' | 'warning' | 'info'
    title: string
    message: string
  }>({ show: false, type: 'success', title: '', message: '' })
  // L'export des réquisitions est le plus coûteux des cinq (premier de l'ordre
  // de bascule, §6 de docs/architecture-exports-asynchrones-20260828.md) : c'est
  // celui dont l'attente sera la plus longue, donc celui où un bouton inerte se
  // paie en clics répétés — et en jobs créés pour rien.
  const [exportExcelEnCours, setExportExcelEnCours] = useState(false)
  // Les réquisitions rejetées ou supprimées restent dans le classeur pour la
  // trace, hors totaux ; décoché, sans les supprimées ni le journal.
  const [exportAvecAnnulations, setExportAvecAnnulations] = useState(true)
  const [showValidationColumns, setShowValidationColumns] = useState(true)

  const [activeTab, setActiveTab] = useState<'classique' | 'remboursement_transport'>('classique')
  const [searchQuery, setSearchQuery] = useState('')
  // Panneau de filtres sur téléphone : replié par défaut pour que la liste
  // apparaisse sans défiler. Sans effet au-delà de 768 px (CSS seul).
  const [filtresMobileOuverts, setFiltresMobileOuverts] = useState(false)
  // La liste s'ouvre sur tous les statuts, et effacer les filtres ramène ici.
  const [filterStatut, setFilterStatut] = useState<string>(STATUT_PAR_DEFAUT)
  const [filterModePaiement, setFilterModePaiement] = useState<string>('')
  const [filterBudgetPosteId, setFilterBudgetPosteId] = useState<string>('')
  const [filterObjet, setFilterObjet] = useState<string>('')
  const filterServiceId = serviceParam ?? ''
  const setFilterServiceId = (value: string) => {
    const nextParams = new URLSearchParams(searchParams)
    if (value) {
      nextParams.set('service_id', value)
    } else {
      nextParams.delete('service_id')
    }
    setSearchParams(nextParams, { replace: true })
  }
  const today = useMemo(() => format(new Date(), 'yyyy-MM-dd'), [])
  const defaultDateDebut = useMemo(() => format(subDays(new Date(), 30), 'yyyy-MM-dd'), [])
  const [dateDebut, setDateDebut] = useState(defaultDateDebut)
  const [dateFin, setDateFin] = useState(today)
  const [sortField, setSortField] = useState<'created_at' | 'montant_total' | ''>('')
  const [sortDirection, setSortDirection] = useState<'asc' | 'desc'>('desc')
  const [pageSize, setPageSize] = useState(50)
  const [page, setPage] = useState(1)
  const [selectedDraftDossierId, setSelectedDraftDossierId] = useState('')
  const [editDossierId, setEditDossierId] = useState<string | null>(null)
  const [editDossierDescription, setEditDossierDescription] = useState('')
  const [draftDossierPage, setDraftDossierPage] = useState(0)
  const draftDossierPageSize = 10

  const [formData, setFormData] = useState({
    objet: '',
    // Date métier, pré-remplie au jour courant mais modifiable : une réquisition
    // papier saisie en retard doit pouvoir porter sa date réelle.
    date_requisition: new Date().toISOString().slice(0, 10),
    mode_paiement: 'cash' as ModePaiement,
    compte_bancaire_id: '',
    type_requisition: 'classique' as 'classique' | 'remboursement_transport',
    nature_requisition: 'BUDGETAIRE' as 'BUDGETAIRE' | 'HORS_BUDGET' | 'FONDS_DE_TIERS',
    montant_autorise: '',
    service_id: '',
    beneficiaire: '',
    tiers_organisation_id: null as number | null,
    tiers_nom_libre: '',
    a_valoir: false,
    decaissement_progressif: false,
    instance_beneficiaire: '',
    notes_a_valoir: ''
  })
  const [instanceBeneficiaireSelection, setInstanceBeneficiaireSelection] = useState<number | null>(null)
  // Qui est le bénéficiaire et comment le joindre : il sera prévenu au paiement.
  const [beneficiaireSaisie, setBeneficiaireSaisie] = useState<BeneficiaireSaisie>(BENEFICIAIRE_VIDE)
  // Reversement groupé : fonds encore dus, et part de chacun retenue par cette
  // réquisition (identifiant -> montant saisi). Un seul versement peut en
  // solder plusieurs ; leur somme fait le montant autorisé.
  const [fondsTiersDisponibles, setFondsTiersDisponibles] = useState<FondsTiersOperation[]>([])
  const [chargementFondsTiers, setChargementFondsTiers] = useState(false)
  const [erreurFondsTiers, setErreurFondsTiers] = useState<string | null>(null)
  const [fondsTiersChoisis, setFondsTiersChoisis] = useState<Record<string, string>>({})
  // Fonds cochés depuis l'écran « Fonds de tiers » (?fonds_tiers=id1,id2) : ils
  // ne sont appliqués qu'une fois, à l'arrivée de la liste.
  const fondsTiersParamRef = useRef<string | null>(searchParams.get('fonds_tiers'))
  const [annexeFile, setAnnexeFile] = useState<File | null>(null)
  const [annexeError, setAnnexeError] = useState('')
  const [expandedBudgetIds, setExpandedBudgetIds] = useState<Set<number>>(() => new Set())
  const [activeGroupId, setActiveGroupId] = useState<string | null>(null)
  const budgetLoadSeqRef = useRef(0)
  const draftIdSeqRef = useRef(0)
  const pendingExpenseFocusRef = useRef<
    { type: 'poste'; groupId: string } | { type: 'ligne'; lineId: string } | null
  >(null)
  const makeDraftId = (prefix: string) => {
    draftIdSeqRef.current += 1
    return `${prefix}-${draftIdSeqRef.current}`
  }

  const [groupesDepense, setGroupesDepense] = useState<GroupeDepenseDraft[]>(() =>
    groupLignesByBudgetPoste(
      [{ budget_poste_id: null, rubrique: '', description: '', quantite: 1, montant_unitaire: 0, montant_total: 0, devise: 'USD' }],
      makeDraftId,
    )
  )
  const lignes = useMemo(() => flattenLignes(groupesDepense), [groupesDepense])
  // Règlement ligne par ligne : masqué par défaut. La quasi-totalité des
  // réquisitions est mono-mode ; leur imposer une colonne de plus alourdirait la
  // saisie courante pour un besoin marginal.
  const [reglementParLigne, setReglementParLigne] = useState(false)
  // Le décaissement progressif devient obligatoire dès qu'il y a plusieurs
  // volets. On mémorise le choix propre du demandeur pour le lui rendre s'il
  // revient à un règlement unique, plutôt que de laisser une case cochée par
  // une contrainte qui n'existe plus.
  const choixProgressifRef = useRef(false)

  useEffect(() => {
    loadData()
  }, [])

  useEffect(() => {
    const openForm = searchParams.get('new')
    if (effectiveServiceParam) {
      setFormData((prev) => ({ ...prev, service_id: effectiveServiceParam }))
    }
    if (openForm === '1' || openForm === 'true') {
      setActiveTab('classique')
      // ?new=1 (venant du portail service) redirige vers la page de création
      // dédiée en conservant le ?service_id= qui verrouille la commission.
      const nextParams = new URLSearchParams(searchParams)
      nextParams.delete('new')
      const search = nextParams.toString()
      navigate({ pathname: '/requisitions/nouvelle', search: search ? `?${search}` : '' }, { replace: true })
    }
  }, [searchParams, effectiveServiceParam, navigate])

  useEffect(() => {
    if (!isCreatePage) return
    setFormData((prev) => ({ ...prev, type_requisition: activeTab }))
  }, [activeTab, isCreatePage])

  useEffect(() => {
    if (isCreatePage && fondsTiersParamRef.current) {
      setFormData((prev) => ({ ...prev, nature_requisition: 'FONDS_DE_TIERS' }))
    }
  }, [isCreatePage])

  const estFondsDeTiers = formData.nature_requisition === 'FONDS_DE_TIERS'
  useEffect(() => {
    if (!isCreatePage || !estFondsDeTiers) return
    let annule = false
    setChargementFondsTiers(true)
    setErreurFondsTiers(null)
    listFondsTiers()
      .then((ops) => {
        if (annule) return
        const ouverts = ops.filter(
          (op) => (op.statut === 'OUVERT' || op.statut === 'PARTIELLEMENT_REMBOURSE') && fondsTiersDisponible(op) > 0,
        )
        setFondsTiersDisponibles(ouverts)
        const demandes = (fondsTiersParamRef.current || '').split(',').filter(Boolean)
        fondsTiersParamRef.current = null
        if (demandes.length > 0) {
          const retenus = ouverts.filter((op) => demandes.includes(String(op.id)))
          // Une seule devise par versement : la première cochée l'impose.
          const devise = retenus[0]?.devise
          const choix: Record<string, string> = {}
          retenus
            .filter((op) => op.devise === devise)
            .forEach((op) => {
              choix[String(op.id)] = String(fondsTiersDisponible(op))
            })
          setFondsTiersChoisis(choix)
        }
      })
      .catch((error) => {
        if (annule) return
        setFondsTiersDisponibles([])
        setErreurFondsTiers(error instanceof Error && error.message ? error.message : 'Impossible de charger les fonds de tiers.')
      })
      .finally(() => {
        if (!annule) setChargementFondsTiers(false)
      })
    return () => {
      annule = true
    }
  }, [isCreatePage, estFondsDeTiers])

  const fondsTiersSelection = useMemo(
    () => fondsTiersDisponibles.filter((op) => String(op.id) in fondsTiersChoisis),
    [fondsTiersDisponibles, fondsTiersChoisis],
  )
  const deviseFondsTiers = fondsTiersSelection[0]?.devise ?? null
  const totalFondsTiers = useMemo(
    () =>
      Math.round(
        fondsTiersSelection.reduce((sum, op) => sum + toNumber(fondsTiersChoisis[String(op.id)]), 0) * 100,
      ) / 100,
    [fondsTiersSelection, fondsTiersChoisis],
  )
  const versementGroupe = estFondsDeTiers && fondsTiersSelection.length > 0

  // Le montant autorisé d'un versement groupé est la somme des parts : il ne
  // se saisit pas, il se lit.
  useEffect(() => {
    if (!versementGroupe) return
    const total = String(totalFondsTiers)
    setFormData((prev) => (prev.montant_autorise === total ? prev : { ...prev, montant_autorise: total }))
  }, [versementGroupe, totalFondsTiers])

  // Destinataire proposé : le tiers commun aux fonds cochés, tant que rien
  // n'a été choisi. Il reste modifiable — le versement peut aller à une autre
  // instance que celle pour qui l'argent a été reçu.
  useEffect(() => {
    if (fondsTiersSelection.length === 0) return
    setFormData((prev) => {
      if (prev.tiers_organisation_id || prev.tiers_nom_libre.trim()) return prev
      const orgs = new Set(fondsTiersSelection.map((op) => op.tiers_organisation_id ?? null))
      if (orgs.size === 1 && fondsTiersSelection[0].tiers_organisation_id) {
        return {
          ...prev,
          tiers_organisation_id: fondsTiersSelection[0].tiers_organisation_id,
          beneficiaire: prev.beneficiaire || fondsTiersSelection[0].tiers_display_name,
        }
      }
      const noms = new Set(fondsTiersSelection.map((op) => op.tiers_display_name))
      if (noms.size === 1 && fondsTiersSelection.every((op) => op.tiers_type !== 'ORGANISATION')) {
        return {
          ...prev,
          tiers_nom_libre: fondsTiersSelection[0].tiers_display_name,
          beneficiaire: prev.beneficiaire || fondsTiersSelection[0].tiers_display_name,
        }
      }
      return prev
    })
    setFormData((prev) =>
      prev.objet.trim()
        ? prev
        : {
            ...prev,
            objet:
              fondsTiersSelection.length === 1
                ? `Reversement de fonds de tiers — ${fondsTiersSelection[0].tiers_display_name}`
                : `Reversement groupé de ${fondsTiersSelection.length} fonds de tiers`,
          },
    )
  }, [fondsTiersSelection])

  const basculerFondsTiers = (op: FondsTiersOperation) => {
    const id = String(op.id)
    setFondsTiersChoisis((prev) => {
      const next = { ...prev }
      if (id in next) delete next[id]
      else next[id] = String(fondsTiersDisponible(op))
      return next
    })
  }

  useEffect(() => {
    if (formData.mode_paiement !== 'virement') {
      if (formData.compte_bancaire_id) {
        setFormData((prev) => ({ ...prev, compte_bancaire_id: '' }))
      }
      return
    }
    const bankAccounts = comptesBancaires.filter(
      (compte) => String(compte.account_type || 'BANK').toUpperCase() === 'BANK'
    )
    const current = bankAccounts.find((compte) => String(compte.id) === String(formData.compte_bancaire_id))
    if (current) return
    const nextId = bankAccounts.length === 1 ? String(bankAccounts[0].id) : ''
    if (String(nextId) !== String(formData.compte_bancaire_id || '')) {
      setFormData((prev) => ({ ...prev, compte_bancaire_id: nextId }))
    }
  }, [formData.mode_paiement, formData.compte_bancaire_id, comptesBancaires])


  // Tout paramètre envoyé au serveur doit figurer dans la clé, sinon changer le
  // filtre ne recharge rien. Statut, mode, recherche et objet sont filtrés côté
  // client : la liste chargée couvre tous les statuts, ce qui garde « Toutes »
  // et les compteurs par statut justes.
  const requisitionsQueryKey = ['requisitions', activeTab, dateDebut, dateFin, filterServiceId, filterBudgetPosteId] as const

  const requisitionsQuery = useQuery({
    queryKey: requisitionsQueryKey,
    queryFn: async () => {
      const resp = await apiRequest('GET', '/requisitions', {
        params: {
          include: 'demandeur,validateur,approbateur,examinateur,caissier',
          date_debut: dateDebut,
          date_fin: dateFin,
          type_requisition: activeTab,
          ...(filterServiceId ? { service_id: Number(filterServiceId) } : {}),
          ...(filterBudgetPosteId ? { budget_poste_id: Number(filterBudgetPosteId) } : {}),
          limit: 5000,
          offset: 0,
        }
      })
      return (Array.isArray(resp) ? resp : (resp as any)?.items ?? (resp as any)?.data ?? []) as any[]
    },
  })

  const requisitions = requisitionsQuery.data ?? []

  const refetchRequisitions = () => queryClient.invalidateQueries({ queryKey: ['requisitions'] })

  useEffect(() => {
    if (!requisitionsQuery.error) return
    console.error('Erreur chargement réquisitions:', requisitionsQuery.error)
    setNotification({
      show: true,
      type: 'error',
      title: 'Erreur de chargement',
      message: (requisitionsQuery.error as any)?.message || 'Impossible de charger les réquisitions pour ce filtre.'
    })
  }, [requisitionsQuery.error])

  const loadFilterBudgetOptions = async () => {
    const resp = await getBudgetPostes({ type: 'DEPENSE', active: true })
    const items = resp?.postes ?? []
    items.sort((a: any, b: any) => compareBudgetCodes(a.code, b.code))
    setFilterBudgetOptions(items)
  }

  // Les postes proposés sont exactement ceux rattachés au service choisi
  // (ServiceRubrique côté API). Sans service, aucun poste : proposer le budget
  // complet mènerait à une réquisition créée puis des lignes refusées en 403.
  const loadBudgetPostes = async (serviceId?: string) => {
    const loadSeq = ++budgetLoadSeqRef.current
    if (!serviceId) {
      setBudgetPostes([])
      return
    }
    try {
      const resp: any = await apiRequest('GET', '/budget/lines/autorisees', {
        params: {
          type: 'DEPENSE',
          active: true,
          service_id: Number(serviceId),
        },
      })
      const items = resp?.lignes ?? []
      if (loadSeq !== budgetLoadSeqRef.current) return
      setBudgetPostes(items)
    } catch (error) {
      console.error('Error loading allowed budget postes:', error)
      if (loadSeq !== budgetLoadSeqRef.current) return
      // Un échec ne doit pas laisser en place la liste du service précédent.
      setBudgetPostes([])
    }
  }

  const loadServiceBudgetPostes = async (serviceId: string) => {
    if (!serviceId) {
      setServiceBudgetLines([])
      return
    }
    try {
      const resp: any = await apiRequest('GET', '/budget/lines/autorisees', {
        params: {
          type: 'DEPENSE',
          active: true,
          service_id: Number(serviceId),
        },
      })
      const items = resp?.lignes ?? []
      setServiceBudgetLines(items)
    } catch (error) {
      console.error('Error loading service budget lines:', error)
      setServiceBudgetLines([])
    }
  }

  const loadServices = async () => {
    const resp = await getServices({ active: true })
    const items = Array.isArray(resp) ? resp : []
    setServices(items)
  }

  const loadComptesBancaires = async () => {
    const resp = await listComptesBancaires({ active: true, account_type: 'BANK' })
    setComptesBancaires(Array.isArray(resp) ? resp : [])
  }

  const loadDraftDossiers = async () => {
    const resp: any = await apiRequest('GET', '/dossiers/drafts', {
      params: { limit: 200 },
    })
    const items = Array.isArray(resp) ? resp : (resp?.items ?? [])
    setDraftDossiers(items)
  }
  
  const loadSettings = async () => {
    try {
      const settings = await getPrintSettings()
      setPrintSettings(settings)
    } catch (error) {
      console.error('Error loading settings:', error)
      setPrintSettings(null)
    }
  }

  const loadData = async () => {
    setLoading(true)
    try {
      await Promise.all([
        refetchRequisitions(),
        loadFilterBudgetOptions(),
        loadServices(),
        loadComptesBancaires(),
        loadDraftDossiers(),
        loadSettings(),
      ])
    } catch (error) {
      console.error('Error loading data:', error)
      setNotification({
        show: true,
        type: 'error',
        title: 'Erreur de chargement',
        message: 'Impossible de charger les données. Veuillez vérifier la connexion au serveur.'
      })
    } finally {
      setLoading(false)
    }
  }

  const openRequisitionAnnexe = async (annexe?: { id: string; filename?: string | null } | null) => {
    if (!annexe?.id) return
    try {
      if (annexe.filename) {
        await downloadAuthenticatedFile(`/requisitions/annexe/${annexe.id}`, annexe.filename)
      } else {
        await openAuthenticatedFile(`/requisitions/annexe/${annexe.id}`)
      }
    } catch (error: any) {
      console.error('Erreur ouverture annexe:', error)
      setNotification({
        show: true,
        type: 'error',
        title: 'Erreur pièce jointe',
        message: "Impossible d'ouvrir la pièce jointe de la réquisition."
      })
    }
  }

  useEffect(() => {
    loadServiceBudgetPostes(formData.service_id)
  }, [formData.service_id])

  const selectableServices = useMemo(() => {
    if (!isServiceUser) return services
    if (!serviceIds.length) return services
    return services.filter((service) => serviceIds.includes(service.id))
  }, [services, isServiceUser, serviceIds])
  const servicesById = useMemo(() => {
    return new Map(services.map((service) => [String(service.id), service]))
  }, [services])
  const filterServiceLabel = useMemo(() => {
    if (!filterServiceId) return ''
    const service = servicesById.get(filterServiceId)
    return service ? `${service.code} - ${service.libelle}` : `Service #${filterServiceId}`
  }, [filterServiceId, servicesById])
  const defaultServiceId = useMemo(() => {
    if (effectiveServiceParam) return effectiveServiceParam
    if (isServiceUser && selectableServices.length === 1) return String(selectableServices[0].id)
    return ''
  }, [effectiveServiceParam, isServiceUser, selectableServices])
  const isServiceLockedByContext =
    Boolean(effectiveServiceParam) || (isServiceUser && selectableServices.length === 1)

  useEffect(() => {
    if (defaultServiceId && !formData.service_id) {
      setFormData((prev) => ({ ...prev, service_id: defaultServiceId }))
    }
  }, [defaultServiceId, formData.service_id])

  // Service posé par la copie d'une réquisition : ses postes viennent d'être
  // repris, ils ne doivent pas être effacés comme lors d'un changement manuel.
  const conserverPostesServiceRef = useRef<string | null>(null)

  useEffect(() => {
    if (!formData.service_id) return
    if (conserverPostesServiceRef.current === formData.service_id) {
      conserverPostesServiceRef.current = null
      return
    }
    setGroupesDepense((prev) =>
      prev.map((groupe) => ({
        ...groupe,
        budget_poste_id: null,
        rubrique: '',
        budgetSearch: '',
        showBudgetDropdown: false,
      }))
    )
  }, [formData.service_id])

  useEffect(() => {
    const targetServiceId = formData.service_id || defaultServiceId
    if (targetServiceId) {
      loadBudgetPostes(targetServiceId)
      return
    }
    loadBudgetPostes()
  }, [formData.service_id, defaultServiceId])

  const addGroupeDepense = () => {
    const groupId = makeDraftId('poste')
    pendingExpenseFocusRef.current = { type: 'poste', groupId }
    setGroupesDepense((prev) => [
      ...prev,
      {
        id: groupId,
        budget_poste_id: null,
        rubrique: '',
        budgetSearch: '',
        showBudgetDropdown: true,
        lignes: [nouvelleLigneDepense(makeDraftId('ligne'))],
      },
    ])
    setActiveGroupId(groupId)
  }

  const addLigne = (groupId: string) => {
    const lineId = makeDraftId('ligne')
    pendingExpenseFocusRef.current = { type: 'ligne', lineId }
    setGroupesDepense((prev) =>
      prev.map((groupe) =>
        groupe.id === groupId
          ? { ...groupe, lignes: [...groupe.lignes, nouvelleLigneDepense(lineId)] }
          : groupe
      )
    )
    setActiveGroupId(groupId)
  }

  const removeGroupeDepense = (groupId: string) => {
    setGroupesDepense((prev) => {
      const next = prev.filter((groupe) => groupe.id !== groupId)
      if (next.length > 0) return next
      const fallbackId = makeDraftId('poste')
      return [{
        id: fallbackId,
        budget_poste_id: null,
        rubrique: '',
        budgetSearch: '',
        showBudgetDropdown: false,
        lignes: [nouvelleLigneDepense(makeDraftId('ligne'))],
      }]
    })
    setActiveGroupId((prev) => (prev === groupId ? null : prev))
  }

  const removeLigne = (groupId: string, lineId: string) => {
    setGroupesDepense((prev) =>
      prev.map((groupe) => {
        if (groupe.id !== groupId) return groupe
        const nextLignes = groupe.lignes.filter((ligne) => ligne.id !== lineId)
        return { ...groupe, lignes: nextLignes.length > 0 ? nextLignes : [nouvelleLigneDepense(makeDraftId('ligne'))] }
      })
    )
  }

  const updateGroupePoste = (groupId: string, budgetPosteId: number | null, rubrique?: string) => {
    const selected = budgetPosteId ? budgetLinesById.get(Number(budgetPosteId)) : null
    const label = rubrique ?? (selected ? `${selected.code} - ${selected.libelle}` : '')
    setGroupesDepense((prev) =>
      prev.map((groupe) =>
        groupe.id === groupId
          ? { ...groupe, budget_poste_id: budgetPosteId, rubrique: label, budgetSearch: label }
          : groupe
      )
    )
  }

  const updateGroupeSearch = (groupId: string, value: string) => {
    setGroupesDepense((prev) =>
      prev.map((groupe) =>
        groupe.id === groupId
          ? { ...groupe, budget_poste_id: null, rubrique: '', budgetSearch: value, showBudgetDropdown: true }
          : groupe
      )
    )
  }

  const setGroupeDropdown = (groupId: string, show: boolean) => {
    setGroupesDepense((prev) =>
      prev.map((groupe) =>
        groupe.id === groupId ? { ...groupe, showBudgetDropdown: show } : groupe
      )
    )
  }

  const updateLigne = (groupId: string, lineId: string, field: string, value: any) => {
    setGroupesDepense((prev) =>
      prev.map((groupe) => {
        if (groupe.id !== groupId) return groupe
        return {
          ...groupe,
          lignes: groupe.lignes.map((ligne) => {
            if (ligne.id !== lineId) return ligne
            const next = { ...ligne, [field]: value }
            if (field === 'quantite' || field === 'montant_unitaire') {
              const quantite = Number(next.quantite || 0)
              const montantUnitaire = toNumber(next.montant_unitaire || 0)
              next.montant_total = quantite * montantUnitaire
            }
            return next
          }),
        }
      })
    )
  }

  const changerPartLigne = (groupId: string, lineId: string, saisie: Required<SaisiePart>) => {
    setGroupesDepense((prev) =>
      prev.map((groupe) => groupe.id !== groupId ? groupe : {
        ...groupe,
        lignes: groupe.lignes.map((ligne) => (ligne.id === lineId ? { ...ligne, ...saisie } : ligne)),
      })
    )
  }

  // Dérogation de règlement sur une ligne. Le compte est pré-rempli avec celui
  // du règlement global (ou l'unique compte du tenant) : le cas « une autre
  // banque » reste une modification, pas une saisie repartie de zéro.
  const changerModeLigne = (groupId: string, lineId: string, mode: '' | 'cash' | 'virement') => {
    setGroupesDepense((prev) =>
      prev.map((groupe) => {
        if (groupe.id !== groupId) return groupe
        return {
          ...groupe,
          lignes: groupe.lignes.map((ligne) => {
            if (ligne.id !== lineId) return ligne
            if (!mode) return { ...ligne, mode_paiement: null, compte_bancaire_id: null }
            if (mode === 'cash') return { ...ligne, mode_paiement: 'cash', compte_bancaire_id: null }
            const compteDefaut =
              reglementGlobal.compteId ?? (comptesBancaires.length === 1 ? Number(comptesBancaires[0].id) : null)
            return {
              ...ligne,
              mode_paiement: 'virement',
              compte_bancaire_id: ligne.compte_bancaire_id ?? compteDefaut,
            }
          }),
        }
      })
    )
  }

  // Refermer le règlement par ligne efface les dérogations : laisser des lignes
  // divergentes derrière un bloc masqué ferait basculer la réquisition en mixte
  // sans que l'écran ne le montre nulle part.
  const activerReglementParLigne = (actif: boolean) => {
    setReglementParLigne(actif)
    if (!actif) {
      setGroupesDepense((prev) =>
        prev.map((groupe) => ({
          ...groupe,
          lignes: groupe.lignes.map((ligne) => ({ ...ligne, mode_paiement: null, compte_bancaire_id: null })),
        }))
      )
    }
  }

  const exchangeRate = printSettings?.exchange_rate_cdf
    ? Number(printSettings.exchange_rate_cdf)
    : printSettings?.exchange_rate
      ? Number(printSettings.exchange_rate)
      : 0
  const toUsd = (amount: Money | null | undefined, devise: 'USD' | 'CDF') => {
    const numericAmount = toNumber(amount ?? 0)
    if (devise === 'USD') return numericAmount
    if (!exchangeRate) return numericAmount
    return numericAmount / exchangeRate
  }

  const calculateTotalUsd = () => {
    return lignes.reduce((sum, ligne) => {
      const devise = (ligne as any).devise || 'USD'
      return sum + toUsd(ligne.montant_total, devise)
    }, 0)
  }

  // Des lignes à valoir sur une réquisition qui ne l'est pas toute.
  const partielAValoir = !formData.a_valoir && formData.nature_requisition === 'BUDGETAIRE' && lignes.some(estAValoir)
  const aValoirEnvoye = formData.a_valoir || partielAValoir
  const totalAValoirUsd = () =>
    lignes.reduce((somme, l) => somme + toUsd(montantSaisi(l, l.montant_total), l.devise || 'USD'), 0)

  // Délègue au module extrait : le sous-total affiché et celui qu'oppose le
  // contrôle de dépassement doivent être le même calcul, pas deux jumeaux.
  const getGroupeSousTotalUsd = (groupe: GroupeDepenseDraft) => sousTotalGroupeUsd(groupe, toUsd)

  // Règlement de référence de la pièce : celui du bloc « Règlement ». Toute
  // ligne qui n'a pas explicitement dérogé s'y rattache.
  const reglementGlobal = useMemo(
    () => ({
      mode: formData.mode_paiement,
      compteId:
        formData.mode_paiement === 'virement' && formData.compte_bancaire_id
          ? Number(formData.compte_bancaire_id)
          : null,
    }),
    [formData.mode_paiement, formData.compte_bancaire_id]
  )

  // Découpage en volets, calculé comme côté serveur (services/reglement.py) pour
  // que l'écran annonce exactement ce que le backend enregistrera. Un volet
  // caisse n'a jamais de compte : le neutraliser évite de scinder en deux un
  // règlement espèces à cause d'un compte resté sélectionné.
  const volets = useMemo<VoletSaisie[]>(() => {
    const parCle = new Map<string, VoletSaisie>()
    lignes.forEach((ligne, index) => {
      const mode = (ligne.mode_paiement || reglementGlobal.mode) as ModePaiement
      const compteId =
        mode === 'virement'
          ? ligne.mode_paiement
            ? ligne.compte_bancaire_id ?? null
            : reglementGlobal.compteId
          : null
      const cle = `${mode}:${compteId ?? ''}`
      const montantUsd = toUsd(ligne.montant_total, ((ligne as any).devise || 'USD') as 'USD' | 'CDF')
      const existant = parCle.get(cle)
      if (existant) {
        existant.montantUsd += montantUsd
        existant.numerosLignes.push(index + 1)
      } else {
        parCle.set(cle, { mode, compteId, montantUsd, numerosLignes: [index + 1] })
      }
    })
    return Array.from(parCle.values())
  }, [lignes, reglementGlobal, exchangeRate])

  const reglementMixte = volets.length > 1

  // Deux volets qui partagent le mode mais visent deux comptes différents ne
  // rendent pas la pièce « mixte » : elle reste `virement`. Le règlement est
  // bien scindé, mais le mode affiché doit rester juste (resume_mode_paiement).
  const modeResumeReglement = useMemo(() => {
    if (!volets.length) return formData.mode_paiement as string
    const modes = new Set(volets.map((volet) => volet.mode))
    return modes.size > 1 ? MODE_PAIEMENT_MIXTE : volets[0].mode
  }, [volets, formData.mode_paiement])

  // Un règlement scindé ne peut pas être soldé en un seul paiement : la case est
  // cochée d'office et verrouillée tant que les volets sont multiples.
  useEffect(() => {
    setFormData((prev) => {
      const cible = reglementMixte ? true : choixProgressifRef.current
      return prev.decaissement_progressif === cible
        ? prev
        : { ...prev, decaissement_progressif: cible }
    })
  }, [reglementMixte])

  const libelleCompteBancaire = (compteId: number | null) => {
    if (!compteId) return 'compte à désigner'
    const compte = comptesBancaires.find((item) => Number(item.id) === compteId)
    return compte ? `${compte.banque?.nom || 'Banque'} - ${compte.intitule}` : `Compte #${compteId}`
  }

  const MAX_ANNEXE_SIZE = 3 * 1024 * 1024
  const ALLOWED_ANNEXE_TYPES = ['application/pdf', 'image/jpeg', 'image/png', 'image/jpg']

  const validateAnnexe = (file: File) => {
    if (!ALLOWED_ANNEXE_TYPES.includes(file.type)) {
      return 'Format non autorisé (PDF, JPG, PNG).'
    }
    if (file.size > MAX_ANNEXE_SIZE) {
      return 'Fichier trop volumineux (max 3 Mo).'
    }
    return ''
  }

  const setAnnexeSelection = (file: File | null) => {
    if (!file) {
      setAnnexeFile(null)
      setAnnexeError('')
      return
    }
    const error = validateAnnexe(file)
    setAnnexeError(error)
    if (!error) {
      setAnnexeFile(file)
    } else {
      setAnnexeFile(null)
    }
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()

    if (submitting) return

    const isNatureBudgetaire = formData.nature_requisition === 'BUDGETAIRE'

    if (!formData.objet || (isNatureBudgetaire && lignes.length === 0)) {
      setNotification({
        show: true,
        type: 'error',
        title: 'Informations manquantes',
        message: isNatureBudgetaire
          ? 'Veuillez remplir l\'objet de la réquisition et ajouter au moins une ligne de dépense.'
          : 'Veuillez remplir l\'objet de la réquisition.'
      })
      return
    }
    if (!isNatureBudgetaire && toNumber(formData.montant_autorise) <= 0) {
      setNotification({
        show: true,
        type: 'error',
        title: 'Montant requis',
        message: 'Le montant autorisé doit être strictement positif.'
      })
      return
    }

    const invalidLigne = isNatureBudgetaire ? lignes.find(
      (l) => !l.budget_poste_id || !l.description || toNumber(l.montant_unitaire) <= 0
    ) : undefined
    if (invalidLigne) {
      setNotification({
        show: true,
        type: 'error',
        title: 'Lignes incomplètes',
        message: 'Toutes les lignes doivent avoir un poste budgétaire, une description et un montant positif.'
      })
      return
    }

    const depassement = isNatureBudgetaire
      ? trouverGroupeEnDepassement(groupesDepense, {
          toUsd,
          disponiblePourPoste: (posteId) => {
            const budgetLine = posteId ? budgetLinesById.get(Number(posteId)) : null
            return budgetLine ? toNumber(budgetLine.montant_disponible) : null
          },
          // Un groupe sans poste connu ne peut pas être garanti tenir dans un
          // budget : à la validation de la pièce, il compte comme dépassement.
          groupeSansPosteDepasse: true,
        })
      : undefined
    if (depassement && printSettings?.budget_block_overrun) {
      setNotification({
        show: true,
        type: 'error',
        title: 'Dépassement budgétaire',
        message: 'Au moins un poste budgétaire dépasse le disponible.'
      })
      return
    }

    if (!formData.service_id) {
      setNotification({
        show: true,
        type: 'error',
        title: 'Service requis',
        message: 'Le choix d’une commission/service est obligatoire pour cette réquisition.'
      })
      return
    }

    if (formData.service_id && isNatureBudgetaire) {
      const overrunGroup = trouverGroupeEnDepassement(groupesDepense, {
        toUsd,
        disponiblePourPoste: (posteId) => {
          const serviceLine = posteId ? serviceBudgetLinesById.get(Number(posteId)) : null
          return serviceLine ? toNumber(serviceLine.montant_disponible) : null
        },
        // Ici on contrôle l'allocation du SERVICE : un groupe dont le poste n'y
        // figure pas est hors sujet, pas en dépassement.
        groupeSansPosteDepasse: false,
      })
      if (overrunGroup) {
        const budgetLine = overrunGroup.budget_poste_id
          ? budgetLinesById.get(Number(overrunGroup.budget_poste_id))
          : null
        const confirmed = await confirm({
          title: 'Dépassement budgétaire',
          description: `Attention, cette dépense dépasse l’allocation budgétaire prévue pour ce service${budgetLine?.code ? ` (${budgetLine.code})` : ''}.\n\nSouhaitez-vous continuer ?`,
          confirmText: 'Continuer',
          cancelText: 'Annuler',
          variant: 'danger',
        })
        if (!confirmed) {
          setNotification({
            show: true,
            type: 'warning',
            title: 'Dépassement (service)',
            message: 'Création annulée. Ajustez le montant ou le service.'
          })
          return
        }
      }
    }

    if (annexeError) {
      setNotification({
        show: true,
        type: 'error',
        title: 'Annexe invalide',
        message: annexeError
      })
      return
    }

    // Garde-fou : des lignes en CDF sans taux de change seraient additionnées
    // comme si elles étaient en USD → montant total faux. On bloque.
    const hasCdfLine = isNatureBudgetaire && lignes.some((l) => ((l as any).devise || 'USD') === 'CDF')
    if (hasCdfLine && (!exchangeRate || exchangeRate <= 0)) {
      setNotification({
        show: true,
        type: 'error',
        title: 'Taux de change manquant',
        message: 'Des lignes sont en CDF mais aucun taux de change n’est défini. Renseignez le taux (réglages) avant de créer la réquisition, sinon le montant total serait erroné.'
      })
      return
    }

    // Un volet bancaire sans compte serait refusé par l'API : on le dit ici,
    // avec le numéro de ligne, plutôt que de laisser remonter un 400 opaque.
    const voletSansCompte = isNatureBudgetaire
      ? volets.find((volet) => volet.mode === 'virement' && !volet.compteId)
      : undefined
    if (voletSansCompte) {
      setNotification({
        show: true,
        type: 'error',
        title: 'Compte bancaire manquant',
        message: `Un règlement par banque doit désigner un compte (ligne${voletSansCompte.numerosLignes.length > 1 ? 's' : ''} ${voletSansCompte.numerosLignes.join(', ')}).`
      })
      return
    }

    // Une avance à valoir sans instance bénéficiaire est une créance que
    // personne ne doit : le champ est un identifiant tenu à part, l'attribut
    // `required` du HTML ne le couvre pas.
    if (aValoirEnvoye && !formData.instance_beneficiaire.trim()) {
      setNotification({
        show: true,
        type: 'error',
        title: 'Instance bénéficiaire manquante',
        message: partielAValoir
          ? "Une ligne est à valoir : désignez l'instance qui remboursera."
          : "Une réquisition à valoir doit désigner l'instance qui remboursera."
      })
      return
    }

    if (partielAValoir) {
      const erreurs = lignes.map((l) => erreurPart(l, l.montant_total))
      const rang = erreurs.findIndex(Boolean)
      if (rang >= 0) {
        setNotification({
          show: true,
          type: 'error',
          title: 'Part à valoir à corriger',
          message: `Ligne ${rang + 1} : ${erreurs[rang]}`
        })
        return
      }
    }

    if (versementGroupe) {
      const partInvalide = fondsTiersSelection.find((op) => {
        const part = toNumber(fondsTiersChoisis[String(op.id)])
        return !(part > 0) || part > fondsTiersDisponible(op)
      })
      if (partInvalide) {
        setNotification({
          show: true,
          type: 'error',
          title: 'Montant à reverser invalide',
          message: `La part de « ${partInvalide.tiers_display_name} » doit être positive et ne pas dépasser ce qui reste disponible (${fondsTiersDisponible(partInvalide).toFixed(2)} ${partInvalide.devise}).`
        })
        return
      }
    }

    if (formData.nature_requisition === 'FONDS_DE_TIERS' && !formData.tiers_organisation_id && !formData.tiers_nom_libre.trim()) {
      setNotification({
        show: true,
        type: 'error',
        title: 'Tiers requis',
        message: 'Une réquisition Fonds de tiers doit identifier le tiers concerné.'
      })
      return
    }

    setSubmitting(true)
    try {
      // Lignes envoyées avec la réquisition : le backend écrit les deux dans la
      // même transaction. Un refus sur une ligne (rubrique non autorisée,
      // dépassement…) n'enregistre plus une réquisition vide en arrière-plan.
      // Une ligne sans dérogation part sans règlement : c'est le backend qui la
      // fait hériter de la pièce, une seule règle d'héritage pour tout le monde.
      const lignesPayload = isNatureBudgetaire ? lignes.map(({ a_valoir_unite, a_valoir_valeur, ...l }) => {
        const devise = (l as any).devise || 'USD'
        return {
          ...l,
          ...(partielAValoir ? partPayload({ a_valoir_unite, a_valoir_valeur }, (m) => toUsd(m, devise)) : {}),
          montant_unitaire: toUsd(l.montant_unitaire, devise),
          montant_total: toUsd(l.montant_total, devise),
          mode_paiement: l.mode_paiement ?? null,
          compte_bancaire_id: l.mode_paiement === 'virement' ? l.compte_bancaire_id ?? null : null,
        }
      }) : null

      const reqRes: any = await apiRequest('POST', '/requisitions', {
        objet: formData.objet,
        date_requisition: formData.date_requisition || null,
        mode_paiement: formData.mode_paiement,
        compte_bancaire_id: formData.mode_paiement === 'virement' && formData.compte_bancaire_id
          ? Number(formData.compte_bancaire_id)
          : null,
        type_requisition: 'classique',
        nature_requisition: formData.nature_requisition,
        montant_total: isNatureBudgetaire
          ? calculateTotalUsd()
          : versementGroupe ? totalFondsTiers : toNumber(formData.montant_autorise),
        // Un versement groupé part dans la devise de ses fonds : ils ont été
        // encaissés ainsi et se reversent ainsi.
        devise: versementGroupe && deviseFondsTiers ? deviseFondsTiers : 'USD',
        status: 'BROUILLON',
        service_id: Number(formData.service_id),
        created_by: user?.id,
        beneficiaire: formData.beneficiaire.trim() || null,
        ...(formData.beneficiaire.trim() ? payloadBeneficiaire(beneficiaireSaisie) : {}),
        tiers_organisation_id: formData.nature_requisition === 'FONDS_DE_TIERS' ? formData.tiers_organisation_id : null,
        tiers_nom_libre: formData.nature_requisition === 'FONDS_DE_TIERS' && !formData.tiers_organisation_id
          ? formData.tiers_nom_libre
          : null,
        fonds_tiers_lignes: versementGroupe
          ? fondsTiersSelection.map((op) => ({
              fonds_tiers_operation_id: op.id,
              montant: toNumber(fondsTiersChoisis[String(op.id)]),
            }))
          : null,
        a_valoir: aValoirEnvoye,
        decaissement_progressif: formData.decaissement_progressif,
        project_activity_id: projetActiviteId ? Number(projetActiviteId) : null,
        instance_beneficiaire: aValoirEnvoye ? formData.instance_beneficiaire : null,
        notes_a_valoir: aValoirEnvoye ? formData.notes_a_valoir : null,
        lignes: lignesPayload
      })

      const reqData = reqRes as any
      const numeroData = reqData.numero_requisition
      const lignesData = (lignesPayload || []).map(l => ({ ...l, requisition_id: reqData.id }))

      let pdfUploaded = false
      let annexeUploaded = false
      try {
        const pdfBlob = await generateSingleRequisitionPDF(
          reqData,
          lignesData,
          'blob',
          `${user?.prenom} ${user?.nom}`
        )
        if (pdfBlob) {
          const pdfForm = new FormData()
          pdfForm.append(
            'file',
            pdfBlob,
            `requisition_${reqData.numero_requisition || reqData.id}.pdf`
          )
          await apiRequest('POST', `/requisitions/${reqData.id}/pdf`, {
            params: { notify: !annexeFile },
            body: pdfForm
          })
          pdfUploaded = true
        }
      } catch (pdfError) {
        console.error('Error uploading requisition PDF:', pdfError)
        setNotification({
          show: true,
          type: 'warning',
          title: 'PDF requisition manquant',
          message: 'Le PDF n’a pas pu être uploadé. Le mail ne sera pas envoyé.'
        })
      }

      if (annexeFile && pdfUploaded) {
        const form = new FormData()
        form.append('file', annexeFile)
        await apiRequest('POST', `/requisitions/${reqData.id}/annexe`, { params: { notify: true }, body: form })
        annexeUploaded = true
      } else if (annexeFile && !pdfUploaded) {
        setNotification({
          show: true,
          type: 'warning',
          title: 'Annexe non envoyée',
          message: 'Veuillez réessayer après l’upload du PDF.'
        })
      }

      if (pdfUploaded && (!annexeFile || annexeUploaded)) {
        setNotification({
          show: true,
          type: 'success',
          title: 'Réquisition créée avec succès',
          message: `Votre réquisition a été créée et enregistrée comme brouillon.\n\nNuméro de réquisition : ${numeroData}\n\nLe PDF officiel a bien été sauvegardé.\n\nCliquez sur “Soumettre à l’examen” pour l’envoyer à l’étape d’examen.`
        })
      } else {
        setNotification({
          show: true,
          type: 'warning',
          title: 'Réquisition créée partiellement',
          message: `La réquisition ${numeroData} a été créée, mais le PDF officiel ou l’annexe n’a pas été sauvegardé correctement. Ne lancez pas la validation examen avant correction.`
        })
      }
      resetForm()
      loadData()
      // En page dédiée, on revient à la liste : la notification de succès reste
      // montée (même instance de composant) et s'affiche au-dessus du tableau.
      if (isCreatePage) navigate('/requisitions')
    } catch (error: any) {
      console.error('Error creating requisition:', error)
      setNotification({
        show: true,
        type: 'error',
        title: 'Erreur de création',
        message: error?.message || 'Une erreur est survenue lors de la création de la réquisition. Veuillez vérifier les informations et réessayer.'
      })
    } finally {
      setSubmitting(false)
    }
  }

  const resetForm = () => {
      setProjetActiviteId('')
      setFormData({
        objet: '',
        date_requisition: new Date().toISOString().slice(0, 10),
        mode_paiement: 'cash',
        compte_bancaire_id: '',
        type_requisition: 'classique',
        nature_requisition: 'BUDGETAIRE',
        montant_autorise: '',
        service_id: defaultServiceId,
        beneficiaire: '',
        tiers_organisation_id: null,
        tiers_nom_libre: '',
        a_valoir: false,
      decaissement_progressif: false,
      instance_beneficiaire: '',
      notes_a_valoir: ''
    })
    setInstanceBeneficiaireSelection(null)
    setBeneficiaireSaisie(BENEFICIAIRE_VIDE)
    setFondsTiersChoisis({})
    const groupId = makeDraftId('poste')
    setGroupesDepense([{
      id: groupId,
      budget_poste_id: null,
      rubrique: '',
      budgetSearch: '',
      showBudgetDropdown: false,
      lignes: [nouvelleLigneDepense(makeDraftId('ligne'))],
    }])
    setActiveGroupId(groupId)
    setReglementParLigne(false)
    choixProgressifRef.current = false
    setAnnexeFile(null)
    setAnnexeError('')
  }

  // Abandon de la saisie : on remet le formulaire à zéro et on revient à la liste.
  const closeCreationForm = () => {
    resetForm()
    navigate('/requisitions')
  }


  const viewDetails = async (req: Requisition) => {
    setSelectedRequisition(req)
    try {
      const lignesRes: any = await apiRequest('GET', '/lignes-requisition', { params: { requisition_id: req.id } })
      const data = Array.isArray(lignesRes) ? lignesRes : (lignesRes as any)?.items ?? (lignesRes as any)?.data ?? []
      setSelectedLignes(data || [])
      // Les lignes (avec budget_poste_id) doivent vivre sur la réquisition pour que
      // le Plan de décaissement détecte le multi-postes et propose la répartition.
      setSelectedRequisition((prev) => (prev ? { ...prev, lignes: data || [] } : { ...req, lignes: data || [] }))

      const users: any = {}
      if ((req as any).demandeur) users.demandeur = (req as any).demandeur
      if ((req as any).validateur) users.validateur = (req as any).validateur
      if ((req as any).approbateur) users.approbateur = (req as any).approbateur

      setSelectedRequisitionUsers(users)
      setShowDetailModal(true)
    } catch (error: any) {
      console.error('Error loading requisition details:', error)
      setNotification({
        show: true,
        type: 'error',
        title: 'Erreur de chargement',
        message: error?.message || 'Impossible de charger les détails de la réquisition. Veuillez réessayer.'
      })
    }
  }

  const [rapportDecaissementEnCours, setRapportDecaissementEnCours] = useState(false)
  // Projet facultatif de la réquisition en cours de saisie ('' = aucun).
  const [projetActiviteId, setProjetActiviteId] = useState('')

  // Copie d'une réquisition existante (?copie=<id>) : le formulaire de création
  // repart de ses données pour éviter de ressaisir des dizaines de lignes. Ne
  // sont repris que les éléments de saisie ; la date, la pièce jointe, le
  // workflow et les fonds de tiers retenus (dont le solde a pu bouger) restent
  // à établir pour la nouvelle pièce.
  const [copieSource, setCopieSource] = useState<{ id: string; numero: string } | null>(null)
  const [copieEnCours, setCopieEnCours] = useState(false)
  const copieId = isCreatePage ? searchParams.get('copie') : null

  useEffect(() => {
    if (!copieId) return
    let annule = false
    const reprendre = async () => {
      setCopieEnCours(true)
      try {
        const [reqRes, lignesRes]: any[] = await Promise.all([
          apiRequest('GET', '/requisitions', { params: { id: copieId, limit: 1 } }),
          apiRequest('GET', '/lignes-requisition', { params: { requisition_id: copieId } }),
        ])
        if (annule) return
        const source = (Array.isArray(reqRes) ? reqRes : reqRes?.items ?? reqRes?.data ?? [])[0]
        if (!source) throw new Error('Réquisition introuvable.')
        const lignesSource: any[] = Array.isArray(lignesRes) ? lignesRes : lignesRes?.items ?? lignesRes?.data ?? []

        const nature = String(source.nature_requisition || 'BUDGETAIRE').toUpperCase() as
          'BUDGETAIRE' | 'HORS_BUDGET' | 'FONDS_DE_TIERS'
        const modeSource: ModePaiement = (
          source.mode_paiement && source.mode_paiement !== MODE_PAIEMENT_MIXTE ? source.mode_paiement : 'cash'
        ) as ModePaiement
        const compteSource = source.compte_bancaire_id ?? null
        // Un service hors de ceux de l'utilisateur serait refusé à l'envoi : on
        // garde alors celui que le formulaire a déjà retenu.
        const serviceSource = source.service_id != null
          && (!isServiceUser || serviceIds.includes(Number(source.service_id)))
          ? String(source.service_id)
          : ''

        // Les lignes stockées portent déjà le règlement hérité : on ne garde en
        // dérogation que ce qui diffère réellement de la pièce.
        let derogation = false
        const lignesCopiees: LigneFormulaire[] = lignesSource.map((l) => {
          const mode = l.mode_paiement ?? null
          const compte = l.compte_bancaire_id ?? null
          const herite = !mode || (mode === modeSource && (mode !== 'virement' || compte === compteSource))
          if (!herite) derogation = true
          return {
            budget_poste_id: l.budget_poste_id ?? null,
            rubrique: l.rubrique || '',
            description: l.description || '',
            quantite: Number(l.quantite) || 1,
            montant_unitaire: toNumber(l.montant_unitaire),
            montant_total: toNumber(l.montant_total),
            // Les montants des lignes sont enregistrés en USD.
            devise: 'USD',
            mode_paiement: herite ? null : mode,
            compte_bancaire_id: herite ? null : compte,
            ...(source.a_valoir && aUnePart(lignesSource) ? saisieDepuisLigne(l) : {}),
          }
        })

        resetForm()
        setFormData((prev) => {
          if (serviceSource && serviceSource !== prev.service_id) {
            conserverPostesServiceRef.current = serviceSource
          }
          return {
          ...prev,
          objet: source.objet || '',
          mode_paiement: modeSource,
          compte_bancaire_id: modeSource === 'virement' && compteSource != null ? String(compteSource) : '',
          type_requisition: 'classique',
          nature_requisition: nature,
          montant_autorise: nature !== 'BUDGETAIRE' && !(source.fonds_tiers_lignes?.length)
            ? String(toNumber(source.montant_total) || '')
            : '',
          service_id: serviceSource || prev.service_id,
          beneficiaire: source.beneficiaire || '',
          tiers_organisation_id: source.tiers_organisation_id ?? null,
          tiers_nom_libre: source.tiers_nom_libre || '',
          // Des lignes à valoir, pas toute la pièce : les cases des lignes le disent.
          a_valoir: Boolean(source.a_valoir) && !aUnePart(lignesSource),
          decaissement_progressif: Boolean(source.decaissement_progressif),
          instance_beneficiaire: source.instance_beneficiaire || '',
          notes_a_valoir: source.notes_a_valoir || '',
          }
        })
        choixProgressifRef.current = Boolean(source.decaissement_progressif)
        setBeneficiaireSaisie(saisieDepuis(source))
        setProjetActiviteId(source.project_activity_id != null ? String(source.project_activity_id) : '')
        if (lignesCopiees.length > 0) {
          const groupes = groupLignesByBudgetPoste(lignesCopiees, makeDraftId)
          setGroupesDepense(groupes)
          setActiveGroupId(groupes[0]?.id ?? null)
        }
        setReglementParLigne(derogation)
        setCopieSource({ id: String(source.id), numero: source.numero_requisition || '' })
      } catch (error: any) {
        if (annule) return
        setNotification({
          show: true,
          type: 'error',
          title: 'Copie impossible',
          message: error?.message || 'Impossible de reprendre les données de cette réquisition.'
        })
      } finally {
        if (!annule) setCopieEnCours(false)
      }
    }
    reprendre()
    return () => { annule = true }
    // Seul l'identifiant à copier déclenche la reprise : les autres valeurs lues
    // sont celles du moment, une relecture ultérieure écraserait la saisie.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [copieId])

  useEffect(() => {
    if (!copieId) setCopieSource(null)
  }, [copieId])

  // Quitter la copie pour une saisie vierge, sans quitter la page.
  const abandonnerCopie = () => {
    resetForm()
    setCopieSource(null)
    const nextParams = new URLSearchParams(searchParams)
    nextParams.delete('copie')
    setSearchParams(nextParams, { replace: true })
  }

  const dupliquerRequisition = (req: Requisition) => {
    setShowDetailModal(false)
    navigate(`/requisitions/nouvelle?copie=${encodeURIComponent(String(req.id))}`)
  }

  const imprimerRapportDecaissement = async (requisition: Requisition) => {
    setRapportDecaissementEnCours(true)
    try {
      await genererRapportDecaissement({
        requisition,
        lignes: selectedLignes,
        ...selectedRequisitionUsers,
        emisPar: [user?.prenom, user?.nom].filter(Boolean).join(' ') || null,
      })
    } catch (error: any) {
      setNotification({
        show: true,
        type: 'error',
        title: 'Rapport indisponible',
        message: error?.message || 'Impossible de générer le rapport de décaissement.',
      })
    } finally {
      setRapportDecaissementEnCours(false)
    }
  }

  const printRequisition = async (requisition: Requisition) => {
    try {
      const lignesRes: any = await apiRequest('GET', '/lignes-requisition', { params: { requisition_id: requisition.id } })
      const lignesData = Array.isArray(lignesRes) ? lignesRes : (lignesRes as any)?.items ?? (lignesRes as any)?.data ?? []

      if (!lignesData?.length && String((requisition as any).nature_requisition || 'BUDGETAIRE').toUpperCase() === 'BUDGETAIRE') {
        setNotification({
          show: true,
          type: 'error',
          title: 'Erreur',
          message: 'Aucune ligne de dépense trouvée pour cette réquisition'
        })
        return
      }

      await generateSingleRequisitionPDF(
        requisition,
        lignesData,
        'print',
        `${user?.prenom} ${user?.nom}`
      )
    } catch (error: any) {
      console.error('Error printing PDF:', error)
      setNotification({
        show: true,
        type: 'error',
        title: 'Erreur d\'impression',
        message: error?.message || 'Impossible d\'imprimer. Veuillez réessayer.'
      })
    }
  }

  const downloadRequisition = async (requisition: Requisition) => {
    try {
      const lignesRes: any = await apiRequest('GET', '/lignes-requisition', { params: { requisition_id: requisition.id } })
      const lignesData = Array.isArray(lignesRes) ? lignesRes : (lignesRes as any)?.items ?? (lignesRes as any)?.data ?? []

      if (!lignesData?.length && String((requisition as any).nature_requisition || 'BUDGETAIRE').toUpperCase() === 'BUDGETAIRE') {
        setNotification({
          show: true,
          type: 'error',
          title: 'Erreur',
          message: 'Aucune ligne de dépense trouvée pour cette réquisition'
        })
        return
      }

      await generateSingleRequisitionPDF(
        requisition,
        lignesData,
        'download',
        `${user?.prenom} ${user?.nom}`
      )
    } catch (error: any) {
      console.error('Error downloading PDF:', error)
      setNotification({
        show: true,
        type: 'error',
        title: 'Erreur de téléchargement',
        message: error?.message || 'Impossible de télécharger le PDF. Veuillez réessayer.'
      })
    }
  }

  const handleSort = (field: 'created_at' | 'montant_total') => {
    if (sortField === field) {
      setSortDirection(sortDirection === 'asc' ? 'desc' : 'asc')
    } else {
      setSortField(field)
      setSortDirection('desc')
    }
  }

  const canSelectRequisition = (req: Requisition) => {
    const status = String((req as any).status ?? req.statut ?? '').toUpperCase()
    const examen = String((req as any).examen_status ?? '').toUpperCase()
    const isFinal = ['APPROUVEE', 'PAYEE', 'REJETEE'].includes(status)
    if (isFinal || examen === 'EXAMINE') return false
    if (req.dossier_id) return examen === 'NON_EXAMINE'
    return true
  }

  const toggleSelectRequisition = (id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((rid) => rid !== id) : [...prev, id]))
  }

  const clearSelection = () => {
    setSelectedIds([])
    setSelectedDraftDossierId('')
  }

  const toggleSelectPage = () => {
    const selectableIds = paginatedRequisitions.filter(canSelectRequisition).map((r) => String(r.id))
    const allSelected = selectableIds.length > 0 && selectableIds.every((rid) => selectedIds.includes(rid))
    setSelectedIds((prev) => {
      if (allSelected) {
        return prev.filter((rid) => !selectableIds.includes(rid))
      }
      const next = new Set([...prev, ...selectableIds])
      return Array.from(next)
    })
  }

  const handleCreateDossier = async () => {
    if (selectedIds.length === 0) return
    try {
      const res: any = await apiRequest('POST', '/dossiers', { requisition_ids: selectedIds })
      const dossierReference = res?.reference
      clearSelection()
      setNotification({
        show: true,
        type: 'success',
        title: 'Dossier créé',
        message: dossierReference
          ? `Dossier ${dossierReference} créé en brouillon. Vous pouvez le soumettre à l’examen quand vous le souhaitez.`
          : 'Dossier créé en brouillon. Vous pouvez le soumettre à l’examen quand vous le souhaitez.'
      })
      loadData()
    } catch (error) {
      console.error('Error creating dossier:', error)
      await confirm({
        title: 'Erreur',
        description: 'Impossible de créer le dossier groupé. Veuillez réessayer.',
        confirmText: 'OK',
        hideCancel: true,
        variant: 'danger',
      })
    }
  }

  const handleAddToDraftDossier = async () => {
    if (selectedIds.length === 0 || !selectedDraftDossierId) return
    try {
      await apiRequest('POST', `/dossiers/${selectedDraftDossierId}/add-requisitions`, {
        requisition_ids: selectedIds,
      })
      clearSelection()
      setNotification({
        show: true,
        type: 'success',
        title: 'Dossier mis à jour',
        message: 'Les réquisitions sélectionnées ont été ajoutées au dossier brouillon.'
      })
      loadData()
    } catch (error) {
      console.error('Error adding requisitions to dossier:', error)
      await confirm({
        title: 'Erreur',
        description: 'Impossible d’ajouter les réquisitions au dossier.',
        confirmText: 'OK',
        hideCancel: true,
        variant: 'danger',
      })
    }
  }

  const openEditDossier = (dossier: { id: string; description?: string | null }) => {
    setEditDossierId(dossier.id)
    setEditDossierDescription(dossier.description || '')
  }

  const closeEditDossier = () => {
    setEditDossierId(null)
    setEditDossierDescription('')
  }

  const handleUpdateDossierDescription = async () => {
    if (!editDossierId) return
    try {
      await apiRequest('PATCH', `/dossiers/${editDossierId}`, {
        description: editDossierDescription.trim() || null,
      })
      closeEditDossier()
      loadData()
    } catch (error) {
      console.error('Error updating dossier description:', error)
      await confirm({
        title: 'Erreur',
        description: 'Impossible de modifier la description du dossier.',
        confirmText: 'OK',
        hideCancel: true,
        variant: 'danger',
      })
    }
  }

  const handleDeleteDossier = async (dossierId: string) => {
    const confirmed = await confirm({
      title: 'Supprimer le dossier',
      description: 'Supprimer ce dossier brouillon ? Les réquisitions seront détachées.',
      confirmText: 'Supprimer',
      cancelText: 'Annuler',
      variant: 'danger',
    })
    if (!confirmed) return
    try {
      await apiRequest('DELETE', `/dossiers/${dossierId}`)
      loadData()
    } catch (error) {
      console.error('Error deleting dossier:', error)
      await confirm({
        title: 'Erreur',
        description: 'Impossible de supprimer le dossier.',
        confirmText: 'OK',
        hideCancel: true,
        variant: 'danger',
      })
    }
  }

  const handleSubmitDossier = async (dossierId: string) => {
    try {
      await apiRequest('POST', `/dossiers/${dossierId}/submit-examen`)
      clearSelection()
      setNotification({
        show: true,
        type: 'success',
        title: 'Dossier soumis',
        message: "Le dossier a été soumis à l’examen."
      })
      loadData()
    } catch (error) {
      console.error('Error submitting dossier:', error)
      await confirm({
        title: 'Erreur',
        description: "Impossible de soumettre le dossier à l'examen.",
        confirmText: 'OK',
        hideCancel: true,
        variant: 'danger',
      })
    }
  }

  const handleSubmitRequisitionExamen = async (req: Requisition) => {
    try {
      await apiRequest('POST', `/requisitions/${req.id}/submit-examen`)
      setNotification({
        show: true,
        type: 'success',
        title: 'Réquisition soumise',
        message: "La réquisition a été envoyée à l'examen."
      })
      loadData()
    } catch (error) {
      console.error('Error submitting requisition examen:', error)
      await confirm({
        title: 'Erreur',
        description: (error as any)?.message || "Impossible de soumettre la réquisition à l'examen.",
        confirmText: 'OK',
        hideCancel: true,
        variant: 'danger',
      })
    }
  }

  const handleDeleteRequisition = async (req: Requisition) => {
    const confirmed = await confirm({
      title: 'Supprimer la réquisition',
      description: req.dossier_id
        ? 'Cette réquisition sera supprimée car son dossier est encore en brouillon.'
        : 'Supprimer cette réquisition ?',
      confirmText: 'Supprimer',
      variant: 'danger',
    })
    if (!confirmed) return

    try {
      await apiRequest('POST', `/requisitions/${req.id}/soft-delete`)
      setSelectedIds((prev) => prev.filter((id) => id !== String(req.id)))
      if (selectedRequisition?.id === req.id) {
        setShowDetailModal(false)
        setSelectedRequisition(null)
      }
      await loadData()
      setNotification({
        show: true,
        type: 'success',
        title: 'Réquisition supprimée',
        message: 'La réquisition a été supprimée.'
      })
    } catch (error: any) {
      console.error('Error deleting requisition:', error)
      await confirm({
        title: 'Suppression impossible',
        description: error?.message || 'La réquisition ne peut pas être supprimée.',
        confirmText: 'OK',
        hideCancel: true,
        variant: 'danger',
      })
    }
  }

  const requisitionsList = Array.isArray(requisitions) ? requisitions : []
  const selectedRequisitions = useMemo(
    () => requisitionsList.filter((req) => selectedIds.includes(String(req.id))),
    [requisitionsList, selectedIds]
  )
  const selectedDossierIds = useMemo(() => {
    const ids = new Set<string>()
    selectedRequisitions.forEach((req) => {
      if (req.dossier_id) ids.add(String(req.dossier_id))
    })
    return ids
  }, [selectedRequisitions])
  const selectedDossierId =
    selectedDossierIds.size === 1 && selectedRequisitions.every((req) => req.dossier_id)
      ? Array.from(selectedDossierIds)[0]
      : null
  const canCreateDossier = selectedRequisitions.length > 0 && selectedRequisitions.every((req) => !req.dossier_id)
  const canSubmitDossier = Boolean(selectedDossierId)
  const hasMixedDossierSelection =
    selectedRequisitions.length > 0 && !canCreateDossier && !canSubmitDossier
  const canAddToDraftDossier = canCreateDossier && draftDossiers.length > 0
  const draftDossierTotalPages = Math.max(1, Math.ceil(draftDossiers.length / draftDossierPageSize))
  const pagedDraftDossiers = draftDossiers.slice(
    draftDossierPage * draftDossierPageSize,
    (draftDossierPage + 1) * draftDossierPageSize
  )
  const natureHelpText = formData.nature_requisition === 'FONDS_DE_TIERS'
    ? "Reversement de fonds appartenant à un tiers. Aucun poste budgétaire n'est consommé : identifiez le tiers et le montant autorisé."
    : formData.nature_requisition === 'HORS_BUDGET'
      ? 'Dépense autorisée sans imputation budgétaire immédiate. Elle pourra être régularisée et affectée au budget ultérieurement.'
      : 'Dépense rattachée au budget. Les lignes de dépense ci-dessous portent les postes imputés et fondent le montant total.'

  const budgetLinesById = useMemo(() => {
    return new Map(budgetLines.map(line => [line.id, line]))
  }, [budgetLines])
  // Postes repris qui ne sont plus ouverts au service (budget clos, poste
  // désactivé) : la copie les signale plutôt que de les laisser échouer à l'envoi.
  const postesCopiesIndisponibles = useMemo(() => {
    if (!copieSource || budgetLines.length === 0) return []
    return groupesDepense.filter(
      (groupe) => groupe.budget_poste_id != null && !budgetLinesById.has(Number(groupe.budget_poste_id))
    )
  }, [copieSource, budgetLines, budgetLinesById, groupesDepense])
  const budgetLinesList = Array.isArray(budgetLines) ? budgetLines : []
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
  const serviceBudgetLinesById = useMemo(() => {
    return new Map(serviceBudgetLines.map(line => [line.id, line]))
  }, [serviceBudgetLines])
  const activeServiceId = useMemo(() => {
    if (formData.service_id) return Number(formData.service_id)
    if (hasGlobalServiceAccess) return null
    if (serviceIds.length === 1) return serviceIds[0]
    return null
  }, [formData.service_id, hasGlobalServiceAccess, serviceIds])

  const serviceLabel = useMemo(() => {
    if (!activeServiceId) return ''
    const service = services.find((s) => s.id === activeServiceId)
    return service ? `${service.code} - ${service.libelle}` : `Service #${activeServiceId}`
  }, [services, activeServiceId])


  const activeGroupe = groupesDepense.find((groupe) => groupe.id === activeGroupId) ?? groupesDepense[0] ?? null
  const activeBudgetLine = activeGroupe?.budget_poste_id
    ? budgetLinesById.get(Number(activeGroupe.budget_poste_id))
    : null
  const activeTotalUsd = activeGroupe
    ? activeGroupe.lignes.reduce((sum, ligne) => sum + toUsd(ligne.montant_total, (ligne.devise || 'USD') as 'USD' | 'CDF'), 0)
    : 0
  const activeDisponible = activeBudgetLine ? toNumber(activeBudgetLine.montant_disponible) : 0
  const activeSoldeApres = activeBudgetLine ? activeDisponible - activeTotalUsd : 0
  const activeMontantPrevu = activeBudgetLine ? toNumber(activeBudgetLine.montant_prevu) : 0
  const activeMontantEngage = activeBudgetLine ? toNumber(activeBudgetLine.montant_engage) : 0
  const activeConsumption = activeMontantPrevu > 0
    ? ((activeMontantEngage + activeTotalUsd) / activeMontantPrevu) * 100
    : 0
  // Réétiquetage des groupes une fois les postes chargés : un groupe qui porte
  // déjà un id de poste mais pas encore son libellé le reçoit ici.
  useEffect(() => {
    setGroupesDepense((prev) => {
      let modifie = false
      const suivant = prev.map((groupe) => {
        if (groupe.budgetSearch || !groupe.budget_poste_id) return groupe
        const line = budgetLinesById.get(Number(groupe.budget_poste_id))
        if (!line) return groupe
        modifie = true
        const label = `${line.code} - ${line.libelle}`
        return { ...groupe, rubrique: label, budgetSearch: label }
      })
      // `prev.map` rend toujours un tableau NEUF, même quand aucun groupe ne
      // change : sans ce test, chaque chargement des postes provoquait un
      // re-rendu et le recalcul de `lignes` pour rien.
      return modifie ? suivant : prev
    })
  }, [budgetLinesById])

  useEffect(() => {
    if (!groupesDepense.length) return
    if (!activeGroupId || !groupesDepense.some((groupe) => groupe.id === activeGroupId)) {
      setActiveGroupId(groupesDepense[0].id)
    }
  }, [groupesDepense, activeGroupId])

  // Une action d'ajout se termine là où l'utilisateur doit poursuivre sa
  // saisie. Ce focus évite de devoir rechercher le nouveau poste ou la nouvelle
  // dépense plus bas dans la page, notamment au clavier et sur mobile.
  useEffect(() => {
    const pending = pendingExpenseFocusRef.current
    if (!pending) return
    pendingExpenseFocusRef.current = null
    const elementId = pending.type === 'poste'
      ? `req-poste-${pending.groupId}`
      : `req-ligne-description-${pending.lineId}`
    const frame = window.requestAnimationFrame(() => {
      const element = document.getElementById(elementId) as HTMLInputElement | null
      if (!element) return
      element.focus()
      element.scrollIntoView({
        block: 'center',
        behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
      })
    })
    return () => window.cancelAnimationFrame(frame)
  }, [groupesDepense])

  const filterBudgetTree = (query: string) => {
    const normalized = query.trim().toLowerCase()
    if (!normalized) return budgetTree

    const matches = (node: any) => {
      const code = String(node.code || '').toLowerCase()
      const libelle = String(node.libelle || '').toLowerCase()
      return code.includes(normalized)
        || libelle.includes(normalized)
        || `${code} - ${libelle}`.includes(normalized)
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

  const selectBudgetPoste = (line: any, groupId: string) => {
    if ((line.children?.length || 0) > 0) return
    updateGroupePoste(groupId, line.id, `${line.code} - ${line.libelle}`)
    setActiveGroupId(groupId)
    setGroupeDropdown(groupId, false)
  }

  const BudgetDropdownNode = ({
    node,
    depth,
    groupId,
    expandedIds,
    onToggle,
    onSelect,
    forceExpand,
  }: {
    node: any
    depth: number
    groupId: string
    expandedIds: Set<number>
    onToggle: (id: number, row?: HTMLElement | null) => void
    onSelect: (line: any) => void
    forceExpand: boolean
  }) => {
    const hasChildren = (node.children || []).length > 0
    const isExpanded = forceExpand || expandedIds.has(node.id)
    const disponibleLabel = hasChildren ? '' : formatCurrency(toNumber(node.montant_disponible ?? 0))
    const moveFocus = (event: React.KeyboardEvent<HTMLButtonElement>, offset: number) => {
      const tree = event.currentTarget.closest<HTMLElement>('[role="tree"]')
      if (!tree) return
      const items = Array.from(tree.querySelectorAll<HTMLButtonElement>('[role="treeitem"]'))
        .filter((item) => item.offsetParent !== null)
      const currentIndex = items.indexOf(event.currentTarget)
      const next = items[Math.max(0, Math.min(items.length - 1, currentIndex + offset))]
      next?.focus()
    }
    return (
      <>
        <button
          type="button"
          role="treeitem"
          tabIndex={-1}
          aria-level={depth + 1}
          aria-expanded={hasChildren ? isExpanded : undefined}
          className={`${styles.dropdownItem} ${hasChildren ? styles.parentItem : ''}`}
          style={{ paddingLeft: `${10 + depth * 16}px` }}
          data-tree-node={hasChildren ? node.id : undefined}
          data-budget-option
          onClick={(event) => {
            if (hasChildren) {
              onToggle(node.id, event.currentTarget)
            } else {
              onSelect(node)
            }
          }}
          onKeyDown={(event) => {
            if (event.key === 'ArrowDown') {
              event.preventDefault()
              moveFocus(event, 1)
            } else if (event.key === 'ArrowUp') {
              event.preventDefault()
              moveFocus(event, -1)
            } else if (event.key === 'Home') {
              event.preventDefault()
              moveFocus(event, -Number.MAX_SAFE_INTEGER)
            } else if (event.key === 'End') {
              event.preventDefault()
              moveFocus(event, Number.MAX_SAFE_INTEGER)
            } else if (event.key === 'ArrowRight' && hasChildren && !isExpanded) {
              event.preventDefault()
              onToggle(node.id, event.currentTarget)
            } else if (event.key === 'ArrowLeft' && hasChildren && isExpanded && !forceExpand) {
              event.preventDefault()
              onToggle(node.id, event.currentTarget)
            } else if (event.key === 'Escape') {
              event.preventDefault()
              setGroupeDropdown(groupId, false)
              document.getElementById(`req-poste-${groupId}`)?.focus()
            }
          }}
        >
          {hasChildren && (
            <span className={`${styles.treeToggle} ${isExpanded ? styles.treeToggleOpen : ''}`} />
          )}
          <span className={styles.dropdownText}>
            <strong>{node.code}</strong> - {node.libelle}
          </span>
          {!hasChildren && (
            <span className={styles.dropdownMeta}>{disponibleLabel}</span>
          )}
          {hasChildren && <span className={styles.parentBadge}>Parent</span>}
        </button>
        {hasChildren && isExpanded && (
          <div className={styles.treeBranch} data-tree-branch={node.id} role="group">
            {node.children.map((child: any) => (
              <BudgetDropdownNode
                key={child.id}
                node={child}
                depth={depth + 1}
                groupId={groupId}
                expandedIds={expandedIds}
                onToggle={onToggle}
                onSelect={onSelect}
                forceExpand={forceExpand}
              />
            ))}
          </div>
        )}
      </>
    )
  }
  // Qui rembourse : demandé au bloc Paiement quand toute la réquisition est à
  // valoir, sous les lignes quand seules certaines le sont.
  const champsRemboursement = (
    <div className={styles.compactGrid}>
      <div className={styles.field}>
        <label htmlFor="req-instance-beneficiaire">Instance bénéficiaire (qui doit rembourser) *</label>
        <OrganisationAutocomplete
          inputId="req-instance-beneficiaire"
          value={instanceBeneficiaireSelection}
          onChange={(value, organisation) => {
            setInstanceBeneficiaireSelection(typeof value === 'number' ? value : null)
            setFormData({ ...formData, instance_beneficiaire: organisation?.nom || '' })
          }}
          placeholder="Sélectionnez l'instance"
        />
      </div>

      <div className={`${styles.field} ${styles.span2}`}>
        <label htmlFor="req-notes-a-valoir">Notes / Justification</label>
        <textarea
          id="req-notes-a-valoir"
          value={formData.notes_a_valoir}
          onChange={(e) => setFormData({ ...formData, notes_a_valoir: e.target.value })}
          rows={2}
          placeholder="Ex: Dépense effectuée pour le compte du Conseil National qui remboursera..."
        />
      </div>
    </div>
  )

  const selectedLignesList = Array.isArray(selectedLignes) ? selectedLignes : []
  const detailPartiel = Boolean(selectedRequisition?.a_valoir) && aUnePart(selectedLignesList)
  const detailAValoir = selectedLignesList.reduce((somme, ligne) => somme + partLigne(ligne), 0)
  const getLignePosteLabel = (ligne: LigneRequisition) => {
    const code = String(ligne.budget_poste_code_snapshot || '').trim()
    const libelle = String(ligne.budget_poste_libelle_snapshot || '').trim()
    if (code && libelle) return `${code} - ${libelle}`
    if (code) return code
    if (libelle) return libelle
    return ligne.rubrique
  }
  // Statut à AFFICHER (badges, compteurs, filtre). Un rejet à l'examen ne
  // touche pas le statut de workflow : pièce seule → BROUILLON, dossier →
  // statut de soumission conservé pendant les 48 h de décision. Seul
  // examen_status le porte ; sans le lire, la pièce paraissait « En attente »
  // ou « Brouillon ». Même règle que le portail service. Les actions, elles,
  // continuent de lire le vrai statut (getRequisitionStatus).
  const statutAffiche = (req: any) =>
    String(req?.examen_status || '').toUpperCase() === 'REJETE' ? 'REJETEE' : (req?.status ?? req?.statut)

  const getRequisitionStatus = (req: Requisition) => {
    return normalizeStatusValue((req as any).status ?? (req as any).statut)
  }

  const canSubmitRequisitionExamen = (req: Requisition) => {
    const examenValue = String((req as any).examen_status ?? '').toUpperCase()
    const statusValue = getRequisitionStatus(req)
    const hasEligibleExamenStatus = examenValue === 'NON_EXAMINE' || examenValue === 'REJETE'
    // Seule une réquisition budgétaire est portée par des lignes (même règle
    // que le serveur, `requisition_exige_des_lignes`). Hors budget, fonds de
    // tiers et remboursement d'une recette à identifier autorisent un montant
    // en bloc : leur demander une ligne cachait le bouton pour toujours.
    const exigeDesLignes = String((req as any).nature_requisition || 'BUDGETAIRE').toUpperCase() === 'BUDGETAIRE'
    const hasLines = !exigeDesLignes || (req as any).lignes_count == null || Number((req as any).lignes_count) > 0
    if (req.dossier_id || !hasEligibleExamenStatus) return false
    return (
      Boolean((req as any).service_id) &&
      statusValue === 'SIGNEE_SERVICE' &&
      Boolean((req as any).signed_by_id) &&
      Boolean((req as any).signed_at) &&
      hasLines
    )
  }

  const canDeleteRequisition = (req: Requisition) => {
    return String((req as any).examen_status ?? '').toUpperCase() === 'NON_EXAMINE'
  }

  const normalizeStatusValue = (value: any) => {
    const raw = String(value ?? '').trim()
    if (!raw) return ''
    const upper = raw.toUpperCase()
    if (upper === 'BROUILLON') return 'BROUILLON'
    if (upper === 'SIGNEE_SERVICE') return 'SIGNEE_SERVICE'
    if (upper === 'EN_ATTENTE') return 'EN_ATTENTE'
    if (upper === 'AUTORISEE' || upper === 'VALIDEE' || upper === 'VALIDEE_TRESORERIE' || upper === 'VALIDE_TECHNIQUE') return 'AUTORISEE'
    if (upper === 'APPROUVEE') return 'APPROUVEE'
    if (upper === 'EN_DECAISSEMENT') return 'EN_DECAISSEMENT'
    if (upper === 'PAYEE' || upper === 'DECAISSE') return 'PAYEE'
    if (upper === 'REJETEE' || upper === 'REJETTE') return 'REJETEE'
    return upper
  }

  const statusKpis = [
    { status: '', label: 'Toutes', hint: 'Tous statuts' },
    ...['BROUILLON', 'SIGNEE_SERVICE', 'EN_ATTENTE', 'AUTORISEE', 'APPROUVEE', 'EN_DECAISSEMENT', 'PAYEE', 'REJETEE'].map((status) => {
      const meta = getStatusMeta(status)
      return { status, label: meta.label, hint: meta.description || '' }
    }),
  ]

  const baseFilteredRequisitions = requisitionsList.filter(req => {
    if ((req as any).dossier_id) return false
    const reqTypeReq = (req as any).type_requisition || 'classique'
    if (reqTypeReq !== activeTab) return false

    const searchLower = searchQuery.toLowerCase()
    const demandeurFull = `${req.demandeur?.prenom || ''} ${req.demandeur?.nom || ''}`.trim().toLowerCase()
    const matchesSearch = searchLower === '' ||
      req.numero_requisition.toLowerCase().includes(searchLower) ||
      req.objet.toLowerCase().includes(searchLower) ||
      demandeurFull.includes(searchLower)

    const matchesMode = !filterModePaiement || req.mode_paiement === filterModePaiement
    const matchesObjet = !filterObjet || req.objet.toLowerCase().includes(filterObjet.toLowerCase())
    const matchesService = !filterServiceId || String(req.service_id ?? '') === filterServiceId

    if (!dateDebut && !dateFin) return matchesSearch && matchesMode && matchesObjet && matchesService

    const reqDate = new Date(req.created_at)
    const debut = dateDebut ? new Date(dateDebut) : null
    const fin = dateFin ? new Date(dateFin) : null
    if (debut) debut.setHours(0, 0, 0, 0)
    if (fin) fin.setHours(23, 59, 59, 999)

    const matchesDate = (!debut || reqDate >= debut) && (!fin || reqDate <= fin)

    return matchesSearch && matchesMode && matchesObjet && matchesService && matchesDate
  })

  const statusCounts = (() => {
    const counts: Record<string, number> = {}
    baseFilteredRequisitions.forEach((req) => {
      const normalized = normalizeStatusValue(statutAffiche(req))
      if (!normalized) return
      counts[normalized] = (counts[normalized] || 0) + 1
    })
    return counts
  })()

  const filteredRequisitions = baseFilteredRequisitions
    .filter(req => {
      if (!filterStatut) return true
      return normalizeStatusValue(statutAffiche(req)) === filterStatut
    })
    .sort((a, b) => {
      if (!sortField) return 0

      let aVal: any = a[sortField]
      let bVal: any = b[sortField]

      if (sortField === 'created_at') {
        aVal = new Date(aVal).getTime()
        bVal = new Date(bVal).getTime()
      } else if (sortField === 'montant_total') {
        aVal = toNumber(aVal)
        bVal = toNumber(bVal)
      }

      if (sortDirection === 'asc') {
        return aVal > bVal ? 1 : -1
      } else {
        return aVal < bVal ? 1 : -1
      }
    })

  const hasActiveFilters = searchQuery !== '' || filterStatut !== STATUT_PAR_DEFAUT || filterModePaiement !== '' || filterObjet !== '' || filterBudgetPosteId !== '' || filterServiceId !== ''
  // Filtres posés dans le panneau repliable (la recherche reste visible).
  const nbFiltresPanneau =
    [filterStatut !== STATUT_PAR_DEFAUT, filterModePaiement, filterObjet, filterBudgetPosteId, filterServiceId].filter(Boolean).length +
    (dateDebut !== defaultDateDebut || dateFin !== today ? 1 : 0)

  useEffect(() => {
    setPage(1)
  }, [activeTab, searchQuery, filterStatut, filterModePaiement, filterObjet, filterBudgetPosteId, filterServiceId, dateDebut, dateFin, sortField, sortDirection, pageSize])

  useEffect(() => {
    setDraftDossierPage(0)
  }, [draftDossiers.length])

  const totalPages = Math.max(1, Math.ceil(filteredRequisitions.length / pageSize))
  const safePage = Math.min(page, totalPages)

  useEffect(() => {
    if (page > totalPages) {
      setPage(totalPages)
    }
  }, [page, totalPages])

  const startIndex = filteredRequisitions.length === 0 ? 0 : (safePage - 1) * pageSize + 1
  const endIndex = Math.min(safePage * pageSize, filteredRequisitions.length)
  const paginatedRequisitions = filteredRequisitions.slice((safePage - 1) * pageSize, safePage * pageSize)
  const selectablePageIds = useMemo(
    () => paginatedRequisitions.filter(canSelectRequisition).map((req) => String(req.id)),
    [paginatedRequisitions]
  )
  const allPageSelected =
    selectablePageIds.length > 0 && selectablePageIds.every((rid) => selectedIds.includes(rid))

  const clearFilters = () => {
    setSearchQuery('')
    setFilterStatut(STATUT_PAR_DEFAUT)
    setFilterModePaiement('')
    setFilterObjet('')
    setFilterBudgetPosteId('')
    setFilterServiceId('')
    setSortField('')
    setSortDirection('desc')
  }

  const resetPeriod = () => {
    setDateDebut(defaultDateDebut)
    setDateFin(today)
  }

  const applyQuickPeriod = (days: number | 'all') => {
    if (days === 'all') {
      setDateDebut('')
      setDateFin('')
      return
    }
    setDateDebut(days === 0 ? today : format(subDays(new Date(), days), 'yyyy-MM-dd'))
    setDateFin(today)
  }

  const formatCurrency = (amount: Money) => {
    return new Intl.NumberFormat('fr-FR', {
      style: 'currency',
      currency: 'USD',
    }).format(toNumber(amount))
  }

  const formatCdf = (amount: number) => {
    return new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'CDF' }).format(amount)
  }

  const getStatutBadge = (statut: StatutRequisition | string) => {
    const meta = getStatusMeta(String(statut || '').toUpperCase())
    return (
      <span className={styles.badge} style={{ background: meta.bg, color: meta.color }}>
        {meta.label}
      </span>
    )
  }

  const getVisaBadge = (req: any) => {
    const statusValue = String(req?.status ?? req?.statut ?? '').toLowerCase()
    if (!statusValue) return null
    if (statusValue !== 'autorisee') return null
    return (
      <span className={styles.visaBadge} title="Validation 2/2 requise avant décaissement.">
        Validation 2/2 requise
      </span>
    )
  }

  const getPaymentStatusBadge = (req: Requisition) => {
    const statutValue = String((req as any).status ?? req.statut ?? '').toLowerCase()
    if (statutValue !== 'approuvee' && statutValue !== 'payee') {
      return null
    }

    const total = toNumber(req.montant_total)
    const paid = toNumber((req as any).montant_deja_paye ?? 0)
    const remaining = total - paid

    if (remaining <= 0) {
      return (
        <span className={`${styles.badge} ${styles.badgePaye}`}>
          <CheckCircle2 size={12} aria-hidden="true" />Payé
        </span>
      )
    }

    if (paid > 0) {
      return (
        <span className={`${styles.badge} ${styles.badgeAttente}`}>
          <ReceiptText size={12} aria-hidden="true" />Partiellement payée ({formatCurrency(remaining)})
        </span>
      )
    }

    return (
      <span className={`${styles.badge} ${styles.badgeAttente} ${styles.paymentPulse}`}>
        <Clock size={12} aria-hidden="true" />À payer ({formatCurrency(remaining)})
      </span>
    )
  }

  const canCreate = hasPermission('requisitions')
  // Même accès que la route de création, qui s'ouvre aussi aux services.
  const canDupliquer = canCreate || hasPermission('services')

  const totalRequisitions = filteredRequisitions.reduce((sum, r) => sum + toNumber(r.montant_total), 0)

  const exportToExcel = async () => {
    if (exportExcelEnCours) return
    setExportExcelEnCours(true)
    try {
      const periodeSuffix = dateDebut || dateFin
        ? `_${dateDebut || 'debut'}_${dateFin || 'fin'}`
        : `_${format(new Date(), 'yyyy-MM-dd')}`
      // Export aligné sur le modèle budget : généré côté backend (openpyxl),
      // avec en-tête stylé, ligne TOTAL et feuille Synthèse.
      await downloadExcel(
        '/exports/requisitions',
        {
          date_debut: dateDebut || undefined,
          date_fin: dateFin || undefined,
          statut: filterStatut || undefined,
          service_id: filterServiceId ? Number(filterServiceId) : undefined,
          budget_poste_id: filterBudgetPosteId ? Number(filterBudgetPosteId) : undefined,
          search: searchQuery || undefined,
          objet: filterObjet || undefined,
          type_requisition: activeTab,
          mode_paiement: filterModePaiement || undefined,
          avec_annulations: exportAvecAnnulations,
        },
        `requisitions${periodeSuffix}.xlsx`,
        {
          // Le serveur a répondu 202 : le classeur se construit dans le worker.
          // Sans ce message, l'attente est indiscernable d'une interface figée.
          onMiseEnFile: () =>
            setNotification({
              show: true,
              type: 'info',
              title: 'Export en préparation',
              message:
                "Cet export est généré en arrière-plan. Laissez cette page ouverte : le téléchargement démarrera automatiquement dès que le fichier sera prêt.",
            }),
        }
      )
    } catch (error: any) {
      console.error('Error exporting Excel:', error)
      setNotification({
        show: true,
        type: 'error',
        title: 'Erreur export Excel',
        // Message du serveur d'abord : c'est lui qui sait si l'export a été
        // refusé pour cause de volume, et ce qu'il faut restreindre.
        message: error?.message || 'Impossible d’exporter le fichier Excel. Veuillez réessayer.'
      })
    } finally {
      setExportExcelEnCours(false)
    }
  }

  const exportToPDF = async () => {
    const dataForPDF = await Promise.all(
      filteredRequisitions.map(async (req) => {
        const lignesRes: any = await apiRequest('GET', '/lignes-requisition', { params: { requisition_id: req.id } })
        const lignesData = Array.isArray(lignesRes) ? lignesRes : (lignesRes as any)?.items ?? (lignesRes as any)?.data ?? []

        const posteBudgetaire = lignesData
          ? [...new Set(lignesData.map((l: any) => l.rubrique))].join(', ')
          : ''

        return {
          ...req,
          poste_budgetaire: posteBudgetaire,
          service_libelle: req.service_id
            ? (servicesById.get(String(req.service_id))?.libelle ?? '')
            : '',
        }
      })
    )

    const start = dateDebut || format(new Date(), 'yyyy-MM-dd')
    const end = dateFin || format(new Date(), 'yyyy-MM-dd')

    await generateRequisitionsReportPDF(dataForPDF, {
      dateDebut: start,
      dateFin: end,
      filters: [
        filterStatut ? { label: 'Statut', value: getStatusMeta(filterStatut).label } : null,
        filterModePaiement
          ? {
              label: 'Mode',
              value:
                filterModePaiement === 'cash'
                  ? 'Caisse'
                  : filterModePaiement === 'mobile_money'
                  ? 'Mobile Money'
                  : filterModePaiement === 'card'
                  ? 'Carte (Visa)'
                  : 'Opération bancaire',
            }
          : null,
        filterObjet ? { label: 'Objet', value: filterObjet } : null,
        filterServiceLabel ? { label: 'Service', value: filterServiceLabel } : null,
        searchQuery ? { label: 'Recherche', value: searchQuery } : null,
      ],
    })
  }

  const renderBudgetOptions = (groupId: string, query: string) => {
    const forceExpand = query.trim().length > 0
    return filterBudgetTree(query).map((node: any) => (
      <BudgetDropdownNode
        key={node.id}
        node={node}
        depth={0}
        groupId={groupId}
        expandedIds={expandedBudgetIds}
        onToggle={toggleBudgetNode}
        onSelect={(line) => selectBudgetPoste(line, groupId)}
        forceExpand={forceExpand}
      />
    ))
  }

  const natureLabel = formData.nature_requisition === 'FONDS_DE_TIERS'
    ? 'Fonds de tiers'
    : formData.nature_requisition === 'HORS_BUDGET'
      ? 'Hors budget'
      : 'Budgétaire'
  const totalCreation = formData.nature_requisition === 'BUDGETAIRE'
    ? calculateTotalUsd()
    : toNumber(formData.montant_autorise)
  const lignesCompletes = formData.nature_requisition !== 'BUDGETAIRE' || lignes.every(
    (ligne) => Boolean(ligne.budget_poste_id && ligne.description.trim() && toNumber(ligne.montant_unitaire) > 0)
  )

  // Le bénéficiaire peut manquer à la création, mais aucune sortie ne part sans
  // destinataire nommé : on le rappelle tant que la pièce reste à payer. Le
  // fonds de tiers est dispensé, son tiers créancier tient lieu de bénéficiaire.
  const beneficiaireADesigner = (req: any) =>
    !String(req?.beneficiaire || '').trim()
    && String(req?.nature_requisition || '').toUpperCase() !== 'FONDS_DE_TIERS'
    && !['PAYEE', 'REJETEE', 'ANNULEE'].includes(String(statutAffiche(req) || '').toUpperCase())

  if (loading || permissionsLoading) {
    return (
      <div className={styles.loading}>
        <div className={styles.skeletonGrid}>
          {Array.from({ length: 4 }).map((_, idx) => (
            <div key={`req-skel-${idx}`} className={styles.skeletonCard}>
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
      <PageHeader
        title={isCreatePage ? 'Nouvelle réquisition' : 'Réquisitions de fonds'}
        subtitle={isCreatePage
          ? copieSource?.numero
            ? `Copie de ${copieSource.numero}`
            : 'Demande de fonds et engagement budgétaire'
          : "Demandes et workflow d'approbation"}
        actions={
          isCreatePage ? (
            <div className={styles.headerActions}>
              <Link to="/" className={styles.breadcrumbLink}>Accueil</Link>
              <span className={styles.breadcrumbSeparator}>›</span>
              <Link to="/requisitions" className={styles.breadcrumbLink}>Réquisitions</Link>
              <span className={styles.breadcrumbSeparator}>›</span>
              <span className={styles.breadcrumbCurrent}>Nouvelle réquisition</span>
              <Link to="/requisitions" className={styles.secondaryBtn}>
                Retour à la liste
              </Link>
              <button
                type="submit"
                form="requisition-form"
                className={styles.primaryBtn}
                disabled={submitting}
              >
                {submitting ? 'Création en cours...' : 'Enregistrer la réquisition'}
              </button>
            </div>
          ) : canCreate && (
            <div className={styles.headerActions}>
              <Link
                to="/requisitions/nouvelle"
                className={styles.primaryBtn}
                onClick={() => setFormData({ ...formData, type_requisition: 'classique' })}
              >
                + Nouvelle réquisition
              </Link>
            </div>
          )
        }
      />

      {!isCreatePage && (<>
      <ReunionsADecider onChange={() => void refetchRequisitions()} />

      {filterServiceId && (
        <div className={styles.serviceContextBanner}>
          <span className={styles.serviceContextLabel}>
            Réquisitions filtrées sur le service : <strong>{filterServiceLabel}</strong>
          </span>
          <button
            type="button"
            className={styles.serviceContextClear}
            onClick={() => setFilterServiceId('')}
          >
            <X size={14} aria-hidden="true" /> Retirer le filtre
          </button>
        </div>
      )}

      <div className={styles.kpiGrid}>
        {statusKpis.map((item) => {
          const count = item.status ? (statusCounts[item.status] || 0) : baseFilteredRequisitions.length
          const isActive = filterStatut === item.status
          return (
            <button
              key={item.status || 'all'}
              type="button"
              className={`${styles.kpiCard} ${isActive ? styles.kpiCardActive : ''}`}
              onClick={() => {
                setFilterStatut((prev) => (prev === item.status ? '' : item.status))
                setPage(1)
              }}
            >
              <div className={styles.kpiLabel}>{item.label}</div>
              <div className={styles.kpiValue}>{count}</div>
              <div className={styles.kpiHint}>{item.hint}</div>
            </button>
          )
        })}
      </div>

      {/* Recherche collante du téléphone (masquée en desktop), placée avant
          le panneau de filtres pour que le bouton « Filtres » le déplie
          juste en dessous. */}
      <div className={styles.searchSticky}>
        <div className={styles.searchStickyRow}>
          <div className={styles.searchBox} data-zone-filtres>
            <span className={styles.searchIcon}><Search size={16} /></span>
            <input
              type="text"
              placeholder="Rechercher par numéro, objet ou demandeur..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className={styles.searchInputMobile}
              aria-label="Rechercher une réquisition par numéro, objet ou demandeur"
            />
            {searchQuery && (
              <button
                type="button"
                className={styles.searchClear}
                onClick={() => setSearchQuery('')}
                aria-label="Effacer la recherche"
              >
                <X size={16} aria-hidden="true" />
              </button>
            )}
          </div>
          <FiltresMobileToggle
            ouvert={filtresMobileOuverts}
            onToggle={() => setFiltresMobileOuverts((prev) => !prev)}
            controle="req-filtres-panneau"
            actifs={nbFiltresPanneau}
          />
        </div>
      </div>

      <div
        id="req-filtres-panneau"
        className={`${styles.filtersSection} ${filtresMobileOuverts ? styles.filtersSectionOpen : ''}`}
      >
        {draftDossiers.length > 0 && (
          <div className={styles.dossierSection}>
            <div className={styles.dossierHeader}>
              <h3>Dossiers brouillons</h3>
              <span>{draftDossiers.length} dossier{draftDossiers.length > 1 ? 's' : ''}</span>
            </div>
            <div className={styles.dossierTableWrap}>
              <table className={styles.dossierTable}>
                <thead>
                  <tr>
                    <th>Référence</th>
                    <th>Statut</th>
                    <th>Créé le</th>
                    <th className={styles.alignRight}>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {pagedDraftDossiers.map((dossier) => (
                    <tr key={dossier.id}>
                      <td className={styles.dossierRef}>{dossier.reference}</td>
                      <td>
                        <span className={styles.dossierBadge}>Brouillon</span>
                      </td>
                      <td>{format(new Date(dossier.created_at), 'dd/MM/yyyy')}</td>
                      <td className={styles.alignRight}>
                        <div className={styles.dossierActions}>
                          <button
                            type="button"
                            className={styles.actionBtn}
                            onClick={() => navigate(`/requisitions/examen/${dossier.id}`)}
                          >
                            Ouvrir
                          </button>
                          <button
                            type="button"
                            className={styles.actionBtn}
                            onClick={() => openEditDossier(dossier)}
                          >
                            Modifier description
                          </button>
                          <button
                            type="button"
                            className={styles.groupingPrimary}
                            onClick={() => handleSubmitDossier(dossier.id)}
                          >
                            Soumettre à l'examen
                          </button>
                          <button
                            type="button"
                            className={styles.groupingSecondary}
                            onClick={() => handleDeleteDossier(dossier.id)}
                          >
                            Supprimer
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {draftDossiers.length > draftDossierPageSize && (
              <div className={styles.dossierPagination}>
                <button
                  type="button"
                  className={styles.pageBtn}
                  onClick={() => setDraftDossierPage((prev) => Math.max(0, prev - 1))}
                  disabled={draftDossierPage === 0}
                >
                  Précédent
                </button>
                <span className={styles.pageInfo}>
                  Page {draftDossierPage + 1} / {draftDossierTotalPages}
                </span>
                <button
                  type="button"
                  className={styles.pageBtn}
                  onClick={() => setDraftDossierPage((prev) => Math.min(draftDossierTotalPages - 1, prev + 1))}
                  disabled={draftDossierPage >= draftDossierTotalPages - 1}
                >
                  Suivant
                </button>
              </div>
            )}
          </div>
        )}
        <div className={styles.filtersGrid}>
          <div className={styles.searchBar}>
            <label htmlFor="req-recherche">Recherche</label>
            <input
              id="req-recherche"
              type="text"
              placeholder="Rechercher par numéro ou objet..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              aria-label="Rechercher une réquisition par numéro ou objet"
            />
          </div>

          <div className={styles.filterGroup}>
            <label htmlFor="req-filtre-statut">Statut</label>
            <select id="req-filtre-statut" value={filterStatut} onChange={(e) => setFilterStatut(e.target.value)}>
              <option value="">Tous les statuts</option>
              {statusKpis.filter((item) => item.status).map((item) => (
                <option key={item.status} value={item.status}>{item.label}</option>
              ))}
            </select>
          </div>

          <div className={styles.filterGroup}>
            <label htmlFor="req-filtre-mode">Mode de paiement</label>
            <select id="req-filtre-mode" value={filterModePaiement} onChange={(e) => setFilterModePaiement(e.target.value)}>
              <option value="">Tous les modes</option>
              <option value="cash">Caisse</option>
              <option value="mobile_money">Mobile Money</option>
              <option value="virement">Opération bancaire</option>
            </select>
          </div>

          <div className={styles.filterGroup}>
            <label htmlFor="req-filtre-poste">Poste budgétaire</label>
            <select id="req-filtre-poste" value={filterBudgetPosteId} onChange={(e) => setFilterBudgetPosteId(e.target.value)}>
              <option value="">Tous les postes</option>
              {filterBudgetOptions.map((poste) => (
                <option key={poste.id} value={String(poste.id)}>
                  {poste.code} - {poste.libelle}
                </option>
              ))}
            </select>
          </div>

          <div className={styles.filterGroup}>
            <label htmlFor="req-filtre-service">Service / Commission</label>
            <select id="req-filtre-service" value={filterServiceId} onChange={(e) => setFilterServiceId(e.target.value)}>
              <option value="">Tous les services</option>
              {selectableServices.map((service) => (
                <option key={service.id} value={String(service.id)}>
                  {service.code} - {service.libelle}
                </option>
              ))}
            </select>
          </div>

          <div className={styles.filterGroup}>
            <label htmlFor="req-filtre-objet">Recherche objet</label>
            <input
              id="req-filtre-objet"
              type="text"
              value={filterObjet}
              onChange={(e) => setFilterObjet(e.target.value)}
              placeholder="Filtrer par objet..."
            />
          </div>

          <div className={styles.filterGroup}>
            <label htmlFor="req-filtre-date-debut">Date début</label>
            <input
              id="req-filtre-date-debut"
              type="date"
              value={dateDebut}
              onChange={(e) => setDateDebut(e.target.value)}
            />
          </div>

          <div className={styles.filterGroup}>
            <label htmlFor="req-filtre-date-fin">Date fin</label>
            <input
              id="req-filtre-date-fin"
              type="date"
              value={dateFin}
              onChange={(e) => setDateFin(e.target.value)}
            />
          </div>
        </div>
        <div className={styles.filtersActions}>
          <div className={styles.periodQuick} role="group" aria-label="Raccourcis de période">
            <button type="button" className={styles.periodQuickBtn} onClick={() => applyQuickPeriod(0)}>
              Aujourd'hui
            </button>
            <button type="button" className={styles.periodQuickBtn} onClick={() => applyQuickPeriod(7)}>
              7 jours
            </button>
            <button type="button" className={styles.periodQuickBtn} onClick={() => applyQuickPeriod(30)}>
              30 jours
            </button>
            <button type="button" className={styles.periodQuickBtn} onClick={() => applyQuickPeriod('all')}>
              Tout
            </button>
          </div>
          <div className={styles.pageSize}>
            <label htmlFor="req-page-size">Affichage</label>
            <select
              id="req-page-size"
              value={String(pageSize)}
              onChange={(e) => setPageSize(Number(e.target.value))}
            >
              <option value="20">20 / page</option>
              <option value="50">50 / page</option>
              <option value="100">100 / page</option>
            </select>
          </div>
          <label className={styles.validationToggle}>
            <input
              type="checkbox"
              checked={showValidationColumns}
              onChange={(e) => setShowValidationColumns(e.target.checked)}
            />
            Validations 1/2 et 2/2
          </label>
          <span className={styles.actionsSpacer} />
          <button onClick={resetPeriod} className={styles.secondaryActionBtn}>
            Réinitialiser période
          </button>
          {hasActiveFilters && (
            <button onClick={clearFilters} className={styles.clearFiltersBtn}>
              Réinitialiser les filtres
            </button>
          )}
          {filteredRequisitions.length > 0 && (
            <>
              {hasPermission('view_cancelled_financial_operations') && (
                <ExportAnnulationsToggle
                  checked={exportAvecAnnulations}
                  onChange={setExportAvecAnnulations}
                />
              )}
              <button
                onClick={exportToExcel}
                className={`${styles.exportBtn} ${styles.exportExcel}`}
                disabled={exportExcelEnCours}
              >
                {exportExcelEnCours ? 'Export en cours…' : 'Exporter Excel'}
              </button>
              <button onClick={exportToPDF} className={`${styles.exportBtn} ${styles.exportPDF}`}>
                Exporter PDF
              </button>
            </>
          )}
        </div>

        <div className={styles.resultsInfo}>
          <p>
            <strong>{filteredRequisitions.length}</strong> réquisition{filteredRequisitions.length > 1 ? 's' : ''} trouvée{filteredRequisitions.length > 1 ? 's' : ''}
            <span className={styles.totalCount}> sur {requisitionsList.length} au total</span>
          </p>
          <p className={styles.resultsTotal}>
            Total période
            <strong>
              {new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'USD' }).format(totalRequisitions)}
            </strong>
            {exchangeRate > 0 && (
              <span className={styles.totalCount}>{formatCdf(totalRequisitions * exchangeRate)}</span>
            )}
          </p>
        </div>
      </div>

      </>)}

      {isCreatePage && (
        <div className={styles.createPageShell}>
          <div className={styles.createPageContent}>
            <form id="requisition-form" onSubmit={handleSubmit} className={`${styles.form} ${styles.createForm}`}>
              {copieEnCours && (
                <div className={styles.copieBanner} role="status">
                  <span className={styles.copieBannerIcon} aria-hidden="true">
                    <Loader2 size={18} className={styles.spin} />
                  </span>
                  <div className={styles.copieBannerText}>
                    <strong>Reprise des données en cours…</strong>
                    <span>Les lignes de la réquisition d'origine arrivent dans le formulaire.</span>
                  </div>
                </div>
              )}
              {!copieEnCours && copieSource && (
                <div className={styles.copieBanner} role="status">
                  <span className={styles.copieBannerIcon} aria-hidden="true">
                    <Copy size={18} />
                  </span>
                  <div className={styles.copieBannerText}>
                    <strong>
                      Copie de la réquisition{' '}
                      <span className={styles.copieBannerRef}>{copieSource.numero || 'd’origine'}</span>
                    </strong>
                    <span>
                      Une nouvelle réquisition sera créée en brouillon ; l'originale ne change pas.
                      Ajustez ce qui doit l'être avant d'enregistrer.
                    </span>
                    <ul className={styles.copieChecklist}>
                      <li><strong>À vérifier :</strong> objet, bénéficiaire éventuel, quantités et montants.</li>
                      <li><strong>Remis à neuf :</strong> date (aujourd'hui), pièce jointe, validations{formData.nature_requisition === 'FONDS_DE_TIERS' ? ', fonds de tiers retenus' : ''}.</li>
                    </ul>
                    {postesCopiesIndisponibles.length > 0 && (
                      <p className={styles.copieWarning}>
                        <AlertTriangle size={14} aria-hidden="true" />
                        {postesCopiesIndisponibles.length === 1
                          ? `Le poste « ${postesCopiesIndisponibles[0].rubrique} » n'est plus ouvert à ce service : choisissez-en un autre.`
                          : `${postesCopiesIndisponibles.length} postes ne sont plus ouverts à ce service : choisissez-en d'autres (signalés ci-dessous).`}
                      </p>
                    )}
                  </div>
                  <button type="button" className={styles.copieResetBtn} onClick={abandonnerCopie}>
                    <RotateCcw size={14} aria-hidden="true" />
                    Repartir de zéro
                  </button>
                </div>
              )}
              <RequisitionSectionNav
                items={[
                  {
                    id: 'req-section-general',
                    label: 'Informations',
                    complete: Boolean(formData.objet.trim() && formData.date_requisition && formData.service_id),
                  },
                  { id: 'req-section-beneficiaire', label: 'Bénéficiaire', complete: Boolean(formData.beneficiaire.trim()), optional: true },
                  {
                    id: 'req-section-paiement',
                    label: 'Paiement',
                    complete: formData.mode_paiement === 'cash' || Boolean(formData.compte_bancaire_id),
                  },
                  { id: 'req-section-justificatif', label: 'Justificatif', complete: Boolean(annexeFile && !annexeError), optional: true },
                  ...(formData.nature_requisition === 'BUDGETAIRE'
                    ? [{ id: 'req-section-lignes', label: 'Dépenses', complete: lignesCompletes }]
                    : []),
                  {
                    id: 'req-section-verification',
                    label: 'Vérification',
                    complete: Boolean(formData.objet.trim() && formData.service_id && lignesCompletes),
                  },
                ]}
              />
              <div className={styles.createLayout}>
                <div className={styles.createMain}>

                  <RequisitionSection
                    id="req-section-general"
                    number={1}
                    title="Informations générales"
                    description="Les informations essentielles de la demande, regroupées dans une grille compacte."
                  >
                    <div className={styles.compactGrid}>
                      <div className={`${styles.field} ${styles.span2}`}>
                        <label htmlFor="req-objet">Objet de la réquisition *</label>
                        <textarea
                          id="req-objet"
                          value={formData.objet}
                          onChange={(e) => setFormData({ ...formData, objet: e.target.value })}
                          rows={2}
                          placeholder="Ex: Achat de livres pour la bibliothèque"
                          required
                        />
                      </div>

                      <div className={styles.field}>
                        <label htmlFor="req-date">Date de la réquisition *</label>
                        <input
                          id="req-date"
                          type="date"
                          value={formData.date_requisition}
                          onChange={(e) => setFormData({ ...formData, date_requisition: e.target.value })}
                          required
                        />
                        <small className={styles.fieldHint}>
                          Date métier : modifiable pour une réquisition papier saisie en retard.
                        </small>
                      </div>

                      <ProjetActiviteSelect
                        id="req-projet"
                        value={projetActiviteId}
                        onChange={setProjetActiviteId}
                        className={styles.field}
                        hintClassName={styles.fieldHint}
                      />

                      <div className={styles.field}>
                        {isServiceLockedByContext ? (
                          <>
                            <span className={styles.fieldLabel}>Service / Commission *</span>
                            <input type="hidden" value={formData.service_id} />
                            <div className={styles.readonlyField}>{serviceLabel || 'Service assigné'}</div>
                          </>
                        ) : (
                          <>
                            <label htmlFor="req-service">Service / Commission *</label>
                            <select
                              id="req-service"
                              value={formData.service_id}
                              onChange={(e) => setFormData({ ...formData, service_id: e.target.value })}
                              required
                            >
                              <option value="">Sélectionner un service...</option>
                              {selectableServices.map((service) => (
                                <option key={service.id} value={service.id}>
                                  {service.code} - {service.libelle}
                                </option>
                              ))}
                            </select>
                          </>
                        )}
                      </div>

                      {activeTab === 'classique' && (
                        <div className={styles.field}>
                          <label htmlFor="req-type">Type de réquisition</label>
                          <input id="req-type" type="text" value="Réquisition classique" disabled />
                        </div>
                      )}

                      {activeTab === 'classique' && (
                        <div className={styles.field}>
                          <label htmlFor="req-nature">Nature de la dépense *</label>
                          <select
                            id="req-nature"
                            value={formData.nature_requisition}
                            onChange={(e) => setFormData({
                              ...formData,
                              nature_requisition: e.target.value as 'BUDGETAIRE' | 'HORS_BUDGET' | 'FONDS_DE_TIERS',
                              tiers_organisation_id: null,
                              tiers_nom_libre: '',
                            })}
                            required
                          >
                            <option value="BUDGETAIRE">Budgétaire</option>
                            <option value="HORS_BUDGET">Hors budget</option>
                            <option value="FONDS_DE_TIERS">Fonds de tiers</option>
                          </select>
                          <small className={styles.fieldHint}>{natureHelpText}</small>
                        </div>
                      )}

                      {formData.nature_requisition !== 'BUDGETAIRE' && (
                        <div className={styles.field}>
                          <label htmlFor="req-montant-autorise">Montant autorisé *</label>
                          <input
                            id="req-montant-autorise"
                            type="number"
                            min="0"
                            step="0.01"
                            value={formData.montant_autorise}
                            onChange={(e) => setFormData({ ...formData, montant_autorise: e.target.value })}
                            readOnly={versementGroupe}
                            aria-describedby={versementGroupe ? 'req-montant-autorise-aide' : undefined}
                            required
                          />
                          {versementGroupe && (
                            <small id="req-montant-autorise-aide" className={styles.fieldHint}>
                              Somme des fonds sélectionnés, en {deviseFondsTiers}.
                            </small>
                          )}
                        </div>
                      )}

                      {formData.nature_requisition === 'FONDS_DE_TIERS' && (
                        <>
                          <fieldset className={`${styles.field} ${styles.fondsTiersPicker}`}>
                            <legend className={styles.fieldLabel}>Fonds à reverser</legend>
                            <p className={styles.fieldHint}>
                              Cochez un ou plusieurs fonds : ils partiront en un seul versement. Une même devise par versement.
                            </p>
                            {chargementFondsTiers ? (
                              <p className={styles.fieldHint}>Chargement des fonds de tiers…</p>
                            ) : erreurFondsTiers ? (
                              <p className={styles.fieldHint} role="alert">{erreurFondsTiers}</p>
                            ) : fondsTiersDisponibles.length === 0 ? (
                              <p className={styles.fieldHint}>Aucun fonds de tiers en attente de reversement.</p>
                            ) : (
                              <div className={styles.fondsTiersList}>
                                {fondsTiersDisponibles.map((op) => {
                                  const id = String(op.id)
                                  const coche = id in fondsTiersChoisis
                                  const autreDevise = !!deviseFondsTiers && op.devise !== deviseFondsTiers
                                  return (
                                    <div key={id} className={`${styles.fondsTiersRow} ${coche ? styles.fondsTiersRowActive : ''}`}>
                                      <label className={styles.fondsTiersCheck} title={autreDevise ? `Fonds en ${op.devise} : versement séparé` : undefined}>
                                        <input
                                          type="checkbox"
                                          checked={coche}
                                          disabled={autreDevise}
                                          onChange={() => basculerFondsTiers(op)}
                                        />
                                        <span>
                                          <strong>{op.tiers_display_name}</strong>
                                          <small className={styles.fieldHint}>
                                            {[op.reference, op.motif, new Date(op.created_at).toLocaleDateString('fr-FR')]
                                              .filter(Boolean)
                                              .join(' · ')}
                                          </small>
                                        </span>
                                      </label>
                                      <span className={styles.fondsTiersSolde}>
                                        {toNumber(op.montant_reserve) > 0 ? 'Disponible' : 'Reste'} {fondsTiersDisponible(op).toLocaleString('fr-FR', { minimumFractionDigits: 2 })} {op.devise}
                                      </span>
                                      <input
                                        type="number"
                                        min="0.01"
                                        step="0.01"
                                        max={fondsTiersDisponible(op)}
                                        className={styles.fondsTiersMontant}
                                        aria-label={`Montant à reverser sur ${op.tiers_display_name}`}
                                        value={coche ? fondsTiersChoisis[id] : ''}
                                        disabled={!coche}
                                        onChange={(e) => setFondsTiersChoisis((prev) => ({ ...prev, [id]: e.target.value }))}
                                      />
                                    </div>
                                  )
                                })}
                              </div>
                            )}
                            {versementGroupe && (
                              <p className={styles.fieldHint} aria-live="polite">
                                {fondsTiersSelection.length} fonds · total {totalFondsTiers.toLocaleString('fr-FR', { minimumFractionDigits: 2 })} {deviseFondsTiers}
                              </p>
                            )}
                          </fieldset>
                          <div className={styles.field}>
                            <label htmlFor="req-tiers-org">Tiers concerné</label>
                            <OrganisationAutocomplete
                              inputId="req-tiers-org"
                              excludeCurrentOrganisation
                              value={formData.tiers_organisation_id}
                              onChange={(value, organisation) => {
                                setFormData({
                                  ...formData,
                                  tiers_organisation_id: typeof value === 'number' ? value : null,
                                  tiers_nom_libre: organisation?.nom ? '' : formData.tiers_nom_libre,
                                  beneficiaire: organisation?.nom || formData.beneficiaire,
                                })
                              }}
                              placeholder="Sélectionnez l'organisation tiers"
                            />
                            <small className={styles.fieldHint}>
                              Instance qui recevra le versement : celle pour qui l'argent a été reçu, ou une autre instance.
                            </small>
                          </div>
                          <div className={styles.field}>
                            <label htmlFor="req-tiers-libre">Tiers externe</label>
                            <input
                              id="req-tiers-libre"
                              type="text"
                              value={formData.tiers_nom_libre}
                              onChange={(e) => setFormData({
                                ...formData,
                                tiers_nom_libre: e.target.value,
                                tiers_organisation_id: null,
                                beneficiaire: e.target.value || formData.beneficiaire,
                              })}
                              placeholder="Nom du tiers si absent du référentiel"
                            />
                          </div>
                        </>
                      )}
                    </div>
                  </RequisitionSection>

                  <BeneficiarySection>
                    <div className={styles.field}>
                      <BeneficiaireIdentification
                        id="req-beneficiaire"
                        label="Rechercher ou saisir un bénéficiaire"
                        nom={formData.beneficiaire}
                        onNomChange={(nom) => setFormData((prev) => ({ ...prev, beneficiaire: nom }))}
                        value={beneficiaireSaisie}
                        onChange={setBeneficiaireSaisie}
                        compactEmpty
                      />
                    </div>
                  </BeneficiarySection>

                  <PaymentSection
                    mode={formData.mode_paiement}
                    onModeChange={(mode) => setFormData({ ...formData, mode_paiement: mode })}
                    bankAccountId={formData.compte_bancaire_id}
                    onBankAccountChange={(id) => setFormData({ ...formData, compte_bancaire_id: id })}
                    bankAccounts={comptesBancaires}
                    perLine={reglementParLigne}
                    onPerLineChange={activerReglementParLigne}
                    aValoir={formData.a_valoir}
                    onAValoirChange={(checked) => setFormData({ ...formData, a_valoir: checked })}
                    progressive={formData.decaissement_progressif}
                    onProgressiveChange={(checked) => {
                      choixProgressifRef.current = checked
                      setFormData({ ...formData, decaissement_progressif: checked })
                    }}
                    progressiveLocked={reglementMixte}
                    progressiveDescription={reglementMixte
                      ? `Imposé par les ${volets.length} volets de règlement.`
                      : 'Autoriser des sorties de fonds par tranches.'}
                    extraFields={formData.a_valoir ? champsRemboursement : undefined}
                  />

                  <AttachmentSection
                    file={annexeFile}
                    error={annexeError}
                    onFileChange={setAnnexeSelection}
                  />

                  {formData.nature_requisition === 'BUDGETAIRE' && (
                    <RequisitionExpenseEditor
                      groups={groupesDepense}
                      activeGroupId={activeGroupId}
                      onActiveGroupChange={setActiveGroupId}
                      budgetLinesById={budgetLinesById}
                      budgetLineCount={budgetLines.length}
                      copiedRequisition={Boolean(copieSource)}
                      perLinePayment={reglementParLigne}
                      accounts={comptesBancaires}
                      globalPaymentMode={formData.mode_paiement}
                      exchangeRate={exchangeRate}
                      alertThreshold={printSettings?.budget_alert_threshold ?? 80}
                      blockOverrun={Boolean(printSettings?.budget_block_overrun)}
                      formatCurrency={formatCurrency}
                      toUsd={toUsd}
                      subtotalUsd={(group) => getGroupeSousTotalUsd(group)}
                      totalUsd={calculateTotalUsd()}
                      renderBudgetOptions={renderBudgetOptions}
                      onSearchBudget={updateGroupeSearch}
                      onDropdownChange={setGroupeDropdown}
                      onRemoveGroup={removeGroupeDepense}
                      onAddGroup={addGroupeDepense}
                      onUpdateLine={updateLigne}
                      onChangeLinePayment={changerModeLigne}
                      onRemoveLine={removeLigne}
                      onAddLine={addLigne}
                      paymentLabel={libelleModePaiement}
                      partAValoir={!formData.a_valoir ? {
                        totalUsd: totalAValoirUsd(),
                        onLineChange: changerPartLigne,
                        instance: partielAValoir ? champsRemboursement : null,
                      } : undefined}
                      footer={reglementMixte ? (
                        <div className={styles.voletsPanel} aria-live="polite">
                          <div className={styles.voletsPanelHeader}>
                            <strong>Règlement en {volets.length} volets</strong>
                            <span>
                              {modeResumeReglement === MODE_PAIEMENT_MIXTE
                                ? 'La réquisition sera enregistrée avec le mode « Mixte ».'
                                : `Même mode (${libelleModePaiement(modeResumeReglement)}), mais plusieurs comptes : un volet par compte.`}
                            </span>
                          </div>
                          <ul className={styles.voletsList}>
                            {volets.map((volet) => (
                              <li key={`${volet.mode}-${volet.compteId ?? 'caisse'}`}>
                                <span className={styles.voletLabel}>
                                  <strong>
                                    {libelleModePaiement(volet.mode)}
                                    {volet.mode === 'virement' && ` · ${libelleCompteBancaire(volet.compteId)}`}
                                  </strong>
                                  <small>
                                    Ligne{volet.numerosLignes.length > 1 ? 's' : ''} {volet.numerosLignes.join(', ')}
                                  </small>
                                </span>
                                <strong className={styles.voletMontant}>{formatCurrency(volet.montantUsd)}</strong>
                              </li>
                            ))}
                          </ul>
                          <p className={styles.voletsNote}>
                            Décaissement progressif activé automatiquement : chaque volet sera autorisé puis payé séparément.
                          </p>
                        </div>
                      ) : undefined}
                    />
                  )}
                </div>

                <RequisitionSummaryPanel
                  total={formatCurrency(totalCreation)}
                  service={serviceLabel || 'Non sélectionné'}
                  date={formData.date_requisition ? formData.date_requisition.split('-').reverse().join('/') : '—'}
                  payment={reglementMixte
                    ? `${libelleModePaiement(modeResumeReglement)} · ${volets.length} volets`
                    : libelleModePaiement(modeResumeReglement)}
                  nature={natureLabel}
                  beneficiary={formData.beneficiaire.trim() || 'Non renseigné (facultatif)'}
                  lineCount={formData.nature_requisition === 'BUDGETAIRE' ? lignes.length : null}
                  groupCount={formData.nature_requisition === 'BUDGETAIRE' ? groupesDepense.length : null}
                  budgetary={formData.nature_requisition === 'BUDGETAIRE'}
                  activeBudget={activeBudgetLine ? {
                    code: activeBudgetLine.code,
                    label: activeBudgetLine.libelle,
                    current: formatCurrency(activeDisponible),
                    after: formatCurrency(activeSoldeApres),
                    expense: formatCurrency(activeTotalUsd),
                    consumption: activeConsumption,
                    overrun: activeSoldeApres < 0,
                  } : null}
                />
              </div>

              <div className={styles.formActions}>
                <button type="button" onClick={closeCreationForm} className={styles.secondaryBtn} disabled={submitting}>
                  Annuler
                </button>
                <button type="button" onClick={resetForm} className={styles.secondaryBtn} disabled={submitting}>
                  Réinitialiser
                </button>
                <button
                  type="submit"
                  className={`${styles.primaryBtn} ${formData.nature_requisition === 'BUDGETAIRE' && printSettings?.budget_block_overrun && groupesDepense.some(groupe => {
                    const line = budgetLinesById.get(Number(groupe.budget_poste_id))
                    if (!line) return false
                    return getGroupeSousTotalUsd(groupe) > toNumber(line.montant_disponible)
                  }) ? styles.primaryBtnDisabled : ''}`}
                  disabled={submitting || (formData.nature_requisition === 'BUDGETAIRE' && printSettings?.budget_block_overrun && groupesDepense.some(groupe => {
                    const line = budgetLinesById.get(Number(groupe.budget_poste_id))
                    if (!line) return false
                    return getGroupeSousTotalUsd(groupe) > toNumber(line.montant_disponible)
                  }))}
                >
                  {submitting ? 'Création en cours...' : 'Enregistrer'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {!isCreatePage && (<>

      {selectedIds.length > 0 && (
        <div className={styles.groupingBar}>
          <div className={styles.groupingCount}>
            {selectedIds.length} réquisition{selectedIds.length > 1 ? 's' : ''} sélectionnée
            {selectedIds.length > 1 ? 's' : ''}
          </div>
          <div className={styles.groupingActions}>
            {canCreateDossier && (
              <button type="button" className={styles.groupingPrimary} onClick={handleCreateDossier}>
                Créer un dossier
              </button>
            )}
            {canAddToDraftDossier && (
              <div className={styles.groupingSelectWrap}>
                <select
                  className={styles.groupingSelect}
                  value={selectedDraftDossierId}
                  onChange={(event) => setSelectedDraftDossierId(event.target.value)}
                >
                  <option value="">Ajouter à un dossier…</option>
                  {draftDossiers.map((dossier) => (
                    <option key={dossier.id} value={dossier.id}>
                      {dossier.reference}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className={styles.groupingPrimary}
                  onClick={handleAddToDraftDossier}
                  disabled={!selectedDraftDossierId}
                >
                  Ajouter au dossier
                </button>
              </div>
            )}
            {canSubmitDossier && selectedDossierId && (
              <button
                type="button"
                className={styles.groupingPrimary}
                onClick={() => handleSubmitDossier(selectedDossierId)}
              >
                Soumettre le dossier à l'examen
              </button>
            )}
            {hasMixedDossierSelection && (
              <div className={styles.groupingHint}>
                Sélection incompatible : choisissez des réquisitions du même dossier ou sans dossier.
              </div>
            )}
            <button type="button" className={styles.groupingSecondary} onClick={clearSelection}>
              Annuler
            </button>
          </div>
        </div>
      )}

      <div className={styles.listControls}>
        <div className={styles.pagination}>
          <button
            className={styles.pageBtn}
            onClick={() => setPage((p) => Math.max(1, p - 1))}
            disabled={safePage <= 1}
          >
            ← Précédent
          </button>
          <span className={styles.pageInfo}>
            Page {safePage} / {totalPages} · {startIndex}-{endIndex} sur {filteredRequisitions.length}
          </span>
          <button
            className={styles.pageBtn}
            onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            disabled={safePage >= totalPages}
          >
            Suivant →
          </button>
        </div>
      </div>

      <div className={styles.tableContainer}>
        <table className={styles.table}>
          <thead>
            <tr>
              <th className={styles.colSelect}>
                <input
                  type="checkbox"
                  checked={allPageSelected}
                  onChange={toggleSelectPage}
                  aria-label="Sélectionner toutes les réquisitions de la page"
                />
              </th>
              <th className={styles.colNumero}>N° Réquisition</th>
              <th
                className={`${styles.sortableHeader} ${styles.colDate}`}
                onClick={() => handleSort('created_at')}
              >
                Date
                {sortField === 'created_at' && (
                  <span className={styles.sortIcon}>{sortDirection === 'asc' ? ' ▲' : ' ▼'}</span>
                )}
              </th>
              <th className={styles.colObjet}>Objet</th>
              <th className={styles.colService}>Service / Commission</th>
              <th
                className={`${styles.sortableHeader} ${styles.colMontant}`}
                onClick={() => handleSort('montant_total')}
              >
                Montant
                {sortField === 'montant_total' && (
                  <span className={styles.sortIcon}>{sortDirection === 'asc' ? ' ▲' : ' ▼'}</span>
                )}
              </th>
              <th className={styles.colType}>Type</th>
              <th className={styles.colStatut}>Statut</th>
              {showValidationColumns && <th className={styles.colAutorisateur}>Validation 1/2</th>}
              {showValidationColumns && <th className={styles.colViseur}>Validation 2/2</th>}
              <th className={styles.colActions}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {paginatedRequisitions.length === 0 ? (
              <tr>
                <td colSpan={showValidationColumns ? 11 : 9} className={styles.empty}>
                  <Inbox size={32} className={styles.emptyIcon} />
                  <span>Aucune réquisition trouvée</span>
                </td>
              </tr>
            ) : (
              paginatedRequisitions.map((req) => {
                const canSubmitExamen = canSubmitRequisitionExamen(req)
                return (
                <tr key={req.id}>
                <td className={styles.colSelect}>
                  <input
                    type="checkbox"
                    checked={selectedIds.includes(String(req.id))}
                    onChange={() => toggleSelectRequisition(String(req.id))}
                    disabled={!canSelectRequisition(req)}
                    aria-label={`Sélectionner la réquisition ${req.numero_requisition}`}
                  />
                </td>
                <td className={styles.colNumero}>{req.numero_requisition}</td>
                  <td className={styles.colDate}>{format(new Date(req.created_at), 'dd/MM/yyyy')}</td>
                  <td className={styles.colObjet} title={req.objet}>{req.objet}</td>
                  <td className={styles.colService}>
                    {req.service_id
                      ? (servicesById.get(String(req.service_id))?.libelle ?? '—')
                      : '—'}
                  </td>
                  <td className={styles.colMontant}>
                    <div>
                      <div className={styles.amountRow}>
                        <span className={styles.amountValue}>{formatCurrency(req.montant_total)}</span>
                      </div>
                      {exchangeRate > 0 && (
                        <div className={styles.amountSubValue}>
                          {formatCdf(toNumber(req.montant_total) * exchangeRate)}
                        </div>
                      )}
                    </div>
                  </td>
                  <td className={styles.colType}>
                    <div className={styles.badgeStack}>
                      {(req as any).a_valoir ? (
                        <>
                          <span className={`${styles.badge} ${styles.badgeAValoir}`}>À valoir</span>
                          {partieAValoir(req) != null && (
                            <span className={styles.badgeNote}>{formatCurrency(partieAValoir(req) ?? 0)} sur {formatCurrency(req.montant_total)}</span>
                          )}
                          {(req as any).instance_beneficiaire && (
                            <span className={styles.badgeNote}>
                              {(req as any).instance_beneficiaire}
                            </span>
                          )}
                        </>
                      ) : (
                        <span className={`${styles.badge} ${styles.badgeNeutre}`}>Standard</span>
                      )}
                      {(req as any).decaissement_progressif && (
                        <span className={`${styles.badge} ${styles.badgeProgressif}`}>Progressif</span>
                      )}
                      {beneficiaireADesigner(req) && (
                        <span
                          className={`${styles.badge} ${styles.badgeBeneficiaireManquant}`}
                          title="À désigner via « Modifier », même après validation ; à défaut, la caisse le nommera au paiement."
                        >
                          Bénéficiaire non désigné
                        </span>
                      )}
                    </div>
                  </td>
                  <td className={styles.colStatut}>
                    <div className={styles.badgeStack}>
                      {getStatutBadge(statutAffiche(req))}
                      {getPaymentStatusBadge(req)}
                      {getVisaBadge(req)}
                    </div>
                  </td>
                  {showValidationColumns && (
                    <td className={styles.colAutorisateur}>
                      {(req as any).validateur
                        ? `${(req as any).validateur.prenom || ''} ${(req as any).validateur.nom || ''}`.trim() || '—'
                        : '—'}
                    </td>
                  )}
                  {showValidationColumns && (
                    <td className={`${styles.colViseur} ${(req as any).approbateur ? '' : styles.missingViseur}`}>
                      {(req as any).approbateur
                        ? `${(req as any).approbateur.prenom || ''} ${(req as any).approbateur.nom || ''}`.trim() || '—'
                        : 'En attente'}
                    </td>
                  )}
                  <td className={styles.colActions}>
                    <div className={styles.actions}>
                      <button
                        type="button"
                        onClick={(event) => {
                          event.preventDefault()
                          event.stopPropagation()
                          viewDetails(req)
                        }}
                        className={`${styles.viewBtn} ${styles.actionIconBtn}`}
                        title="Voir les détails"
                        aria-label="Voir les détails"
                      >
                        <Search size={16} />
                      </button>
                      <MenuActionsLigne
                        libelle={`Autres actions sur la réquisition ${req.numero_requisition}`}
                        items={[
                          ...((req as any).annexe?.id
                            ? [{
                                cle: 'annexe',
                                libelle: 'Voir la pièce jointe',
                                icone: <Paperclip size={15} />,
                                onSelect: () => { void openRequisitionAnnexe((req as any).annexe) },
                              }]
                            : []),
                          ...(canDupliquer
                            ? [{
                                cle: 'dupliquer',
                                libelle: 'Dupliquer et modifier',
                                icone: <Copy size={15} />,
                                onSelect: () => dupliquerRequisition(req),
                              }]
                            : []),
                          {
                            cle: 'imprimer',
                            libelle: 'Imprimer la réquisition',
                            icone: <Printer size={15} />,
                            onSelect: () => printRequisition(req),
                          },
                          {
                            cle: 'telecharger',
                            libelle: 'Télécharger en PDF',
                            icone: <Download size={15} />,
                            onSelect: () => downloadRequisition(req),
                          },
                          ...(canSubmitExamen
                            ? [{
                                cle: 'examen',
                                libelle: "Soumettre à l'examen",
                                icone: <Send size={15} />,
                                onSelect: () => handleSubmitRequisitionExamen(req),
                              }]
                            : []),
                          ...(canDeleteRequisition(req)
                            ? [{
                                cle: 'supprimer',
                                libelle: 'Supprimer la réquisition',
                                icone: <Trash2 size={15} />,
                                onSelect: () => handleDeleteRequisition(req),
                                destructive: true,
                              }]
                            : []),
                        ]}
                      />
                    </div>
                  </td>
                </tr>
              )
            })
            )}
          </tbody>
        </table>
      </div>

      <div className={styles.mobileCards}>
        {paginatedRequisitions.length === 0 ? (
          <div className={styles.emptyCards}>
            <Inbox size={32} className={styles.emptyIcon} />
            <span>Aucune réquisition trouvée</span>
          </div>
        ) : (
          paginatedRequisitions.map((req) => {
            const canSubmitExamen = canSubmitRequisitionExamen(req)
            return (
            <div
              key={`card-${req.id}`}
              className={styles.card}
              data-statut={String((req as any).status ?? req.statut ?? '').toLowerCase()}
              role="button"
              tabIndex={0}
              onClick={() => viewDetails(req)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault()
                  viewDetails(req)
                }
              }}
            >
              <div className={styles.cardHeader}>
                <div>
                  <div className={styles.cardTitle}>{req.objet}</div>
                  <div className={styles.cardSub}>
                    {req.demandeur ? `${req.demandeur.prenom} ${req.demandeur.nom}` : 'N/A'}
                  </div>
                </div>
                <div className={styles.cardHeaderRight}>
                  <div className={styles.cardAmount}>{formatCurrency(req.montant_total)}</div>
                  <div className={styles.cardSelect}>
                    <input
                      type="checkbox"
                      checked={selectedIds.includes(String(req.id))}
                      onChange={() => toggleSelectRequisition(String(req.id))}
                      onClick={(e) => e.stopPropagation()}
                      disabled={!canSelectRequisition(req)}
                      aria-label={`Sélectionner la réquisition ${req.numero_requisition}`}
                    />
                  </div>
                </div>
              </div>

              <div className={styles.cardBody}>
                <div className={styles.cardGrid}>
                  <div>
                    <div className={styles.cardLabel}>Numéro</div>
                    <div className={styles.cardValue}>{req.numero_requisition}</div>
                  </div>
                  <div>
                    <div className={styles.cardLabel}>Date</div>
                    <div className={styles.cardValue}>{format(new Date(req.created_at), 'dd/MM/yyyy')}</div>
                  </div>
                  <div>
                    <div className={styles.cardLabel}>Type</div>
                    <div className={styles.cardValue}>
                      {(req as any).a_valoir ? 'À valoir' : 'Standard'}
                      {partieAValoir(req) != null && ` (${formatCurrency(partieAValoir(req) ?? 0)})`}
                    </div>
                  </div>
                  <div>
                    <div className={styles.cardLabel}>Statut</div>
                    <div className={styles.cardValue}>{getStatutBadge(statutAffiche(req))}</div>
                  </div>
                </div>
                <div className={styles.cardBadges}>
                  {getPaymentStatusBadge(req)}
                  {getVisaBadge(req)}
                </div>
              </div>

              <div className={styles.cardFooter}>
                <span className={styles.cardHint}>Touchez pour voir le détail</span>
                {canSubmitExamen && (
                  <button
                    type="button"
                    className={styles.cardActionBtn}
                    onClick={(event) => {
                      event.preventDefault()
                      event.stopPropagation()
                      handleSubmitRequisitionExamen(req)
                    }}
                  >
                    Soumettre à l'examen
                  </button>
                )}
                {canDeleteRequisition(req) && (
                  <button
                    type="button"
                    className={`${styles.cardActionBtn} ${styles.cardActionDanger}`}
                    onClick={(event) => {
                      event.preventDefault()
                      event.stopPropagation()
                      handleDeleteRequisition(req)
                    }}
                  >
                    Supprimer
                  </button>
                )}
                <span className={styles.cardChevron}>›</span>
              </div>
            </div>
          )})
        )}
      </div>

      </>)}

      {requisitionAModifier && (
        <RequisitionEditModal
          requisition={requisitionAModifier}
          utilisateurId={user?.id}
          onClose={() => setRequisitionAModifier(null)}
          onSaved={async () => {
            await loadData()
            // La fiche ouverte doit montrer la version corrigée, pas celle
            // qu'on vient de remplacer.
            if (selectedRequisition) await viewDetails(selectedRequisition)
          }}
        />
      )}

      {showDetailModal && selectedRequisition && (
        <div className={`${styles.modal} ${styles.detailModalOverlay}`}>
          <div className={`${styles.modalContent} ${styles.detailModalContent}`}>
            <div className={styles.modalHeader}>
              <h2>Détails de la réquisition {selectedRequisition.numero_requisition}</h2>
              <div className={styles.modalHeaderActions}>
                {(() => {
                  const statutFiche = String((selectedRequisition as any).status ?? (selectedRequisition as any).statut ?? '')
                  const payable = ['APPROUVEE', 'EN_DECAISSEMENT', 'PAYEE'].includes(statutFiche.toUpperCase())
                  const progressif = Boolean((selectedRequisition as any).decaissement_progressif)
                  const actions: ActionEnTete[] = []
                  // Corriger : chacune existe pour une pièce que le verrou protège,
                  // validée ou payée ; le composant sait quand elle s'applique.
                  if (correctionsDisponibles.poste) {
                    actions.push({ cle: 'poste', libelle: 'Corriger le poste budgétaire', icone: <ArrowRightLeft size={15} />, onSelect: () => ouvrirCorrection('poste'), description: 'Même payée' })
                  }
                  if (correctionsDisponibles.activite) {
                    actions.push({
                      cle: 'activite',
                      libelle: selectedRequisition.project_activity_id ? "Changer l'activité" : 'Rattacher à une activité',
                      icone: <FolderKanban size={15} />,
                      onSelect: () => ouvrirCorrection('activite'),
                      description: 'Même payée',
                    })
                  }
                  if (!progressif && correctionsDisponibles.canal) {
                    actions.push({ cle: 'canal', libelle: 'Changer le canal de paiement', icone: <Landmark size={15} />, onSelect: () => ouvrirCorrection('canal'), description: 'Tant que rien n’est payé' })
                  }
                  if (correctionsDisponibles.compte) {
                    actions.push({ cle: 'compte', libelle: 'Changer le compte bancaire', icone: <ArrowRightLeft size={15} />, onSelect: () => ouvrirCorrection('compte'), description: "D'un volet qui n'a rien décaissé" })
                  }
                  // Documents : un trait les sépare des corrections.
                  if (payable) {
                    actions.push({
                      cle: 'rapport',
                      libelle: 'Rapport de décaissement',
                      icone: rapportDecaissementEnCours ? <Loader2 size={15} className={styles.spin} /> : <Printer size={15} />,
                      onSelect: () => void imprimerRapportDecaissement(selectedRequisition),
                      disabled: rapportDecaissementEnCours,
                      description: 'Ce qui est sorti, ce qui reste, les justificatifs attendus',
                      separateurAvant: actions.length > 0,
                    })
                  }
                  if (canDupliquer) {
                    actions.push({
                      cle: 'dupliquer',
                      libelle: 'Dupliquer et modifier',
                      icone: <Copy size={15} />,
                      onSelect: () => dupliquerRequisition(selectedRequisition),
                      description: 'Nouvelle réquisition pré-remplie avec celle-ci',
                      separateurAvant: actions.length > 0 && !payable,
                    })
                  }
                  return (
                    <>
                      {/* Le bouton ne disparaît plus sur une pièce close : le
                          bénéficiaire, souvent inconnu au départ, s'y renseigne
                          encore. La modale n'ouvre alors que ce champ — le reste est
                          ce que les validateurs ont signé. */}
                      <button
                        type="button"
                        className={styles.editReqBtn}
                        onClick={() => setRequisitionAModifier(selectedRequisition)}
                      >
                        <Pencil size={14} aria-hidden="true" />
                        {peutModifierRequisition(selectedRequisition as any, user?.id)
                          ? 'Modifier'
                          : 'Bénéficiaire'}
                      </button>
                      <RowActionsMenu
                        items={actions}
                        libelle={`Actions sur la réquisition ${selectedRequisition.numero_requisition}`}
                        libelleDeclencheur="Actions"
                      />
                      {/* Sans bouton propre : ouvertes depuis le menu, elles gardent leurs règles. */}
                      <ReimputationBudgetaire
                        requisitionId={String(selectedRequisition.id)}
                        lignes={selectedLignes}
                        onReimpute={() => void viewDetails(selectedRequisition)}
                        declenchement={ouvertures.poste}
                        onDisponible={signalerCorrection('poste')}
                      />
                      <RattachementActivite
                        requisitionId={String(selectedRequisition.id)}
                        projetActuelId={selectedRequisition.project_activity_id}
                        onChange={(projetId) => {
                          void viewDetails({ ...selectedRequisition, project_activity_id: projetId } as Requisition)
                          void refetchRequisitions()
                        }}
                        declenchement={ouvertures.activite}
                        onDisponible={signalerCorrection('activite')}
                      />
                      {/* Une réquisition à décaissement progressif porte le changement
                          de canal dans son plan, où il reste ouvert entre deux tranches. */}
                      {!progressif && (
                        <ChangementCanalPaiement
                          requisitionId={String(selectedRequisition.id)}
                          statut={statutFiche}
                          modeActuel={String(selectedRequisition.mode_paiement || '')}
                          compteActuelId={(selectedRequisition as any).compte_bancaire_id ?? null}
                          comptesBancaires={comptesBancaires}
                          onChange={(canal) => {
                            const corrigee = { ...selectedRequisition, ...canal } as Requisition
                            void viewDetails(corrigee)
                            void refetchRequisitions()
                          }}
                          declenchement={ouvertures.canal}
                          onDisponible={signalerCorrection('canal')}
                        />
                      )}
                      <ChangementCompteVolet
                        requisitionId={String(selectedRequisition.id)}
                        statut={statutFiche}
                        lignes={selectedLignes}
                        comptesBancaires={comptesBancaires}
                        onChange={() => {
                          void viewDetails(selectedRequisition)
                          void refetchRequisitions()
                        }}
                        declenchement={ouvertures.compte}
                        onDisponible={signalerCorrection('compte')}
                      />
                    </>
                  )
                })()}
                <button onClick={() => setShowDetailModal(false)} className={styles.closeBtn} aria-label="Fermer la fiche"><X size={18} aria-hidden="true" /></button>
              </div>
            </div>

            <div className={styles.detailContent}>
              <ReunionsImputees
                key={String(selectedRequisition.id)}
                requisitionId={String(selectedRequisition.id)}
                onChange={() => {
                  void viewDetails(selectedRequisition)
                  void refetchRequisitions()
                }}
              />
              <div className={`${styles.detailSection} ${styles.detailSectionSuccess}`}>
                <h3>Traçabilité et Responsabilité</h3>
                <div className={styles.detailGrid}>
                  <div className={styles.detailItem}>
                    <label>Demandeur</label>
                    <p><strong>{selectedRequisitionUsers.demandeur ? `${selectedRequisitionUsers.demandeur.prenom} ${selectedRequisitionUsers.demandeur.nom}` : 'Non disponible'}</strong></p>
                  </div>
                  <div className={styles.detailItem}>
                    <label>Date de la demande</label>
                    <p>{format(new Date(selectedRequisition.created_at), 'dd/MM/yyyy à HH:mm')}</p>
                  </div>
                  {((selectedRequisition as any).validee_par || (selectedRequisition as any).approuvee_par) && (
                    <>
                      <div className={styles.detailItem}>
                        <label>Validation 1/2</label>
                        <p><strong>
                          {selectedRequisitionUsers.validateur
                            ? `${selectedRequisitionUsers.validateur.prenom} ${selectedRequisitionUsers.validateur.nom}`
                            : 'Non disponible'}
                        </strong></p>
                      </div>
                      <div className={styles.detailItem}>
                        <label>Date d'autorisation</label>
                        <p>
                          {(selectedRequisition as any).validee_le
                            ? format(new Date((selectedRequisition as any).validee_le), 'dd/MM/yyyy à HH:mm')
                            : 'En attente'}
                        </p>
                      </div>
                      <div className={styles.detailItem}>
                        <label>Validation 2/2</label>
                        <p><strong>
                      {selectedRequisitionUsers.approbateur
                            ? `${selectedRequisitionUsers.approbateur.prenom} ${selectedRequisitionUsers.approbateur.nom}`
                            : 'En attente'}
                        </strong></p>
                      </div>
                      <div className={styles.detailItem}>
                        <label>Date de visa</label>
                        <p>
                          {(selectedRequisition as any).approuvee_le
                            ? format(new Date((selectedRequisition as any).approuvee_le), 'dd/MM/yyyy à HH:mm')
                            : 'En attente'}
                        </p>
                      </div>
                    </>
                  )}
                  <div className={styles.detailItem}>
                    <label>Statut actuel</label>
                    <div className={styles.badgeStack}>
                      {getStatutBadge(statutAffiche(selectedRequisition))}
                      {getPaymentStatusBadge(selectedRequisition)}
                    </div>
                  </div>
                  {selectedRequisition.annexe?.id && (
                    <div className={styles.detailItem}>
                      <label>Pièce jointe</label>
                      <button
                        className={styles.viewBtn}
                        type="button"
                        onClick={async (event) => {
                          event.preventDefault()
                          event.stopPropagation()
                          await openRequisitionAnnexe(selectedRequisition.annexe)
                        }}
                      >
                        <Eye size={15} aria-hidden="true" />Voir la pièce jointe
                      </button>
                    </div>
                  )}
                </div>
              </div>

              {(selectedRequisition as any).decaissement_progressif && (
                <PlanDecaissement
                  requisition={selectedRequisition}
                  currentUserId={user?.id}
                  canAuthorize={hasPermission('can_authorize_disbursement')}
                  isAdmin={isAdmin}
                  onChanged={() => refetchRequisitions()}
                  onCanalChange={(canal) => {
                    // Les volets mémorisés décrivent l'ancien canal : on les
                    // écarte, le plan les relit des lignes rechargées.
                    const corrigee = { ...selectedRequisition, ...canal, volets_reglement: undefined } as Requisition
                    void viewDetails(corrigee)
                    void refetchRequisitions()
                  }}
                />
              )}

              <div className={styles.detailSection}>
                <h3>Informations générales</h3>
                <div className={styles.detailGrid}>
                  <div className={styles.detailItem}>
                    <label>Numéro</label>
                    <p><strong>{selectedRequisition.numero_requisition}</strong></p>
                  </div>
                  <div className={styles.detailItem}>
                    <label>Objet</label>
                    <p>{selectedRequisition.objet}</p>
                  </div>
                  <div className={styles.detailItem}>
                    <label>Mode de paiement</label>
                    <p>
                      {/* `mixte` ne vient jamais d'une saisie : le serveur le pose
                          quand les lignes ne s'accordent pas. Le détail des volets
                          dit alors d'où sort réellement l'argent. */}
                      {String(selectedRequisition.mode_paiement) === MODE_PAIEMENT_MIXTE && 'Mixte'}
                      {selectedRequisition.mode_paiement === 'cash' && 'Caisse'}
                      {selectedRequisition.mode_paiement === 'mobile_money' && 'Mobile Money'}
                      {selectedRequisition.mode_paiement === 'card' && 'Carte (Visa)'}
                      {selectedRequisition.mode_paiement === 'virement' && 'Opération bancaire'}
                    </p>
                    {Array.isArray((selectedRequisition as any).volets_reglement) &&
                      (selectedRequisition as any).volets_reglement.length > 1 && (
                        <ul className={styles.voletsDetailList}>
                          {(selectedRequisition as any).volets_reglement.map((volet: any, index: number) => (
                            <li key={`${volet.mode_paiement}-${volet.compte_bancaire_id ?? 'caisse'}-${index}`}>
                              <span>
                                {libelleModePaiement(volet.mode_paiement)}
                                {volet.mode_paiement === 'virement' &&
                                  ` · ${libelleCompteBancaire(volet.compte_bancaire_id ?? null)}`}
                              </span>
                              <strong>{formatCurrency(volet.montant_total)}</strong>
                            </li>
                          ))}
                        </ul>
                      )}
                  </div>
                  <div className={styles.detailItem}>
                    <label>Montant total</label>
                    <p><strong className={styles.detailAmount}>{formatCurrency(selectedRequisition.montant_total)}</strong></p>
                  </div>
                  {detailPartiel && (
                    <div className={styles.detailItem}>
                      <label>À valoir</label>
                      <p>
                        <strong>{formatCurrency(detailAValoir)}</strong>
                        {selectedRequisition.instance_beneficiaire && ` · ${selectedRequisition.instance_beneficiaire}`}
                      </p>
                    </div>
                  )}
                </div>
              </div>

              <div className={styles.detailSection}>
                <h3>Snapshot budgétaire à la demande</h3>
                <BudgetDecisionTable
                  lines={selectedLignesList}
                  requestedAmount={selectedRequisition.montant_total}
                  emptyLabel="Aucun poste budgétaire rattaché à cette réquisition."
                />
              </div>

              <div className={styles.detailSection}>
                <h3>Lignes de dépense</h3>
                <div className={styles.detailTableWrap}>
                  <table className={styles.detailTable}>
                    <thead>
                      <tr>
                        <th>Poste budgétaire</th>
                        <th>Description</th>
                        <th className={styles.numCell}>Qté</th>
                        <th className={styles.numCell}>Prix unitaire</th>
                        <th className={styles.numCell}>Total</th>
                        {detailPartiel && <th className={styles.numCell}>À valoir</th>}
                      </tr>
                    </thead>
                    <tbody>
                      {selectedLignesList.map((ligne) => (
                        <tr key={ligne.id}>
                          <td><span className={styles.rubriqueTag}>{getLignePosteLabel(ligne)}</span></td>
                          <td>{ligne.description}</td>
                          <td className={styles.numCell}>{ligne.quantite}</td>
                          <td className={styles.numCell}>{formatCurrency(ligne.montant_unitaire)}</td>
                          <td className={styles.numCell}><strong>{formatCurrency(ligne.montant_total)}</strong></td>
                          {detailPartiel && <td className={styles.numCell}>{partLigne(ligne) > 0 ? <>{pourcentageLigne(ligne)} <strong>{formatCurrency(partLigne(ligne))}</strong></> : '—'}</td>}
                        </tr>
                      ))}
                    </tbody>
                    <tfoot>
                      <tr>
                        <td colSpan={4} className={`${styles.numCell} ${styles.totalLabel}`}>Total général</td>
                        <td className={styles.numCell}><strong className={styles.detailAmount}>{formatCurrency(selectedRequisition.montant_total)}</strong></td>
                        {detailPartiel && <td className={styles.numCell}><strong>{formatCurrency(detailAValoir)}</strong></td>}
                      </tr>
                    </tfoot>
                  </table>
                </div>
              </div>

              {String((selectedRequisition as any).examen_status || '').toUpperCase() === 'REJETE' && (
                <div className={`${styles.detailSection} ${styles.detailSectionDanger}`}>
                  <h3>Rejetée à l'examen</h3>
                  <p>{(selectedRequisition as any).examen_commentaire || 'Aucun motif saisi.'}</p>
                </div>
              )}

              {selectedRequisition.motif_rejet && (
                <div className={`${styles.detailSection} ${styles.detailSectionDanger}`}>
                  <h3>Motif du rejet</h3>
                  <p>{selectedRequisition.motif_rejet}</p>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {editDossierId && (
        <div className={styles.modal}>
          <div className={styles.modalContent}>
            <div className={styles.modalHeader}>
              <h3>Modifier la description du dossier</h3>
              <button type="button" className={styles.closeBtn} onClick={closeEditDossier} aria-label="Fermer">
                <X size={18} aria-hidden="true" />
              </button>
            </div>
            <textarea
              className={styles.textarea}
              rows={4}
              value={editDossierDescription}
              onChange={(event) => setEditDossierDescription(event.target.value)}
              placeholder="Ajouter une description..."
            />
            <div className={styles.modalActions}>
              <button type="button" className={styles.secondaryBtn} onClick={closeEditDossier}>
                Annuler
              </button>
              <button type="button" className={styles.primaryBtn} onClick={handleUpdateDossierDescription}>
                Enregistrer
              </button>
            </div>
          </div>
        </div>
      )}

      {notification.show && (
        <div className={styles.notificationOverlay}>
          <div className={`${styles.notificationBox} ${notification.type === 'success' ? styles.notificationSuccess : styles.notificationError}`}>
            <div className={styles.notificationHeader}>
              <div className={styles.notificationIcon} aria-hidden="true">
                {notification.type === 'success' ? <CheckCircle2 size={20} /> : <X size={20} />}
              </div>
              <h3>{notification.title}</h3>
            </div>
            <p className={styles.notificationMessage}>{notification.message}</p>
            <button
              onClick={() => setNotification({ ...notification, show: false })}
              className={styles.notificationBtn}
            >
              OK
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

import React, { useState, useEffect, useMemo, useCallback, useId, useRef } from 'react'
import { format, subMonths } from 'date-fns'
import { AlertTriangle, Lock, Unlock, Check, ListFilter, Loader2, Search, SearchX } from 'lucide-react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { apiRequest } from '../lib/apiClient'
import { ExpertComptable, ModePaiement, NatureMouvement, TypeClient, Service } from '../types'
import { toNumber } from '../utils/amount'
import { TYPE_CLIENT_LABELS, estTypeClientExpert, libelleNomClient, typeClientDemandeLeSexe } from '../utils/encaissementHelpers'
import type { ProjetActivite } from '../api/projetsActivites'
import type { CompteBancaire } from '../types/banque'
import { uploadEncaissementPiece } from '../api/encaissementPieces'
import { listCaisses, type Caisse } from '../api/caisses'
import { listerNotesImpayees } from '../api/creances'
import { listEncaissementTarifs, type EncaissementTarif } from '../api/encaissementTarifs'
import { listRecettesAIdentifier, type RecetteAIdentifier } from '../api/recettesAIdentifier'
import { usePermissions } from '../hooks/usePermissions'
import NotesImpayeesPanel, { type CiblePayeur } from './NotesImpayeesPanel'
import { useTreeBranchReveal } from '../hooks/useTreeBranchReveal'
import { useConfirm } from '../contexts/ConfirmContext'
import OrganisationAutocomplete, {
  ORGANISATION_OTHER_VALUE,
  type OrganisationAutocompleteValue,
} from './OrganisationAutocomplete'
import { libelleCompteBancaire } from '../utils/compteBancaire'
import styles from '../pages/Encaissements.module.css'

interface EncaissementFormProps {
  user: any
  services: Service[]
  projetsActivites: ProjetActivite[]
  comptesBancaires: CompteBancaire[]
  comptesBancairesLoading: boolean
  isCashClosed: boolean
  tauxChange: number
  libellePresets: string[]
  budgetTree: any[]
  /** Année du budget dont viennent les postes : l'exercice proposé pour la note. */
  anneeBudget?: number | null
  onClose: () => void
  onSuccess: (message: string, details?: string) => void
  onError: (title: string, message: string, details?: string) => void
  onProformaCreated: (numero: string, montant: number) => void
  loadData: () => Promise<void>
  loadBudgetLines: (serviceId: number | null) => Promise<void>
  variant?: 'modal' | 'page'
  formId?: string
  destinationContext?: {
    canal: 'CAISSE' | 'BANQUE'
    compteBancaireId: string | null
    /** Caisse imposée par l'espace Caisse (canal CAISSE). */
    caisseId?: number | null
    label: string
  }
}

const LIMITE_RECHERCHE_EC = 20
const MIN_RECHERCHE_EC = 2

const SEXES = [
  { value: 'M', libelle: 'Masculin' },
  { value: 'F', libelle: 'Féminin' },
] as const

const CANAUX = [
  { value: 'CAISSE', libelle: 'Caisse' },
  { value: 'BANQUE', libelle: 'Banque' },
] as const

type DestinationLock = {
  canal: 'CAISSE' | 'BANQUE'
  compteBancaireId: string | null
  devise: 'USD' | 'CDF'
}

const destinationStorageKey = (user: any) => {
  const identity = `${user?.organisation_id ?? 'organisation'}:${user?.id ?? user?.email ?? 'session'}`
  return `onec.encaissements.destination.${encodeURIComponent(String(identity))}`
}

const readDestinationLock = (user: any): DestinationLock | null => {
  if (typeof window === 'undefined') return null
  try {
    const raw = window.sessionStorage.getItem(destinationStorageKey(user))
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<DestinationLock>
    if (parsed.canal === 'CAISSE') {
      return { canal: 'CAISSE', compteBancaireId: null, devise: 'USD' }
    }
    if (
      parsed.canal === 'BANQUE' &&
      parsed.compteBancaireId !== null &&
      parsed.compteBancaireId !== undefined &&
      (parsed.devise === 'USD' || parsed.devise === 'CDF')
    ) {
      return {
        canal: 'BANQUE',
        compteBancaireId: String(parsed.compteBancaireId),
        devise: parsed.devise,
      }
    }
  } catch {
    // Un stockage indisponible ou une ancienne valeur illisible ne doit jamais
    // empêcher l'ouverture du formulaire.
  }
  return null
}

const saveDestinationLock = (user: any, destination: DestinationLock): boolean => {
  try {
    window.sessionStorage.setItem(destinationStorageKey(user), JSON.stringify(destination))
    return true
  } catch {
    return false
  }
}

const removeDestinationLock = (user: any) => {
  try {
    window.sessionStorage.removeItem(destinationStorageKey(user))
  } catch {
    // L'état React reste déverrouillé même si le navigateur refuse le stockage.
  }
}

const roundMoney = (value: number): number => {
  return Math.round((value + Number.EPSILON) * 100) / 100
}

const formatCurrency = (amount: string | number | null | undefined) => {
  return new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'USD' }).format(toNumber(amount))
}

const normalizeDecimalInput = (value: string) => {
  const normalized = value.replace(/,/g, '.').replace(/[^\d.]/g, '')
  const [integerPart, ...decimalParts] = normalized.split('.')
  return decimalParts.length === 0 ? integerPart : `${integerPart}.${decimalParts.join('')}`
}

type ArticleDraft = {
  libelle: string
  quantite: string
  prix_unitaire: string
  /** Poste imposé par le tarif reconnu, s'il en impose un. */
  budget_poste_id?: number | null
  /** L'utilisateur a demandé à sortir du prix tarifé sur CETTE ligne. */
  force?: boolean
  /** Le poste a été choisi à la main sur la ligne (aucun tarif ne l'impose). */
  poste_manuel?: boolean
  /** Payé sur cette ligne, en USD (unité de la note), tel que la caisse l'a tapé. */
  paye?: string
}

/** Clé de reconnaissance d'un libellé : mêmes règles que le serveur
 *  (minuscules, espaces resserrés), sans quoi l'écran et lui ne
 *  reconnaîtraient pas les mêmes lignes. */
const normaliserLibelle = (valeur: string) => valeur.trim().replace(/\s+/g, ' ').toLowerCase()

// Même liste que le serveur (`ROLES_ANTIDATAGE_BANQUE`, app/core/horodatage.py).
const ROLES_ANTIDATAGE_BANQUE = ['caissier', 'admin', 'rapporteur']

export default function EncaissementForm({
  user,
  services,
  projetsActivites,
  comptesBancaires,
  comptesBancairesLoading,
  isCashClosed,
  tauxChange: tauxChangeParametres,
  libellePresets,
  budgetTree,
  anneeBudget,
  onClose,
  onSuccess,
  onError,
  onProformaCreated,
  loadData,
  loadBudgetLines,
  variant = 'modal',
  formId = 'encaissement-form',
  destinationContext,
}: EncaissementFormProps) {
  const roleUtilisateur = String(user?.role || '').toLowerCase()
  const [destinationLock, setDestinationLock] = useState<DestinationLock | null>(
    () => readDestinationLock(user),
  )
  const [formData, setFormData] = useState(() => {
    const lockedDestination = readDestinationLock(user)
    const initialCanal = destinationContext?.canal || lockedDestination?.canal || 'CAISSE'
    const lockedBank = initialCanal === 'BANQUE'
    const initialCompte = destinationContext?.compteBancaireId || (lockedBank ? lockedDestination?.compteBancaireId || '' : '')
    return {
      type_client: 'expert_comptable' as TypeClient,
      expert_comptable_id: '',
      client_nom: '',
      libelle: '',
      description: '',
      devise_perception: lockedBank ? (lockedDestination?.devise || 'USD') : 'USD',
      montant: '',
      montant_paye: '',
      canal: initialCanal as 'CAISSE' | 'BANQUE',
      compte_bancaire_id: initialCompte,
      mode_paiement: (lockedBank ? 'virement' : 'cash') as ModePaiement,
      reference: '',
      date_encaissement: format(new Date(), 'yyyy-MM-dd'),
      budget_poste_id: '',
      service_id: '',
      project_activity_id: '',
      nature_mouvement: 'BUDGETAIRE' as NatureMouvement,
      // Renseignés uniquement pour un fonds de tiers : de qui vient l'argent, et
      // pour qui il est gardé.
      ft_tiers_selection: null as OrganisationAutocompleteValue,
      ft_tiers_nom_libre: '',
      ft_payeur_origine: '',
      ft_motif: '',
      ft_reference: '',
    }
  })
  // L'exercice de la note d'un membre. Le Tableau et la situation des notes s'y
  // fient ; sans lui, ils retiennent l'année de la date, et une cotisation 2026
  // saisie en janvier 2027 compterait pour 2027. Vide tant que rien n'est choisi :
  // l'année du budget des postes (voir `exercicePropose`).
  const [exerciceChoisi, setExerciceChoisi] = useState('')
  const contextLocked = Boolean(destinationContext)
  // La caisse qui reçoit l'argent : imposée par l'espace Caisse, sinon choisie
  // (la caisse par défaut d'abord). Le serveur retombe sur la caisse par défaut
  // si rien n'est envoyé.
  const [caisses, setCaisses] = useState<Caisse[]>([])
  const [caisseChoisie, setCaisseChoisie] = useState<string>(
    destinationContext?.caisseId ? String(destinationContext.caisseId) : '',
  )
  useEffect(() => {
    let actif = true
    listCaisses()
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
  // Antidater un encaissement revient à en réécrire la chronologie. Le super
  // administrateur le peut sans limite ; le caissier, l'administrateur et le
  // rapporteur, sur banque seulement et
  // jusqu'à un mois en arrière, car un versement est souvent connu après coup.
  // La caisse reste au jour. Le serveur applique la même règle et refuse le reste.
  const aujourdHui = format(new Date(), 'yyyy-MM-dd')
  const antidatageIllimite = roleUtilisateur === 'super_admin'
  const antidatageBanque =
    ROLES_ANTIDATAGE_BANQUE.includes(roleUtilisateur) && formData.canal === 'BANQUE'
  const peutAntidater = antidatageIllimite || antidatageBanque
  const dateMinimale = antidatageBanque ? format(subMonths(new Date(), 1), 'yyyy-MM-dd') : undefined
  // Repasser sur la caisse remet la date au jour : sinon le champ, désactivé,
  // garderait une date passée que le serveur refuserait.
  useEffect(() => {
    if (!peutAntidater && formData.date_encaissement !== aujourdHui) {
      setFormData(prev => ({ ...prev, date_encaissement: aujourdHui }))
    }
  }, [peutAntidater, formData.date_encaissement, aujourdHui])
  const [articles, setArticles] = useState<ArticleDraft[]>([
    { libelle: '', quantite: '1', prix_unitaire: '' },
  ])
  // Tarifs actifs : ce qu'un libellé connu vaut, et où il s'impute. Le serveur
  // les impose de son côté ; ici ils évitent la frappe et annoncent le verrou.
  const [tarifs, setTarifs] = useState<EncaissementTarif[]>([])
  // Forcer un prix tarifé est réservé à qui règle les tarifs — le serveur
  // applique la même règle, l'écran ne fait que la montrer.
  const { hasPermission } = usePermissions()
  const confirm = useConfirm()
  const peutForcerTarif = hasPermission('can_edit_settings')

  const [searchEC, setSearchEC] = useState('')
  const [filteredExperts, setFilteredExperts] = useState<ExpertComptable[]>([])
  const [isSearchingExperts, setIsSearchingExperts] = useState(false)
  const [retourRechercheEC, setRetourRechercheEC] = useState<'court' | 'aucun' | 'erreur' | 'trop' | null>(null)
  const [activeExpertIndex, setActiveExpertIndex] = useState(-1)
  // Distinct des résultats : fermer la liste ne les oublie pas, et une réponse
  // reçue après la sortie du champ attend le retour de l'agent pour s'afficher.
  const [listeExpertsOuverte, setListeExpertsOuverte] = useState(false)
  const listeExpertsVisible = listeExpertsOuverte && filteredExperts.length > 0
  const expertSearchId = useId()
  const expertListboxId = `${expertSearchId}-listbox`
  const expertSearchHelpId = `${expertSearchId}-help`
  const [ftTiersLabel, setFtTiersLabel] = useState('')
  // Référentiel clients (anti-doublons) : suggestions pendant la saisie du nom.
  const [clientId, setClientId] = useState('')
  // Ce que le client sélectionné doit encore, s'il doit quelque chose.
  const [creanceClient, setCreanceClient] = useState<{ reste: number; notes: number } | null>(null)
  // Idem pour un expert-comptable : un expert doit comme un client, et le
  // chemin vers ses notes doit être le même. Sa dette n'accompagne pas la
  // recherche d'experts : elle est lue à la sélection, geste explicite.
  const [creanceExpert, setCreanceExpert] = useState<{ reste: number; notes: number } | null>(null)
  // Le payeur dont on ouvre les notes impayées, s'il y en a un.
  const [payeurAuxNotes, setPayeurAuxNotes] = useState<{ cible: CiblePayeur; libelle: string } | null>(null)
  const [clientEmail, setClientEmail] = useState('')
  const [clientTelephone, setClientTelephone] = useState('')
  const [clientSexe, setClientSexe] = useState('')
  const [clientSuggestions, setClientSuggestions] = useState<any[]>([])
  const [isSearchingClients, setIsSearchingClients] = useState(false)
  const [showClientDropdown, setShowClientDropdown] = useState(false)
  const [activeSubmitAction, setActiveSubmitAction] = useState<'submit' | 'proforma' | null>(null)
  const [budgetSearch, setBudgetSearch] = useState('')
  const [showBudgetDropdown, setShowBudgetDropdown] = useState(false)
  const [expandedBudgetIds, setExpandedBudgetIds] = useState<Set<number>>(() => new Set())
  const [filteredComptes, setFilteredComptes] = useState<CompteBancaire[]>([])
  const [selectedExpert, setSelectedExpert] = useState<ExpertComptable | null>(null)
  const [justificatifs, setJustificatifs] = useState<File[]>([])
  const submitLockRef = useRef(false)
  const isPage = variant === 'page'

  // Identification d'une recette reçue en banque sans payeur connu : la note
  // reprend le versement déjà en banque — même compte, même devise, même mode —
  // et n'y fait rien entrer de plus.
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const identifierId = isPage ? searchParams.get('identifier') : null
  const [recetteSource, setRecetteSource] = useState<RecetteAIdentifier | null>(null)
  // Identifier une recette en francs, c'est reprendre des francs reçus au taux
  // du jour de leur réception : le serveur convertit à ce taux-là, le
  // formulaire aussi, sans quoi le reste dû affiché ne serait pas le vrai.
  const tauxChange = recetteSource?.devise === 'CDF'
    ? toNumber(recetteSource.taux_change_applique) || tauxChangeParametres
    : tauxChangeParametres
  const verrouBanque = contextLocked || destinationLock?.canal === 'BANQUE' || recetteSource !== null
  useEffect(() => {
    if (!identifierId) {
      setRecetteSource(null)
      return
    }
    let annule = false
    listRecettesAIdentifier('ouvertes')
      .then(({ items }) => {
        if (annule) return
        const source = items.find((item) => item.id === identifierId)
        if (!source) {
          onError('Recette introuvable', "Ce versement n'est plus en attente d'identification.")
          return
        }
        // Une recette est reçue sur un compte : elle s'identifie depuis l'espace
        // de ce compte, jamais depuis la caisse ou un autre compte.
        if (
          destinationContext &&
          (destinationContext.canal !== 'BANQUE' ||
            (destinationContext.compteBancaireId &&
              source.compte_bancaire_id &&
              String(source.compte_bancaire_id) !== String(destinationContext.compteBancaireId)))
        ) {
          // Le compte est connu : on ouvre son espace plutôt que de renvoyer
          // l'agent le chercher (ancienne adresse, favori, autre compte choisi).
          if (source.compte_bancaire_id) {
            navigate(
              `/tresorerie/banque/${source.compte_bancaire_id}/encaissements/nouveau?identifier=${source.id}`,
              { replace: true },
            )
            return
          }
          onError(
            'Compte inconnu',
            "Le compte qui a reçu cette recette n'est pas renseigné : identifiez-la depuis l'espace Banque.",
          )
          return
        }
        // Ce qui n'est ni identifié, ni rendu, ni promis au remboursement.
        const montantSaisi = toNumber(source.disponible)
        setRecetteSource(source)
        setFormData(prev => ({
          ...prev,
          canal: 'BANQUE',
          compte_bancaire_id: source.compte_bancaire_id ? String(source.compte_bancaire_id) : '',
          devise_perception: source.devise,
          mode_paiement: (source.mode_paiement || 'virement') as ModePaiement,
          reference: source.reference || prev.reference,
          montant_paye: String(Math.round(montantSaisi * 100) / 100),
        }))
      })
      .catch((e: any) => !annule && onError('Recette introuvable', e?.message || 'Chargement impossible.'))
    return () => {
      annule = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [identifierId])

  // Un encaissement hors budget ou pour compte de tiers alimente la caisse sans
  // rien apporter au budget : le poste budgétaire n'a alors pas de sens et le
  // serveur refuse qu'on en porte un.
  const natureMouvement = formData.nature_mouvement
  const impacteLeBudget = natureMouvement === 'BUDGETAIRE'
  const estFondsDeTiers = natureMouvement === 'FONDS_DE_TIERS'
  // Le sexe n'est demandé que là où il y a une personne derrière le client.
  // Un mouvement de fonds de tiers force type_client à 'autre' : il ne
  // designe personne, la question ne se pose donc pas non plus.
  const demandeLeSexe = !estFondsDeTiers && typeClientDemandeLeSexe(formData.type_client)
  const estSec = formData.type_client === 'sec'
  // « Autre tiers » ouvre un champ de saisie libre à côté du sélecteur.
  const ftTiersLibre = formData.ft_tiers_selection === ORGANISATION_OTHER_VALUE
  // Largeurs de l'affectation comptable : le poste budgétaire disparaît hors
  // budget, les autres champs se redistribuent pour garder des lignes pleines.
  // L'affectation se lit en deux moments : ce qui CONDITIONNE l'imputation (le
  // service borne les rubriques permises) se choisit avant les lignes ; ce que
  // les lignes DÉTERMINENT se lit après elles.
  const colAffectation = { service: styles.col2, centre: styles.col2, projet: styles.col2 }
  const colImputation = impacteLeBudget
    ? { poste: styles.col2, compte: styles.col2, total: styles.col2 }
    : { poste: styles.col2, compte: styles.col3, total: styles.col3 }
  const natureToneClass = natureMouvement === 'FONDS_DE_TIERS'
    ? styles.natureFunds
    : natureMouvement === 'HORS_BUDGET_A_REGULARISER'
      ? styles.natureOutOfBudget
      : styles.natureBudget
  const natureHelpText = natureMouvement === 'FONDS_DE_TIERS'
    ? "Fonds encaissés pour le compte d’un tiers. Ils n’appartiennent pas à l’organisation et ne consomment aucun poste budgétaire."
    : natureMouvement === 'HORS_BUDGET_A_REGULARISER'
      ? 'Recette enregistrée sans imputation budgétaire immédiate. Elle pourra être régularisée et affectée au budget ultérieurement.'
      : 'Recette rattachée au budget de l’organisation. Le client, l’affectation budgétaire, le montant et le paiement seront renseignés dans les sections suivantes.'

  const userServiceIds = useMemo(() => {
    if (user?.service_ids && user.service_ids.length > 0) {
      return user.service_ids.map((id: string | number) => Number(id)).filter(Number.isFinite)
    }
    if (user?.service_id) return [Number(user.service_id)].filter(Number.isFinite)
    return []
  }, [user?.service_ids, user?.service_id])

  const isServiceUser = useMemo(() => {
    return userServiceIds.length > 0 && user?.role !== 'admin' && user?.role !== 'super_admin'
  }, [userServiceIds, user?.role])

  const mustSelectService = useMemo(() => {
    return user?.role !== 'admin' && user?.role !== 'super_admin' && services.length > 0
  }, [user?.role, services.length])

  useEffect(() => {
    let vivant = true
    listEncaissementTarifs(true)
      .then((liste) => {
        if (vivant) setTarifs(liste)
      })
      .catch(() => {
        // Sans tarifs, la saisie reste entièrement libre : c'est le
        // comportement d'avant, pas une panne à signaler au caissier.
        if (vivant) setTarifs([])
      })
    return () => {
      vivant = false
    }
  }, [])

  const tarifParLibelle = useMemo(() => {
    const index = new Map<string, EncaissementTarif>()
    for (const tarif of tarifs) index.set(normaliserLibelle(tarif.libelle), tarif)
    return index
  }, [tarifs])

  const tarifDeLigne = useCallback(
    (article: ArticleDraft) => tarifParLibelle.get(normaliserLibelle(article.libelle || '')),
    [tarifParLibelle],
  )

  /** Les tarifs arrivent après l'ouverture de l'écran. Une ligne tapée pendant
   *  ce court instant doit recevoir son prix et son poste à leur arrivée :
   *  sinon elle se retrouverait verrouillée sur un montant libre que le serveur
   *  refuserait au moment d'enregistrer. */
  useEffect(() => {
    if (tarifParLibelle.size === 0) return
    setArticles((prev) => {
      let changee = false
      const suivant = prev.map((article) => {
        const tarif = tarifParLibelle.get(normaliserLibelle(article.libelle || ''))
        if (!tarif) return article
        // Un tarif sans poste laisse celui que la caisse a choisi sur la ligne.
        const poste = tarif.budget_poste_id ?? article.budget_poste_id ?? null
        const prix =
          tarif.montant !== null && tarif.montant !== undefined && !article.force
            ? String(tarif.montant)
            : article.prix_unitaire
        if (poste === (article.budget_poste_id ?? null) && prix === article.prix_unitaire) return article
        changee = true
        return { ...article, budget_poste_id: poste, prix_unitaire: prix }
      })
      return changee ? suivant : prev
    })
  }, [tarifParLibelle])

  const articleRows = useMemo(() => {
    return articles.map((article) => {
      const quantite = toNumber(article.quantite || 0)
      const prixUnitaire = toNumber(article.prix_unitaire || 0)
      return {
        ...article,
        quantite,
        prixUnitaire,
        montant: roundMoney(quantite * prixUnitaire),
      }
    })
  }, [articles])

  /** Poste que les lignes désignent d'elles-mêmes : celui qui porte le plus
   *  gros montant. Les tarifs renversent l'ordre de saisie — on tape le
   *  libellé et l'imputation suit —, si bien qu'exiger le poste AVANT les
   *  lignes n'a plus de sens quand les lignes le disent déjà. */
  const postePrincipalDesLignes = useMemo(() => {
    const parPoste = new Map<number, number>()
    for (const article of articles) {
      const poste = article.budget_poste_id
      if (!poste) continue
      const quantite = toNumber(article.quantite || 0)
      const prix = toNumber(article.prix_unitaire || 0)
      parPoste.set(poste, (parPoste.get(poste) || 0) + quantite * prix)
    }
    let gagnant: number | null = null
    let meilleur = -1
    for (const [poste, montant] of parPoste) {
      if (montant > meilleur) {
        gagnant = poste
        meilleur = montant
      }
    }
    return gagnant
  }, [articles])

  /** Nombre de postes distincts portés par les lignes. Un reçu peut mêler deux
   *  natures — chaque ligne garde le sien —, mais l'en-tête de l'encaissement
   *  n'en retient qu'un : mieux vaut le dire que de le choisir en silence. */
  const postesDistinctsDesLignes = useMemo(
    () => new Set(articles.map((a) => a.budget_poste_id).filter(Boolean)).size,
    [articles],
  )

  /** Nom du poste que les lignes imposent, pour que l'écran le dise au lieu de
   *  laisser un champ vide sous une étoile d'obligation. */
  const postePrincipalLibelle = useMemo(() => {
    if (!postePrincipalDesLignes) return null
    const tarif = tarifs.find((t) => t.budget_poste_id === postePrincipalDesLignes)
    return tarif?.budget_poste_libelle || null
  }, [postePrincipalDesLignes, tarifs])

  /** Projets que les libellés saisis proposent (seulement ceux encore
   *  actifs). Un seul : il est retenu d'office. Plusieurs : l'écran le dit et
   *  laisse choisir, plutôt que d'en élire un en silence. */
  const projetsProposesParLignes = useMemo(() => {
    const actifs = new Set(projetsActivites.map((p) => String(p.id)))
    const ids = new Set<string>()
    for (const article of articles) {
      const id = tarifDeLigne(article)?.project_activity_id
      if (id && actifs.has(String(id))) ids.add(String(id))
    }
    return [...ids]
  }, [articles, tarifDeLigne, projetsActivites])
  // Un fonds de tiers n'a pas de champ projet à l'écran : rien ne s'y glisse.
  const projetPropose = !estFondsDeTiers && projetsProposesParLignes.length === 1 ? projetsProposesParLignes[0] : ''
  /** Le caissier a choisi le projet lui-même : la proposition ne l'écrase plus. */
  const [projetChoisiALaMain, setProjetChoisiALaMain] = useState(false)

  useEffect(() => {
    if (projetChoisiALaMain) return
    setFormData((prev) =>
      prev.project_activity_id === projetPropose ? prev : { ...prev, project_activity_id: projetPropose },
    )
  }, [projetPropose, projetChoisiALaMain])

  const libelleProjet = (id: string) => {
    const projet = projetsActivites.find((p) => String(p.id) === id)
    return projet ? `${projet.code} - ${projet.libelle}` : ''
  }

  /** Le poste retenu pour l'encaissement : celui que l'agent a choisi, sinon
   *  celui que ses lignes désignent. */
  const postePourEncaissement = useMemo(
    () => (formData.budget_poste_id ? Number(formData.budget_poste_id) : postePrincipalDesLignes),
    [formData.budget_poste_id, postePrincipalDesLignes],
  )

  const montantTotalArticles = useMemo(() => {
    return roundMoney(articleRows.reduce((total, article) => total + article.montant, 0))
  }, [articleRows])

  const validArticleRows = useMemo(() => {
    return articleRows.filter((article) => article.libelle.trim() && article.quantite > 0 && article.prixUnitaire >= 0)
  }, [articleRows])

  const getMontantPayeUSD = useCallback(() => {
    const raw = toNumber(formData.montant_paye || 0)
    if (formData.devise_perception === 'CDF') {
      return tauxChange > 0 ? raw / tauxChange : 0
    }
    return raw
  }, [formData.montant_paye, formData.devise_perception, tauxChange])

  const ligneValide = (row: { libelle: string; quantite: number; prixUnitaire: number }) =>
    !!row.libelle.trim() && row.quantite > 0 && row.prixUnitaire >= 0

  /** Le payé se tape ligne par ligne : la personne dit ce qu'elle règle sur
   *  chaque ligne (50 sur l'une, 260 sur l'autre). En USD, unité de la note. */
  const payesLignes = useMemo(
    () => articles.map((article) => roundMoney(toNumber(article.paye || 0))),
    [articles],
  )

  /** Au moins deux lignes à payer : le payé de chacune part au serveur. */
  const plusieursLignes = useMemo(
    () => articleRows.filter((row) => ligneValide(row) && row.montant > 0).length >= 2,
    [articleRows],
  )

  /** Le montant payé de la note : la somme des lignes, rien d'autre. */
  const montantPayeNoteUSD = useMemo(
    () => roundMoney(articleRows.reduce(
      (total, row, index) => (ligneValide(row) ? total + payesLignes[index] : total),
      0,
    )),
    [articleRows, payesLignes],
  )

  // Le champ « Montant payé » suit les lignes, dans la devise perçue : des
  // francs au taux du jour pour un paiement en francs. Seule exception : une
  // recette bancaire à identifier, dont le montant est déjà connu ; les lignes
  // doivent alors le totaliser.
  useEffect(() => {
    if (recetteSource) return
    const valeur = formData.devise_perception === 'CDF'
      ? roundMoney(montantPayeNoteUSD * tauxChange)
      : montantPayeNoteUSD
    const texte = String(valeur)
    setFormData((prev) => (prev.montant_paye === texte ? prev : { ...prev, montant_paye: texte }))
  }, [montantPayeNoteUSD, formData.devise_perception, tauxChange, recetteSource])

  /** Recette à identifier : ce que les lignes laissent de côté de son montant. */
  const ecartRecette = recetteSource ? roundMoney(getMontantPayeUSD() - montantPayeNoteUSD) : 0

  const saisirPayeLigne = (index: number, valeur: string) => {
    setArticles((prev) => prev.map((article, idx) => (idx === index ? { ...article, paye: valeur } : article)))
  }

  useEffect(() => {
    if (!contextLocked && isCashClosed && formData.canal === 'CAISSE') {
      setFormData((prev) => ({
        ...prev,
        canal: 'BANQUE',
        mode_paiement: 'virement',
        reference: prev.reference || '',
      }))
    }
  }, [contextLocked, isCashClosed, formData.canal])

  // Une caisse fermée invalide un ancien verrou « Caisse ». Le formulaire suit
  // alors la règle métier existante (banque uniquement) et n'annonce jamais un
  // contexte qui ne pourrait pas être enregistré.
  useEffect(() => {
    if (contextLocked || !isCashClosed || destinationLock?.canal !== 'CAISSE') return
    removeDestinationLock(user)
    setDestinationLock(null)
  }, [contextLocked, destinationLock?.canal, isCashClosed, user])

  useEffect(() => {
    // À l'ouverture, le verrou bancaire est déjà dans formData alors que les
    // comptes arrivent encore du serveur. Ne pas l'effacer pendant ce court
    // chargement est ce qui permet de restaurer exactement le compte choisi.
    if (comptesBancairesLoading && formData.canal === 'BANQUE') {
      setFilteredComptes([])
      return
    }
    const contextCompte = destinationContext?.compteBancaireId
      ? comptesBancaires.find((compte) => String(compte.id) === destinationContext.compteBancaireId)
      : null
    const devise = (String(contextCompte?.devise || formData.devise_perception || 'USD').toUpperCase() === 'CDF' ? 'CDF' : 'USD') as 'USD' | 'CDF'
    const next = formData.canal === 'BANQUE'
      ? comptesBancaires.filter(
          (compte) =>
            String(compte.devise || '').toUpperCase() === devise &&
            String(compte.account_type || 'BANK').toUpperCase() === 'BANK'
        )
      : []
    setFilteredComptes(next)

    setFormData((prev) => {
      const selectedStillAvailable = next.some((c) => String(c.id) === String(prev.compte_bancaire_id))
      // Plusieurs comptes éligibles : on impose un choix explicite, se tromper de
      // compte de dépôt ne se rattrape qu'au rapprochement. Un seul : rien à choisir.
      const nextCompteId = contextLocked && destinationContext?.compteBancaireId
        ? (selectedStillAvailable ? destinationContext.compteBancaireId : '')
        : formData.canal !== 'BANQUE'
        ? ''
        : selectedStillAvailable
          ? prev.compte_bancaire_id
          : next.length === 1
            ? String(next[0].id)
            : ''
      return prev.compte_bancaire_id === nextCompteId
        ? prev
        : { ...prev, compte_bancaire_id: nextCompteId }
    })
  }, [
    contextLocked,
    destinationContext?.compteBancaireId,
    formData.devise_perception,
    formData.canal,
    formData.compte_bancaire_id,
    comptesBancaires,
    comptesBancairesLoading,
  ])

  useEffect(() => {
    if (!destinationContext?.compteBancaireId || comptesBancairesLoading) return
    const compte = comptesBancaires.find((item) => String(item.id) === destinationContext.compteBancaireId)
    const devise = String(compte?.devise || '').toUpperCase() === 'CDF' ? 'CDF' : 'USD'
    if (devise && devise !== String(formData.devise_perception || '').toUpperCase()) {
      setFormData((prev) => ({ ...prev, devise_perception: devise }))
    }
  }, [comptesBancaires, comptesBancairesLoading, destinationContext?.compteBancaireId, formData.devise_perception])

  // Si un compte verrouillé a été désactivé, supprimé ou a changé de devise,
  // le verrou est abandonné. Conserver seulement « Banque » dans ce cas serait
  // précisément le raccourci dangereux que cette fonctionnalité doit éviter.
  useEffect(() => {
    if (comptesBancairesLoading || destinationLock?.canal !== 'BANQUE') return
    const compte = comptesBancaires.find(
      (item) => String(item.id) === destinationLock.compteBancaireId,
    )
    const compteValide =
      compte &&
      String(compte.account_type || 'BANK').toUpperCase() === 'BANK' &&
      String(compte.devise || '').toUpperCase() === destinationLock.devise
    if (compteValide) return

    removeDestinationLock(user)
    setDestinationLock(null)
    setFormData((prev) => ({
      ...prev,
      canal: isCashClosed ? 'BANQUE' : 'CAISSE',
      compte_bancaire_id: '',
      mode_paiement: isCashClosed ? 'virement' : 'cash',
      reference: isCashClosed ? prev.reference : '',
    }))
  }, [comptesBancaires, comptesBancairesLoading, destinationLock, isCashClosed, user])

  useEffect(() => {
    if (isServiceUser && userServiceIds.length === 1 && !formData.service_id) {
      setFormData((prev) => ({ ...prev, service_id: String(userServiceIds[0]) }))
    }
  }, [isServiceUser, userServiceIds, formData.service_id])

  useEffect(() => {
    if (mustSelectService && services.length === 1 && !formData.service_id) {
      setFormData((prev) => ({ ...prev, service_id: String(services[0].id) }))
    }
  }, [mustSelectService, services, formData.service_id])

  useEffect(() => {
    const serviceId = formData.service_id ? Number(formData.service_id) : null
    loadBudgetLines(Number.isFinite(serviceId as number) ? serviceId : null)
  }, [formData.service_id, loadBudgetLines])

  useEffect(() => {
    // Une fiche choisie n'est plus à chercher : son libellé reste dans le champ.
    if (!searchEC.trim() || formData.expert_comptable_id) {
      setFilteredExperts([])
      setRetourRechercheEC(null)
      setActiveExpertIndex(-1)
      setIsSearchingExperts(false)
      return
    }
    if (searchEC.trim().length < MIN_RECHERCHE_EC) {
      setFilteredExperts([])
      setRetourRechercheEC('court')
      setActiveExpertIndex(-1)
      setIsSearchingExperts(false)
      return
    }
    // Une réponse lente ne doit pas remplacer celle d'une saisie plus récente.
    let actif = true
    // Ne jamais laisser une ancienne liste cliquable pendant le délai de frappe.
    setFilteredExperts([])
    setRetourRechercheEC(null)
    setActiveExpertIndex(-1)
    setIsSearchingExperts(true)
    // Chaque type ne cherche que ses fiches : une SEC (type_ec 'SEC') n'est
    // proposée qu'en « SEC », un expert-comptable qu'en « Expert-comptable ».
    const typeEc = formData.type_client === 'sec' ? 'SEC' : 'EC'
    const timer = window.setTimeout(async () => {
      try {
        // Inactifs compris : la liste nationale crée ses experts inactifs tant
        // que leur situation n'est pas vérifiée, et ils doivent pouvoir payer.
        // Le badge « Inactif » de la liste signale le cas à la sélection.
        // Une fiche de plus que la liste n'en montre : c'est ce qui dit qu'il en reste.
        const res = await apiRequest<ExpertComptable[]>(
          'GET',
          `/experts-comptables?identite=${encodeURIComponent(searchEC.trim())}&type_ec=${typeEc}&include_inactive=true&limit=${LIMITE_RECHERCHE_EC + 1}`,
        )
        if (!actif) return
        const fiches = Array.isArray(res) ? res : []
        setFilteredExperts(fiches.slice(0, LIMITE_RECHERCHE_EC))
        setActiveExpertIndex(fiches.length > 0 ? 0 : -1)
        setRetourRechercheEC(
          fiches.length === 0 ? 'aucun' : fiches.length > LIMITE_RECHERCHE_EC ? 'trop' : null,
        )
      } catch (error) {
        console.error('Error searching experts:', error)
        if (!actif) return
        setFilteredExperts([])
        setRetourRechercheEC('erreur')
      } finally {
        if (actif) setIsSearchingExperts(false)
      }
    }, 300)
    return () => {
      actif = false
      window.clearTimeout(timer)
    }
  }, [searchEC, formData.type_client, formData.expert_comptable_id])

  // Modifier le champ annule la fiche choisie : le texte affiché et l'expert
  // imputé ne doivent jamais diverger. Effacer repart de zéro, et une frappe à la
  // suite du libellé commence une nouvelle recherche.
  const saisirRechercheEC = (valeur: string) => {
    let prochaineValeur = valeur
    if (formData.expert_comptable_id) {
      setFormData((prev) => ({ ...prev, expert_comptable_id: '' }))
      setSelectedExpert(null)
      setCreanceExpert(null)
      prochaineValeur = valeur.length < searchEC.length
        ? ''
        : valeur.startsWith(searchEC) ? valeur.slice(searchEC.length) : valeur
    }
    setFilteredExperts([])
    setRetourRechercheEC(null)
    setActiveExpertIndex(-1)
    setListeExpertsOuverte(true)
    setSearchEC(prochaineValeur)
  }

  // Au clavier, l'option active reste dans la partie visible de la liste.
  const activerOptionExpert = (index: number) => {
    setActiveExpertIndex(index)
    document.getElementById(`${expertListboxId}-option-${index}`)?.scrollIntoView({ block: 'nearest' })
  }

  const selectExpert = (expert: ExpertComptable) => {
    setFormData((prev) => ({ ...prev, expert_comptable_id: expert.id, client_nom: '' }))
    setSearchEC(`${expert.numero_ordre} - ${expert.nom_denomination}`)
    setSelectedExpert(expert)
    setFilteredExperts([])
    setRetourRechercheEC(null)
    setActiveExpertIndex(-1)
    setListeExpertsOuverte(false)
    setCreanceExpert(null)
    // Sa dette doit être sous les yeux pendant qu'on saisit le montant : c'est
    // là que se décide « encaisser ici » ou « compléter sa note ».
    void (async () => {
      try {
        const res = await listerNotesImpayees({ expert_comptable_id: expert.id, limit: 1 })
        setCreanceExpert(res.nb_notes > 0 ? { reste: res.total_du, notes: res.nb_notes } : null)
      } catch {
        /* La créance est un signalement : son absence ne doit pas bloquer la saisie. */
      }
    })()
  }

  // Nom libre sans fiche : une ancienne note impayée à ce nom (mots dans
  // n'importe quel ordre, sans accents) est signalée comme celle d'un client
  // enregistré — sinon le payeur repartirait avec une seconde note.
  const [creanceNomLibre, setCreanceNomLibre] = useState<{ reste: number; notes: number } | null>(null)
  useEffect(() => {
    if (estTypeClientExpert(formData.type_client)) return
    const term = formData.client_nom.trim()
    if (clientId || term.length < 4) {
      setCreanceNomLibre(null)
      return
    }
    let actif = true
    const timer = window.setTimeout(async () => {
      try {
        const res = await listerNotesImpayees({ mots: term, limit: 1 })
        if (actif) setCreanceNomLibre(res.nb_notes > 0 ? { reste: res.total_du, notes: res.nb_notes } : null)
      } catch {
        /* La créance est un signalement : son absence ne doit pas bloquer la saisie. */
      }
    }, 400)
    return () => {
      actif = false
      window.clearTimeout(timer)
    }
  }, [formData.client_nom, formData.type_client, clientId])

  // Recherche de clients existants pendant la saisie (anti-doublons) :
  // un client revenu après des mois est proposé au lieu d'être recréé.
  useEffect(() => {
    if (estTypeClientExpert(formData.type_client)) return
    const term = formData.client_nom.trim()
    if (clientId || term.length < 2) {
      setClientSuggestions([])
      return
    }
    const timer = window.setTimeout(async () => {
      try {
        setIsSearchingClients(true)
        const res = await apiRequest<any[]>('GET', '/clients', { params: { search: term, limit: 8, active: true } })
        setClientSuggestions(Array.isArray(res) ? res : [])
        setShowClientDropdown(true)
      } catch (error) {
        console.error('Error searching clients:', error)
        setClientSuggestions([])
      } finally {
        setIsSearchingClients(false)
      }
    }, 300)
    return () => window.clearTimeout(timer)
  }, [formData.client_nom, formData.type_client, clientId])

  const selectClient = (c: any) => {
    setClientId(String(c.id))
    // La dette suit le client sélectionné : elle doit rester sous les yeux
    // pendant qu'on saisit le montant, pas disparaître avec la liste.
    setCreanceClient(
      Number(c.nb_impayes) > 0
        ? { reste: Number(c.reste_du || 0), notes: Number(c.nb_impayes) }
        : null,
    )
    setFormData((prev) => ({
      ...prev,
      client_nom: c.nom,
      // Reprendre automatiquement le type défini du client sélectionné dans le
      // référentiel (hors expert-comptable et SEC, gérés via leur propre
      // sélecteur). Si le client n'a pas de type enregistré, on conserve le
      // type courant.
      type_client:
        c.type_client && !estTypeClientExpert(c.type_client)
          ? (c.type_client as TypeClient)
          : prev.type_client,
    }))
    setClientEmail(c.email || '')
    setClientTelephone(c.telephone || '')
    setClientSexe(c.sexe || '')
    setClientSuggestions([])
    setShowClientDropdown(false)
  }

  const resetClientSelection = () => {
    setClientId('')
    setCreanceClient(null)
    setCreanceExpert(null)
    setClientEmail('')
    setClientTelephone('')
    setClientSexe('')
    setClientSuggestions([])
    setShowClientDropdown(false)
  }

  /** Ce que ce payeur doit encore, et le chemin pour y verser.
   *
   *  Encaisser son règlement ici crée une SECONDE note de débit : l'argent
   *  rentre, la première reste ouverte, et il garde une dette qu'il a pourtant
   *  payée. Le bouton mène à ses notes — le seul geste qui diminue ce qu'il
   *  doit. C'est pourquoi il est plus visible que le chemin qui ne solde rien.
   *
   *  Solder n'est pas la seule issue : un acompte se verse sur la même note, et
   *  la bannière le dit. Ne parler que du solde laisserait croire qu'un client
   *  qui n'avance qu'une partie n'a pas d'autre choix que la nouvelle note —
   *  et sa dette doublerait pour de bon. */
  const banniereCreance = (
    creance: { reste: number; notes: number } | null,
    sujet: string,
    cible: CiblePayeur,
    libelle: string,
  ) =>
    creance ? (
      <div className={styles.creanceBanniere} role="status">
        <AlertTriangle size={16} aria-hidden="true" style={{ flexShrink: 0, marginTop: '1px' }} />
        <span className={styles.creanceTexte}>
          {sujet} doit encore{' '}
          <span className={styles.creanceMontant}>{formatCurrency(creance.reste)}</span>
          {' '}sur {creance.notes} note{creance.notes > 1 ? 's' : ''} de débit.
          <span className={styles.creanceReserve}>
            Tout versement, même partiel, se porte sur sa note : encaisser ici en ouvrirait
            une seconde, et la sienne resterait due.
          </span>
        </span>
        <button
          type="button"
          className={styles.creanceBouton}
          onClick={() => setPayeurAuxNotes({ cible, libelle })}
        >
          Compléter le paiement
        </button>
      </div>
    ) : null

  const filteredBudgetTree = useMemo(() => {
    const query = budgetSearch.trim().toLowerCase()
    if (!query) return budgetTree

    const matches = (node: any) => {
      const code = String(node.code || '').toLowerCase()
      const libelle = String(node.libelle || '').toLowerCase()
      const categorie = String(node.categorie || node.category || node.type || '').toLowerCase()
      return code.includes(query) || libelle.includes(query) || categorie.includes(query)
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

  /** Postes imputables (les feuilles de l'arbre), pour le choix par ligne. */
  const postesImputables = useMemo(() => {
    const feuilles: Array<{ id: number; code: string; libelle: string }> = []
    const parcourir = (nodes: any[]) => {
      for (const node of nodes || []) {
        if ((node.children?.length || 0) > 0) parcourir(node.children)
        else feuilles.push({ id: Number(node.id), code: String(node.code || ''), libelle: String(node.libelle || '') })
      }
    }
    parcourir(budgetTree)
    return feuilles
  }, [budgetTree])

  /** Nom du poste que les lignes désignent, qu'il vienne d'un tarif ou d'un
   *  choix fait sur la ligne. */
  const libellePosteDesLignes = useMemo(() => {
    if (postePrincipalLibelle) return postePrincipalLibelle
    const poste = postesImputables.find((p) => p.id === postePrincipalDesLignes)
    return poste ? `${poste.code} - ${poste.libelle}` : null
  }, [postePrincipalLibelle, postesImputables, postePrincipalDesLignes])

  // Un poste d'arriérés du budget 2027 règle une cotisation 2026 : c'est elle qui
  // met le membre en règle, l'exercice proposé est donc celui d'avant.
  const posteArrieres = useMemo(() => {
    const poste = postesImputables.find((p) => p.id === postePourEncaissement)
    return normaliserLibelle(poste?.libelle || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').includes('arriere')
  }, [postesImputables, postePourEncaissement])
  const anneeCivile = new Date().getFullYear()
  const exercicePropose = (anneeBudget ?? anneeCivile) - (posteArrieres ? 1 : 0)
  const exerciceNote = exerciceChoisi ? Number(exerciceChoisi) : exercicePropose
  const exercicesPossibles = [...new Set([
    ...Array.from({ length: 6 }, (_, recul) => Math.max(exercicePropose, anneeCivile) - recul),
    exercicePropose,
    exerciceNote,
  ])].sort((a, b) => b - a)

  const selectBudgetPoste = (line: any) => {
    if ((line.children?.length || 0) > 0) return
    setFormData((prev) => ({ ...prev, budget_poste_id: String(line.id) }))
    setBudgetSearch(`${line.code} - ${line.libelle}`)
    setShowBudgetDropdown(false)
  }

  const updateArticle = (index: number, field: keyof ArticleDraft, value: string) => {
    setArticles((prev) => prev.map((article, idx) => {
      if (idx !== index) return article
      const suivant: ArticleDraft = { ...article, [field]: value }
      if (field !== 'libelle') return suivant
      // Le libellé vient de changer : un tarif reconnu apporte son prix et son
      // poste. Changer de libellé remet la ligne à plat — le prix d'un tarif
      // n'a plus de raison de rester sur une ligne qui parle d'autre chose.
      const tarif = tarifParLibelle.get(normaliserLibelle(value))
      suivant.force = false
      // Le poste choisi à la main reste, sauf si le nouveau libellé est un
      // tarif qui impose le sien.
      suivant.budget_poste_id = tarif?.budget_poste_id
        ?? (article.poste_manuel ? article.budget_poste_id ?? null : null)
      if (tarif?.budget_poste_id) suivant.poste_manuel = false
      if (tarif?.montant !== null && tarif?.montant !== undefined) {
        suivant.prix_unitaire = String(tarif.montant)
      } else if (article.budget_poste_id || tarifDeLigne(article)) {
        // On quitte un tarif : son prix ne doit pas rester sur la ligne.
        suivant.prix_unitaire = ''
      }
      return suivant
    }))
  }

  /** Poste choisi pour UNE ligne : une note peut mêler deux natures, chacune
   *  sur son poste. Vide : la ligne suit le poste de l'encaissement. */
  const choisirPosteLigne = (index: number, valeur: string) => {
    setArticles((prev) => prev.map((article, idx) => (
      idx === index
        ? { ...article, budget_poste_id: valeur ? Number(valeur) : null, poste_manuel: !!valeur }
        : article
    )))
  }

  /** Rouvre le prix d'une ligne tarifée. Le serveur exige le même droit :
   *  ce bouton annonce la porte, il ne l'ouvre pas à lui seul. */
  const forcerMontant = (index: number) => {
    setArticles((prev) => prev.map((article, idx) => (idx === index ? { ...article, force: true } : article)))
  }

  // Ajouter ou retirer une ligne déplace les index : la répartition saisie
  // ne correspondrait plus. On revient à la règle par défaut.
  const addArticle = () => {
    setArticles((prev) => [...prev, { libelle: '', quantite: '1', prix_unitaire: '' }])
  }

  const removeArticle = (index: number) => {
    setArticles((prev) => prev.length === 1 ? prev : prev.filter((_, idx) => idx !== index))
  }

  const resetForm = () => {
    const lockedBank = destinationContext?.canal === 'BANQUE' || destinationLock?.canal === 'BANQUE'
    const resetToBank = lockedBank || (!destinationContext && isCashClosed)
    setFormData({
      type_client: 'expert_comptable',
      expert_comptable_id: '',
      client_nom: '',
      libelle: '',
      description: '',
      devise_perception: (String(selectedCompte?.devise || (lockedBank ? destinationLock?.devise || 'USD' : 'USD')).toUpperCase() === 'CDF' ? 'CDF' : 'USD'),
      montant: '',
      montant_paye: '',
      canal: destinationContext?.canal || (resetToBank ? 'BANQUE' : 'CAISSE'),
      compte_bancaire_id: destinationContext?.compteBancaireId || (lockedBank ? destinationLock?.compteBancaireId || '' : ''),
      mode_paiement: resetToBank ? 'virement' : 'cash',
      reference: '',
      date_encaissement: format(new Date(), 'yyyy-MM-dd'),
      budget_poste_id: '',
      service_id: '',
      project_activity_id: '',
      nature_mouvement: 'BUDGETAIRE',
      ft_tiers_selection: null as OrganisationAutocompleteValue,
      ft_tiers_nom_libre: '',
      ft_payeur_origine: '',
      ft_motif: '',
      ft_reference: '',
    })
    setArticles([{ libelle: '', quantite: '1', prix_unitaire: '' }])
    setExerciceChoisi('')
    setProjetChoisiALaMain(false)
    setSearchEC('')
    setSelectedExpert(null)
    resetClientSelection()
    setFtTiersLabel('')
    setBudgetSearch('')
    setJustificatifs([])
  }

  const handleArticleKeyDown = (event: React.KeyboardEvent<HTMLInputElement>, index: number) => {
    if (event.key !== 'Enter') return
    event.preventDefault()
    if (index === articles.length - 1) addArticle()
  }

  const buildArticlePayload = (proforma = false) => {
    // Le payé de chaque ligne part dès que la note a plusieurs lignes : c'est
    // ce que la caisse a tapé, le serveur l'impute tel quel.
    const envoyerPayes = !proforma && plusieursLignes && montantPayeNoteUSD > 0
    return articleRows
      .map((article, index) => ({ article, index }))
      .filter(({ article }) => ligneValide(article))
      .map(({ article, index }) => ({
        libelle: article.libelle.trim(),
        quantite: article.quantite,
        prix_unitaire: article.prixUnitaire,
        montant: article.montant,
        // Le poste du tarif, quand il en impose un : c'est lui qui rend possible
        // un reçu mêlant deux natures. Sinon la ligne suit le poste choisi plus
        // haut pour l'encaissement.
        budget_poste_id: article.budget_poste_id ?? null,
        ...(envoyerPayes ? { montant_paye: payesLignes[index] } : {}),
      }))
  }

  const getMainLibelle = () => {
    const labels = validArticleRows.map((article) => article.libelle.trim())
    const value = labels.length <= 1 ? labels[0] : labels.join(', ')
    return (value || 'Encaissement').slice(0, 255)
  }

  const revealBudgetBranch = useTreeBranchReveal()

  const toggleBudgetNode = (id: number, row?: HTMLElement | null) => {
    setExpandedBudgetIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
    // Recentrage seulement à l'ouverture : replier n'a rien à montrer.
    if (!expandedBudgetIds.has(id)) revealBudgetBranch(row ?? null)
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (submitLockRef.current) return
    if (!validateForm()) return

    // Zéro payé n'est pas une faute en soi : c'est ainsi qu'on enregistre une
    // note de débit à recouvrer, et tout le suivi des créances en vit. Mais
    // c'est aussi ce qu'on obtient en oubliant de saisir le montant, et le
    // bouton dit « Enregistrer et valider », pas « Reconnaître une dette ».
    // On ne refuse donc pas : on fait dire à l'agent ce qu'il enregistre.
    if (toNumber(formData.montant_paye) === 0) {
      const assume = await confirm({
        title: 'Aucun montant payé',
        description:
          `Rien n'est encaissé : cet enregistrement créera une note de débit de `
          + `${formatCurrency(montantTotalArticles)} à recouvrer, et la caisse ne bougera pas. `
          + `Si le client a payé, fermez cette fenêtre et saisissez le montant reçu.`,
        confirmText: 'Enregistrer la dette',
        cancelText: 'Saisir le montant',
        variant: 'danger',
      })
      if (!assume) return
    }

    try {
      submitLockRef.current = true
      setActiveSubmitAction('submit')
      const devise = formData.devise_perception === 'CDF' ? 'CDF' : 'USD'
      const montantTotal = montantTotalArticles
      const montantPayeInput = roundMoney(parseFloat(formData.montant_paye))
      const montantPaye = devise === 'CDF'
        ? roundMoney(tauxChange > 0 ? montantPayeInput / tauxChange : 0)
        : montantPayeInput
      const montantPercu = montantPayeInput

      const statutPaiement = montantPaye >= montantTotal ? 'complet' : montantPaye > 0 ? 'partiel' : 'non_paye'

      const created = await apiRequest<any>('POST', '/encaissements', {
        type_client: estFondsDeTiers ? 'autre' : formData.type_client,
        expert_comptable_id: !estFondsDeTiers && estTypeClientExpert(formData.type_client) ? formData.expert_comptable_id : null,
        client_nom: !estFondsDeTiers && !estTypeClientExpert(formData.type_client) ? formData.client_nom.trim() : null,
        client_id: !estFondsDeTiers && !estTypeClientExpert(formData.type_client) && clientId ? clientId : null,
        client_email: !estFondsDeTiers && !estTypeClientExpert(formData.type_client) ? (clientEmail.trim() || null) : null,
        client_telephone: !estFondsDeTiers && !estTypeClientExpert(formData.type_client) ? (clientTelephone.trim() || null) : null,
        client_sexe: demandeLeSexe ? (clientSexe || null) : null,
        libelle: getMainLibelle(),
        description: formData.description || null,
        montant: montantTotal,
        montant_total: montantTotal,
        montant_paye: montantPaye,
        montant_percu: montantPercu,
        devise_perception: devise,
        taux_change_applique: devise === 'CDF' ? tauxChange : 1,
        budget_poste_id: impacteLeBudget ? postePourEncaissement : null,
        exercice: !estFondsDeTiers && estTypeClientExpert(formData.type_client) ? exerciceNote : null,
        nature_mouvement: natureMouvement,
        fonds_tiers: estFondsDeTiers
          ? {
              tiers_organisation_id:
                typeof formData.ft_tiers_selection === 'number'
                  ? formData.ft_tiers_selection
                  : null,
              tiers_nom_libre:
                formData.ft_tiers_selection === ORGANISATION_OTHER_VALUE
                  ? formData.ft_tiers_nom_libre.trim()
                  : null,
              payeur_origine: formData.ft_payeur_origine.trim() || null,
              motif: formData.ft_motif.trim() || null,
              reference: formData.ft_reference.trim() || null,
            }
          : null,
        service_id: formData.service_id ? Number(formData.service_id) : null,
        project_activity_id: formData.project_activity_id ? Number(formData.project_activity_id) : null,
        statut_paiement: statutPaiement,
        mode_paiement: formData.mode_paiement,
        reference: formData.reference || null,
        date_encaissement: formData.date_encaissement,
        canal: formData.canal,
        compte_bancaire_id: formData.compte_bancaire_id ? Number(formData.compte_bancaire_id) : null,
        caisse_id: formData.canal === 'CAISSE' && caisseChoisie ? Number(caisseChoisie) : null,
        created_by: user?.id,
        articles: buildArticlePayload(),
        identification_source_id: recetteSource?.id ?? null,
        // Espace de saisie : le serveur refuse une note qui entrerait dans une autre poche.
        espace_canal: destinationContext?.canal ?? null,
        espace_compte_bancaire_id: destinationContext?.compteBancaireId ? Number(destinationContext.compteBancaireId) : null,
        espace_caisse_id: destinationContext?.caisseId ?? null,
      })

      const encCreated = Array.isArray(created) ? created[0] : created
      if (encCreated?.id && justificatifs.length > 0) {
        for (const file of justificatifs) await uploadEncaissementPiece(String(encCreated.id), file)
      }
      onClose()
      await loadData()
      window.dispatchEvent(new Event('dashboard-refresh'))

      const statutMessage = statutPaiement === 'complet' 
        ? 'Payé en totalité' 
        : `Paiement partiel - Reste à payer : ${formatCurrency(montantTotal - montantPaye)}`
      
      onSuccess(
        `La note de débit ${encCreated?.numero_recu || '—'} a été enregistrée.`,
        `Statut : ${statutMessage}\nMontant total : ${formatCurrency(montantTotal)}\nMontant payé : ${formatCurrency(montantPaye)}`
      )
    } catch (error: any) {
      submitLockRef.current = false
      setActiveSubmitAction(null)
      onError('Erreur d\'enregistrement', error?.message || 'Une erreur inconnue est survenue.')
    }
  }

  const handleCreateProforma = async () => {
    if (submitLockRef.current) return
    if (!validateForm(true)) return

    try {
      submitLockRef.current = true
      setActiveSubmitAction('proforma')
      const devise = formData.devise_perception === 'CDF' ? 'CDF' : 'USD'
      const montantTotal = montantTotalArticles

      const created = await apiRequest<any>('POST', '/encaissements/proformas', {
        type_client: formData.type_client,
        expert_comptable_id: estTypeClientExpert(formData.type_client) ? formData.expert_comptable_id : null,
        client_nom: !estTypeClientExpert(formData.type_client) ? formData.client_nom.trim() : null,
        client_id: !estTypeClientExpert(formData.type_client) && clientId ? clientId : null,
        client_email: !estTypeClientExpert(formData.type_client) ? (clientEmail.trim() || null) : null,
        client_telephone: !estTypeClientExpert(formData.type_client) ? (clientTelephone.trim() || null) : null,
        client_sexe: demandeLeSexe ? (clientSexe || null) : null,
        libelle: getMainLibelle(),
        description: formData.description || null,
        montant: montantTotal,
        montant_total: montantTotal,
        montant_paye: 0,
        montant_percu: 0,
        devise_perception: devise,
        taux_change_applique: devise === 'CDF' ? tauxChange : 1,
        budget_poste_id: postePourEncaissement,
        exercice: estTypeClientExpert(formData.type_client) ? exerciceNote : null,
        service_id: formData.service_id ? Number(formData.service_id) : null,
        project_activity_id: formData.project_activity_id ? Number(formData.project_activity_id) : null,
        statut_paiement: 'non_paye',
        mode_paiement: formData.mode_paiement,
        reference: formData.reference || null,
        date_encaissement: formData.date_encaissement,
        canal: formData.canal,
        compte_bancaire_id: formData.compte_bancaire_id ? Number(formData.compte_bancaire_id) : null,
        caisse_id: formData.canal === 'CAISSE' && caisseChoisie ? Number(caisseChoisie) : null,
        created_by: user?.id,
        articles: buildArticlePayload(true),
      })

      const proCreated = Array.isArray(created) ? created[0] : created
      if (proCreated?.id && justificatifs.length > 0) {
        for (const file of justificatifs) await uploadEncaissementPiece(String(proCreated.id), file)
      }
      onClose()
      await loadData()
      onProformaCreated(proCreated?.numero_proforma || '—', montantTotal)
    } catch (error: any) {
      submitLockRef.current = false
      setActiveSubmitAction(null)
      onError('Erreur de création', error?.message || 'Une erreur inconnue est survenue.')
    }
  }

  const validateForm = (isProforma = false) => {
    // Une proforma est une promesse de recette budgétaire ; elle n'a pas encore
    // touché la trésorerie et n'a donc rien à faire hors budget.
    if (isProforma && !impacteLeBudget) {
      onError(
        'Proforma impossible',
        "Une proforma ne peut être émise que pour un encaissement budgétaire. Repassez la nature sur « Budgétaire ».",
      )
      return false
    }
    if (!estFondsDeTiers && estTypeClientExpert(formData.type_client) && !formData.expert_comptable_id) {
      onError(
        estSec ? 'SEC non sélectionnée' : 'Expert-comptable non sélectionné',
        estSec ? "Veuillez sélectionner une société d'expertise comptable depuis la liste." : 'Veuillez sélectionner un expert-comptable depuis la liste.',
      )
      return false
    }
    if (!estFondsDeTiers && !estTypeClientExpert(formData.type_client) && !formData.client_nom.trim()) {
      onError('Nom du client requis', 'Veuillez saisir le nom complet du client.')
      return false
    }
    if (demandeLeSexe && !clientSexe) {
      onError('Sexe requis', 'Veuillez indiquer le sexe du client (M ou F).')
      return false
    }
    if (
      !estFondsDeTiers && !estTypeClientExpert(formData.type_client) &&
      clientEmail.trim() &&
      !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(clientEmail.trim())
    ) {
      onError('Email invalide', 'L’adresse email du client n’est pas au bon format (ex : nom@domaine.com).')
      return false
    }
    if (validArticleRows.length === 0) {
      onError('Article requis', 'Veuillez renseigner au moins un article avec une quantité et un prix.')
      return false
    }
    if (validArticleRows.length !== articles.length) {
      onError('Article incomplet', 'Chaque article doit avoir un libellé, une quantité et un prix unitaire.')
      return false
    }
    if (montantTotalArticles <= 0) {
      onError('Montant requis', 'Le total des articles doit être supérieur à zéro.')
      return false
    }
    if (!isProforma && !formData.montant_paye) {
      onError('Montant payé requis', 'Veuillez saisir le montant payé.')
      return false
    }
    // Un encaissement fait entrer de l'argent : un montant négatif n'a pas de
    // sens ici. Zéro reste permis (note de débit), mais se confirme à l'envoi.
    // Pas toNumber : il ramène l'illisible à 0, qu'on prendrait pour une dette.
    const montantPayeSaisi = Number(String(formData.montant_paye).trim().replace(',', '.'))
    if (!isProforma && !Number.isFinite(montantPayeSaisi)) {
      onError('Montant payé invalide', 'Le montant payé doit être un nombre.')
      return false
    }
    if (!isProforma && montantPayeSaisi < 0) {
      onError(
        'Montant payé négatif',
        "Un encaissement fait entrer de l'argent. Pour en faire sortir, passez par une sortie de fonds ou un retour en trésorerie.",
      )
      return false
    }

    if (!isProforma) {
      const depasse = articleRows.findIndex(
        (row, index) => ligneValide(row) && payesLignes[index] - row.montant > 0.009,
      )
      if (depasse >= 0) {
        onError(
          'Payé par ligne',
          `Le payé de la ligne « ${articleRows[depasse].libelle.trim()} » dépasse son total.`,
        )
        return false
      }
      if (Math.abs(ecartRecette) > 0.009) {
        onError(
          'Payé par ligne',
          `Les lignes totalisent ${formatCurrency(montantPayeNoteUSD)} USD `
          + `pour une recette de ${formatCurrency(getMontantPayeUSD())} USD. Corrigez le payé des lignes.`,
        )
        return false
      }
    }

    if (formData.canal === 'BANQUE' && !formData.compte_bancaire_id) {
      onError('Compte requis', 'Veuillez sélectionner un compte de dépôt.')
      return false
    }
    if (impacteLeBudget && !postePourEncaissement) {
      onError(
        'Poste requis',
        'Sélectionnez un poste budgétaire, ou choisissez un libellé tarifé qui porte le sien.',
      )
      return false
    }
    if (estFondsDeTiers && !formData.ft_tiers_selection) {
      onError('Tiers requis', "Indiquez pour quel tiers ces fonds sont encaissés.")
      return false
    }
    if (
      estFondsDeTiers &&
      formData.ft_tiers_selection === ORGANISATION_OTHER_VALUE &&
      !formData.ft_tiers_nom_libre.trim()
    ) {
      onError('Nom du tiers requis', 'Veuillez saisir le nom du tiers externe.')
      return false
    }
    if (estFondsDeTiers && !isProforma && toNumber(formData.montant_paye) <= 0) {
      onError(
        'Encaissement immédiat requis',
        "Un fonds de tiers est reçu en une fois : il ne peut pas rester impayé ni être encaissé par tranches.",
      )
      return false
    }
    if (mustSelectService && !formData.service_id) {
      onError('Service requis', 'Veuillez sélectionner la commission concernée.')
      return false
    }
    return true
  }

  // La commission concernée vaut pour toutes les natures : un fonds de tiers
  // est détenu par un service identifiable, et `validateForm` l'exige dès que
  // l'organisation a des services. Rendu ici une seule fois, puis placé dans la
  // section « Fonds de tiers » ou « Affectation comptable » selon la nature —
  // sans le champ à l'écran, un utilisateur multi-commissions se retrouvait
  // bloqué par une erreur qu'il ne pouvait pas corriger.
  const renderServiceField = (colClass: string) => (
    <div className={`${styles.field} ${colClass}`}>
      <label>Service / Commission {mustSelectService ? '*' : '(optionnel)'}</label>
      <select
        value={formData.service_id}
        onChange={(e) => {
          setFormData(prev => ({ ...prev, service_id: e.target.value, budget_poste_id: '' }))
          setBudgetSearch('')
        }}
        disabled={isServiceUser && userServiceIds.length === 1}
      >
        {!mustSelectService && <option value="">-- Recette générale --</option>}
        {services.filter(s => !isServiceUser || userServiceIds.includes(Number(s.id))).map(s => (
          <option key={s.id} value={s.id}>{s.code} - {s.libelle}</option>
        ))}
      </select>
    </div>
  )

  const BudgetDropdownNode = ({ node, depth }: { node: any; depth: number }) => {
    const hasChildren = (node.children || []).length > 0
    const isExpanded = budgetSearch.trim().length > 0 || expandedBudgetIds.has(node.id)
    return (
      <>
        <div
          className={`${styles.dropdownItem} ${hasChildren ? styles.parentItem : ''}`}
          style={{ paddingLeft: `${10 + depth * 16}px` }}
          data-tree-node={hasChildren ? node.id : undefined}
          onClick={(event) => hasChildren ? toggleBudgetNode(node.id, event.currentTarget) : selectBudgetPoste(node)}
        >
          {hasChildren && <span className={`${styles.treeToggle} ${isExpanded ? styles.treeToggleOpen : ''}`} />}
          <strong>{node.code}</strong> - {node.libelle}
          {hasChildren && <span className={styles.parentBadge}>Parent</span>}
        </div>
        {hasChildren && isExpanded && (
          <div className={styles.treeBranch} data-tree-branch={node.id}>
            {node.children.map((child: any) => (
              <BudgetDropdownNode key={child.id} node={child} depth={depth + 1} />
            ))}
          </div>
        )}
      </>
    )
  }

  const selectedServiceLabel = useMemo(() => {
    const service = services.find((item) => String(item.id) === String(formData.service_id))
    return service ? `${service.code} - ${service.libelle}` : 'Recette générale'
  }, [services, formData.service_id])

  const selectedProjectActivityLabel = useMemo(() => {
    const item = projetsActivites.find((entry) => String(entry.id) === String(formData.project_activity_id))
    return item ? `${item.code} - ${item.libelle}` : 'Aucun'
  }, [projetsActivites, formData.project_activity_id])

  const selectedCompte = useMemo(
    () => comptesBancaires.find(
      (item) =>
        String(item.id) === String(formData.compte_bancaire_id) &&
        String(item.account_type || 'BANK').toUpperCase() === 'BANK' &&
        String(item.devise || '').toUpperCase() === formData.devise_perception,
    ) ?? null,
    [comptesBancaires, formData.compte_bancaire_id, formData.devise_perception],
  )

  const selectedCompteLabel = useMemo(() => {
    if (!selectedCompte) {
      return comptesBancairesLoading && formData.compte_bancaire_id
        ? 'Chargement du compte…'
        : 'Compte non sélectionné'
    }
    const numeroCompte = String(selectedCompte.numero_compte || '').replace(/\s+/g, '')
    const numeroMasque = numeroCompte ? `••••${numeroCompte.slice(-4)}` : ''
    return [
      selectedCompte.banque?.nom || 'Banque',
      selectedCompte.devise,
      numeroMasque,
      selectedCompte.intitule,
    ]
      .filter(Boolean)
      .join(' — ')
  }, [comptesBancairesLoading, formData.compte_bancaire_id, selectedCompte])

  const montantPayeUSD = getMontantPayeUSD()
  const solde = roundMoney(Math.max(0, montantTotalArticles - montantPayeUSD))
  const expectedStatus = montantPayeUSD >= montantTotalArticles && montantTotalArticles > 0
    ? 'Complet'
    : montantPayeUSD > 0
      ? 'Partiel'
      : 'Non payé'
  const clientSummary = estTypeClientExpert(formData.type_client)
    ? selectedExpert?.nom_denomination || searchEC || (estSec ? 'SEC non sélectionnée' : 'Expert-comptable non sélectionné')
    : formData.client_nom || 'Client non renseigné'
  const modePaiementLabel: Record<ModePaiement, string> = {
    cash: 'Espèces',
    mobile_money: 'Mobile Money',
    virement: 'Opération bancaire',
    card: 'Carte',
    cheque: 'Chèque',
  }
  const referenceLabel = formData.mode_paiement === 'cheque'
    ? 'Numéro du chèque *'
    : formData.mode_paiement === 'mobile_money'
      ? 'Opérateur et référence *'
      : formData.mode_paiement === 'virement'
        ? "Référence de l'opération bancaire *"
        : 'Référence de paiement'

  const selectCanal = (nextCanal: 'CAISSE' | 'BANQUE') => {
    if (contextLocked || destinationLock || recetteSource) return
    setFormData(prev => ({
      ...prev,
      canal: nextCanal,
      mode_paiement: nextCanal === 'CAISSE'
        ? 'cash'
        : prev.mode_paiement === 'cash'
          ? 'virement'
          : prev.mode_paiement,
      reference: nextCanal === 'CAISSE' ? '' : prev.reference,
    }))
  }

  const toggleDestinationLock = () => {
    if (contextLocked) return
    if (destinationLock) {
      removeDestinationLock(user)
      setDestinationLock(null)
      return
    }

    if (formData.canal === 'BANQUE' && !selectedCompte) {
      onError(
        'Compte requis',
        'Sélectionnez le compte bancaire précis avant de verrouiller le mode Banque.',
      )
      return
    }

    const nextLock: DestinationLock = formData.canal === 'CAISSE'
      ? { canal: 'CAISSE', compteBancaireId: null, devise: 'USD' }
      : {
          canal: 'BANQUE',
          compteBancaireId: String(selectedCompte!.id),
          devise: String(selectedCompte!.devise).toUpperCase() === 'CDF' ? 'CDF' : 'USD',
        }

    if (!saveDestinationLock(user, nextLock)) {
      onError(
        'Verrouillage indisponible',
        'Le navigateur ne permet pas de conserver ce mode pour la session en cours.',
      )
      return
    }
    setDestinationLock(nextLock)
  }

  const destinationName = contextLocked
    ? `${formData.canal === 'CAISSE' ? 'CAISSE' : 'BANQUE'} — ${destinationContext?.label || 'destination sélectionnée'}`
    : formData.canal === 'CAISSE'
      ? 'CAISSE'
      : selectedCompte
        ? `BANQUE — ${selectedCompte.banque?.nom || 'Banque'} — ${selectedCompte.intitule} (${selectedCompte.devise})`
        : comptesBancairesLoading && formData.compte_bancaire_id
          ? 'BANQUE — chargement du compte…'
          : 'BANQUE — compte à sélectionner'

  const destinationMessage = contextLocked
    ? `La destination est fixée par l’espace ${formData.canal === 'CAISSE' ? 'Caisse' : 'Banque'}. Les paiements mixtes pourront ensuite être répartis depuis la fiche de l’encaissement.`
    : formData.canal === 'CAISSE'
      ? 'Vous êtes actuellement en mode CAISSE. Cet encaissement sera enregistré dans la caisse.'
      : selectedCompte
        ? `Vous êtes actuellement en mode BANQUE — ${selectedCompte.banque?.nom || 'Banque'} — ${selectedCompte.intitule} (${selectedCompte.devise}). Cet encaissement sera enregistré sur ce compte bancaire.`
        : 'Vous êtes actuellement en mode BANQUE. Sélectionnez le compte bancaire sur lequel cet encaissement sera enregistré.'

  const renderDestinationContext = () => recetteSource ? (
    <div className={`${styles.destinationContext} ${styles.destinationContextLocked}`} data-canal="banque">
      <div className={styles.destinationContextCopy} role="status" aria-live="polite">
        <span className={styles.destinationContextEyebrow}>Identification d'une recette reçue en banque</span>
        <strong className={styles.destinationContextTitle}>
          {recetteSource.numero} — {new Date(recetteSource.date_valeur).toLocaleDateString('fr-FR')}
          <Lock size={16} aria-label="Destination imposée" />
        </strong>
        <p>
          « {recetteSource.libelle} » sur {recetteSource.compte_bancaire || 'le compte bancaire'}. Reste à
          identifier : {toNumber(recetteSource.disponible).toLocaleString('fr-FR', { minimumFractionDigits: 2 })}{' '}
          {recetteSource.devise}.
        </p>
        <small>
          L'argent est déjà en banque : cette note le reprend sans nouveau mouvement de trésorerie. Le budget est
          imputé aujourd'hui ; le paiement garde la date de valeur bancaire.
        </small>
      </div>
    </div>
  ) : (
    <div
      className={`${styles.destinationContext} ${destinationLock || contextLocked ? styles.destinationContextLocked : ''}`}
      data-canal={formData.canal.toLowerCase()}
    >
      <div className={styles.destinationContextCopy} role="status" aria-live="polite">
        <span className={styles.destinationContextEyebrow}>Destination de l’encaissement</span>
        <strong className={styles.destinationContextTitle}>
          {destinationName}
          {(destinationLock || contextLocked) && <Lock size={16} aria-label="Mode verrouillé" />}
        </strong>
        <p>{destinationMessage}</p>
        {destinationLock && !contextLocked && (
          <small>Cette destination précise sera reprise pour les prochains encaissements de votre session.</small>
        )}
      </div>
      {!contextLocked && <button
        type="button"
        className={destinationLock ? styles.destinationUnlockBtn : styles.destinationLockBtn}
        onClick={toggleDestinationLock}
        disabled={
          activeSubmitAction !== null ||
          (!destinationLock && formData.canal === 'BANQUE' && !selectedCompte)
        }
        title={
          !destinationLock && formData.canal === 'BANQUE' && !selectedCompte
            ? 'Sélectionnez d’abord un compte bancaire précis'
            : undefined
        }
      >
        {destinationLock ? <Unlock size={16} /> : <Lock size={16} />}
        {destinationLock ? 'Déverrouiller' : 'Verrouiller ce mode'}
      </button>}
    </div>
  )

  const renderCanalControl = () => contextLocked ? null : (
    <div className={styles.destinationControlStack}>
      <div className={styles.destinationControl}>
        <span id={`${formId}-canal-label`} className={styles.destinationControlLabel}>Encaisser sur</span>
        <div
          className={styles.segmented}
          role="radiogroup"
          aria-labelledby={`${formId}-canal-label`}
          // Le bouton Caisse désactivé sort du parcours clavier : sans cela, la
          // raison de son absence ne serait lue nulle part.
          aria-describedby={isCashClosed ? `${formId}-canal-warning` : undefined}
        >
          {CANAUX.map(({ value, libelle }) => (
            <button
              key={value}
              type="button"
              role="radio"
              aria-checked={formData.canal === value}
              className={
                formData.canal === value
                  ? `${styles.segmentedItem} ${styles.segmentedItemActive}`
                  : styles.segmentedItem
              }
              onClick={() => selectCanal(value)}
              disabled={destinationLock !== null || recetteSource !== null || (value === 'CAISSE' && isCashClosed)}
            >
              {libelle}
            </button>
          ))}
        </div>
      </div>
      {isCashClosed && (
        <small id={`${formId}-canal-warning`} className={styles.destinationWarning}>
          Caisse fermée : seule la banque est disponible.
        </small>
      )}
      {/* Plusieurs caisses : on dit laquelle reçoit l'argent. Une seule : rien à choisir. */}
      {formData.canal === 'CAISSE' && caisses.length > 1 && (
        <label className={styles.destinationControl}>
          <span className={styles.destinationControlLabel}>Caisse</span>
          <select
            value={caisseChoisie}
            onChange={(event) => setCaisseChoisie(event.target.value)}
            aria-label="Caisse qui reçoit l'encaissement"
          >
            {caisses.map((caisse) => (
              <option key={caisse.id} value={String(caisse.id)}>
                {caisse.nom}{caisse.est_ouverte ? '' : ' (fermée)'}
              </option>
            ))}
          </select>
        </label>
      )}
    </div>
  )

  return (
    <>
    <div className={isPage ? styles.createPageShell : styles.modal}>
      <div className={isPage ? styles.createPageContent : styles.modalContent}>
        {!isPage && (
          <div className={styles.modalHeader}>
            <h2>Nouvel encaissement</h2>
            <div className={styles.topControls}>
            <div className={styles.natureControlStack}>
            <div className={`${styles.natureControl} ${natureToneClass}`}>
              <label htmlFor={`${formId}-nature`}>Nature</label>
              <select
                id={`${formId}-nature`}
                value={formData.nature_mouvement}
                onChange={(e) => {
                  const nature = e.target.value as NatureMouvement
                  setFormData(prev => ({
                    ...prev,
                    nature_mouvement: nature,
                    type_client: nature === 'FONDS_DE_TIERS' ? 'autre' : prev.type_client,
                    expert_comptable_id: nature === 'FONDS_DE_TIERS' ? '' : prev.expert_comptable_id,
                    client_nom: nature === 'FONDS_DE_TIERS' ? '' : prev.client_nom,
                    budget_poste_id: nature === 'BUDGETAIRE' ? prev.budget_poste_id : '',
                    ft_tiers_selection: nature === 'FONDS_DE_TIERS' ? prev.ft_tiers_selection : null,
                    ft_tiers_nom_libre: nature === 'FONDS_DE_TIERS' ? prev.ft_tiers_nom_libre : '',
                    ft_payeur_origine: nature === 'FONDS_DE_TIERS' ? prev.ft_payeur_origine : '',
                    ft_motif: nature === 'FONDS_DE_TIERS' ? prev.ft_motif : '',
                    ft_reference: nature === 'FONDS_DE_TIERS' ? prev.ft_reference : '',
                  }))
                  if (nature !== 'BUDGETAIRE') setBudgetSearch('')
                  if (nature !== 'FONDS_DE_TIERS') setFtTiersLabel('')
                  if (nature === 'FONDS_DE_TIERS') {
                    setSelectedExpert(null)
                    setSearchEC('')
                    resetClientSelection()
                  }
                }}
              >
                <option value="BUDGETAIRE">Budgétaire</option>
                <option value="HORS_BUDGET_A_REGULARISER">Hors budget</option>
                <option value="FONDS_DE_TIERS">Fonds de tiers</option>
              </select>
            </div>
            <p className={styles.natureHelp}>{natureHelpText}</p>
            </div>
            {renderCanalControl()}
            </div>
            <button onClick={onClose} className={styles.closeBtn} disabled={activeSubmitAction !== null}>×</button>
          </div>
        )}

        <form id={formId} onSubmit={handleSubmit} className={`${styles.form} ${isPage ? styles.createForm : ''}`} aria-busy={activeSubmitAction !== null}>
          {isPage && (
            <div className={styles.createFormIntro}>
              <div className={styles.createIntroCopy}>
                <span className={styles.sectionEyebrow}>Recette</span>
                <h2>Informations principales</h2>
                <p>
                  {estFondsDeTiers
                    ? 'Tiers, objet du fonds, montant et paiement sont regroupés pour une saisie rapide.'
                    : natureMouvement === 'HORS_BUDGET_A_REGULARISER'
                      ? 'Client, montant et paiement sont regroupés sans affectation budgétaire obligatoire.'
                      : 'Client, affectation, articles et paiement sont regroupés sur une grille large pour une saisie rapide.'}
                </p>
              </div>
              <div className={styles.topControls}>
              <div className={styles.natureControlStack}>
              <div className={`${styles.natureControl} ${natureToneClass}`}>
                <label htmlFor={`${formId}-nature`}>Nature</label>
                <select
                  id={`${formId}-nature`}
                  value={formData.nature_mouvement}
                  onChange={(e) => {
                    const nature = e.target.value as NatureMouvement
                    setFormData(prev => ({
                      ...prev,
                      nature_mouvement: nature,
                      type_client: nature === 'FONDS_DE_TIERS' ? 'autre' : prev.type_client,
                      expert_comptable_id: nature === 'FONDS_DE_TIERS' ? '' : prev.expert_comptable_id,
                      client_nom: nature === 'FONDS_DE_TIERS' ? '' : prev.client_nom,
                      budget_poste_id: nature === 'BUDGETAIRE' ? prev.budget_poste_id : '',
                      ft_tiers_selection: nature === 'FONDS_DE_TIERS' ? prev.ft_tiers_selection : null,
                      ft_tiers_nom_libre: nature === 'FONDS_DE_TIERS' ? prev.ft_tiers_nom_libre : '',
                      ft_payeur_origine: nature === 'FONDS_DE_TIERS' ? prev.ft_payeur_origine : '',
                      ft_motif: nature === 'FONDS_DE_TIERS' ? prev.ft_motif : '',
                      ft_reference: nature === 'FONDS_DE_TIERS' ? prev.ft_reference : '',
                    }))
                    if (nature !== 'BUDGETAIRE') setBudgetSearch('')
                    if (nature !== 'FONDS_DE_TIERS') setFtTiersLabel('')
                    if (nature === 'FONDS_DE_TIERS') {
                      setSelectedExpert(null)
                      setSearchEC('')
                      resetClientSelection()
                    }
                  }}
                >
                  <option value="BUDGETAIRE">Budgétaire</option>
                  <option value="HORS_BUDGET_A_REGULARISER">Hors budget</option>
                  <option value="FONDS_DE_TIERS">Fonds de tiers</option>
              </select>
              </div>
              <p className={styles.natureHelp}>{natureHelpText}</p>
              </div>
              {renderCanalControl()}
              </div>
            </div>
          )}
          {renderDestinationContext()}
          <div className={isPage ? styles.createLayout : undefined}>
          <div className={isPage ? styles.createMain : undefined}>
          {estFondsDeTiers && (
          <div className={styles.formSection}>
            <h4 className={styles.formSectionTitle}>Fonds de tiers</h4>
            <div className={styles.compactGrid}>
              <div className={`${styles.field} ${ftTiersLibre ? styles.col3 : styles.col6}`}>
                <label>Tiers concerné *</label>
                <OrganisationAutocomplete
                  value={formData.ft_tiers_selection}
                  onChange={(value, organisation) => {
                    setFormData(prev => ({
                      ...prev,
                      ft_tiers_selection: value,
                      ft_tiers_nom_libre: '',
                    }))
                    setFtTiersLabel(value === ORGANISATION_OTHER_VALUE ? 'Autre tiers' : organisation?.nom || '')
                  }}
                  excludeCurrentOrganisation
                  allowOther
                  otherLabel="Autre tiers"
                  placeholder="Rechercher un Conseil ou une organisation"
                />
              </div>
              {formData.ft_tiers_selection === ORGANISATION_OTHER_VALUE && (
                <div className={`${styles.field} ${styles.col3}`}>
                  <label>Nom du tiers *</label>
                  <input
                    type="text"
                    maxLength={255}
                    value={formData.ft_tiers_nom_libre}
                    onChange={e => setFormData(prev => ({ ...prev, ft_tiers_nom_libre: e.target.value }))}
                    placeholder="Ex : Association ABC"
                    required
                  />
                </div>
              )}
              <div className={`${styles.field} ${styles.col4}`}>
                <label>Motif / objet du fonds</label>
                <input
                  type="text"
                  value={formData.ft_motif}
                  onChange={e => setFormData(prev => ({ ...prev, ft_motif: e.target.value }))}
                  placeholder="Pourquoi ces fonds transitent par l'organisation"
                />
              </div>
              <div className={`${styles.field} ${styles.col2}`}>
                <label>Référence</label>
                <input
                  type="text"
                  maxLength={100}
                  value={formData.ft_reference}
                  onChange={e => setFormData(prev => ({ ...prev, ft_reference: e.target.value }))}
                  placeholder="N° de courrier, convention…"
                />
              </div>
              <div className={`${styles.field} ${styles.col3}`}>
                <label>Payeur d'origine</label>
                <input
                  type="text"
                  maxLength={255}
                  value={formData.ft_payeur_origine}
                  onChange={e => setFormData(prev => ({ ...prev, ft_payeur_origine: e.target.value }))}
                  placeholder="Qui a versé les fonds (facultatif)"
                />
              </div>
              {renderServiceField(styles.col3)}
            </div>
          </div>
          )}

          {!estFondsDeTiers && (
          <div className={styles.formSection}>
          <h4 className={styles.formSectionTitle}>Client</h4>
          <div className={styles.compactGrid}>
          <div className={`${styles.field} ${styles.col2}`}>
            <label>Type de client *</label>
            <select
              value={formData.type_client}
              onChange={(e) => {
                setFormData(prev => ({
                  ...prev,
                  type_client: e.target.value as TypeClient,
                  expert_comptable_id: '',
                  client_nom: ''
                }))
                setSelectedExpert(null)
                setSearchEC('')
                resetClientSelection()
              }}
            >
              {Object.entries(TYPE_CLIENT_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </div>

          {estTypeClientExpert(formData.type_client) ? (
            <div className={`${styles.field} ${styles.col4}`}>
              <label htmlFor={expertSearchId}>{estSec ? "Société d'expertise comptable *" : 'Expert-Comptable *'}</label>
              <div className={styles.expertSearchControl} data-selected={Boolean(formData.expert_comptable_id)}>
                <input
                  id={expertSearchId}
                  type="text"
                  role="combobox"
                  aria-autocomplete="list"
                  aria-controls={listeExpertsVisible ? expertListboxId : undefined}
                  aria-expanded={listeExpertsVisible}
                  aria-activedescendant={listeExpertsVisible && activeExpertIndex >= 0 ? `${expertListboxId}-option-${activeExpertIndex}` : undefined}
                  aria-describedby={expertSearchHelpId}
                  autoComplete="off"
                  value={searchEC}
                  onChange={(e) => saisirRechercheEC(e.target.value)}
                  onFocus={() => setListeExpertsOuverte(true)}
                  onClick={() => setListeExpertsOuverte(true)}
                  // Un clic dans la liste garde le focus ici : voir son onMouseDown.
                  onBlur={() => setListeExpertsOuverte(false)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      if (listeExpertsVisible && activeExpertIndex >= 0) {
                        e.preventDefault()
                        selectExpert(filteredExperts[activeExpertIndex])
                      } else if (searchEC.trim() && !formData.expert_comptable_id) {
                        // Une recherche en cours n'est pas une demande d'enregistrer.
                        e.preventDefault()
                        setListeExpertsOuverte(true)
                      }
                      return
                    }
                    if (filteredExperts.length === 0) return
                    if (!listeExpertsOuverte) {
                      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                        e.preventDefault()
                        setListeExpertsOuverte(true)
                      }
                      return
                    }
                    if (e.key === 'Escape') {
                      e.preventDefault()
                      setListeExpertsOuverte(false)
                    } else if (e.key === 'ArrowDown') {
                      e.preventDefault()
                      activerOptionExpert((activeExpertIndex + 1) % filteredExperts.length)
                    } else if (e.key === 'ArrowUp') {
                      e.preventDefault()
                      activerOptionExpert(activeExpertIndex <= 0 ? filteredExperts.length - 1 : activeExpertIndex - 1)
                    }
                  }}
                  placeholder={estSec ? "Rechercher par numéro d'ordre ou dénomination" : "Rechercher par numéro d'ordre ou nom"}
                />
                {formData.expert_comptable_id && <span className={styles.expertSearchCheck}><Check size="1em" aria-hidden="true" /></span>}
              </div>
              {listeExpertsVisible && (
                <div
                  className={`${styles.dropdown} ${styles.expertDropdown}`}
                  id={expertListboxId}
                  role="listbox"
                  aria-label={estSec ? 'SEC trouvées' : 'Experts-comptables trouvés'}
                  onMouseDown={(e) => e.preventDefault()}
                >
                  {filteredExperts.map((expert, index) => (
                    <button
                      id={`${expertListboxId}-option-${index}`}
                      key={expert.id}
                      type="button"
                      role="option"
                      tabIndex={-1}
                      aria-selected={activeExpertIndex === index}
                      onMouseEnter={() => setActiveExpertIndex(index)}
                      onClick={() => selectExpert(expert)}
                      className={`${styles.dropdownItem} ${styles.expertDropdownItem} ${activeExpertIndex === index ? styles.expertDropdownItemActive : ''}`}
                    >
                      <span className={styles.expertOptionMain}>
                        <strong>{expert.numero_ordre}</strong>
                        <span>{expert.nom_denomination}</span>
                        {!estSec && expert.statut_professionnel && (
                          <span className={styles.parentBadge}>{expert.statut_professionnel}</span>
                        )}
                        {expert.active === false && <span className={styles.inactiveBadge}>Inactif</span>}
                      </span>
                      {estSec && expert.associe_gerant && (
                        <small className={styles.dropdownDetail}>Associé gérant : {expert.associe_gerant}</small>
                      )}
                    </button>
                  ))}
                </div>
              )}
              {selectedExpert?.active === false && (
                <small className={styles.expertSearchWarning}>Expert inactif : non publié au Tableau.</small>
              )}
              {banniereCreance(
                creanceExpert,
                estSec ? 'Cette SEC' : 'Cet expert-comptable',
                { expert_comptable_id: formData.expert_comptable_id },
                selectedExpert?.nom_denomination || 'cet expert-comptable',
              )}
              <div id={expertSearchHelpId} aria-live="polite">
                {isSearchingExperts && (
                  <small className={styles.expertSearchFeedback} data-tone="loading">
                    <Loader2 size={13} className={styles.expertSearchSpinner} aria-hidden="true" />
                    Recherche en cours…
                  </small>
                )}
                {!isSearchingExperts && retourRechercheEC === 'court' && (
                  <small className={styles.expertSearchFeedback} data-tone="hint">
                    <Search size={13} aria-hidden="true" />
                    Saisissez au moins {MIN_RECHERCHE_EC} caractères.
                  </small>
                )}
                {!isSearchingExperts && retourRechercheEC === 'aucun' && (
                  <small className={styles.expertSearchFeedback} data-tone="empty">
                    <SearchX size={13} aria-hidden="true" />
                    {estSec ? 'Aucune SEC trouvée' : 'Aucun expert-comptable trouvé'} pour « {searchEC.trim()} ».
                    Vérifiez le type de client.
                  </small>
                )}
                {!isSearchingExperts && retourRechercheEC === 'erreur' && (
                  <small className={styles.expertSearchFeedback} data-tone="error" role="alert">
                    <AlertTriangle size={13} aria-hidden="true" />
                    Recherche impossible pour le moment. Vérifiez la connexion et réessayez.
                  </small>
                )}
                {!isSearchingExperts && retourRechercheEC === 'trop' && (
                  <small className={styles.expertSearchFeedback} data-tone="more">
                    <ListFilter size={13} aria-hidden="true" />
                    Seuls les {LIMITE_RECHERCHE_EC} premiers résultats sont affichés : précisez la recherche.
                  </small>
                )}
              </div>
            </div>
          ) : (
            <>
              <div className={`${styles.field} ${styles.col4}`}>
                <label>{libelleNomClient(formData.type_client)} *</label>
                <div style={{ position: 'relative' }}>
                  <input
                    type="text"
                    value={formData.client_nom}
                    onChange={(e) => {
                      // Nouvelle saisie : on quitte le client sélectionné.
                      if (clientId) resetClientSelection()
                      setFormData(prev => ({ ...prev, client_nom: e.target.value }))
                    }}
                    onFocus={() => {
                      if (clientSuggestions.length > 0) setShowClientDropdown(true)
                    }}
                    onBlur={() => {
                      window.setTimeout(() => setShowClientDropdown(false), 150)
                    }}
                    placeholder="Tapez le nom : les clients existants seront proposés"
                    style={{ borderColor: clientId ? '#10b981' : undefined }}
                    required
                  />
                  {clientId && (
                    <span style={{ position: 'absolute', right: '12px', top: '50%', transform: 'translateY(-50%)', color: '#10b981', fontWeight: 'bold' }}><Check size="1em" aria-hidden="true" /></span>
                  )}
                </div>
                {showClientDropdown && clientSuggestions.length > 0 && (
                  <div className={styles.dropdown} onMouseDown={(e) => e.preventDefault()}>
                    {clientSuggestions.map((c) => (
                      <div key={c.id} onClick={() => selectClient(c)} className={styles.dropdownItem}>
                        <strong>{c.nom}</strong>
                        {(c.email || c.telephone) && (
                          <span style={{ color: '#6b7280', fontSize: '12px' }}>
                            {' '}— {[c.email, c.telephone].filter(Boolean).join(' · ')}
                          </span>
                        )}
                        {typeof c.nb_encaissements === 'number' && c.nb_encaissements > 0 && (
                          <div style={{ fontSize: '11px', color: '#0369a1' }}>
                            {c.nb_encaissements} encaissement{c.nb_encaissements > 1 ? 's' : ''}
                            {c.dernier_encaissement
                              ? ` · dernier le ${format(new Date(c.dernier_encaissement), 'dd/MM/yyyy')}`
                              : ''}
                          </div>
                        )}
                        {Number(c.nb_impayes) > 0 && (
                          // Dès la frappe : la dette annoncée devient le chemin
                          // vers la note à solder, sans passer par la sélection.
                          <button
                            type="button"
                            className={styles.creanceLigneBouton}
                            onClick={(e) => {
                              e.stopPropagation()
                              selectClient(c)
                              setPayeurAuxNotes({ cible: { client_id: String(c.id) }, libelle: c.nom })
                            }}
                          >
                            <AlertTriangle size={12} aria-hidden="true" />
                            Doit <span className={styles.creanceMontant}>{formatCurrency(c.reste_du)}</span>
                            {' '}sur {c.nb_impayes} note{Number(c.nb_impayes) > 1 ? 's' : ''}
                            {' — Compléter le paiement'}
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                )}
                {banniereCreance(
                  creanceClient,
                  'Ce client',
                  clientId ? { client_id: clientId } : { nom: formData.client_nom },
                  formData.client_nom || 'ce client',
                )}
                {!clientId && !creanceClient && banniereCreance(
                  creanceNomLibre,
                  'Un payeur de ce nom (ancienne note, sans fiche)',
                  { mots: formData.client_nom },
                  formData.client_nom,
                )}
                {isSearchingClients && <small>Recherche de clients…</small>}
                {clientId ? (
                  <small style={{ color: '#059669' }}>
                    <Check size="1em" style={{ verticalAlign: '-0.125em' }} aria-hidden="true" /> Client existant sélectionné — ses informations seront réutilisées (pas de doublon).
                  </small>
                ) : formData.client_nom.trim().length >= 2 && !isSearchingClients && clientSuggestions.length === 0 ? (
                  <small style={{ color: '#92400e' }}>
                    Nouveau client : il sera enregistré dans la base avec ses coordonnées ci-dessous.
                  </small>
                ) : null}
              </div>
                {/* Le sexe tient dans une seule colonne : deux valeurs,
                    deux boutons, à côté de l'email et du téléphone. */}
                {demandeLeSexe && (
                  <div className={`${styles.field} ${styles.col1}`}>
                    <label id="client-sexe-label">Sexe *</label>
                    <div
                      className={styles.segmented}
                      role="radiogroup"
                      aria-labelledby="client-sexe-label"
                      aria-required="true"
                    >
                      {SEXES.map(({ value, libelle }) => (
                        <button
                          key={value}
                          type="button"
                          role="radio"
                          aria-checked={clientSexe === value}
                          aria-label={libelle}
                          title={libelle}
                          className={
                            clientSexe === value
                              ? `${styles.segmentedItem} ${styles.segmentedItemActive}`
                              : styles.segmentedItem
                          }
                          onClick={() => setClientSexe(value)}
                        >
                          {value}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                <div className={`${styles.field} ${styles.col3}`}>
                  <label>Email du client</label>
                  <input
                    type="email"
                    value={clientEmail}
                    onChange={(e) => setClientEmail(e.target.value)}
                    placeholder="exemple@domaine.com"
                  />
                </div>
                <div className={`${styles.field} ${demandeLeSexe ? styles.col2 : styles.col3}`}>
                  <label>Téléphone du client</label>
                  <input
                    type="text"
                    value={clientTelephone}
                    onChange={(e) => setClientTelephone(e.target.value)}
                    placeholder="+243 ..."
                  />
                </div>
            </>
          )}
          </div>
          </div>
          )}

          {!estFondsDeTiers && (
          <div className={styles.formSection}>
          <h4 className={styles.formSectionTitle}>Affectation comptable</h4>
          <div className={styles.compactGrid}>
            {renderServiceField(colAffectation.service)}

            <div className={`${styles.field} ${colAffectation.centre}`}>
              <label>Centre de coût</label>
              <input type="text" value={selectedServiceLabel} disabled />
            </div>
            <div className={`${styles.field} ${colAffectation.projet}`}>
              <label>Projet / Activité</label>
              <select
                value={formData.project_activity_id}
                onChange={e => {
                  setProjetChoisiALaMain(true)
                  setFormData(prev => ({ ...prev, project_activity_id: e.target.value }))
                }}
              >
                <option value="">Aucun (facultatif)</option>
                {projetsActivites.map(item => (
                  <option key={item.id} value={item.id}>
                    {item.code} - {item.libelle} ({item.type === 'PROJET' ? 'Projet' : 'Activité'})
                  </option>
                ))}
              </select>
              {!projetChoisiALaMain && projetPropose && (
                <small className={styles.fieldHint}>Proposé par le libellé saisi.</small>
              )}
              {!projetChoisiALaMain && projetsProposesParLignes.length > 1 && (
                <small className={styles.warningText}>
                  Les libellés renvoient à {projetsProposesParLignes.length} projets différents : choisissez celui
                  de l'encaissement.
                </small>
              )}
              {projetChoisiALaMain && projetPropose && formData.project_activity_id !== projetPropose && (
                <button
                  type="button"
                  className={styles.tarifForcer}
                  onClick={() => setProjetChoisiALaMain(false)}
                >
                  Reprendre le projet du libellé ({libelleProjet(projetPropose)})
                </button>
              )}
            </div>
          </div>
          </div>
          )}

          <div className={styles.formSection}>
          <div className={styles.articleSection}>
            <div className={styles.articleHeader}>
              <h3>{estFondsDeTiers ? 'Détail du fonds' : 'Articles du poste budgétaire'}</h3>
              <button type="button" onClick={addArticle} className={styles.secondaryBtn}>Ajouter une ligne</button>
            </div>
            <datalist id="encaissement-libelles">
              {/* Un tarif annonce ce qu'il engage : prix, poste, ou les deux.
                  Les libellés sans tarif restent de simples suggestions. */}
              {tarifs.map((tarif) => (
                <option key={`tarif-${tarif.id}`} value={tarif.libelle}>
                  {[
                    tarif.montant !== null && tarif.montant !== undefined
                      ? `${formatCurrency(toNumber(tarif.montant))} ${tarif.devise}`
                      : null,
                    tarif.budget_poste_id ? tarif.budget_poste_libelle : null,
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </option>
              ))}
              {libellePresets
                .filter((l) => !tarifParLibelle.has(normaliserLibelle(l)))
                .map((l) => <option key={l} value={l} />)}
            </datalist>
            <div className={styles.articleTableWrap}>
              <table
                className={`${styles.articleTable} ${styles.articleTableAvecPaye}`}
              >
                <thead>
                  <tr>
                    <th>Libellé</th>
                    <th>Quantité</th>
                    <th>Prix unitaire</th>
                    <th>Total</th>
                    <th>Payé (USD)</th>
                    <th>Reste</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {articles.map((article, index) => {
                    const row = articleRows[index]
                    const tarifLigne = tarifDeLigne(article)
                    const prixVerrouille =
                      !!tarifLigne &&
                      tarifLigne.montant !== null &&
                      tarifLigne.montant !== undefined &&
                      !article.force
                    return (
                      <tr key={`article-${index}`}>
                        <td data-label="Libellé">
                      <input
                        type="text"
                        value={article.libelle}
                        onChange={(e) => updateArticle(index, 'libelle', e.target.value)}
                        onKeyDown={(e) => handleArticleKeyDown(e, index)}
                        list="encaissement-libelles"
                        placeholder="Libellé de l'article"
                        required
                      />
                      {/* Le poste tenu par le tarif se lit sous le libellé : le
                          caissier voit où tombe la recette sans quitter la ligne. */}
                      {tarifLigne?.budget_poste_id && (
                        <span className={styles.tarifPoste}>
                          → {tarifLigne.budget_poste_libelle}
                        </span>
                      )}
                      {/* Plusieurs lignes : chacune peut tomber sur son poste.
                          Un tarif qui impose le sien l'affiche ci-dessus. */}
                      {impacteLeBudget && articles.length >= 2 && !tarifLigne?.budget_poste_id && (
                        <select
                          className={styles.lignePoste}
                          value={article.budget_poste_id ? String(article.budget_poste_id) : ''}
                          onChange={(e) => choisirPosteLigne(index, e.target.value)}
                          aria-label={`Poste budgétaire de la ligne ${article.libelle || index + 1}`}
                        >
                          <option value="">Poste : celui de l'encaissement</option>
                          {postesImputables.map((poste) => (
                            <option key={poste.id} value={poste.id}>
                              {poste.code} - {poste.libelle}
                            </option>
                          ))}
                        </select>
                      )}
                      {tarifLigne?.project_activity_id && libelleProjet(String(tarifLigne.project_activity_id)) && (
                        <span className={styles.tarifPoste}>
                          Projet : {libelleProjet(String(tarifLigne.project_activity_id))}
                        </span>
                      )}
                        </td>
                        <td data-label="Quantité">
                      <input
                        type="text"
                        inputMode="decimal"
                        pattern="[0-9]+(\\.[0-9]+)?"
                        value={article.quantite}
                        onChange={(e) => updateArticle(index, 'quantite', normalizeDecimalInput(e.target.value))}
                        onKeyDown={(e) => handleArticleKeyDown(e, index)}
                        required
                      />
                        </td>
                        <td data-label="Prix unitaire">
                      <input
                        type="number"
                        inputMode="decimal"
                        min="0"
                        step="0.01"
                        value={article.prix_unitaire}
                        onChange={(e) => updateArticle(index, 'prix_unitaire', e.target.value)}
                        onKeyDown={(e) => handleArticleKeyDown(e, index)}
                        disabled={prixVerrouille}
                        title={prixVerrouille ? `Prix fixé par le tarif « ${tarifLigne?.libelle} »` : undefined}
                        required
                      />
                      {prixVerrouille && peutForcerTarif && (
                        <button
                          type="button"
                          className={styles.tarifForcer}
                          onClick={() => forcerMontant(index)}
                        >
                          Forcer le montant
                        </button>
                      )}
                      {article.force && tarifLigne?.montant !== null && tarifLigne?.montant !== undefined && (
                        <span className={styles.tarifForce}>
                          Tarif : {formatCurrency(toNumber(tarifLigne.montant))} — l'écart sera journalisé
                        </span>
                      )}
                        </td>
                        <td data-label="Total"><strong>{formatCurrency(row?.montant || 0)}</strong></td>
                        {(
                          <td data-label="Payé">
                            <input
                              type="number"
                              inputMode="decimal"
                              min="0"
                              step="0.01"
                              value={article.paye ?? ''}
                              placeholder="0"
                              onChange={(e) => saisirPayeLigne(index, e.target.value)}
                              disabled={!row || !ligneValide(row) || row.montant <= 0}
                              aria-label={`Payé sur la ligne ${article.libelle || index + 1} (USD)`}
                            />
                          </td>
                        )}
                        {(
                          <td data-label="Reste" className={styles.articleReste}>
                            {formatCurrency(Math.max(0, roundMoney((row?.montant || 0) - payesLignes[index])))}
                          </td>
                        )}
                        <td data-label="Action">
                    <button
                      type="button"
                      className={styles.iconBtn}
                      onClick={() => removeArticle(index)}
                      disabled={articles.length === 1}
                      aria-label="Retirer l'article"
                      title="Retirer l'article"
                    >
                      ×
                    </button>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
                <tfoot>
                  <tr>
                    <td colSpan={3} className={styles.articleTotalLabel}>Total général</td>
                    <td className={styles.articleTotalValue} data-label="Total général">{formatCurrency(montantTotalArticles)}</td>
                    <td className={styles.articleTotalValue} data-label="Payé">
                      {formatCurrency(montantPayeNoteUSD)}
                    </td>
                    <td className={styles.articleTotalValue} data-label="Reste">
                      {formatCurrency(Math.max(0, roundMoney(montantTotalArticles - montantPayeNoteUSD)))}
                    </td>
                    <td className={styles.articleTotalSpacer} />
                  </tr>
                </tfoot>
              </table>
            </div>
            {/* Le payé se tape sur chaque ligne ; le montant payé en découle. */}
            <p className={styles.ventilationBar}>
              Saisissez dans la colonne « Payé » ce que la personne règle sur chaque ligne.
              Le montant payé de l'encaissement en est la somme.
              {formData.devise_perception === 'CDF' ? ' Montants en USD, convertis au taux de la note.' : ''}
              {recetteSource && Math.abs(ecartRecette) > 0.009 && (
                <span className={styles.ventilationEcart} role="status">
                  {' '}Reste à répartir sur les lignes : {formatCurrency(ecartRecette)} USD
                </span>
              )}
            </p>
          </div>
          </div>

          {/* L'imputation se lit APRÈS les lignes : un libellé tarifé porte son
              poste, si bien que les lignes répondent souvent d'elles-mêmes à la
              question que cette section posait auparavant. */}
          {!estFondsDeTiers && (
          <div className={styles.formSection}>
          <h4 className={styles.formSectionTitle}>Imputation budgétaire</h4>
          <div className={styles.compactGrid}>
            {impacteLeBudget && (
            <div className={`${styles.field} ${colImputation.poste}`}>
              <label>
                Poste budgétaire *
                {!formData.budget_poste_id && postePrincipalDesLignes && (
                  <span className={styles.tarifPoste}>
                    {libellePosteDesLignes
                      ? `Défini par les lignes : ${libellePosteDesLignes}`
                      : 'Défini par les libellés tarifés'}
                  </span>
                )}
              </label>
              <div style={{ position: 'relative' }}>
                <input
                  type="text"
                  value={budgetSearch}
                  onChange={(e) => {
                    setBudgetSearch(e.target.value)
                    setFormData(prev => ({ ...prev, budget_poste_id: '' }))
                    setShowBudgetDropdown(true)
                  }}
                  onFocus={() => setShowBudgetDropdown(true)}
                  onBlur={() => setTimeout(() => setShowBudgetDropdown(false), 120)}
                  placeholder={
                    libellePosteDesLignes && !formData.budget_poste_id
                      ? `Déduit des lignes : ${libellePosteDesLignes}`
                      : 'Rechercher par code, libellé ou catégorie'
                  }
                />
                {showBudgetDropdown && filteredBudgetTree.length > 0 && (
                  <div className={`${styles.dropdown} ${styles.dropdownWide}`} data-tree-scroll onMouseDown={e => e.preventDefault()}>
                    {filteredBudgetTree.map(node => <BudgetDropdownNode key={node.id} node={node} depth={0} />)}
                  </div>
                )}
              </div>
            </div>
            )}
            <div className={`${styles.field} ${colImputation.compte}`}>
              <label>Compte comptable</label>
              <input
                type="text"
                value={impacteLeBudget ? (budgetSearch || 'Déduit du poste budgétaire') : 'Sans imputation budgétaire'}
                disabled
              />
            </div>
            <div className={`${styles.field} ${colImputation.total}`}>
              <label>Total comptable (USD)</label>
              <input type="text" value={formatCurrency(montantTotalArticles)} disabled />
            </div>
            {impacteLeBudget && postesDistinctsDesLignes > 1 && (
              <div className={`${styles.field} ${styles.col6}`}>
                <small className={styles.warningText}>
                  Les lignes portent {postesDistinctsDesLignes} postes différents. Chacune garde le sien ;
                  l'encaissement, lui, sera rattaché à {libellePosteDesLignes || 'celui qui porte le plus gros montant'}.
                </small>
              </div>
            )}
          </div>
          </div>
          )}

          <div className={styles.formSection}>
          <h4 className={styles.formSectionTitle}>Paiement</h4>
          <div className={styles.compactGrid}>
            {/* Ligne 1 — les montants : total dû, devise, montant remis. */}
            <div className={`${styles.field} ${styles.col3}`}>
              <label>Montant total</label>
              <input type="text" value={formatCurrency(montantTotalArticles)} disabled />
            </div>
            {/* Trois lettres : le champ n'a pas besoin d'une colonne entière. */}
            <div className={`${styles.field} ${styles.col1}`}>
              <label>Devise *</label>
              <select
                value={formData.devise_perception}
                onChange={(e) => setFormData(prev => ({
                  ...prev,
                  devise_perception: e.target.value === 'CDF' ? 'CDF' : 'USD',
                }))}
                disabled={verrouBanque}
                title={destinationLock?.canal === 'BANQUE' ? 'Déverrouillez la destination pour changer de devise' : undefined}
              >
                <option value="USD">USD</option>
                <option value="CDF">CDF</option>
              </select>
            </div>
            <div className={`${styles.field} ${styles.col2}`}>
              <label>Montant payé ({formData.devise_perception}) *</label>
              <input
                type="number"
                inputMode="decimal"
                step="0.01"
                min="0"
                value={formData.montant_paye}
                onChange={e => recetteSource && setFormData(prev => ({ ...prev, montant_paye: e.target.value }))}
                readOnly={!recetteSource}
                title={recetteSource ? 'Montant de la recette à identifier' : 'Somme du payé des lignes'}
                required
              />
            </div>

            {/* Ligne 2 — le canal est choisi une seule fois, en haut du formulaire. */}
            {formData.canal === 'BANQUE' ? (
              <div className={`${styles.field} ${styles.col3}`}>
                <label>Compte bancaire *</label>
                <select
                  value={formData.compte_bancaire_id}
                  onChange={(e) => setFormData(prev => ({ ...prev, compte_bancaire_id: e.target.value }))}
                  disabled={verrouBanque}
                  required
                >
                  <option value="">Sélectionner un compte bancaire</option>
                  {filteredComptes.map(c => (
                    <option key={c.id} value={c.id}>
                      {libelleCompteBancaire(c)}
                    </option>
                  ))}
                </select>
                {filteredComptes.length === 0 && <small className={styles.warningText}>Aucun compte bancaire disponible pour cette devise.</small>}
              </div>
            ) : null}
            {/* En caisse, le mode est nécessairement les espèces : une liste à une
                seule entrée ne se choisit pas, le récapitulatif l'affiche. */}
            {formData.canal === 'BANQUE' && (
              <div className={`${styles.field} ${styles.col3}`}>
                <label>Mode de paiement *</label>
                <select
                  value={formData.mode_paiement}
                  onChange={e => setFormData(prev => ({ ...prev, mode_paiement: e.target.value as ModePaiement }))}
                  disabled={recetteSource !== null}
                >
                  <option value="mobile_money">Mobile Money</option>
                  <option value="card">Carte</option>
                  <option value="virement">Opération bancaire</option>
                  <option value="cheque">Chèque</option>
                </select>
              </div>
            )}
            {/* Ligne 3 — référence de l'opération et date. */}
            {formData.mode_paiement !== 'cash' && (
              <div className={`${styles.field} ${styles.col4}`}>
                <label>{referenceLabel}</label>
                <input
                  type="text"
                  value={formData.reference}
                  onChange={e => setFormData(prev => ({ ...prev, reference: e.target.value }))}
                  placeholder={formData.mode_paiement === 'cheque' ? 'N° chèque' : 'Référence'}
                />
              </div>
            )}
            <div className={`${styles.field} ${styles.col2}`}>
              <label>Date d’encaissement *</label>
              <input
                type="date"
                value={formData.date_encaissement}
                onChange={e => setFormData(prev => ({ ...prev, date_encaissement: e.target.value }))}
                required
                disabled={!peutAntidater}
                min={dateMinimale}
                max={antidatageIllimite ? undefined : aujourdHui}
                title={
                  antidatageIllimite
                    ? 'Super administrateur : vous pouvez régulariser une saisie à une date antérieure'
                    : antidatageBanque
                      ? 'Date de réception par la banque, jusqu’à un mois en arrière'
                      : "L'opération est horodatée par le serveur"
                }
              />
              {antidatageBanque && dateMinimale && (
                <small className={styles.fieldHint}>
                  Date de la banque, au plus tôt le {format(new Date(`${dateMinimale}T00:00:00`), 'dd/MM/yyyy')}.
                </small>
              )}
              {!peutAntidater && (
                <small className={styles.fieldHint}>
                  Horodatage automatique par le serveur.
                </small>
              )}
            </div>
            {!estFondsDeTiers && estTypeClientExpert(formData.type_client) && (
              <div className={`${styles.field} ${styles.col2}`}>
                <label htmlFor={`${formId}-exercice`}>Exercice *</label>
                <select
                  id={`${formId}-exercice`}
                  value={exerciceNote}
                  onChange={e => setExerciceChoisi(e.target.value)}
                  title="L'exercice que cette note règle, même si elle est encaissée l'année suivante"
                >
                  {exercicesPossibles.map(annee => <option key={annee} value={annee}>{annee}</option>)}
                </select>
                <small className={styles.fieldHint}>
                  {posteArrieres && !exerciceChoisi ? 'Arriérés : compte' : 'Compte'} pour le Tableau {exerciceNote + 1}.
                </small>
              </div>
            )}
            <div className={`${styles.field} ${formData.mode_paiement !== 'cash' ? styles.col6 : styles.col4}`}>
              <label>Description</label>
              <textarea
                value={formData.description}
                onChange={e => setFormData(prev => ({ ...prev, description: e.target.value }))}
                rows={2}
                placeholder="Objet de l'encaissement (repris dans la liste et les exports)"
              />
            </div>
          </div>
          </div>

          <div className={styles.formSection}>
            <h4 className={styles.formSectionTitle}>Pièces justificatives</h4>
            <label className={styles.fileDropZone}>
              <input
                type="file"
                multiple
                onChange={(event) => setJustificatifs(Array.from(event.target.files || []))}
              />
              <span>Déposer ou sélectionner des fichiers</span>
              <small>Facture, bordereau, reçu, preuve d'opération…</small>
            </label>
            {justificatifs.length > 0 && (
              <div className={styles.fileList}>
                {justificatifs.map((file, index) => (
                  <div className={styles.fileItem} key={`${file.name}-${file.lastModified}`}>
                    <div>
                      <strong>{file.name}</strong>
                      <span>{file.type || 'Type inconnu'} · {(file.size / 1024).toFixed(1)} Ko</span>
                    </div>
                    <button type="button" onClick={() => setJustificatifs((prev) => prev.filter((_, idx) => idx !== index))}>
                      Supprimer
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
            </div>
            {isPage && (
              <aside className={styles.encaissementSummaryPanel} aria-label="Résumé de l'encaissement">
                <div className={styles.summaryPanelHeader}>
                  <span>Résumé</span>
                  <strong>{montantTotalArticles > 0 ? formatCurrency(montantTotalArticles) : 'Aucun montant'}</strong>
                </div>
                <div className={styles.balanceStatus} data-balanced={solde <= 0 && montantTotalArticles > 0 ? 'true' : 'false'}>
                  {solde <= 0 && montantTotalArticles > 0 ? 'Encaissement équilibré' : 'Montant à compléter'}
                </div>
                <div className={styles.summaryRows}>
                  {estFondsDeTiers ? (
                    <div><span>Tiers concerné</span><strong>{formData.ft_tiers_selection === ORGANISATION_OTHER_VALUE ? formData.ft_tiers_nom_libre || 'Autre tiers' : ftTiersLabel || 'Organisation à sélectionner'}</strong></div>
                  ) : (
                    <>
                      <div><span>Client</span><strong>{clientSummary}</strong></div>
                      <div><span>Type de client</span><strong>{TYPE_CLIENT_LABELS[formData.type_client] || formData.type_client}</strong></div>
                      <div><span>Service / Commission</span><strong>{selectedServiceLabel}</strong></div>
                      <div><span>Projet / Activité</span><strong>{selectedProjectActivityLabel}</strong></div>
                      <div><span>Poste budgétaire</span><strong>{budgetSearch || 'Non sélectionné'}</strong></div>
                    </>
                  )}
                  <div><span>Articles</span><strong>{validArticleRows.length} ligne{validArticleRows.length > 1 ? 's' : ''}</strong></div>
                </div>
                <div className={styles.amountReview}>
                  <div><span>Sous-total</span><strong>{formatCurrency(montantTotalArticles)}</strong></div>
                  <div><span>Montant payé</span><strong>{formatCurrency(montantPayeUSD)}</strong></div>
                  <div className={solde > 0 ? styles.amountWarning : styles.amountCurrent}>
                    <span>Solde éventuel</span><strong>{formatCurrency(solde)}</strong>
                  </div>
                </div>
                <div className={styles.summaryDestination} data-canal={formData.canal.toLowerCase()}>
                  <div><span>Encaisser sur</span><strong>{formData.canal === 'CAISSE' ? 'Caisse' : 'Banque'}</strong></div>
                  {formData.canal === 'BANQUE' && (
                    <div><span>Compte bancaire</span><strong>{selectedCompteLabel}</strong></div>
                  )}
                </div>
                <div className={styles.summaryRows}>
                  <div><span>Mode</span><strong>{modePaiementLabel[formData.mode_paiement]}</strong></div>
                  <div><span>Devise</span><strong>{formData.devise_perception}</strong></div>
                  <div><span>Statut prévu</span><strong>{expectedStatus}</strong></div>
                </div>
              </aside>
            )}
          </div>

          <div className={styles.formActions}>
            <button type="button" onClick={onClose} className={styles.secondaryBtn} disabled={activeSubmitAction !== null}>Annuler</button>
            <button type="button" onClick={handleCreateProforma} className={styles.secondaryBtn} disabled={activeSubmitAction !== null || (contextLocked && isCashClosed && formData.canal === 'CAISSE')}>
              {activeSubmitAction === 'proforma' ? 'Génération en cours…' : 'Générer la pro forma'}
            </button>
            <button type="button" onClick={resetForm} className={styles.secondaryBtn} disabled={activeSubmitAction !== null}>Réinitialiser</button>
            <button type="submit" className={styles.primaryBtn} disabled={activeSubmitAction !== null || (contextLocked && isCashClosed && formData.canal === 'CAISSE')}>
              {activeSubmitAction === 'submit' ? 'Enregistrement en cours…' : 'Enregistrer et valider'}
            </button>
          </div>
        </form>
      </div>
    </div>

    {/* Hors du formulaire à dessein : le règlement en porte un, et deux
        formulaires imbriqués ne sont pas du HTML valide. */}
    {payeurAuxNotes && (
      <NotesImpayeesPanel
        cible={payeurAuxNotes.cible}
        libelle={payeurAuxNotes.libelle}
        onClose={() => setPayeurAuxNotes(null)}
        onCreanceChange={({ total_du, nb_notes }) => {
          const creance = nb_notes > 0 ? { reste: total_du, notes: nb_notes } : null
          if (payeurAuxNotes.cible.expert_comptable_id) setCreanceExpert(creance)
          else if (payeurAuxNotes.cible.mots) setCreanceNomLibre(creance)
          else setCreanceClient(creance)
        }}
      />
    )}
    </>
  )
}

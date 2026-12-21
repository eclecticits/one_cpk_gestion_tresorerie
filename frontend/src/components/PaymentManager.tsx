import { useMemo, useState, useEffect } from 'react'
import { getPaymentHistory, createPayment, cancelPayment, annulerResteDu, CanalPaiement, PaymentHistoryItem } from '../api/payments'
import { listComptesBancaires } from '../api/banques'
import { listCaissesEnCache, type Caisse } from '../api/caisses'
import { useContexteTresorerie } from '../hooks/useContexteTresorerie'
import { apiRequest } from '../lib/apiClient'
import { Encaissement, EncaissementArticle, ModePaiement } from '../types'
import type { CompteBancaire } from '../types/banque'
import { format } from 'date-fns'
import { Ban, Banknote, Check, CreditCard, Inbox, Mail, Plus, Scissors, Wand2 } from 'lucide-react'
import { formatAmount, toNumber } from '../utils/amount'
import styles from './PaymentManager.module.css'
import { useToast } from '../hooks/useToast'
import { useTreasuryLock } from '../hooks/useTreasuryLock'
import { usePermissions } from '../hooks/usePermissions'
import { useConfirmWithInput } from '../contexts/ConfirmContext'

/** Un endroit où l'argent peut entrer, et le moyen qui va avec.
 *
 *  Le moyen ne se choisit pas à part : on ne dépose pas d'espèces au tiroir par
 *  virement, et un virement n'entre pas en caisse. Les deux champs séparés
 *  laissaient composer ces paires impossibles ; ici, choisir la destination
 *  décide du moyen.
 */
type Destination = {
  value: string
  libelle: string
  canal: CanalPaiement
  compteId?: number
  caisseId?: number
  mode: ModePaiement
}

interface PaymentManagerProps {
  encaissement: Encaissement
  onClose: () => void
  onUpdate: () => void
}

export default function PaymentManager({ encaissement, onClose, onUpdate }: PaymentManagerProps) {
  const { notifyError, notifyWarning, notifySuccess } = useToast()
  const { hasPermission } = usePermissions()
  const confirmWithInput = useConfirmWithInput()
  // Même droit que « Annuler l'opération » : rendre de l'argent ou effacer une dette.
  const canCancel = hasPermission('cancel_encaissement')
  const [annulationEnCours, setAnnulationEnCours] = useState(false)
  const [history, setHistory] = useState<PaymentHistoryItem[]>([])
  const [loading, setLoading] = useState(true)
  const [showAddPayment, setShowAddPayment] = useState(false)
  const [sendingRelance, setSendingRelance] = useState(false)
  const MAX_RELANCES = 3
  const [relanceCount, setRelanceCount] = useState<number>(Number((encaissement as any).relance_count || 0))
  const [derniereRelance, setDerniereRelance] = useState<string | null>(
    (encaissement as any).derniere_relance_le || null
  )
  const relanceLimiteAtteinte = relanceCount >= MAX_RELANCES

  const handleRelance = async () => {
    if (sendingRelance || relanceLimiteAtteinte) return
    setSendingRelance(true)
    try {
      const res = await apiRequest<any>('POST', `/encaissements/${encaissement.id}/relance-solde`)
      if (typeof res?.relance_count === 'number') setRelanceCount(res.relance_count)
      setDerniereRelance(new Date().toISOString())
      notifySuccess('Relance envoyée', res?.detail || 'Le client a été relancé par email pour le solde restant.')
    } catch (error: any) {
      notifyError('Relance impossible', error?.payload?.detail || error?.message || 'Erreur lors de la relance.')
    } finally {
      setSendingRelance(false)
    }
  }
  // La destination se choisit versement par versement : un client qui a versé
  // un acompte au guichet peut solder par virement, et l'argent doit alors
  // entrer en banque, pas au tiroir.
  const { isCaisseClosed } = useTreasuryLock()
  const deviseNote = ((encaissement as any).devise_perception || 'USD').toUpperCase()
  const canalNote: CanalPaiement = ((encaissement as any).canal || 'CAISSE') === 'BANQUE' ? 'BANQUE' : 'CAISSE'
  const [comptesBancaires, setComptesBancaires] = useState<CompteBancaire[]>([])
  const [caisses, setCaisses] = useState<Caisse[]>([])
  // Le choix par défaut attend les deux listes : fait plus tôt, il retombait
  // sur la caisse (seule destination connue) et ne se refaisait plus.
  const [comptesCharges, setComptesCharges] = useState(false)
  const [caissesChargees, setCaissesChargees] = useState(false)
  // L'espace où l'on travaille : son tiroir ou son compte est proposé d'abord,
  // quel que soit l'endroit où la note a commencé.
  const contexte = useContexteTresorerie()

  // Même libellé qu'à l'encaissement : la banque d'abord, puis l'intitulé et la
  // devise. Un compte doit se reconnaître d'un écran à l'autre sans hésitation.
  const libelleCompte = (compte: CompteBancaire) =>
    `${compte.banque?.nom || 'Banque'} - ${compte.intitule} (${compte.devise})`
  const [paymentData, setPaymentData] = useState({
    montant: '',
    destination: '',
    reference: '',
    notes: '',
  })
  /** Part saisie de CE versement sur chaque ligne (USD), par id de ligne.
   *  `null` : rien de saisi, la ligne la plus ancienne se paie d'abord. */
  const [partsSaisies, setPartsSaisies] = useState<Record<string, string> | null>(null)
  /** Lignes de la note avec leur payé : la liste des encaissements ne les
   *  porte pas, on les relit sur la note elle-même. */
  const [articlesNote, setArticlesNote] = useState<EncaissementArticle[]>(encaissement.articles || [])
  const chargerLignes = async () => {
    try {
      const note = await apiRequest<Encaissement>('GET', `/encaissements/${encaissement.id}`)
      setArticlesNote(note?.articles || [])
    } catch {
      // Sans les lignes, le versement suit la règle par défaut : rien ne bloque.
    }
  }

  const comptesEligibles = useMemo(
    () =>
      comptesBancaires.filter(
        (compte) =>
          String(compte.devise || '').toUpperCase() === deviseNote &&
          String(compte.account_type || 'BANK').toUpperCase() === 'BANK'
      ),
    [comptesBancaires, deviseNote]
  )

  // Caisse fermée : plus rien n'entre au tiroir, elle disparaît de la liste,
  // mais un virement reste encaissable.
  const destinations = useMemo<Destination[]>(() => {
    const items: Destination[] = []
    const actives = caisses.filter((c) => c.is_active !== false)
    if (actives.length > 1) {
      // Plusieurs caisses : chacune ouverte est une destination, sinon l'argent
      // irait toujours à la caisse par défaut.
      actives
        .filter((c) => c.est_ouverte)
        .forEach((c) => {
          items.push({ value: `CAISSE:${c.id}`, libelle: `Caisse ${c.nom} (espèces)`, canal: 'CAISSE', caisseId: c.id, mode: 'cash' })
        })
    } else if (!isCaisseClosed) {
      items.push({ value: 'CAISSE', libelle: 'Caisse (espèces)', canal: 'CAISSE', mode: 'cash' })
    }
    comptesEligibles.forEach((compte) => {
      items.push({
        value: `BANQUE:${compte.id}`,
        libelle: libelleCompte(compte),
        canal: 'BANQUE',
        compteId: compte.id,
        mode: 'virement',
      })
    })
    return items
  }, [comptesEligibles, isCaisseClosed, caisses])

  const destinationChoisie = destinations.find((d) => d.value === paymentData.destination) || null

  useEffect(() => {
    loadHistory()
    void chargerLignes()
  }, [encaissement.id])

  useEffect(() => {
    listComptesBancaires({ active: true })
      .then(setComptesBancaires)
      .catch(() => setComptesBancaires([]))
      .finally(() => setComptesCharges(true))
    listCaissesEnCache()
      .then((liste) => setCaisses(Array.isArray(liste) ? liste : []))
      .catch(() => setCaisses([]))
      .finally(() => setCaissesChargees(true))
  }, [])

  // Par défaut : l'espace où l'on travaille (sa caisse, son compte), sinon là
  // où la note a commencé. Une note commencée à la banque se solde ainsi à la
  // caisse depuis la caisse, et inversement. Se tromper de compte de dépôt ne se
  // rattrape qu'au rapprochement : rien n'est deviné au-delà de ces deux règles.
  useEffect(() => {
    if (!comptesCharges || !caissesChargees) return
    if (destinations.length === 0) return
    if (destinations.some((d) => d.value === paymentData.destination)) return
    const compteNote = (encaissement as any).compte_bancaire_id
    const caisseNote = (encaissement as any).caisse_id
    const caisseVoulue = (id: unknown) =>
      destinations.find((d) => d.canal === 'CAISSE' && (d.caisseId === undefined || d.caisseId === Number(id)))
    const depuisEspace =
      contexte.canal === 'CAISSE' && !contexte.tous
        ? caisseVoulue(contexte.caisseId)
        : contexte.canal === 'BANQUE' && !contexte.tous
        ? destinations.find((d) => d.compteId === Number(contexte.compteId))
        : undefined
    const defaut =
      depuisEspace ||
      (canalNote === 'BANQUE'
        ? destinations.find((d) => d.compteId === compteNote)
        : caisseVoulue(caisseNote) || destinations.find((d) => d.canal === 'CAISSE'))
    setPaymentData((prev) => ({ ...prev, destination: (defaut || destinations[0]).value }))
  }, [comptesCharges, caissesChargees, destinations, paymentData.destination, canalNote, encaissement, contexte.canal, contexte.caisseId, contexte.compteId, contexte.tous])

  const loadHistory = async () => {
    try {
      const data = await getPaymentHistory(encaissement.id)
      setHistory(data)
    } catch (error) {
      console.error('Error loading payment history:', error)
    } finally {
      setLoading(false)
    }
  }

  const handleAddPayment = async (e: React.FormEvent) => {
    e.preventDefault()

    const saisie = parseFloat(paymentData.montant)
    if (isNaN(saisie) || saisie <= 0) {
      notifyWarning('Montant invalide', 'Veuillez saisir un montant supérieur à 0.')
      return
    }
    const montant = saisieEnFrancs ? Math.round((saisie / tauxNote) * 100) / 100 : saisie

    if (!destinationChoisie) {
      notifyWarning('Destination manquante', 'Choisissez où cet argent est encaissé.')
      return
    }

    if (lignesMultiples && partsSaisies !== null) {
      const depasse = lignesNote.find((l) => partDe(l.id) - l.reste > 0.009)
      if (depasse) {
        notifyWarning('Répartition par ligne', `La part de « ${depasse.libelle} » dépasse le reste de la ligne (${formatCurrency(depasse.reste)}).`)
        return
      }
      const somme = arrondir(lignesNote.reduce((t, l) => t + partDe(l.id), 0))
      if (Math.abs(somme - montant) > 0.009) {
        notifyWarning('Répartition par ligne', `Les lignes totalisent ${formatCurrency(somme)} pour un versement de ${formatCurrency(montant)}.`)
        return
      }
    }

    try {
      await createPayment({
        encaissement_id: encaissement.id,
        montant,
        ...(saisieEnFrancs ? { montant_devise: saisie } : {}),
        mode_paiement: destinationChoisie.mode,
        canal: destinationChoisie.canal,
        compte_bancaire_id: destinationChoisie.compteId,
        caisse_id: destinationChoisie.caisseId,
        reference: paymentData.reference || undefined,
        notes: paymentData.notes || undefined,
        // Envoyée seulement si la caisse a réparti elle-même : sinon le
        // serveur applique la règle que l'écran affiche.
        ...(lignesMultiples && partsSaisies !== null
          ? { ventilation: lignesNote.map((l) => ({ article_id: l.id, montant: partDe(l.id) })) }
          : {}),
      })

      setPaymentData((prev) => ({ ...prev, montant: '', reference: '', notes: '' }))
      setPartsSaisies(null)
      setShowAddPayment(false)
      await loadHistory()
      await chargerLignes()
      onUpdate()
      notifySuccess('Paiement ajouté', 'Le paiement a été enregistré.')
    } catch (error: any) {
      console.error('Error adding payment:', error)
      notifyError('Erreur', error.message || 'Impossible d’ajouter le paiement.')
    }
  }

  // Annuler un seul versement mal saisi : la note reste, et redevient due de ce montant.
  const handleCancelPayment = async (payment: PaymentHistoryItem) => {
    if (annulationEnCours) return
    const result = await confirmWithInput({
      title: 'Annuler ce versement ?',
      description: `Le versement de ${formatCurrency(payment.montant, payment.devise)} du ${format(new Date(payment.created_at), 'dd/MM/yyyy')} sera annulé : l'argent sort de ${libelleDestination(payment).toLowerCase() === 'caisse' ? 'la caisse' : libelleDestination(payment)} et la note redevient due de ce montant. Les autres versements ne bougent pas.`,
      confirmText: 'Annuler le versement',
      variant: 'danger',
      inputLabel: 'Motif (obligatoire)',
      inputPlaceholder: 'Ex : montant mal saisi, versement enregistré deux fois',
      inputRequired: true,
      inputMultiline: true,
      inputRows: 3,
    })
    if (!result.confirmed || !result.value?.trim()) return
    setAnnulationEnCours(true)
    try {
      await cancelPayment(payment.id, result.value.trim())
      notifySuccess('Versement annulé', 'Ressaisissez le bon montant si nécessaire.')
      onUpdate()
      onClose()
    } catch (error: any) {
      notifyError('Annulation impossible', error?.message || "Le versement n'a pas pu être annulé.")
    } finally {
      setAnnulationEnCours(false)
    }
  }

  // Réclamation : la note est ramenée à ce qui a été payé, les versements restent.
  const handleAnnulerReste = async () => {
    if (annulationEnCours) return
    const result = await confirmWithInput({
      title: 'Annuler le reste dû ?',
      description: `Le reste de ${formatCurrency(montantRestant)} ne sera plus réclamé : la note est ramenée à ce qui a été payé (${formatCurrency(montantPaye)}) et passe à « Payé ». Les versements ne bougent pas ; aucun mouvement de caisse ni de banque.`,
      confirmText: 'Annuler le reste dû',
      variant: 'danger',
      inputLabel: 'Motif (obligatoire)',
      inputPlaceholder: 'Ex : réclamation du membre acceptée, pénalité contestée',
      inputRequired: true,
      inputMultiline: true,
      inputRows: 3,
    })
    if (!result.confirmed || !result.value?.trim()) return
    setAnnulationEnCours(true)
    try {
      await annulerResteDu(encaissement.id, result.value.trim())
      notifySuccess('Reste dû annulé', 'La note est soldée.')
      onUpdate()
      onClose()
    } catch (error: any) {
      notifyError('Annulation impossible', error?.message || "Le reste dû n'a pas pu être annulé.")
    } finally {
      setAnnulationEnCours(false)
    }
  }

  // Où cet argent est entré. Deux versements d'une même note peuvent viser deux
  // endroits : le lire sur la note effacerait justement ce qu'on cherche ici.
  const libelleDestination = (payment: PaymentHistoryItem) => {
    const canal = payment.canal || canalNote
    if (canal !== 'BANQUE') {
      const nomCaisse = caisses.length > 1 ? caisses.find((c) => c.id === (payment as any).caisse_id)?.nom : undefined
      return nomCaisse ? `Caisse ${nomCaisse}` : 'Caisse'
    }
    const compte = comptesBancaires.find((c) => c.id === payment.compte_bancaire_id)
    return compte ? libelleCompte(compte) : 'Banque'
  }

  const formatCurrency = (amount: string | number | null | undefined, devise: string = 'USD') => {
    return new Intl.NumberFormat('fr-FR', {
      style: 'currency',
      currency: devise === 'CDF' ? 'CDF' : 'USD',
    }).format(toNumber(amount))
  }

  const getStatutLabel = () => {
    switch (encaissement.statut_paiement) {
      case 'non_paye':
        return { text: 'Non payé', color: '#dc2626' }
      case 'partiel':
        return { text: 'Partiellement payé', color: '#f59e0b' }
      case 'complet':
        return { text: 'Payé', color: '#16a34a' }
      case 'avance':
        return { text: 'Paiement en avance', color: '#2563eb' }
      default:
        return { text: 'Inconnu', color: '#6b7280' }
    }
  }

  const montantTotal = toNumber(encaissement.montant_total)
  const montantPaye = toNumber(encaissement.montant_paye)
  const montantRestant = montantTotal - montantPaye
  // Une note en francs est libellée en dollars mais payée en francs : le
  // caissier saisit les francs qu'il reçoit, au taux figé sur la note.
  const tauxNote = toNumber((encaissement as any).taux_change_applique)
  const saisieEnFrancs = deviseNote === 'CDF' && tauxNote > 0
  const deviseSaisie = saisieEnFrancs ? 'CDF' : 'USD'
  const restantSaisie = saisieEnFrancs ? Math.round(montantRestant * tauxNote * 100) / 100 : montantRestant
  const isCancelled = (encaissement.statut_operation || 'ACTIVE') === 'ANNULEE'

  // Lignes de la note, dans l'ordre où la règle par défaut les paie : exercice,
  // puis ordre de la note — le même ordre que le serveur.
  const arrondir = (v: number) => Math.round(v * 100) / 100
  const exerciceNote = Number((encaissement as any).exercice || 0)
  const lignesNote = useMemo(
    () => articlesNote
      .filter((a) => toNumber(a.montant) > 0)
      .map((a) => ({
        id: a.id,
        libelle: a.libelle,
        montant: toNumber(a.montant),
        paye: toNumber(a.montant_paye),
        reste: Math.max(0, arrondir(toNumber(a.montant) - toNumber(a.montant_paye))),
        exercice: Number(a.exercice || exerciceNote || 0),
        ordre: Number(a.sort_order || 0),
      }))
      .sort((x, y) => x.exercice - y.exercice || x.ordre - y.ordre),
    [articlesNote, exerciceNote],
  )
  const libelleLigne = (id: string) => lignesNote.find((l) => l.id === id)?.libelle || 'Ligne retirée'
  const lignesMultiples = lignesNote.length >= 2
  const montantVersementUSD = (() => {
    const saisie = toNumber(paymentData.montant)
    return arrondir(saisieEnFrancs ? saisie / tauxNote : saisie)
  })()
  const partsAuto = useMemo(() => {
    let aPlacer = montantVersementUSD
    const parts: Record<string, number> = {}
    for (const ligne of lignesNote) {
      const part = arrondir(Math.max(0, Math.min(ligne.reste, aPlacer)))
      parts[ligne.id] = part
      aPlacer = arrondir(aPlacer - part)
    }
    return parts
  }, [lignesNote, montantVersementUSD])
  const partDe = (id: string) => (partsSaisies ? arrondir(toNumber(partsSaisies[id] || 0)) : partsAuto[id] || 0)
  const ecartParts = arrondir(montantVersementUSD - lignesNote.reduce((t, l) => t + partDe(l.id), 0))
  const saisirPart = (id: string, valeur: string) => {
    setPartsSaisies((prev) => {
      const base = prev ?? Object.fromEntries(lignesNote.map((l) => [l.id, partsAuto[l.id] ? String(partsAuto[l.id]) : '']))
      return { ...base, [id]: valeur }
    })
  }

  const statut = getStatutLabel()

  // Où l'argent est entré : par destination, versements actifs seulement ; les
  // annulés à part.
  const regrouper = (liste: PaymentHistoryItem[]) => {
    const groupes = new Map<string, { libelle: string; devise: string; montant: number }>()
    for (const p of liste) {
      const libelle = libelleDestination(p)
      const devise = String(p.devise || 'USD')
      const cle = `${libelle}|${devise}`
      const g = groupes.get(cle) || { libelle, devise, montant: 0 }
      g.montant = arrondir(g.montant + toNumber(p.montant))
      groupes.set(cle, g)
    }
    return [...groupes.values()]
  }
  const parDestination = regrouper(history.filter((p) => p.statut !== 'ANNULE'))
  const annules = regrouper(history.filter((p) => p.statut === 'ANNULE'))
  // Dès le premier versement : à la caisse, on doit voir d'un coup d'oeil
  // qu'un acompte a été reçu à la banque (et inversement).
  const montrerRepartition = parDestination.length > 0 || annules.length > 0

  return (
    <div className={styles.modal}>
      <div className={styles.modalContent}>
        <div className={styles.modalHeader}>
          <h2>Gestion des paiements</h2>
          <button onClick={onClose} className={styles.closeBtn}>×</button>
        </div>

        <div className={styles.encaissementInfo}>
          <div className={styles.infoRow}>
            <span className={styles.label}>N° Note de débit:</span>
            <span className={styles.value}>{encaissement.numero_recu}</span>
          </div>
          <div className={styles.infoRow}>
            <span className={styles.label}>Client:</span>
            <span className={styles.value}>
              {encaissement.fonds_tiers_display_name || encaissement.expert_comptable?.nom_denomination || encaissement.client_nom}
            </span>
          </div>
          <div className={styles.infoRow}>
            <span className={styles.label}>Description:</span>
            <span className={styles.value}>{encaissement.description}</span>
          </div>
          {toNumber(encaissement.reste_annule_montant) > 0 && (
            <div className={styles.infoRow}>
              <span className={styles.label}>Reste annulé:</span>
              <span className={styles.value}>
                {formatCurrency(encaissement.reste_annule_montant)}
                {encaissement.reste_annule_le ? ` le ${format(new Date(encaissement.reste_annule_le), 'dd/MM/yyyy')}` : ''}
                {encaissement.reste_annule_motif ? ` · ${encaissement.reste_annule_motif}` : ''}
              </span>
            </div>
          )}
          {isCancelled && (
            <div className={styles.infoRow}>
              <span className={styles.label}>État:</span>
              <span className={styles.value}>
                Opération annulée{encaissement.motif_annulation ? ` · ${encaissement.motif_annulation}` : ''}
              </span>
            </div>
          )}
        </div>

        <div className={styles.paymentSummary}>
          <div className={styles.summaryCard}>
            <div className={styles.summaryLabel}>Montant total</div>
            <div className={styles.summaryValue}>{formatCurrency(montantTotal)}</div>
          </div>
          <div className={styles.summaryCard}>
            <div className={styles.summaryLabel}>Montant payé</div>
            <div className={styles.summaryValue} style={{ color: '#16a34a' }}>
              {formatCurrency(montantPaye)}
            </div>
          </div>
          <div className={styles.summaryCard}>
            <div className={styles.summaryLabel}>Restant</div>
            <div className={styles.summaryValue} style={{ color: montantRestant > 0 ? '#dc2626' : '#16a34a' }}>
              {formatCurrency(montantRestant)}
            </div>
          </div>
          <div className={styles.summaryCard}>
            <div className={styles.summaryLabel}>Statut</div>
            <div className={styles.summaryValue} style={{ color: statut.color }}>
              {statut.text}
            </div>
          </div>
        </div>

        {montrerRepartition && (
          <div className={styles.repartition}>
            {parDestination.length > 0 && (
              <div>
                <span className={styles.repartitionLabel}>Payé par</span>
                {parDestination.map((g) => (
                  <span key={`${g.libelle}-${g.devise}`} className={styles.repartitionPart}>
                    {g.libelle} <strong>{formatCurrency(g.montant, g.devise)}</strong>
                  </span>
                ))}
              </div>
            )}
            {annules.length > 0 && (
              <div className={styles.repartitionAnnule}>
                <span className={styles.repartitionLabel}>Annulé</span>
                {annules.map((g) => (
                  <span key={`${g.libelle}-${g.devise}`} className={styles.repartitionPart}>
                    {g.libelle} <s>{formatCurrency(g.montant, g.devise)}</s>
                  </span>
                ))}
                <span className={styles.repartitionNote}>non compté dans le montant payé</span>
              </div>
            )}
          </div>
        )}

        {canCancel && !isCancelled && montantRestant > 0 && montantPaye > 0 && !showAddPayment && (
          <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: '12px' }}>
            <button
              type="button"
              onClick={() => void handleAnnulerReste()}
              disabled={annulationEnCours}
              title="Réclamation acceptée : le reste ne sera plus réclamé, les versements restent"
              style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '8px 12px', fontSize: '13px', fontWeight: 600, color: '#b91c1c', background: '#fff', border: '1px solid #fecaca', borderRadius: '6px', cursor: 'pointer' }}
            >
              <Scissors size={15} aria-hidden="true" /> Annuler le reste dû ({formatCurrency(montantRestant)})
            </button>
          </div>
        )}

        {!isCancelled && montantRestant > 0 && !showAddPayment && (
          <div style={{marginBottom: '20px'}}>
            <button
              onClick={() => setShowAddPayment(true)}
              className={styles.primaryBtn}
              style={{
                width: '100%',
                padding: '14px',
                fontSize: '16px',
                fontWeight: 600,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                gap: '10px'
              }}
            >
              {history.length === 0 ? <Banknote size={20} aria-hidden="true" /> : <Plus size={20} aria-hidden="true" />}
              {history.length === 0 ? 'Enregistrer le premier paiement' : 'Ajouter un paiement supplémentaire'}
            </button>
            <button
              type="button"
              onClick={handleRelance}
              disabled={sendingRelance || relanceLimiteAtteinte}
              style={{
                width: '100%',
                marginTop: '10px',
                padding: '10px',
                fontSize: '14px',
                fontWeight: 600,
                background: 'transparent',
                color: relanceLimiteAtteinte ? '#9ca3af' : '#b45309',
                border: relanceLimiteAtteinte ? '1px solid #d1d5db' : '1px solid #fbbf24',
                borderRadius: '8px',
                cursor: relanceLimiteAtteinte ? 'not-allowed' : 'pointer',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                gap: '8px',
              }}
            >
              <Mail size={16} aria-hidden="true" />
              {sendingRelance
                ? 'Envoi de la relance…'
                : relanceLimiteAtteinte
                  ? `Limite de relances atteinte (${relanceCount}/${MAX_RELANCES})`
                  : `Relancer le client par email (reste ${formatCurrency(montantRestant)})${relanceCount > 0 ? ` — ${relanceCount}/${MAX_RELANCES}` : ''}`}
            </button>
            {(relanceCount > 0 || relanceLimiteAtteinte) && (
              <div style={{ marginTop: '6px', fontSize: '12px', color: '#6b7280', textAlign: 'center' }}>
                {relanceCount} relance{relanceCount > 1 ? 's' : ''} envoyée{relanceCount > 1 ? 's' : ''}
                {derniereRelance ? ` · dernière le ${format(new Date(derniereRelance), 'dd/MM/yyyy')}` : ''}
                {relanceLimiteAtteinte
                  ? ' — privilégiez désormais un contact direct (téléphone, courrier).'
                  : ' · délai minimum de 7 jours entre deux relances.'}
              </div>
            )}
            {history.length === 0 && (
              <div style={{
                marginTop: '8px',
                padding: '8px 12px',
                background: '#fef3c7',
                borderRadius: '6px',
                fontSize: '13px',
                color: '#92400e',
                textAlign: 'center'
              }}>
                Cette note de débit n'a pas encore été payée. Montant à encaisser : <strong>{formatCurrency(montantRestant)}</strong>
              </div>
            )}
          </div>
        )}

        {!isCancelled && showAddPayment && (
          <div className={styles.addPaymentForm}>
            <div style={{
              background: history.length === 0 ? 'linear-gradient(135deg, #dbeafe 0%, #bfdbfe 100%)' : 'linear-gradient(135deg, #fef3c7 0%, #fde68a 100%)',
              padding: '16px',
              borderRadius: '8px',
              marginBottom: '20px',
              border: history.length === 0 ? '2px solid #3b82f6' : '2px solid #f59e0b',
            }}>
              <div style={{
                display: 'flex',
                alignItems: 'center',
                gap: '12px',
                marginBottom: '8px'
              }}>
                {history.length === 0 ? <CreditCard size={24} aria-hidden="true" /> : <Plus size={24} aria-hidden="true" />}
                <h3 style={{
                  margin: 0,
                  color: history.length === 0 ? '#1e40af' : '#92400e',
                  fontSize: '18px',
                  fontWeight: 700
                }}>
                  {history.length === 0 ? 'Premier encaissement' : 'Paiement supplémentaire'}
                </h3>
              </div>
              <p style={{
                margin: '0',
                fontSize: '14px',
                color: history.length === 0 ? '#1e3a8a' : '#78350f',
                lineHeight: '1.5'
              }}>
                {history.length === 0
                  ? `Enregistrez le premier paiement pour cette note de débit. Montant à encaisser : ${formatCurrency(montantRestant)}`
                  : `Ajoutez un paiement complémentaire. Montant restant à encaisser : ${formatCurrency(montantRestant)}`
                }
              </p>
            </div>
            <form onSubmit={handleAddPayment}>
              <div className={styles.fieldRow}>
                <div className={styles.field}>
                  <label>Montant ({deviseSaisie}) *</label>
                  <input
                    type="number"
                    step="0.01"
                    value={paymentData.montant}
                    onChange={(e) => setPaymentData({ ...paymentData, montant: e.target.value })}
                    placeholder={`Montant à encaisser (max: ${formatAmount(restantSaisie)})`}
                    max={restantSaisie}
                    required
                  />
                  {saisieEnFrancs && (
                    <div style={{ fontSize: '12px', color: '#6b7280', marginTop: '4px' }}>
                      Note libellée en dollars, payée en francs au taux de la note (1 USD = {formatAmount(tauxNote)} FC).
                      {toNumber(paymentData.montant) > 0 &&
                        ` Soit ${formatCurrency(toNumber(paymentData.montant) / tauxNote)} sur la note.`}
                    </div>
                  )}
                  <div style={{
                    fontSize: '12px',
                    color: '#6b7280',
                    marginTop: '4px'
                  }}>
                    {montantRestant === montantTotal
                      ? `Montant total de la note de débit : ${formatCurrency(montantTotal)}`
                      : `Reste à payer : ${formatCurrency(montantRestant)} sur ${formatCurrency(montantTotal)}`
                    }
                  </div>
                  {/* Un client qui n'avance qu'une partie reste sur SA note : la
                      dette diminue d'autant. Sans le dire ici, on laisse croire
                      qu'il faut solder ou repartir sur une nouvelle note — et
                      alors il devrait deux fois. Solder, lui, ne vaut pas une
                      frappe de plus qu'un clic. */}
                  <div style={{
                    fontSize: '12px',
                    color: '#6b7280',
                    marginTop: '6px',
                    display: 'flex',
                    alignItems: 'center',
                    gap: '8px',
                    flexWrap: 'wrap'
                  }}>
                    <span>Un acompte suffit : saisissez ce que le client avance.</span>
                    <button
                      type="button"
                      // `formatAmount` écrit à la française (virgule) : un champ
                      // numérique la refuserait. Le point décimal est ici une
                      // valeur, pas un affichage.
                      onClick={() => setPaymentData({ ...paymentData, montant: restantSaisie.toFixed(2) })}
                      style={{
                        padding: 0,
                        border: 'none',
                        background: 'none',
                        color: '#1d4ed8',
                        fontSize: '12px',
                        fontWeight: 600,
                        textDecoration: 'underline',
                        cursor: 'pointer'
                      }}
                    >
                      Ou solder ({formatCurrency(restantSaisie, deviseSaisie)})
                    </button>
                  </div>
                </div>
                <div className={styles.field}>
                  <label>Encaisser sur *</label>
                  <select
                    value={paymentData.destination}
                    onChange={(e) => setPaymentData({ ...paymentData, destination: e.target.value })}
                    required
                  >
                    {destinations.length === 0 && <option value="">Aucune destination disponible</option>}
                    {destinations.map((destination) => (
                      <option key={destination.value} value={destination.value}>
                        {destination.libelle}
                      </option>
                    ))}
                  </select>
                  <div style={{ fontSize: '12px', color: '#6b7280', marginTop: '4px' }}>
                    {destinationChoisie?.canal === 'BANQUE'
                      ? 'Opération bancaire : l’argent entre sur ce compte, pas en caisse.'
                      : 'Espèces au guichet : l’argent entre en caisse.'}
                  </div>
                  {destinations.length === 0 && (
                    <div style={{ fontSize: '12px', color: '#b45309', marginTop: '4px' }}>
                      {isCaisseClosed
                        ? `Caisse fermée et aucun compte ${deviseNote} actif : ouvrez la caisse ou un compte bancaire pour encaisser.`
                        : `Aucun compte ${deviseNote} actif : ouvrez-en un dans les paramètres bancaires.`}
                    </div>
                  )}
                </div>
              </div>

              {destinationChoisie?.canal === 'BANQUE' && (
                <div className={styles.field}>
                  <label>Référence de l’opération bancaire</label>
                  <input
                    type="text"
                    value={paymentData.reference}
                    onChange={(e) => setPaymentData({ ...paymentData, reference: e.target.value })}
                    placeholder="Numéro de l’opération, du bordereau ou du chèque"
                  />
                </div>
              )}

              {/* Plusieurs lignes : où va ce versement. Sans rien saisir, la
                  ligne la plus ancienne se paie d'abord ; la caisse corrige si
                  la personne a dit autre chose. */}
              {lignesMultiples && (
                <div className={styles.field}>
                  <label>Répartition par ligne (USD)</label>
                  <table className={styles.lineTable}>
                    <thead>
                      <tr>
                        <th>Ligne</th>
                        <th>Total</th>
                        <th>Déjà payé</th>
                        <th>Reste</th>
                        <th>Ce versement</th>
                      </tr>
                    </thead>
                    <tbody>
                      {lignesNote.map((ligne) => (
                        <tr key={ligne.id} className={ligne.reste <= 0 ? styles.lineSoldee : undefined}>
                          <td>{ligne.libelle}</td>
                          <td>{formatCurrency(ligne.montant)}</td>
                          <td>{formatCurrency(ligne.paye)}</td>
                          <td>{formatCurrency(ligne.reste)}</td>
                          <td>
                            <input
                              type="number"
                              step="0.01"
                              min="0"
                              max={ligne.reste}
                              value={partsSaisies ? (partsSaisies[ligne.id] ?? '') : (partsAuto[ligne.id] ? String(partsAuto[ligne.id]) : '')}
                              placeholder="0"
                              onChange={(e) => saisirPart(ligne.id, e.target.value)}
                              disabled={ligne.reste <= 0}
                              aria-label={`Part de ce versement sur ${ligne.libelle}`}
                            />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <div className={styles.lineBar}>
                    <button
                      type="button"
                      className={styles.secondaryBtn}
                      onClick={() => setPartsSaisies(null)}
                      disabled={partsSaisies === null}
                    >
                      <Wand2 size={15} aria-hidden="true" /> Répartir automatiquement
                    </button>
                    <span>
                      {partsSaisies === null
                        ? "Automatique : la ligne la plus ancienne se paie d'abord."
                        : 'Répartition saisie à la main.'}
                    </span>
                    {partsSaisies !== null && Math.abs(ecartParts) > 0.009 && (
                      <span className={styles.lineEcart} role="status">Écart : {formatCurrency(ecartParts)}</span>
                    )}
                  </div>
                </div>
              )}

              <div className={styles.field}>
                <label>Notes (optionnel)</label>
                <textarea
                  value={paymentData.notes}
                  onChange={(e) => setPaymentData({ ...paymentData, notes: e.target.value })}
                  rows={3}
                  placeholder="Ajoutez des notes sur ce paiement (ex: payé par M. Dupont, note de débit soldée, etc.)"
                />
              </div>

              <div className={styles.formActions}>
                <button
                  type="button"
                  onClick={() => {
                    setShowAddPayment(false)
                    setPaymentData((prev) => ({ ...prev, montant: '', reference: '', notes: '' }))
                    setPartsSaisies(null)
                  }}
                  className={styles.secondaryBtn}
                >
                  Annuler
                </button>
                <button type="submit" className={styles.primaryBtn} style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: '8px'
                }}>
                  <Check size={16} aria-hidden="true" />
                  {history.length === 0 ? 'Enregistrer le premier paiement' : 'Enregistrer ce paiement'}
                </button>
              </div>
            </form>
          </div>
        )}

        <div className={styles.historySection}>
          <h3>Historique des paiements</h3>
          {loading ? (
            <div style={{padding: '20px', textAlign: 'center', color: '#6b7280'}}>
              Chargement de l'historique...
            </div>
          ) : history.length === 0 ? (
            <div style={{
              padding: '32px 20px',
              textAlign: 'center',
              background: '#f9fafb',
              borderRadius: '8px',
              border: '2px dashed #d1d5db'
            }}>
              <div style={{marginBottom: '12px', color: '#9ca3af'}}>
                <Inbox size={44} aria-hidden="true" />
              </div>
              <div style={{fontSize: '16px', fontWeight: 600, color: '#374151', marginBottom: '6px'}}>
                Aucun paiement enregistré
              </div>
              <div style={{fontSize: '14px', color: '#6b7280'}}>
                Cette note de débit n'a pas encore reçu de paiement
              </div>
            </div>
          ) : (
            <div className={styles.historyList}>
              {history.map((payment) => {
                const annule = payment.statut === 'ANNULE'
                return (
                <div key={payment.id} className={styles.historyItem} style={annule ? { opacity: 0.7 } : undefined}>
                  <div className={styles.historyHeader}>
                    {/* Le versement porte l'argent réellement reçu, dans sa devise. */}
                    <span className={styles.historyAmount} style={annule ? { textDecoration: 'line-through', color: '#6b7280' } : undefined}>
                      {formatCurrency(payment.montant, payment.devise)}
                    </span>
                    <span className={styles.historyDate}>
                      {format(new Date(payment.created_at), 'dd/MM/yyyy HH:mm')}
                    </span>
                  </div>
                  <div className={styles.historyDetails}>
                    <span className={styles.historyMode}>{libelleDestination(payment)}</span>
                    {payment.mode_paiement !== 'cash' && payment.mode_paiement !== 'virement' && (
                      <span className={styles.historyRef}>
                        {payment.mode_paiement === 'mobile_money' ? 'Mobile Money' :
                         payment.mode_paiement === 'card' ? 'Carte (Visa)' : 'Chèque'}
                      </span>
                    )}
                    {payment.reference && (
                      <span className={styles.historyRef}>Réf: {payment.reference}</span>
                    )}
                  </div>
                  {payment.notes && (
                    <div className={styles.historyNotes}>{payment.notes}</div>
                  )}
                  {/* Où ce versement est allé, ligne par ligne. */}
                  {(payment.ventilation || []).length > 1 && (
                    <div className={styles.historyNotes}>
                      {(payment.ventilation || [])
                        .map((part) => `${libelleLigne(part.article_id)} : ${formatCurrency(part.montant)}`)
                        .join(' · ')}
                    </div>
                  )}
                  {annule ? (
                    <div className={styles.historyNotes} style={{ color: '#b91c1c' }}>
                      Annulé{payment.annule_le ? ` le ${format(new Date(payment.annule_le), 'dd/MM/yyyy HH:mm')}` : ''}
                      {payment.motif_annulation ? ` · ${payment.motif_annulation}` : ''}
                    </div>
                  ) : canCancel && !isCancelled && (
                    <div style={{ marginTop: '8px' }}>
                      <button
                        type="button"
                        onClick={() => void handleCancelPayment(payment)}
                        disabled={annulationEnCours}
                        style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '6px 10px', fontSize: '12px', fontWeight: 600, color: '#b91c1c', background: '#fff', border: '1px solid #fecaca', borderRadius: '6px', cursor: 'pointer' }}
                      >
                        <Ban size={14} aria-hidden="true" /> Annuler ce versement
                      </button>
                    </div>
                  )}
                </div>
                )
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

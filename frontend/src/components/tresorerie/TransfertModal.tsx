import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowRightLeft, X } from 'lucide-react'
import { createTransfertInterne, type JambeTransfert } from '../../api/caisses'
import type { TreasuryCaisseItem, TreasuryCompte } from '../../types/treasury'
import { toNumber } from '../../utils/amount'
import styles from './TransfertModal.module.css'

type Devise = 'USD' | 'CDF'

interface Props {
  caisses: TreasuryCaisseItem[]
  comptes: TreasuryCompte[]
  /** Droit `sorties_fonds_banque` : sans lui, rien ne part d'une banque. */
  voitLaBanque: boolean
  /** Point de départ proposé (la carte d'où l'on vient). */
  source?: { type: JambeTransfert; id: number }
  /**
   * Formulaire de sortie qui reçoit les transferts caisse ↔ banque : sous
   * l'espace Trésorerie quand on en vient, sinon la page des sorties.
   */
  cheminSortie?: string
  onClose: () => void
  onSuccess: (message: string) => void
}

const SENS: { source: JambeTransfert; destination: JambeTransfert; label: string }[] = [
  { source: 'CAISSE', destination: 'CAISSE', label: 'Caisse vers caisse' },
  { source: 'CAISSE', destination: 'BANQUE', label: 'Caisse vers banque' },
  { source: 'BANQUE', destination: 'CAISSE', label: 'Banque vers caisse' },
  { source: 'BANQUE', destination: 'BANQUE', label: 'Banque vers banque' },
]

const money = (value: unknown, devise: string) =>
  new Intl.NumberFormat('fr-FR', { style: 'currency', currency: devise }).format(toNumber(value as any))

const nouvelleCle = () =>
  typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `trf-${Date.now()}-${Math.random().toString(36).slice(2)}`

export default function TransfertModal({
  caisses,
  comptes,
  voitLaBanque,
  source,
  cheminSortie = '/sorties-fonds/nouvelle',
  onClose,
  onSuccess,
}: Props) {
  const navigate = useNavigate()
  const sensPermis = SENS.filter((sens) => voitLaBanque || sens.source === 'CAISSE')
  const sensInitial = sensPermis.find((sens) => sens.source === (source?.type || 'CAISSE')) || sensPermis[0]
  const [sens, setSens] = useState(sensInitial)
  const [sourceId, setSourceId] = useState<string>(
    source && source.type === sensInitial.source ? String(source.id) : '',
  )
  const [destinationId, setDestinationId] = useState('')
  const [deviseCaisse, setDeviseCaisse] = useState<Devise>('USD')
  const [montant, setMontant] = useState('')
  const [reference, setReference] = useState('')
  const [erreur, setErreur] = useState<string | null>(null)
  const [envoi, setEnvoi] = useState(false)
  // Une clé par saisie : un double clic ne fait pas deux transferts.
  const [cle] = useState(nouvelleCle)

  const compteSource = sens.source === 'BANQUE' ? comptes.find((c) => String(c.id) === sourceId) : undefined
  const compteDestination = sens.destination === 'BANQUE' ? comptes.find((c) => String(c.id) === destinationId) : undefined
  // Un compte bancaire n'a qu'une devise : elle s'impose au transfert.
  const devise: Devise = (compteSource?.devise || compteDestination?.devise || deviseCaisse) as Devise

  const optionsSource = useMemo(
    () => (sens.source === 'CAISSE'
      ? caisses.map((c) => ({ id: String(c.id), label: `${c.nom}${c.est_ouverte ? '' : ' (fermée)'}` }))
      : comptes.map((c) => ({ id: String(c.id), label: `${c.banque?.nom || 'Banque'} · ${c.intitule} (${c.devise})` }))),
    [caisses, comptes, sens.source],
  )
  const optionsDestination = useMemo(() => {
    if (sens.destination === 'CAISSE') {
      return caisses
        .filter((c) => !(sens.source === 'CAISSE' && String(c.id) === sourceId))
        .map((c) => ({ id: String(c.id), label: `${c.nom}${c.est_ouverte ? '' : ' (fermée)'}` }))
    }
    return comptes
      .filter((c) => !(sens.source === 'BANQUE' && String(c.id) === sourceId))
      .filter((c) => !compteSource || c.devise === compteSource.devise)
      .map((c) => ({ id: String(c.id), label: `${c.banque?.nom || 'Banque'} · ${c.intitule} (${c.devise})` }))
  }, [caisses, comptes, compteSource, sens.destination, sens.source, sourceId])

  const disponible = (() => {
    if (sens.source === 'BANQUE') return compteSource ? money(compteSource.solde_actuel, compteSource.devise) : null
    const caisse = caisses.find((c) => String(c.id) === sourceId)
    if (!caisse) return null
    return money(devise === 'CDF' ? caisse.solde_cdf : caisse.solde_usd, devise)
  })()

  // Caisse ↔ banque, c'est le versement à la banque ou l'approvisionnement de
  // la caisse : ils gardent leur formulaire de sortie (bordereau, bon PDF,
  // rapports, clôture). La fenêtre l'ouvre rempli ; elle ne fait elle-même que
  // caisse → caisse et banque → banque.
  const versSortie = sens.source !== sens.destination
  const estVersement = sens.source === 'CAISSE' && sens.destination === 'BANQUE'

  const choisirSens = (index: number) => {
    const suivant = sensPermis[index]
    setSens(suivant)
    setSourceId(source && source.type === suivant.source ? String(source.id) : '')
    setDestinationId('')
    setErreur(null)
  }

  const soumettre = async (event: React.FormEvent) => {
    event.preventDefault()
    const valeur = Number(montant)
    if (!sourceId || !destinationId) return setErreur('Choisissez la provenance et la destination.')
    if (!Number.isFinite(valeur) || valeur <= 0) return setErreur('Saisissez un montant positif.')
    if (compteSource && compteDestination && compteSource.devise !== compteDestination.devise) {
      return setErreur('Les deux comptes doivent être dans la même devise.')
    }
    if (versSortie) {
      const params = estVersement
        ? new URLSearchParams({
          canal: 'CAISSE',
          caisse_id: sourceId,
          type_sortie: 'versement_banque',
          compte_destination_id: destinationId,
        })
        : new URLSearchParams({
          canal: 'BANQUE',
          compte_bancaire_id: sourceId,
          caisse_id: destinationId,
          type_sortie: 'approvisionnement_caisse',
        })
      params.set('montant', String(valeur))
      params.set('devise', devise)
      if (reference.trim()) params.set('reference', reference.trim())
      onClose()
      navigate(`${cheminSortie}?${params.toString()}`)
      return
    }
    setEnvoi(true)
    setErreur(null)
    try {
      await createTransfertInterne(
        {
          source_type: sens.source,
          source_id: Number(sourceId),
          destination_type: sens.destination,
          destination_id: Number(destinationId),
          montant: valeur,
          devise,
          reference: reference.trim() || null,
        },
        cle,
      )
      onSuccess(`Transfert de ${money(valeur, devise)} enregistré.`)
    } catch (reason: any) {
      setErreur(reason?.message || 'Le transfert a été refusé.')
    } finally {
      setEnvoi(false)
    }
  }

  return (
    <div className={styles.overlay} role="presentation" onClick={onClose}>
      <div
        className={styles.modal}
        role="dialog"
        aria-modal="true"
        aria-labelledby="transfert-modal-title"
        onClick={(event) => event.stopPropagation()}
      >
        <div className={styles.header}>
          <h2 id="transfert-modal-title"><ArrowRightLeft size={18} /> Transfert interne</h2>
          <button type="button" className={styles.close} onClick={onClose} aria-label="Fermer"><X size={18} /></button>
        </div>
        <form onSubmit={soumettre} className={styles.body}>
          <div className={styles.sens} role="radiogroup" aria-label="Sens du transfert">
            {sensPermis.map((item, index) => (
              <button
                key={item.label}
                type="button"
                role="radio"
                aria-checked={item === sens}
                className={item === sens ? styles.sensActif : styles.sensBouton}
                onClick={() => choisirSens(index)}
              >
                {item.label}
              </button>
            ))}
          </div>

          <label className={styles.field}>
            <span>Provenance</span>
            <select value={sourceId} onChange={(e) => { setSourceId(e.target.value); setDestinationId('') }} required>
              <option value="">Choisir…</option>
              {optionsSource.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
            </select>
            {disponible && <small>Disponible : {disponible}</small>}
          </label>

          <label className={styles.field}>
            <span>Destination</span>
            <select value={destinationId} onChange={(e) => setDestinationId(e.target.value)} required>
              <option value="">Choisir…</option>
              {optionsDestination.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
            </select>
          </label>

          <div className={styles.row}>
            <label className={styles.field}>
              <span>Montant</span>
              <input type="number" min="0" step="0.01" value={montant} onChange={(e) => setMontant(e.target.value)} required />
            </label>
            <label className={styles.field}>
              <span>Devise</span>
              {compteSource || compteDestination ? (
                <input type="text" value={devise} disabled />
              ) : (
                <select value={deviseCaisse} onChange={(e) => setDeviseCaisse(e.target.value as Devise)}>
                  <option value="USD">USD</option>
                  <option value="CDF">CDF</option>
                </select>
              )}
            </label>
          </div>

          <label className={styles.field}>
            <span>Référence (facultatif)</span>
            <input type="text" value={reference} maxLength={100} onChange={(e) => setReference(e.target.value)} />
          </label>

          <p className={styles.note}>
            {versSortie
              ? `Le formulaire ${estVersement ? 'de versement à la banque' : "d'approvisionnement de la caisse"} s'ouvre déjà rempli : vous y joignez le bordereau, et le bon de sortie est édité comme d'habitude.`
              : 'Même devise des deux côtés : le transfert ne fait pas de change.'}
          </p>
          {erreur && <div className={styles.error} role="alert">{erreur}</div>}

          <div className={styles.actions}>
            <button type="button" className={styles.secondary} onClick={onClose} disabled={envoi}>Annuler</button>
            <button type="submit" className={styles.primary} disabled={envoi}>
              {envoi
                ? 'Enregistrement…'
                : versSortie
                  ? (estVersement ? 'Continuer vers le versement' : "Continuer vers l'approvisionnement")
                  : 'Transférer'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}

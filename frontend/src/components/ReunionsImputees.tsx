import { useCallback, useEffect, useState } from 'react'
import { Check, Lock, X } from 'lucide-react'
import { format } from 'date-fns'
import {
  autoriserImputation,
  cloturerReliquat,
  etatImputation,
  getReliquatRequisition,
  listImputationsADecider,
  listRequisitionsFinancables,
  proposerImputation,
  refuserImputation,
  type ImputationReunion,
  type ReliquatRequisition,
  type RequisitionFinancable,
} from '../api/remboursementsTransport'
import { useConfirm } from '../contexts/ConfirmContext'
import { useNotification } from '../contexts/NotificationContext'
import { toNumber } from '../utils/amount'
import styles from './ReunionsImputees.module.css'

const montant = (value: string | number | null | undefined, devise: string) =>
  `${(toNumber(value) || 0).toLocaleString('fr-FR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${devise}`

const dateCourte = (value?: string | null) => (value ? format(new Date(value), 'dd/MM/yyyy') : '')

function BadgeImputation({ imp }: { imp: ImputationReunion }) {
  const etat = etatImputation(imp)
  return (
    <span className={styles.badge} style={{ background: etat.bg, color: etat.color }}>
      {etat.libelle}
    </span>
  )
}

/** Autoriser ou refuser une réunion proposée : réservé au demandeur (le serveur contrôle). */
function DecisionImputation({ imp, onDone }: { imp: ImputationReunion; onDone: () => void }) {
  const confirm = useConfirm()
  const { showSuccess, showError } = useNotification()
  const [refus, setRefus] = useState(false)
  const [motif, setMotif] = useState('')
  const [enCours, setEnCours] = useState(false)

  if (!imp.peut_decider) return null

  const autoriser = async () => {
    const ok = await confirm({
      title: `Autoriser la réunion ${imp.numero_remboursement || ''}`,
      description: `${montant(imp.montant, imp.devise)} seront pris sur le reliquat de ${imp.numero_requisition}, sous forme d'une tranche à payer par la caisse.`,
      confirmText: 'Autoriser',
      cancelText: 'Annuler',
    })
    if (!ok) return
    setEnCours(true)
    try {
      const res = await autoriserImputation(imp.id)
      showSuccess('Réunion autorisée', `Tranche ${res.numero_ordre || ''} créée sur ${imp.numero_requisition}.`)
      onDone()
    } catch (e: any) {
      showError('Autorisation impossible', e?.message || "L'autorisation a échoué.")
    } finally {
      setEnCours(false)
    }
  }

  const refuser = async () => {
    if (motif.trim().length < 3) return
    setEnCours(true)
    try {
      await refuserImputation(imp.id, motif.trim())
      showSuccess('Réunion refusée', 'Le montant est rendu au reliquat.')
      setRefus(false)
      setMotif('')
      onDone()
    } catch (e: any) {
      showError('Refus impossible', e?.message || 'Le refus a échoué.')
    } finally {
      setEnCours(false)
    }
  }

  if (refus) {
    return (
      <div className={styles.refus}>
        <input
          type="text"
          value={motif}
          onChange={(e) => setMotif(e.target.value)}
          placeholder="Motif du refus"
          aria-label="Motif du refus"
          autoFocus
        />
        <button type="button" className={styles.btnDanger} onClick={() => void refuser()} disabled={enCours || motif.trim().length < 3}>
          Refuser
        </button>
        <button type="button" className={styles.btnGhost} onClick={() => setRefus(false)} disabled={enCours}>
          Annuler
        </button>
      </div>
    )
  }
  return (
    <div className={styles.actions}>
      <button type="button" className={styles.btnPrimary} onClick={() => void autoriser()} disabled={enCours}>
        <Check size={14} aria-hidden="true" /> Autoriser
      </button>
      <button type="button" className={styles.btnGhost} onClick={() => setRefus(true)} disabled={enCours}>
        <X size={14} aria-hidden="true" /> Refuser
      </button>
    </div>
  )
}

function LigneImputation({ imp, avecRequisition, onDone }: { imp: ImputationReunion; avecRequisition?: boolean; onDone: () => void }) {
  return (
    <tr>
      <td>
        <strong>{imp.numero_remboursement}</strong>
        <div className={styles.sous}>
          {dateCourte(imp.date_reunion)} {imp.nature_reunion ? `— ${imp.nature_reunion}` : ''}
        </div>
      </td>
      {avecRequisition && (
        <td>
          <strong>{imp.numero_requisition}</strong>
          <div className={styles.sous}>{imp.budget_poste_code} {imp.budget_poste_libelle}</div>
        </td>
      )}
      <td className={styles.num}>{montant(imp.montant, imp.devise)}</td>
      <td>
        <BadgeImputation imp={imp} />
        {imp.numero_ordre && <div className={styles.sous}>Tranche {imp.numero_ordre}</div>}
        {imp.motif && <div className={styles.sous}>Motif : {imp.motif}</div>}
      </td>
      <td className={styles.sous}>
        Proposée par {imp.proposee_par_nom || '—'} le {dateCourte(imp.proposee_le)}
        {imp.decidee_le && (
          <div>
            Décidée par {imp.decidee_par_nom || '—'} le {dateCourte(imp.decidee_le)}
          </div>
        )}
      </td>
      <td>
        <DecisionImputation imp={imp} onDone={onDone} />
      </td>
    </tr>
  )
}

/**
 * Fiche réquisition : reliquat par poste, réunions imputées, décisions du
 * demandeur et clôture du reliquat. Ne s'affiche que si la réquisition a des
 * réunions imputées ou un reliquat à clôturer.
 */
export default function ReunionsImputees({ requisitionId, onChange }: { requisitionId: string; onChange?: () => void }) {
  const confirm = useConfirm()
  const { showSuccess, showError } = useNotification()
  const [data, setData] = useState<ReliquatRequisition | null>(null)
  const [enCours, setEnCours] = useState(false)

  const charger = useCallback(async () => {
    try {
      setData(await getReliquatRequisition(requisitionId))
    } catch {
      setData(null)
    }
  }, [requisitionId])

  useEffect(() => {
    void charger()
  }, [charger])

  if (!data) return null
  const avecImputations = data.imputations.length > 0
  if (!avecImputations && !data.peut_cloturer && !data.reliquat_cloture_le) return null

  const apresDecision = () => {
    void charger()
    onChange?.()
  }

  const cloturer = async () => {
    const ok = await confirm({
      title: 'Clôturer le reliquat',
      description: `${montant(data.disponible, data.devise)} non consommés seront rendus au budget. La réquisition sera ramenée à ${montant(toNumber(data.paye) + toNumber(data.autorise), data.devise)} et ne pourra plus recevoir de tranche ni de réunion.`,
      confirmText: 'Clôturer',
      cancelText: 'Annuler',
    })
    if (!ok) return
    setEnCours(true)
    try {
      const res = await cloturerReliquat(requisitionId)
      showSuccess('Reliquat clôturé', `${montant(res.montant_rendu, data.devise)} rendus au budget.`)
      apresDecision()
    } catch (e: any) {
      showError('Clôture impossible', e?.message || 'La clôture a échoué.')
    } finally {
      setEnCours(false)
    }
  }

  return (
    <div className={styles.section}>
      <div className={styles.entete}>
        <h3>Reliquat et réunions imputées</h3>
        {data.peut_cloturer && (
          <button type="button" className={styles.btnGhost} onClick={() => void cloturer()} disabled={enCours}>
            <Lock size={14} aria-hidden="true" /> Clôturer le reliquat
          </button>
        )}
      </div>
      {data.reliquat_cloture_le && (
        <p className={styles.note}>
          Reliquat clôturé le {dateCourte(data.reliquat_cloture_le)} : montant approuvé{' '}
          {montant(data.montant_avant_cloture, data.devise)}, ramené à {montant(data.montant_total, data.devise)}.
        </p>
      )}
      <div className={styles.chiffres}>
        <div><span>Montant</span><strong>{montant(data.montant_total, data.devise)}</strong></div>
        <div><span>Payé</span><strong>{montant(data.paye, data.devise)}</strong></div>
        <div><span>Autorisé à payer</span><strong>{montant(data.autorise, data.devise)}</strong></div>
        <div><span>Réservé (en attente)</span><strong>{montant(data.propose, data.devise)}</strong></div>
        <div className={styles.dispo}><span>Disponible</span><strong>{montant(data.disponible, data.devise)}</strong></div>
      </div>
      {data.postes.length > 1 && (
        <table className={styles.table}>
          <thead>
            <tr><th>Poste</th><th className={styles.num}>Enveloppe</th><th className={styles.num}>Consommé</th><th className={styles.num}>Réservé</th><th className={styles.num}>Disponible</th></tr>
          </thead>
          <tbody>
            {data.postes.map((p) => (
              <tr key={String(p.budget_poste_id)}>
                <td>{p.budget_poste_code} {p.budget_poste_libelle}</td>
                <td className={styles.num}>{montant(p.enveloppe, data.devise)}</td>
                <td className={styles.num}>{montant(toNumber(p.paye) + toNumber(p.autorise), data.devise)}</td>
                <td className={styles.num}>{montant(p.propose, data.devise)}</td>
                <td className={styles.num}>{montant(p.disponible, data.devise)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {avecImputations && (
        <table className={styles.table}>
          <thead>
            <tr><th>Réunion</th><th className={styles.num}>Montant</th><th>Statut</th><th>Traçabilité</th><th /></tr>
          </thead>
          <tbody>
            {data.imputations.map((imp) => (
              <LigneImputation key={imp.id} imp={imp} onDone={apresDecision} />
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}

/** Bandeau de la liste des réquisitions : réunions qui attendent ma décision. */
export function ReunionsADecider({ onChange }: { onChange?: () => void }) {
  const [items, setItems] = useState<ImputationReunion[]>([])

  const charger = useCallback(async () => {
    try {
      setItems(await listImputationsADecider())
    } catch {
      setItems([])
    }
  }, [])

  useEffect(() => {
    void charger()
  }, [charger])

  if (items.length === 0) return null
  return (
    <div className={`${styles.section} ${styles.bandeau}`}>
      <div className={styles.entete}>
        <h3>
          {items.length} réunion{items.length > 1 ? 's' : ''} à imputer sur vos réquisitions
        </h3>
      </div>
      <p className={styles.note}>
        Autoriser crée une tranche sur la réquisition ; une réquisition qui n'était pas en décaissement progressif y passe.
      </p>
      <table className={styles.table}>
        <thead>
          <tr><th>Réunion</th><th>Réquisition</th><th className={styles.num}>Montant</th><th>Statut</th><th>Traçabilité</th><th /></tr>
        </thead>
        <tbody>
          {items.map((imp) => (
            <LigneImputation
              key={imp.id}
              imp={imp}
              avecRequisition
              onDone={() => {
                void charger()
                onChange?.()
              }}
            />
          ))}
        </tbody>
      </table>
    </div>
  )
}


/**
 * Choix de la réquisition qui finance une réunion : approuvées, même poste,
 * même devise, reliquat > 0 sur ce poste. Signale un montant qui dépasse.
 */
export function SelecteurRequisitionFinancante({
  budgetPosteId,
  devise = 'USD',
  montantReunion,
  value,
  onChange,
  id,
}: {
  budgetPosteId: string | number | null | undefined
  devise?: string
  montantReunion: number
  value: string
  onChange: (requisitionId: string, choix: RequisitionFinancable | null) => void
  id?: string
}) {
  const [options, setOptions] = useState<RequisitionFinancable[]>([])
  const [chargement, setChargement] = useState(false)

  useEffect(() => {
    if (!budgetPosteId) {
      setOptions([])
      return
    }
    let annule = false
    setChargement(true)
    listRequisitionsFinancables(budgetPosteId, devise)
      .then((res) => { if (!annule) setOptions(res || []) })
      .catch(() => { if (!annule) setOptions([]) })
      .finally(() => { if (!annule) setChargement(false) })
    return () => { annule = true }
  }, [budgetPosteId, devise])

  const choix = options.find((o) => o.id === value) || null
  if (!budgetPosteId) return <p className={styles.note}>Choisissez d'abord le poste budgétaire.</p>
  if (chargement) return <p className={styles.note}>Recherche des réquisitions…</p>
  if (options.length === 0) {
    return <p className={styles.alerte}>Aucune réquisition approuvée de ce poste n'a de reliquat disponible en {devise}.</p>
  }
  return (
    <>
      <select
        id={id}
        className={styles.select}
        value={value}
        onChange={(e) => onChange(e.target.value, options.find((o) => o.id === e.target.value) || null)}
        required
      >
        <option value="">Sélectionner une réquisition…</option>
        {options.map((o) => (
          <option key={o.id} value={o.id}>
            {o.numero_requisition} — disponible {montant(o.disponible_poste, o.devise)} — {o.objet.slice(0, 60)}
          </option>
        ))}
      </select>
      {choix && (
        <p className={styles.note}>
          Demandeur : {choix.demandeur_nom || '—'}{choix.service_libelle ? ` (${choix.service_libelle})` : ''}. Il devra autoriser l'imputation.
          {!choix.decaissement_progressif && ' La réquisition passera en décaissement progressif.'}
        </p>
      )}
      {choix && montantReunion > toNumber(choix.disponible_poste) && (
        <p className={styles.alerte}>
          Le montant de la réunion ({montant(montantReunion, devise)}) dépasse le disponible de cette réquisition.
        </p>
      )}
    </>
  )
}

/** Proposer de nouveau une réunion imputée (après un refus, un retrait ou une tranche annulée). */
export function ProposerImputationModal({
  remboursement,
  onClose,
  onDone,
}: {
  remboursement: { id: string; numero_remboursement: string; budget_poste_id?: number | null; devise?: string; montant_total: any }
  onClose: () => void
  onDone: (imp: ImputationReunion) => void
}) {
  const { showError } = useNotification()
  const [requisitionId, setRequisitionId] = useState('')
  const [enCours, setEnCours] = useState(false)
  const devise = remboursement.devise || 'USD'

  const proposer = async () => {
    if (!requisitionId) return
    setEnCours(true)
    try {
      onDone(await proposerImputation(remboursement.id, requisitionId))
    } catch (e: any) {
      showError('Proposition impossible', e?.message || 'La proposition a échoué.')
    } finally {
      setEnCours(false)
    }
  }

  return (
    <div className={styles.overlay} role="dialog" aria-modal="true" aria-labelledby="proposer-imputation-titre">
      <div className={styles.modal}>
        <div className={styles.entete}>
          <h3 id="proposer-imputation-titre">Imputer la réunion {remboursement.numero_remboursement}</h3>
          <button type="button" className={styles.btnGhost} onClick={onClose} aria-label="Fermer"><X size={14} aria-hidden="true" /></button>
        </div>
        <SelecteurRequisitionFinancante
          budgetPosteId={remboursement.budget_poste_id}
          devise={devise}
          montantReunion={toNumber(remboursement.montant_total)}
          value={requisitionId}
          onChange={(id) => setRequisitionId(id)}
        />
        <div className={styles.actions}>
          <button type="button" className={styles.btnGhost} onClick={onClose} disabled={enCours}>Annuler</button>
          <button type="button" className={styles.btnPrimary} onClick={() => void proposer()} disabled={enCours || !requisitionId}>
            Proposer au demandeur
          </button>
        </div>
      </div>
    </div>
  )
}

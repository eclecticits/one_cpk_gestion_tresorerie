import { useCallback, useEffect, useState } from 'react'
import { Check, Lock, Pencil, Plus, X } from 'lucide-react'
import { format } from 'date-fns'
import {
  autoriserImputation,
  cloturerReliquat,
  creerDotation,
  etatImputation,
  getReliquatRequisition,
  listImputationsADecider,
  listRequisitionsFinancables,
  modifierDotation,
  proposerImputation,
  refuserImputation,
  retirerDotation,
  type DotationReunion,
  type ImputationReunion,
  type ReliquatRequisition,
  type RequisitionFinancable,
} from '../api/remboursementsTransport'
import { useConfirm } from '../contexts/ConfirmContext'
import { useNotification } from '../contexts/NotificationContext'
import { getServices } from '../api/services'
import type { Service } from '../types'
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

function LigneDotation({
  d,
  peutModifier,
  onDone,
}: {
  d: DotationReunion
  peutModifier: boolean
  onDone: () => void
}) {
  const confirm = useConfirm()
  const { showSuccess, showError } = useNotification()
  const [edition, setEdition] = useState(false)
  const [valeur, setValeur] = useState(String(toNumber(d.montant)))
  const [enCours, setEnCours] = useState(false)
  const active = d.statut === 'ACTIVE'

  const enregistrer = async () => {
    const nouveau = Number(valeur)
    if (!Number.isFinite(nouveau) || nouveau <= 0) return
    setEnCours(true)
    try {
      await modifierDotation(d.id, nouveau)
      showSuccess('Dotation modifiée', `${d.service_libelle || 'Unité'} : ${montant(nouveau, d.devise)}.`)
      setEdition(false)
      onDone()
    } catch (e: any) {
      showError('Modification impossible', e?.message || 'La modification a échoué.')
    } finally {
      setEnCours(false)
    }
  }

  const retirer = async () => {
    const ok = await confirm({
      title: `Retirer la dotation de ${d.service_libelle || "l'unité"}`,
      description: `Le restant (${montant(d.restant, d.devise)}) revient au disponible de la réquisition. Les réunions déjà autorisées restent payables ; les suivantes vous seront proposées.`,
      confirmText: 'Retirer',
      cancelText: 'Garder',
    })
    if (!ok) return
    setEnCours(true)
    try {
      await retirerDotation(d.id)
      showSuccess('Dotation retirée', `${montant(d.restant, d.devise)} rendus au disponible.`)
      onDone()
    } catch (e: any) {
      showError('Retrait impossible', e?.message || 'Le retrait a échoué.')
    } finally {
      setEnCours(false)
    }
  }

  return (
    <tr className={active ? undefined : styles.inactive}>
      <td>
        <strong>{d.service_libelle || `Unité #${d.service_id}`}</strong>
        {!active && <div className={styles.sous}>{d.statut === 'RETIREE' ? 'Retirée' : 'Clôturée'}{d.motif ? ` — ${d.motif}` : ''}</div>}
      </td>
      <td>{d.budget_poste_code} {d.budget_poste_libelle}</td>
      <td className={styles.num}>
        {edition ? (
          <input
            type="number"
            min={toNumber(d.consomme)}
            step="0.01"
            className={styles.montantInput}
            value={valeur}
            onChange={(e) => setValeur(e.target.value)}
            aria-label={`Nouveau montant de la dotation de ${d.service_libelle || "l'unité"}`}
            autoFocus
          />
        ) : (
          montant(d.montant, d.devise)
        )}
      </td>
      <td className={styles.num}>{montant(d.consomme, d.devise)}</td>
      <td className={styles.num}>{montant(d.paye, d.devise)}</td>
      <td className={`${styles.num} ${styles.restant}`}>{active ? montant(d.restant, d.devise) : '—'}</td>
      <td>
        {peutModifier && active && (
          <div className={styles.actions}>
            {edition ? (
              <>
                <button type="button" className={styles.btnPrimary} onClick={() => void enregistrer()} disabled={enCours}>
                  Enregistrer
                </button>
                <button type="button" className={styles.btnGhost} onClick={() => setEdition(false)} disabled={enCours}>
                  Annuler
                </button>
              </>
            ) : (
              <>
                <button type="button" className={styles.btnGhost} onClick={() => setEdition(true)} disabled={enCours} title="Modifier le montant">
                  <Pencil size={14} aria-hidden="true" /> Modifier
                </button>
                <button type="button" className={styles.btnGhost} onClick={() => void retirer()} disabled={enCours}>
                  <X size={14} aria-hidden="true" /> Retirer
                </button>
              </>
            )}
          </div>
        )}
      </td>
    </tr>
  )
}

/**
 * Dotations par unité opérationnelle : le demandeur réserve, par unité et par
 * poste, un plafond. Les réunions de l'unité qui y tiennent sont autorisées
 * d'office et apparaissent aussitôt à la sortie, sans examen.
 */
function DotationsUnites({ data, onDone }: { data: ReliquatRequisition; onDone: () => void }) {
  const { showSuccess, showError } = useNotification()
  const [ajout, setAjout] = useState(false)
  const [unites, setUnites] = useState<Service[]>([])
  const [serviceId, setServiceId] = useState('')
  const postes = data.postes.filter((p) => p.budget_poste_id != null)
  const [posteId, setPosteId] = useState(postes.length === 1 ? String(postes[0].budget_poste_id) : '')
  const [valeur, setValeur] = useState('')
  const [enCours, setEnCours] = useState(false)
  const dotations = data.dotations || []

  useEffect(() => {
    if (!ajout || unites.length) return
    getServices({ active: true })
      .then((res) => setUnites(Array.isArray(res) ? res : []))
      .catch(() => setUnites([]))
  }, [ajout, unites.length])

  if (!data.peut_doter && dotations.length === 0) return null
  const poste = postes.find((p) => String(p.budget_poste_id) === posteId)
  const disponible = poste ? toNumber(poste.disponible) : 0
  const montantSaisi = Number(valeur)
  const depasse = poste != null && montantSaisi > disponible

  const ajouter = async () => {
    if (!serviceId || !posteId || !(montantSaisi > 0) || depasse) return
    setEnCours(true)
    try {
      const d = await creerDotation(data.requisition_id, {
        service_id: Number(serviceId),
        budget_poste_id: Number(posteId),
        montant: montantSaisi,
      })
      showSuccess('Unité dotée', `${d.service_libelle || 'Unité'} : ${montant(d.montant, d.devise)} sur ${d.budget_poste_code || 'le poste'}.`)
      setAjout(false)
      setServiceId('')
      setValeur('')
      onDone()
    } catch (e: any) {
      showError('Dotation impossible', e?.message || 'La dotation a échoué.')
    } finally {
      setEnCours(false)
    }
  }

  return (
    <div className={styles.sousSection}>
      <div className={styles.entete}>
        <h4>Dotations par unité opérationnelle</h4>
        {data.peut_doter && !ajout && (
          <button type="button" className={styles.btnGhost} onClick={() => setAjout(true)}>
            <Plus size={14} aria-hidden="true" /> Doter une unité
          </button>
        )}
      </div>
      <p className={styles.note}>
        Les réunions d'une unité qui tiennent dans le restant de sa dotation sont autorisées d'office et payables à la
        caisse, sans examen. Au-delà, elles vous sont proposées.
      </p>
      {ajout && (
        <div className={styles.formDotation}>
          <label>
            <span>Unité opérationnelle</span>
            <select className={styles.select} value={serviceId} onChange={(e) => setServiceId(e.target.value)}>
              <option value="">Sélectionner…</option>
              {unites.map((u) => (
                <option key={u.id} value={u.id}>{u.code} - {u.libelle}</option>
              ))}
            </select>
          </label>
          <label>
            <span>Poste budgétaire</span>
            <select className={styles.select} value={posteId} onChange={(e) => setPosteId(e.target.value)}>
              <option value="">Sélectionner…</option>
              {postes.map((p) => (
                <option key={String(p.budget_poste_id)} value={String(p.budget_poste_id)}>
                  {p.budget_poste_code} {p.budget_poste_libelle} — disponible {montant(p.disponible, data.devise)}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span>Montant ({data.devise})</span>
            <input
              type="number"
              min="0.01"
              step="0.01"
              className={styles.montantInput}
              value={valeur}
              onChange={(e) => setValeur(e.target.value)}
            />
          </label>
          <div className={styles.actions}>
            <button
              type="button"
              className={styles.btnPrimary}
              onClick={() => void ajouter()}
              disabled={enCours || !serviceId || !posteId || !(montantSaisi > 0) || depasse}
            >
              Doter
            </button>
            <button type="button" className={styles.btnGhost} onClick={() => setAjout(false)} disabled={enCours}>
              Annuler
            </button>
          </div>
          {depasse && (
            <p className={styles.alerte}>Le montant dépasse le disponible de ce poste ({montant(disponible, data.devise)}).</p>
          )}
        </div>
      )}
      {dotations.length > 0 ? (
        <table className={styles.table}>
          <thead>
            <tr>
              <th>Unité</th>
              <th>Poste</th>
              <th className={styles.num}>Dotation</th>
              <th className={styles.num}>Consommé</th>
              <th className={styles.num}>Payé</th>
              <th className={styles.num}>Restant</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {dotations.map((d) => (
              <LigneDotation key={d.id} d={d} peutModifier={Boolean(data.peut_doter)} onDone={onDone} />
            ))}
          </tbody>
        </table>
      ) : (
        !ajout && <p className={styles.note}>Aucune unité dotée.</p>
      )}
    </div>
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
  const avecDotations = Boolean(data.peut_doter) || (data.dotations || []).length > 0
  if (!avecImputations && !avecDotations && !data.peut_cloturer && !data.reliquat_cloture_le) return null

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
        <h3>Reliquat, dotations et réunions imputées</h3>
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
        {toNumber(data.reserve_dotations) > 0 && (
          <div><span>Réservé aux unités</span><strong>{montant(data.reserve_dotations, data.devise)}</strong></div>
        )}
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
                <td className={styles.num}>{montant(toNumber(p.propose) + toNumber(p.reserve_dotations), data.devise)}</td>
                <td className={styles.num}>{montant(p.disponible, data.devise)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <DotationsUnites data={data} onDone={apresDecision} />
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
  serviceId,
  devise = 'USD',
  montantReunion,
  value,
  onChange,
  id,
}: {
  budgetPosteId: string | number | null | undefined
  serviceId?: string | number | null
  devise?: string
  montantReunion: number
  value: string
  onChange: (requisitionId: string, choix: RequisitionFinancable | null) => void
  id?: string
}) {
  const [options, setOptions] = useState<RequisitionFinancable[]>([])
  const [chargement, setChargement] = useState(false)
  // Poste et devise de la dernière liste reçue : tant qu'elle ne correspond
  // pas à la demande en cours, on ne juge pas le choix.
  const [listePour, setListePour] = useState<string | null>(null)
  const cleListe = `${budgetPosteId ?? ''}|${devise}|${serviceId ?? ''}`

  useEffect(() => {
    if (!budgetPosteId) {
      setOptions([])
      return
    }
    let annule = false
    setChargement(true)
    listRequisitionsFinancables(budgetPosteId, devise, serviceId)
      .then((res) => {
        if (annule) return
        setOptions(res || [])
        setListePour(`${budgetPosteId}|${devise}|${serviceId ?? ''}`)
      })
      .catch(() => { if (!annule) setOptions([]) })
      .finally(() => { if (!annule) setChargement(false) })
    return () => { annule = true }
  }, [budgetPosteId, devise, serviceId])

  // Choix repris d'un brouillon : si la réquisition n'est plus finançable
  // (reliquat épuisé, clôturée…), on l'efface plutôt que d'envoyer un
  // identifiant que le serveur refuserait.
  useEffect(() => {
    if (listePour !== cleListe || !value) return
    if (!options.some((o) => o.id === value)) onChange('', null)
  }, [listePour, cleListe, options, value, onChange])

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
            {o.numero_requisition} —{' '}
            {o.dotation_restante != null && toNumber(o.dotation_restante) > 0
              ? `dotation de votre unité : reste ${montant(o.dotation_restante, o.devise)}`
              : `disponible ${montant(o.disponible_poste, o.devise)}`}{' '}
            — {o.objet.slice(0, 60)}
          </option>
        ))}
      </select>
      {choix && (() => {
        const restant = choix.dotation_restante != null ? toNumber(choix.dotation_restante) : null
        const dOffice = restant != null && montantReunion > 0 && montantReunion <= restant
        const libre = toNumber(choix.disponible_poste)
        return (
          <>
            <p className={styles.note}>
              {dOffice
                ? <>Dans la dotation de votre unité : la réunion sera autorisée d'office et payable à la caisse dès l'enregistrement, sans examen.</>
                : <>Demandeur : {choix.demandeur_nom || '—'}{choix.service_libelle ? ` (${choix.service_libelle})` : ''}. Il devra autoriser l'imputation.</>}
              {!choix.decaissement_progressif && ' La réquisition passera en décaissement progressif.'}
            </p>
            {restant != null && !dOffice && montantReunion > restant && (
              <p className={styles.alerte}>
                La réunion ({montant(montantReunion, devise)}) dépasse le restant de la dotation de votre unité
                ({montant(restant, devise)}) : elle sera proposée au demandeur.
              </p>
            )}
            {!dOffice && montantReunion > libre && (
              <p className={styles.alerte}>
                Le montant de la réunion ({montant(montantReunion, devise)}) dépasse le disponible de cette réquisition
                ({montant(libre, devise)}).
              </p>
            )}
          </>
        )
      })()}
    </>
  )
}

/** Proposer de nouveau une réunion imputée (après un refus, un retrait ou une tranche annulée). */
export function ProposerImputationModal({
  remboursement,
  onClose,
  onDone,
}: {
  remboursement: {
    id: string
    numero_remboursement: string
    budget_poste_id?: number | null
    service_id?: number | null
    devise?: string
    montant_total: any
  }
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
          serviceId={remboursement.service_id}
          devise={devise}
          montantReunion={toNumber(remboursement.montant_total)}
          value={requisitionId}
          onChange={(id) => setRequisitionId(id)}
        />
        <div className={styles.actions}>
          <button type="button" className={styles.btnGhost} onClick={onClose} disabled={enCours}>Annuler</button>
          <button type="button" className={styles.btnPrimary} onClick={() => void proposer()} disabled={enCours || !requisitionId}>
            Imputer
          </button>
        </div>
      </div>
    </div>
  )
}

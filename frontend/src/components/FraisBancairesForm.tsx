import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { format } from 'date-fns'
import {
  AlertCircle,
  AlertTriangle,
  Landmark,
  Loader2,
  Paperclip,
  RefreshCw,
  ShieldCheck,
  Trash2,
  XCircle,
} from 'lucide-react'
import { listComptesBancaires } from '../api/banques'
import {
  NATURES_FRAIS_BANCAIRES,
  constaterFraisBancaires,
  libelleNatureFrais,
} from '../api/ordresDecaissement'
import type { PrintSettings } from '../api/settings'
import type { Service } from '../types'
import type { CompteBancaire } from '../types/banque'
import type { BudgetPosteSummary } from '../types/budget'
import { toNumber } from '../utils/amount'
import { useToast } from '../hooks/useToast'
import { useConfirm } from '../contexts/ConfirmContext'
import PosteBudgetairePicker, { PosteBudgetaireResume } from './PosteBudgetairePicker'
import ProjetActiviteSelect from './ProjetActiviteSelect'
import pageStyles from '../pages/SortieDirecteProgrammee.module.css'
import styles from './FraisBancairesForm.module.css'

/** Taille maximale d'une pièce, la même que le serveur. */
const MAX_PIECE_OCTETS = 3 * 1024 * 1024

const fmtMontant = (v: number, devise: string) =>
  new Intl.NumberFormat('fr-FR', { style: 'currency', currency: devise === 'CDF' ? 'CDF' : 'USD' }).format(v)

const sansAccents = (v: string) => v.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()

interface Props {
  /** Le sélecteur de nature de la page, pour qu'on puisse revenir en arrière. */
  modeSwitch: ReactNode
  services: Service[]
  postes: BudgetPosteSummary[]
  referencesLoading: boolean
  referencesError: string | null
  onRetryReferences: () => void
  reglagesBudget: PrintSettings | null
  /** Code du poste proposé d'office (Paramètres), sinon « Frais bancaires ». */
  posteCodeDefaut?: string | null
  seuilAlerteUsd: number
  onClose: () => void
  onSaved: () => void | Promise<void>
}

/**
 * Constat de frais bancaires. La banque s'est servie elle-même : on ne
 * programme rien, on enregistre un débit déjà passé. D'où un formulaire sans
 * bénéficiaire (c'est la banque), sans devise à choisir (celle du compte),
 * sans plafond (personne n'a choisi la dépense) — mais avec l'avis de débit
 * exigé, seule pièce possible et qui existe toujours.
 */
export default function FraisBancairesForm({
  modeSwitch,
  services,
  postes,
  referencesLoading,
  referencesError,
  onRetryReferences,
  reglagesBudget,
  posteCodeDefaut,
  seuilAlerteUsd,
  onClose,
  onSaved,
}: Props) {
  const { notifySuccess, notifyError, notifyWarning } = useToast()
  const confirm = useConfirm()
  const fichierRef = useRef<HTMLInputElement>(null)

  const [comptes, setComptes] = useState<CompteBancaire[]>([])
  const [comptesLoading, setComptesLoading] = useState(true)
  const [comptesError, setComptesError] = useState<string | null>(null)

  const [compteId, setCompteId] = useState('')
  const [nature, setNature] = useState('TENUE_COMPTE')
  const [dateValeur, setDateValeur] = useState('')
  const [reference, setReference] = useState('')
  const [montant, setMontant] = useState('')
  const [posteId, setPosteId] = useState<number | null>(null)
  const [serviceId, setServiceId] = useState('')
  const [motif, setMotif] = useState('')
  const [projetActiviteId, setProjetActiviteId] = useState('')
  const [fichiers, setFichiers] = useState<File[]>([])
  const [validationAttempted, setValidationAttempted] = useState(false)
  const [submitting, setSubmitting] = useState(false)

  const aujourdhui = format(new Date(), 'yyyy-MM-dd')

  const chargerComptes = async () => {
    setComptesLoading(true)
    setComptesError(null)
    try {
      const liste = await listComptesBancaires({ active: true, account_type: 'BANK' })
      const comptesBanque = (liste || []).filter((c) => (c.account_type || 'BANK') === 'BANK')
      setComptes(comptesBanque)
      // Un seul compte : rien à choisir.
      if (comptesBanque.length === 1) setCompteId(String(comptesBanque[0].id))
    } catch {
      setComptesError('Les comptes bancaires n’ont pas pu être chargés.')
    } finally {
      setComptesLoading(false)
    }
  }

  useEffect(() => {
    void chargerComptes()
  }, [])

  // Le poste se propose de lui-même : celui des Paramètres, sinon le premier
  // dont le libellé parle de frais bancaires. On peut toujours en changer.
  useEffect(() => {
    if (posteId || postes.length === 0) return
    const code = (posteCodeDefaut || '').trim()
    const parCode = code ? postes.find((p) => p.code === code) : undefined
    const parLibelle = postes.find((p) => sansAccents(p.libelle || '').includes('frais bancaire'))
    const propose = parCode || parLibelle
    if (propose) setPosteId(propose.id)
  }, [postes, posteCodeDefaut, posteId])

  const compte = useMemo(() => comptes.find((c) => String(c.id) === compteId), [comptes, compteId])
  const devise = String(compte?.devise || 'USD').toUpperCase() === 'CDF' ? 'CDF' : 'USD'
  const montantNombre = Number.isFinite(parseFloat(montant)) ? parseFloat(montant) : 0
  const tauxCdf = toNumber(reglagesBudget?.exchange_rate_cdf ?? 0)
  const montantUsd: number | null = devise === 'USD' ? montantNombre : tauxCdf > 0 ? montantNombre / tauxCdf : null
  const auDelaDuSeuil = montantUsd !== null && montantUsd > seuilAlerteUsd
  const solde = compte ? toNumber(compte.solde_actuel ?? 0) : null
  const soldeInsuffisant = solde !== null && montantNombre > solde
  const poste = posteId ? postes.find((p) => p.id === posteId) : undefined

  const dirty = Boolean(reference.trim() || montant.trim() || motif.trim() || fichiers.length || dateValeur)

  const fermer = async () => {
    if (dirty) {
      const ok = await confirm({
        title: 'Abandonner ce constat ?',
        description: 'Ce qui a été saisi sera perdu.',
        confirmText: 'Abandonner',
        cancelText: 'Continuer la saisie',
        variant: 'danger',
      })
      if (!ok) return
    }
    onClose()
  }

  const ajouterFichiers = (liste: FileList | null) => {
    if (!liste) return
    const retenus: File[] = []
    Array.from(liste).forEach((f) => {
      if (f.size > MAX_PIECE_OCTETS) {
        notifyWarning('Fichier trop volumineux', `${f.name} dépasse 3 Mo.`)
        return
      }
      retenus.push(f)
    })
    setFichiers((prev) => [...prev, ...retenus.filter((f) => !prev.some((p) => p.name === f.name && p.size === f.size))])
    if (fichierRef.current) fichierRef.current.value = ''
  }

  const erreurs = {
    compte: !compteId,
    date: !dateValeur || dateValeur > aujourdhui,
    reference: !reference.trim(),
    montant: !(montantNombre > 0),
    poste: !posteId,
    service: !serviceId,
    pieces: fichiers.length === 0,
  }
  const formulaireValide = !Object.values(erreurs).some(Boolean)

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    setValidationAttempted(true)
    if (!formulaireValide) {
      notifyWarning(
        'Constat incomplet',
        erreurs.pieces && !Object.entries(erreurs).some(([k, v]) => k !== 'pieces' && v)
          ? "Joignez le scan de l'avis de débit ou du relevé."
          : 'Complétez les champs signalés.',
      )
      return
    }
    const ok = await confirm({
      title: 'Constater ce débit ?',
      description:
        `${fmtMontant(montantNombre, devise)} de ${libelleNatureFrais(nature).toLowerCase()} ` +
        `débités sur ${compte?.banque?.nom || compte?.intitule || 'le compte'} le ${format(new Date(dateValeur), 'dd/MM/yyyy')}. ` +
        'Le compte et le poste sont débités tout de suite ; une erreur se corrige en annulant la sortie, avec un motif.' +
        (auDelaDuSeuil ? ` Ce montant dépasse le seuil d'alerte de ${seuilAlerteUsd} $ : il sera signalé.` : ''),
      confirmText: 'Constater et débiter',
      cancelText: 'Revoir',
    })
    if (!ok) return
    setSubmitting(true)
    try {
      const out = await constaterFraisBancaires({
        compte_bancaire_id: Number(compteId),
        nature,
        date_valeur: dateValeur,
        reference: reference.trim(),
        montant: montantNombre,
        budget_poste_id: posteId as number,
        service_id: Number(serviceId),
        motif: motif.trim() || null,
        project_activity_id: projetActiviteId ? Number(projetActiviteId) : null,
        fichiers,
      })
      notifySuccess(
        'Frais bancaires constatés',
        `${fmtMontant(montantNombre, devise)} débités — sortie ${out.sortie_reference_numero || out.numero_ordre}.`,
      )
      if (out.au_dela_du_seuil) {
        notifyWarning(
          'Débit inhabituel',
          `Au-delà du seuil d'alerte de ${toNumber(out.seuil_alerte_usd ?? seuilAlerteUsd)} $ : vérifiez-le avec la banque.`,
        )
      }
      await onSaved()
    } catch (err: any) {
      notifyError('Constat refusé', err?.message || 'Impossible de constater ces frais bancaires.')
    } finally {
      setSubmitting(false)
    }
  }

  const invalide = (champ: keyof typeof erreurs) => validationAttempted && erreurs[champ]

  return (
    <form className={pageStyles.formCard} onSubmit={handleSubmit} noValidate>
      <div className={pageStyles.sectionHeader}>
        <span className={pageStyles.sectionIcon}><Landmark size={20} aria-hidden="true" /></span>
        <div>
          <span className={pageStyles.eyebrow}>Constat côté banque</span>
          <h2>Constater des frais bancaires</h2>
          <p>La banque a déjà prélevé : on enregistre le débit, pièce à l’appui. Rien ne passe par la caisse.</p>
        </div>
        <button
          type="button"
          className={pageStyles.closeFormBtn}
          onClick={() => void fermer()}
          title="Fermer le formulaire"
          aria-label="Fermer le formulaire"
        >
          <XCircle size={18} aria-hidden="true" />
        </button>
      </div>

      <div className={pageStyles.formBody}>
        {(referencesError || comptesError) && (
          <div className={pageStyles.inlineError} role="alert">
            <AlertCircle size={19} aria-hidden="true" />
            <div><strong>Référentiels indisponibles</strong><span>{comptesError || referencesError}</span></div>
            <button
              type="button"
              onClick={() => {
                if (comptesError) void chargerComptes()
                if (referencesError) onRetryReferences()
              }}
            >
              <RefreshCw size={15} aria-hidden="true" /> Réessayer
            </button>
          </div>
        )}

        {modeSwitch}

        <div className={styles.grid}>
          <div className={`${pageStyles.field} ${styles.wide}`}>
            <label htmlFor="frais-compte">Compte débité <span aria-hidden="true">*</span></label>
            <select
              id="frais-compte"
              value={compteId}
              onChange={(e) => setCompteId(e.target.value)}
              disabled={comptesLoading}
              aria-invalid={invalide('compte')}
              required
            >
              <option value="">{comptesLoading ? 'Chargement des comptes…' : 'Choisir le compte'}</option>
              {comptes.map((c) => (
                <option key={c.id} value={c.id}>
                  {[c.banque?.nom, c.intitule, c.numero_compte].filter(Boolean).join(' — ')} ({c.devise})
                </option>
              ))}
            </select>
            {compte && (
              <small className={soldeInsuffisant ? pageStyles.fieldError : pageStyles.fieldHint}>
                Solde enregistré : {fmtMontant(solde ?? 0, devise)}
                {soldeInsuffisant ? ' — insuffisant pour ce débit, le constat sera refusé.' : ''}
              </small>
            )}
            {invalide('compte') && <small className={pageStyles.fieldError}>Choisissez le compte débité.</small>}
          </div>

          <div className={pageStyles.field}>
            <label htmlFor="frais-nature">Nature des frais <span aria-hidden="true">*</span></label>
            <select id="frais-nature" value={nature} onChange={(e) => setNature(e.target.value)} required>
              {NATURES_FRAIS_BANCAIRES.map((n) => (
                <option key={n.value} value={n.value}>{n.label}</option>
              ))}
            </select>
          </div>

          <div className={pageStyles.field}>
            <label htmlFor="frais-date">Date de valeur <span aria-hidden="true">*</span></label>
            <input
              id="frais-date"
              type="date"
              max={aujourdhui}
              value={dateValeur}
              onChange={(e) => setDateValeur(e.target.value)}
              aria-invalid={invalide('date')}
              required
            />
            {invalide('date') && (
              <small className={pageStyles.fieldError}>
                {dateValeur ? 'Un débit constaté est déjà passé.' : 'Date du débit sur le relevé.'}
              </small>
            )}
          </div>

          <div className={pageStyles.field}>
            <label htmlFor="frais-reference">Référence de l’avis ou du relevé <span aria-hidden="true">*</span></label>
            <input
              id="frais-reference"
              value={reference}
              onChange={(e) => setReference(e.target.value)}
              maxLength={100}
              placeholder="Ex. : relevé 2026/11, ligne 14"
              aria-invalid={invalide('reference')}
              required
            />
            {invalide('reference') && <small className={pageStyles.fieldError}>Elle évite de constater deux fois le même débit.</small>}
          </div>

          <div className={pageStyles.field}>
            <label htmlFor="frais-montant">Montant ({devise}) <span aria-hidden="true">*</span></label>
            <input
              id="frais-montant"
              type="number"
              min="0.01"
              step="0.01"
              value={montant}
              onChange={(e) => setMontant(e.target.value)}
              placeholder="0,00"
              aria-invalid={invalide('montant')}
              required
            />
            {invalide('montant') && <small className={pageStyles.fieldError}>Saisissez un montant positif.</small>}
          </div>

          <div className={pageStyles.field}>
            <label htmlFor="frais-service">Service / commission <span aria-hidden="true">*</span></label>
            <select
              id="frais-service"
              value={serviceId}
              onChange={(e) => setServiceId(e.target.value)}
              disabled={referencesLoading || Boolean(referencesError)}
              aria-invalid={invalide('service')}
              required
            >
              <option value="">{referencesLoading ? 'Chargement des services…' : 'Choisir le service responsable'}</option>
              {services.map((s) => (
                <option key={s.id} value={s.id}>{s.code} — {s.libelle}</option>
              ))}
            </select>
          </div>

          <div className={`${pageStyles.field} ${styles.wide}`}>
            <label htmlFor="frais-poste">Poste budgétaire <span aria-hidden="true">*</span></label>
            <PosteBudgetairePicker
              id="frais-poste"
              postes={postes}
              value={posteId}
              onChange={(id) => setPosteId(id ? Number(id) : null)}
              disabled={referencesLoading || Boolean(referencesError)}
              loading={referencesLoading}
              invalid={invalide('poste')}
            />
            {poste && (
              <PosteBudgetaireResume
                poste={poste}
                montantUsd={montantUsd}
                seuil={toNumber(reglagesBudget?.budget_alert_threshold ?? 80)}
                bloque={Boolean(reglagesBudget?.budget_block_overrun)}
              />
            )}
            {invalide('poste') && <small className={pageStyles.fieldError}>Sélectionnez un poste.</small>}
          </div>
        </div>

        <div className={`${styles.pieces} ${invalide('pieces') ? styles.piecesInvalid : ''}`}>
          <div className={styles.piecesHeader}>
            <div>
              <strong>Avis de débit ou relevé <span aria-hidden="true">*</span></strong>
              <small>PDF ou image, 3 Mo au plus par fichier. C’est la pièce de ce constat.</small>
            </div>
            <button type="button" className={pageStyles.addBtn} onClick={() => fichierRef.current?.click()}>
              <Paperclip size={16} aria-hidden="true" /> Joindre le scan
            </button>
            <input
              ref={fichierRef}
              type="file"
              accept="application/pdf,image/png,image/jpeg,image/webp"
              multiple
              hidden
              onChange={(e) => ajouterFichiers(e.target.files)}
            />
          </div>
          {fichiers.length > 0 && (
            <ul className={styles.fileList}>
              {fichiers.map((f, i) => (
                <li key={`${f.name}-${f.size}`}>
                  <span>{f.name}</span>
                  <small>{Math.max(1, Math.round(f.size / 1024))} ko</small>
                  <button
                    type="button"
                    onClick={() => setFichiers((prev) => prev.filter((_, j) => j !== i))}
                    aria-label={`Retirer ${f.name}`}
                    title="Retirer"
                  >
                    <Trash2 size={15} aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ul>
          )}
          {invalide('pieces') && <small className={pageStyles.fieldError}>Joignez au moins un fichier.</small>}
        </div>

        <div className={pageStyles.complementaryOptions}>
          <div className={pageStyles.field}>
            <label htmlFor="frais-motif">Précision (facultatif)</label>
            <textarea
              id="frais-motif"
              rows={2}
              value={motif}
              onChange={(e) => setMotif(e.target.value)}
              placeholder="Ex. : commission du virement au fournisseur X"
            />
          </div>
          <ProjetActiviteSelect
            id="frais-projet"
            value={projetActiviteId}
            onChange={setProjetActiviteId}
            className={pageStyles.field}
            hintClassName={pageStyles.fieldHint}
          />
        </div>
      </div>

      <div className={pageStyles.formFooter}>
        <div className={pageStyles.controlSummary}>
          {auDelaDuSeuil ? (
            <div className={styles.alerte} role="status">
              <AlertTriangle size={17} aria-hidden="true" />
              <span>
                Au-delà du seuil d’alerte de {seuilAlerteUsd} $ : le constat passera, mais il sera signalé.
              </span>
            </div>
          ) : (
            <div className={pageStyles.securityNote}>
              <ShieldCheck size={17} aria-hidden="true" />
              <span>Pas de plafond : la banque a déjà prélevé. Seuil d’alerte : {seuilAlerteUsd} $.</span>
            </div>
          )}
          <div className={pageStyles.securityNote}>
            <ShieldCheck size={17} aria-hidden="true" />
            <span>Le même débit (compte, référence, nature, date, montant) ne peut pas être constaté deux fois.</span>
          </div>
        </div>

        <div className={pageStyles.totalPanel} aria-live="polite">
          <span>Débit constaté</span>
          <strong>{fmtMontant(montantNombre, devise)}</strong>
          <button type="submit" className={pageStyles.submitBtn} disabled={submitting || comptesLoading || referencesLoading}>
            {submitting ? <Loader2 className={pageStyles.spin} size={18} aria-hidden="true" /> : <Landmark size={18} aria-hidden="true" />}
            {submitting ? 'Enregistrement…' : 'Constater et débiter'}
          </button>
          <button type="button" className={pageStyles.ghostBtn} onClick={() => void fermer()} disabled={submitting}>
            Annuler
          </button>
        </div>
      </div>
    </form>
  )
}

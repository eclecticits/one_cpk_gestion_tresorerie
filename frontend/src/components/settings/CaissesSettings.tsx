import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRightLeft, ArrowUpRight, Check, Pencil, Plus, Star, Trash2, Wallet, X } from 'lucide-react'
import { createCaisse, listCaisses, retirerCaisse, updateCaisse, type Caisse } from '../../api/caisses'
import { getTreasuryBalances } from '../../api/treasury'
import type { TreasuryCompte } from '../../types/treasury'
import { useNotification } from '../../contexts/NotificationContext'
import { usePermissions } from '../../hooks/usePermissions'
import TransfertModal from '../tresorerie/TransfertModal'
import { toNumber } from '../../utils/amount'
import styles from './BankSettings.module.css'

const money = (value: unknown, devise: string) =>
  new Intl.NumberFormat('fr-FR', { style: 'currency', currency: devise }).format(toNumber(value as any))

/**
 * Les caisses de l'organisation : une par défaut, d'autres à ajouter ou
 * retirer. Chaque caisse tient USD et CDF et s'ouvre, se compte et se clôture
 * à part. Seule une caisse vide se retire : on la vide d'abord par un
 * transfert ou une sortie, qui laissent chacun leur trace. Son historique
 * reste consultable.
 */
export default function CaissesSettings() {
  const { showSuccess, showError } = useNotification()
  const { hasPermission } = usePermissions()
  const voitLaBanque = hasPermission('sorties_fonds_banque')
  const peutSortir = hasPermission('sorties_fonds')
  const [comptes, setComptes] = useState<TreasuryCompte[]>([])
  const [transfertDepuis, setTransfertDepuis] = useState<number | null>(null)
  const [caisses, setCaisses] = useState<Caisse[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [nouveauNom, setNouveauNom] = useState('')
  const [ajout, setAjout] = useState(false)
  const [edition, setEdition] = useState<{ id: number; nom: string } | null>(null)
  const [retrait, setRetrait] = useState<{ caisse: Caisse; motif: string } | null>(null)

  const charger = useCallback(async () => {
    try {
      const items = await listCaisses()
      setCaisses(items)
      // La fiche en cours de retrait suit les soldes après un transfert.
      setRetrait((prev) => {
        if (!prev) return prev
        const aJour = items.find((c) => c.id === prev.caisse.id)
        return aJour ? { ...prev, caisse: aJour } : null
      })
    } catch (error: any) {
      showError('Caisses', error?.message || 'Impossible de charger les caisses.')
    } finally {
      setLoading(false)
    }
  }, [showError])

  useEffect(() => {
    void charger()
  }, [charger])

  const executer = async (action: () => Promise<unknown>, message: string) => {
    setSaving(true)
    try {
      await action()
      showSuccess('Caisses', message)
      window.dispatchEvent(new Event('cash-closure-updated'))
      await charger()
      return true
    } catch (error: any) {
      showError('Caisses', error?.message || 'Opération refusée.')
      return false
    } finally {
      setSaving(false)
    }
  }

  const ajouter = async (event: React.FormEvent) => {
    event.preventDefault()
    const nom = nouveauNom.trim()
    if (nom.length < 2) return
    if (await executer(() => createCaisse({ nom }), `Caisse « ${nom} » ajoutée. Ouvrez-la avant d'y encaisser.`)) {
      setNouveauNom('')
      setAjout(false)
    }
  }

  const renommer = async () => {
    if (!edition || edition.nom.trim().length < 2) return
    if (await executer(() => updateCaisse(edition.id, { nom: edition.nom.trim() }), 'Caisse renommée.')) {
      setEdition(null)
    }
  }

  const aDeLArgent = (caisse: Caisse) => toNumber(caisse.solde_usd) !== 0 || toNumber(caisse.solde_cdf) !== 0

  const ouvrirTransfert = async (caisseId: number) => {
    // Les comptes bancaires ne servent qu'ici : chargés à la demande.
    if (comptes.length === 0) {
      try {
        const vue = await getTreasuryBalances()
        setComptes((vue.comptes || []).filter((c) => c.is_active !== false))
      } catch {
        // Sans comptes, la caisse vers caisse reste possible.
      }
    }
    setTransfertDepuis(caisseId)
  }

  const confirmerRetrait = async () => {
    if (!retrait) return
    const { caisse, motif } = retrait
    const ok = await executer(
      () => retirerCaisse(caisse.id, { motif: motif.trim() || null }),
      `Caisse « ${caisse.nom} » retirée.`,
    )
    if (ok) setRetrait(null)
  }

  return (
    <div className={styles.bankCard}>
      <div className={styles.bankHeader}>
        <div>
          <div className={styles.bankName}><Wallet size={16} /> Caisses</div>
          <div className={styles.bankMeta}>
            Chaque caisse tient ses espèces en USD et en CDF, avec sa propre ouverture et sa clôture.
          </div>
        </div>
        {!ajout && (
          <button type="button" className={styles.linkBtn} onClick={() => setAjout(true)} disabled={saving}>
            <Plus size={14} /> Ajouter une caisse
          </button>
        )}
      </div>

      {ajout && (
        <form onSubmit={ajouter} className={styles.form}>
          <div className={styles.formRow}>
            <div className={styles.field}>
              <label htmlFor="nouvelle-caisse">Nom de la caisse</label>
              <input
                id="nouvelle-caisse"
                value={nouveauNom}
                onChange={(e) => setNouveauNom(e.target.value)}
                placeholder="Ex. Caisse guichet"
                maxLength={120}
                autoFocus
              />
            </div>
          </div>
          <div className={styles.actions}>
            <button type="submit" className={styles.primaryBtn} disabled={saving || nouveauNom.trim().length < 2}>
              Ajouter
            </button>
            <button type="button" className={styles.secondaryBtn} onClick={() => { setAjout(false); setNouveauNom('') }}>
              Annuler
            </button>
          </div>
        </form>
      )}

      <div className={styles.accountList}>
        {loading ? (
          <div className={styles.emptySmall}>Chargement…</div>
        ) : (
          <table className={styles.table}>
            <thead>
              <tr><th>Caisse</th><th>Solde USD</th><th>Solde CDF</th><th>Session</th><th aria-label="Actions" /></tr>
            </thead>
            <tbody>
              {caisses.map((caisse) => (
                <tr key={caisse.id}>
                  <td>
                    {edition?.id === caisse.id ? (
                      <span className={styles.inlineEdit}>
                        <input
                          value={edition.nom}
                          onChange={(e) => setEdition({ id: caisse.id, nom: e.target.value })}
                          maxLength={120}
                          aria-label="Nouveau nom"
                          autoFocus
                        />
                        <button type="button" className={styles.linkBtn} onClick={renommer} disabled={saving} aria-label="Enregistrer"><Check size={14} /></button>
                        <button type="button" className={styles.linkBtn} onClick={() => setEdition(null)} aria-label="Annuler"><X size={14} /></button>
                      </span>
                    ) : (
                      <div className={styles.accountTitle}>
                        {caisse.nom}
                        {caisse.is_default && <span className={styles.statusActive}>Par défaut</span>}
                      </div>
                    )}
                  </td>
                  <td>{money(caisse.solde_usd, 'USD')}</td>
                  <td>{money(caisse.solde_cdf, 'CDF')}</td>
                  <td>
                    <span className={caisse.est_ouverte ? styles.statusActive : styles.statusInactive}>
                      {caisse.est_ouverte ? 'Ouverte' : 'Fermée'}
                    </span>
                  </td>
                  <td>
                    <span className={styles.rowActions}>
                      <button type="button" className={styles.linkBtn} onClick={() => setEdition({ id: caisse.id, nom: caisse.nom })} disabled={saving}>
                        <Pencil size={14} /> Renommer
                      </button>
                      {!caisse.is_default && (
                        <>
                          <button
                            type="button"
                            className={styles.linkBtn}
                            onClick={() => executer(() => updateCaisse(caisse.id, { is_default: true }), `« ${caisse.nom} » est la caisse par défaut.`)}
                            disabled={saving}
                          >
                            <Star size={14} /> Par défaut
                          </button>
                          <button
                            type="button"
                            className={styles.dangerBtn}
                            onClick={() => setRetrait({ caisse, motif: '' })}
                            disabled={saving}
                          >
                            <Trash2 size={14} /> Retirer
                          </button>
                        </>
                      )}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {retrait && (
        <div className={styles.card}>
          <div className={styles.form}>
            <strong>Retirer « {retrait.caisse.nom} »</strong>
            {aDeLArgent(retrait.caisse) ? (
              <>
                <p className={styles.bankMeta}>
                  Cette caisse contient encore {money(retrait.caisse.solde_usd, 'USD')} et{' '}
                  {money(retrait.caisse.solde_cdf, 'CDF')}. Une caisse ne se retire que vide :
                  transférez ce reste vers une autre caisse ou la banque, ou faites-en une sortie.
                </p>
                <div className={styles.actions}>
                  {peutSortir && (
                    <button type="button" className={styles.primaryBtn} onClick={() => ouvrirTransfert(retrait.caisse.id)}>
                      <ArrowRightLeft size={14} /> Transférer le reste
                    </button>
                  )}
                  {peutSortir && (
                    <Link
                      className={styles.secondaryBtn}
                      to={`/sorties-fonds/nouvelle?canal=CAISSE&caisse_id=${retrait.caisse.id}`}
                    >
                      <ArrowUpRight size={14} /> Faire une sortie
                    </Link>
                  )}
                </div>
              </>
            ) : (
              <p className={styles.bankMeta}>La caisse est vide : elle sera retirée, son historique reste consultable.</p>
            )}
            <div className={styles.formRow}>
              <div className={styles.field}>
                <label htmlFor="motif-retrait">Motif (facultatif)</label>
                <input
                  id="motif-retrait"
                  value={retrait.motif}
                  maxLength={500}
                  onChange={(e) => setRetrait({ ...retrait, motif: e.target.value })}
                />
              </div>
            </div>
            <div className={styles.actions}>
              <button
                type="button"
                className={styles.dangerBtn}
                onClick={confirmerRetrait}
                disabled={saving || aDeLArgent(retrait.caisse)}
                title={aDeLArgent(retrait.caisse) ? "Videz d'abord la caisse" : undefined}
              >
                Retirer la caisse
              </button>
              <button type="button" className={styles.secondaryBtn} onClick={() => setRetrait(null)}>Annuler</button>
            </div>
          </div>
        </div>
      )}

      {transfertDepuis != null && (
        <TransfertModal
          caisses={caisses}
          comptes={comptes}
          voitLaBanque={voitLaBanque}
          source={{ type: 'CAISSE', id: transfertDepuis }}
          onClose={() => setTransfertDepuis(null)}
          onSuccess={(message) => {
            setTransfertDepuis(null)
            showSuccess('Transfert', message)
            window.dispatchEvent(new Event('cash-closure-updated'))
            void charger()
          }}
        />
      )}
    </div>
  )
}

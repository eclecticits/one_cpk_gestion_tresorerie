import { Suspense, useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { ArrowDownLeft, ArrowRightLeft, ArrowUpRight, Landmark, Plus, Wallet } from 'lucide-react'
import { getTreasuryBalances } from '../api/treasury'
import { toNumber } from '../utils/amount'
import { lazyWithRetry } from '../utils/lazyWithRetry'
import type { TreasuryOverviewData } from '../types/treasury'
import type { JambeTransfert } from '../api/caisses'
import { usePermissions } from '../hooks/usePermissions'
import { useNotification } from '../contexts/NotificationContext'
import PageHeader from '../components/PageHeader'
import CaisseSessionBanner from '../components/CaisseSessionBanner'
import TransfertModal from '../components/tresorerie/TransfertModal'
import styles from './TresorerieWorkspace.module.css'

// Les deux listes de l'espace sont les pages Encaissements et Sorties de fonds
// elles-mêmes, en mode intégré : mêmes filtres, mêmes actions, rien à recopier.
const Encaissements = lazyWithRetry(() => import('./Encaissements'))
const SortiesFonds = lazyWithRetry(() => import('./SortiesFonds'))

type WorkspaceKind = 'CAISSE' | 'BANQUE'
type Onglet = 'encaissements' | 'sorties'

const money = (value: unknown, devise: string) =>
  new Intl.NumberFormat('fr-FR', { style: 'currency', currency: devise }).format(toNumber(value as any))

export default function TresorerieWorkspace() {
  const { espace } = useParams<{ espace: string }>()
  const kind: WorkspaceKind = espace === 'banque' ? 'BANQUE' : 'CAISSE'
  const [searchParams, setSearchParams] = useSearchParams()
  const { hasPermission } = usePermissions()
  const { showSuccess } = useNotification()
  const voitLaBanque = hasPermission('sorties_fonds_banque')
  const peutTransferer = hasPermission('sorties_fonds')
  const [data, setData] = useState<TreasuryOverviewData | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [transfert, setTransfert] = useState<{ source?: { type: JambeTransfert; id: number } } | null>(null)

  const charger = useCallback(async () => {
    try {
      setData(await getTreasuryBalances())
      setError(null)
    } catch (reason: any) {
      setError(reason?.message || 'Impossible de charger les soldes de trésorerie.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void charger()
    // Une opération enregistrée dans un onglet change les soldes du bandeau.
    const rafraichir = () => void charger()
    window.addEventListener('cash-closure-updated', rafraichir)
    return () => window.removeEventListener('cash-closure-updated', rafraichir)
  }, [charger])

  const caisses = data?.caisses || []
  const comptes = useMemo(() => (data?.comptes || []).filter((compte) => compte.is_active !== false), [data])

  // Onglets offerts : la caisse ne voit pas les sorties banque.
  const onglets = useMemo(() => {
    const liste: Onglet[] = []
    if (hasPermission('encaissements')) liste.push('encaissements')
    if (hasPermission('sorties_fonds') && (kind === 'CAISSE' || voitLaBanque)) liste.push('sorties')
    return liste
  }, [hasPermission, kind, voitLaBanque])

  // Le contexte vit dans l'adresse (canal, caisse ou compte, onglet) : les
  // listes intégrées le lisent, et un lien ou un rechargement le retrouve.
  const cleId = kind === 'CAISSE' ? 'caisse_id' : 'compte_bancaire_id'
  const idDemande = searchParams.get(cleId) || ''
  const ids = kind === 'CAISSE' ? caisses.map((c) => String(c.id)) : comptes.map((c) => String(c.id))
  const idParDefaut = kind === 'CAISSE'
    ? String(caisses.find((c) => c.is_default)?.id ?? caisses[0]?.id ?? '')
    : String(comptes[0]?.id ?? '')
  const idCourant = ids.includes(idDemande) ? idDemande : idParDefaut
  const ongletDemande = searchParams.get('onglet') as Onglet | null
  const onglet: Onglet | undefined = ongletDemande && onglets.includes(ongletDemande) ? ongletDemande : onglets[0]

  const contexte = useCallback((id: string, ong: Onglet | undefined) => {
    const params = new URLSearchParams({ canal: kind })
    if (id) params.set(cleId, id)
    if (ong) params.set('onglet', ong)
    return params
  }, [cleId, kind])

  useEffect(() => {
    if (!data) return
    const attendu = contexte(idCourant, onglet)
    const coherent =
      (searchParams.get('canal') || '').toUpperCase() === kind &&
      (searchParams.get(cleId) || '') === idCourant &&
      (searchParams.get('onglet') || '') === (onglet || '') &&
      !searchParams.has(kind === 'CAISSE' ? 'compte_bancaire_id' : 'caisse_id')
    if (!coherent) setSearchParams(attendu, { replace: true })
  }, [cleId, contexte, data, idCourant, kind, onglet, searchParams, setSearchParams])

  const pret = Boolean(data) && searchParams.get(cleId) === idCourant && idCourant !== ''
  const query = `?${contexte(idCourant, onglet).toString()}`

  const caisse = kind === 'CAISSE' ? caisses.find((c) => String(c.id) === idCourant) : undefined
  const compte = kind === 'BANQUE' ? comptes.find((c) => String(c.id) === idCourant) : undefined
  const deviseCompte = String(compte?.devise || 'USD').toUpperCase()
  const vide = data && ids.length === 0

  const choisir = (id: string) => setSearchParams(contexte(id, onglet))
  const changerOnglet = (ong: Onglet) => setSearchParams(contexte(idCourant, ong))

  return (
    <div className={styles.page}>
      <PageHeader
        title={kind === 'CAISSE' ? 'Espace Caisse' : 'Espace Banque'}
        subtitle={kind === 'CAISSE'
          ? 'Encaissements et sorties de la caisse, avec son ouverture et sa clôture'
          : 'Encaissements et sorties du compte bancaire'}
        actions={
          <div className={styles.headerActions}>
            {peutTransferer && (kind === 'CAISSE' || voitLaBanque) && (
              <button
                type="button"
                className={styles.secondaryBtn}
                onClick={() => setTransfert(idCourant ? { source: { type: kind, id: Number(idCourant) } } : {})}
              >
                <ArrowRightLeft size={15} /> Transfert
              </button>
            )}
            <div className={styles.switcher} aria-label="Espace de trésorerie">
              <Link className={kind === 'CAISSE' ? styles.switchActive : styles.switch} to="/tresorerie/caisse">
                <Wallet size={15} /> Caisse
              </Link>
              <Link className={kind === 'BANQUE' ? styles.switchActive : styles.switch} to="/tresorerie/banque">
                <Landmark size={15} /> Banque
              </Link>
            </div>
          </div>
        }
      />

      {error && <div className={styles.error}>{error}</div>}
      {loading && !data && <div className={styles.loading}>Chargement des soldes…</div>}
      {vide && (
        <div className={styles.empty}>
          <strong>{kind === 'CAISSE' ? 'Aucune caisse active' : 'Aucun compte bancaire actif'}</strong>
          <span>{kind === 'CAISSE' ? 'Ajoutez une caisse dans les paramètres.' : 'Ajoutez un compte dans les paramètres bancaires.'}</span>
          <Link to="/settings?tab=general&sub=banques" className={styles.primaryBtn}><Plus size={15} /> Paramétrer</Link>
        </div>
      )}

      {(caisse || compte) && (
        <section className={styles.contextBar} aria-label={kind === 'CAISSE' ? 'Caisse' : 'Compte bancaire'}>
          <div className={styles.identity}>
            <span className={styles.identityIcon}>{kind === 'CAISSE' ? <Wallet size={18} /> : <Landmark size={18} />}</span>
            {ids.length > 1 ? (
              <label className={styles.selectWrap}>
                <span>{kind === 'CAISSE' ? 'Caisse' : 'Compte'}</span>
                <select value={idCourant} onChange={(e) => choisir(e.target.value)}>
                  {kind === 'CAISSE'
                    ? caisses.map((c) => (
                      <option key={c.id} value={c.id}>{c.nom}{c.is_default ? ' (par défaut)' : ''}</option>
                    ))
                    : comptes.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.intitule} · {String(c.devise || 'USD').toUpperCase()}
                      </option>
                    ))}
                </select>
              </label>
            ) : (
              <div className={styles.identityText}>
                <strong>{caisse ? caisse.nom : compte?.intitule}</strong>
                <span>{caisse ? 'Caisse' : `${compte?.banque?.nom || 'Banque'} · ${deviseCompte}`}</span>
              </div>
            )}
          </div>

          <div className={styles.soldes}>
            {caisse ? (
              <>
                <div><span>Solde USD</span><strong>{money(caisse.solde_usd, 'USD')}</strong></div>
                <div><span>Solde CDF</span><strong>{money(caisse.solde_cdf, 'CDF')}</strong></div>
              </>
            ) : (
              <div><span>Solde {deviseCompte}</span><strong>{money(compte?.solde_actuel, deviseCompte)}</strong></div>
            )}
          </div>

          <div className={styles.liens}>
            <Link to={`/rapports/journal${query}`}>Journal</Link>
            {caisse && <Link to={`/cloture-caisse?caisse_id=${caisse.id}`}>Ouverture / clôture</Link>}
          </div>
        </section>
      )}

      {kind === 'CAISSE' && pret && <CaisseSessionBanner key={idCourant} caisseId={Number(idCourant)} onChanged={() => void charger()} />}

      {pret && onglets.length > 0 && (
        <>
          <nav className={styles.tabs} aria-label="Opérations">
            {onglets.includes('encaissements') && (
              <button
                type="button"
                className={onglet === 'encaissements' ? styles.tabActive : styles.tab}
                aria-current={onglet === 'encaissements' ? 'page' : undefined}
                onClick={() => changerOnglet('encaissements')}
              >
                <ArrowDownLeft size={15} /> Encaissements
              </button>
            )}
            {onglets.includes('sorties') && (
              <button
                type="button"
                className={onglet === 'sorties' ? styles.tabActive : styles.tab}
                aria-current={onglet === 'sorties' ? 'page' : undefined}
                onClick={() => changerOnglet('sorties')}
              >
                <ArrowUpRight size={15} /> Sorties
              </button>
            )}
          </nav>

          <Suspense fallback={<div className={styles.loading}>Chargement…</div>}>
            {/* La clé remonte la liste quand le contexte change : ses filtres
                partent de la caisse ou du compte choisi, pas du précédent. */}
            {onglet === 'encaissements' && <Encaissements key={`enc-${kind}-${idCourant}`} embedded />}
            {onglet === 'sorties' && <SortiesFonds key={`sor-${kind}-${idCourant}`} embedded />}
          </Suspense>
        </>
      )}

      {transfert && data && (
        <TransfertModal
          caisses={caisses}
          comptes={comptes}
          voitLaBanque={voitLaBanque}
          source={transfert.source}
          onClose={() => setTransfert(null)}
          onSuccess={(message) => {
            setTransfert(null)
            showSuccess('Transfert', message)
            window.dispatchEvent(new Event('cash-closure-updated'))
          }}
        />
      )}
    </div>
  )
}

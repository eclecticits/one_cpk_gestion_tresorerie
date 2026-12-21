import { Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Link, Navigate, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { ArrowDownLeft, ArrowRightLeft, ArrowUpRight, BookOpen, FileQuestion, HandCoins, Landmark, ListOrdered, LockKeyhole, Plus, Wallet } from 'lucide-react'
import { getTreasuryBalances } from '../api/treasury'
import { toNumber } from '../utils/amount'
import { lazyWithRetry } from '../utils/lazyWithRetry'
import type { TreasuryOverviewData } from '../types/treasury'
import type { JambeTransfert } from '../api/caisses'
import { usePermissions } from '../hooks/usePermissions'
import { CONTEXTE_TOUS } from '../hooks/useContexteTresorerie'
import { useNotification } from '../contexts/NotificationContext'
import PageHeader from '../components/PageHeader'
import CaisseSessionBanner from '../components/CaisseSessionBanner'
import { SEUIL_ALERTE_HEURES, useCaisseNonCloturee } from '../hooks/useCaisseNonCloturee'
import { ID_EMPLACEMENT_FILTRES_ONGLETS } from '../components/tresorerie/emplacementFiltres'
import { finNumeroCompte, libelleCompteBancaire } from '../utils/compteBancaire'
import TransfertModal from '../components/tresorerie/TransfertModal'
import styles from './TresorerieWorkspace.module.css'

// Les deux listes de l'espace sont les pages Encaissements et Sorties de fonds
// elles-mêmes, en mode intégré : mêmes filtres, mêmes actions, rien à recopier.
const Encaissements = lazyWithRetry(() => import('./Encaissements'))
const SortiesFonds = lazyWithRetry(() => import('./SortiesFonds'))
const MouvementsTresorerie = lazyWithRetry(() => import('../components/tresorerie/MouvementsTresorerie'))
// Fonds de tiers (les deux espaces) et recettes à identifier (la banque) : les
// pages des menus Encaissements, intégrées et filtrées sur la caisse ou le compte.
const FondsTiers = lazyWithRetry(() => import('./FondsTiers'))
const RecettesAIdentifier = lazyWithRetry(() => import('./RecettesAIdentifier'))
// Clôture de la caisse choisie, sans quitter l'espace.
const ClotureCaisse = lazyWithRetry(() => import('./ClotureCaisse'))

type WorkspaceKind = 'CAISSE' | 'BANQUE'
// « Mouvements » est la page d'arrivée (entrées et sorties ensemble) ; on entre
// dans les listes Encaissements ou Sorties en cliquant sur leur onglet.
type Onglet = 'mouvements' | 'encaissements' | 'sorties' | 'fonds-tiers' | 'recettes-a-identifier' | 'cloture'
const ONGLETS: Onglet[] = ['mouvements', 'encaissements', 'sorties', 'fonds-tiers', 'recettes-a-identifier', 'cloture']

const money = (value: unknown, devise: string) =>
  new Intl.NumberFormat('fr-FR', { style: 'currency', currency: devise }).format(toNumber(value as any))

export default function TresorerieWorkspace() {
  const { espace, contexteId, onglet: ongletChemin } = useParams<{ espace: string; contexteId?: string; onglet?: string }>()
  const kind: WorkspaceKind = espace === 'banque' ? 'BANQUE' : 'CAISSE'
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const location = useLocation()
  const { hasPermission } = usePermissions()
  const { showSuccess } = useNotification()
  const voitLaBanque = hasPermission('sorties_fonds_banque')
  // Chaque espace a sa permission ; un transfert relève de l'espace d'où part l'argent.
  const accesCaisse = hasPermission('espace_caisse')
  const accesBanque = hasPermission('espace_banque')
  const accesEspace = kind === 'CAISSE' ? accesCaisse : accesBanque
  const peutTransferer = hasPermission(kind === 'CAISSE' ? 'treso.espace_caisse.transfert' : 'treso.espace_banque.transfert')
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
  const ongletsPermis = useMemo(() => {
    const liste: Onglet[] = []
    // Les mouvements montrent les sorties : la banque seulement à qui voit ses sorties.
    if (hasPermission('encaissements') && hasPermission('sorties_fonds') && (kind === 'CAISSE' || voitLaBanque)) {
      liste.push('mouvements')
    }
    if (hasPermission('encaissements')) liste.push('encaissements')
    if (hasPermission('sorties_fonds') && (kind === 'CAISSE' || voitLaBanque)) liste.push('sorties')
    if (hasPermission('encaissements') || hasPermission('sorties_fonds')) liste.push('fonds-tiers')
    // Une recette à identifier est un versement reçu sur un compte : banque seulement.
    if (kind === 'BANQUE' && hasPermission('encaissements')) liste.push('recettes-a-identifier')
    // Une banque ne se clôture pas : la clôture est celle d'une caisse.
    if (kind === 'CAISSE' && hasPermission('cloture_caisse')) liste.push('cloture')
    return liste
  }, [hasPermission, kind, voitLaBanque])

  // Le contexte vit dans le chemin : /tresorerie/caisse/1/encaissements,
  // /tresorerie/banque/3/sorties. Les listes intégrées le lisent
  // (useContexteTresorerie), et un lien ou un rechargement le retrouve.
  // Une adresse incomplète ou de l'ancienne forme (?canal=…&caisse_id=…&onglet=…)
  // est réécrite vers celle-ci.
  const espaceChemin = kind === 'CAISSE' ? 'caisse' : 'banque'
  const cleAncienne = kind === 'CAISSE' ? 'caisse_id' : 'compte_bancaire_id'
  // « /tresorerie/caisse/sorties » : l'onglet à la place de l'id.
  const idEstOnglet = ONGLETS.includes(contexteId as Onglet)
  const idDemande = (idEstOnglet ? '' : contexteId) || searchParams.get(cleAncienne) || ''
  const ids = kind === 'CAISSE' ? caisses.map((c) => String(c.id)) : comptes.map((c) => String(c.id))
  const idParDefaut = kind === 'CAISSE'
    ? String(caisses.find((c) => c.is_default)?.id ?? caisses[0]?.id ?? '')
    : String(comptes[0]?.id ?? '')
  // Plusieurs caisses (ou comptes) : une vue d'ensemble « tous » s'y ajoute.
  const idsValides = ids.length > 1 ? [...ids, CONTEXTE_TOUS] : ids
  const idCourant = idsValides.includes(idDemande) ? idDemande : idParDefaut
  const tous = idCourant === CONTEXTE_TOUS
  // Vue d'ensemble : la clôture est celle d'une caisse précise, et le journal
  // bancaire celui d'un compte (le journal de caisse, lui, cumule les caisses).
  const onglets = tous
    ? ongletsPermis.filter((o) => o !== 'cloture' && !(o === 'mouvements' && kind === 'BANQUE'))
    : ongletsPermis
  const ongletDemande = (idEstOnglet ? contexteId : ongletChemin || searchParams.get('onglet')) as Onglet | null
  const onglet: Onglet | undefined = ongletDemande && onglets.includes(ongletDemande) ? ongletDemande : onglets[0]

  const chemin = useCallback((id: string, ong: Onglet | undefined) => {
    // Les mouvements sont la page de la caisse elle-même : /tresorerie/caisse/1.
    return ['/tresorerie', espaceChemin, id, id && ong !== 'mouvements' ? ong : undefined].filter(Boolean).join('/')
  }, [espaceChemin])

  useEffect(() => {
    // Sans accès à cet espace, la page redirige vers l'autre : rien à réécrire ici.
    if (!data || !accesEspace) return
    const attendu = chemin(idCourant, onglet)
    const restants = new URLSearchParams(searchParams)
    let ancienneForme = false
    for (const cle of ['canal', 'caisse_id', 'compte_bancaire_id', 'onglet']) {
      if (restants.has(cle)) {
        restants.delete(cle)
        ancienneForme = true
      }
    }
    if (location.pathname !== attendu || ancienneForme) {
      const reste = restants.toString()
      navigate(`${attendu}${reste ? `?${reste}` : ''}`, { replace: true })
    }
  }, [accesEspace, chemin, data, idCourant, location.pathname, navigate, onglet, searchParams])

  const pret = Boolean(data) && idCourant !== '' && location.pathname === chemin(idCourant, onglet)
  // Le journal (page Rapports) lit encore le contexte dans ses paramètres.
  const query = `?${new URLSearchParams({ canal: kind, ...(idCourant && !tous ? { [cleAncienne]: idCourant } : {}) }).toString()}`

  const caisse = kind === 'CAISSE' ? caisses.find((c) => String(c.id) === idCourant) : undefined
  // Caisse ouverte depuis plus de 72 h sans clôture : l'onglet Clôture clignote en rouge.
  const clotureEnRetard = useCaisseNonCloturee(caisse ? caisse.id : null)
  const compte = kind === 'BANQUE' ? comptes.find((c) => String(c.id) === idCourant) : undefined
  const deviseCompte = String(compte?.devise || 'USD').toUpperCase()
  const vide = data && ids.length === 0
  // Vue d'ensemble : la somme des caisses (les deux devises), ou des comptes par devise.
  const soldesComptes = comptes.reduce<Record<string, number>>((acc, c) => {
    const devise = String(c.devise || 'USD').toUpperCase()
    acc[devise] = (acc[devise] || 0) + toNumber(c.solde_actuel as any)
    return acc
  }, {})

  const choisir = (id: string) => navigate(chemin(id, onglet))
  const changerOnglet = (ong: Onglet) => navigate(chemin(idCourant, ong))

  // Filtres de l'onglet sur la ligne des onglets quand ils y tiennent, dessous
  // sinon. La largeur dépend du contenu (onglets permis, filtres de l'onglet),
  // pas seulement de l'écran : on constate le retour à la ligne et on le
  // signale à la feuille de style (data-empile), qui range alors les filtres
  // pleine largeur sous le filet des onglets. Affichage seulement.
  const navOngletsRef = useRef<HTMLElement>(null)
  useLayoutEffect(() => {
    const nav = navOngletsRef.current
    const liste = nav?.firstElementChild as HTMLElement | null | undefined
    const outils = nav?.querySelector<HTMLElement>(`#${ID_EMPLACEMENT_FILTRES_ONGLETS}`)
    if (!nav || !liste || !outils) return
    const mesurer = () => {
      // Mesure sans l'état empilé, puis le repose si les filtres passent dessous.
      delete nav.dataset.empile
      if (outils.childElementCount > 0 && outils.offsetTop > liste.offsetTop + 1) nav.dataset.empile = ''
    }
    mesurer()
    const taille = new ResizeObserver(mesurer)
    taille.observe(nav)
    taille.observe(outils)
    // Les filtres arrivent par portail, après ce premier passage.
    const contenu = new MutationObserver(mesurer)
    contenu.observe(outils, { childList: true, subtree: true })
    return () => {
      taille.disconnect()
      contenu.disconnect()
      delete nav.dataset.empile
    }
  }, [onglet, pret, onglets.length])

  // L'espace demandé n'est pas ouvert à ce rôle : l'autre, s'il l'est (la route
  // n'admet que les rôles qui ont l'un des deux).
  if (!accesEspace) {
    return <Navigate to={kind === 'CAISSE' ? '/tresorerie/banque' : '/tresorerie/caisse'} replace />
  }

  return (
    <div className={styles.page}>
      <PageHeader
        title={kind === 'CAISSE' ? 'Espace Caisse' : 'Espace Banque'}
        subtitle={kind === 'CAISSE'
          ? 'Encaissements et sorties de la caisse, avec son ouverture et sa clôture'
          : 'Encaissements et sorties du compte bancaire'}
        // La bascule Caisse / Banque qui suivait ce bouton doublait les entrées
        // « Caisse » et « Banque » de la barre latérale (et de la barre mobile),
        // sous les mêmes permissions : elle est retirée, elles restent.
        actions={peutTransferer && (kind === 'CAISSE' || voitLaBanque) ? (
          <div className={styles.headerActions}>
            <button
              type="button"
              className={styles.secondaryBtn}
              onClick={() => setTransfert(idCourant && !tous ? { source: { type: kind, id: Number(idCourant) } } : {})}
            >
              <ArrowRightLeft size={16} aria-hidden="true" /> Transfert
            </button>
          </div>
        ) : undefined}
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

      {(caisse || compte || tous) && (
        <section className={styles.contextBar} aria-label={kind === 'CAISSE' ? 'Caisse' : 'Compte bancaire'}>
          <div className={styles.identity}>
            <span className={styles.identityIcon} aria-hidden="true">{kind === 'CAISSE' ? <Wallet size={18} /> : <Landmark size={18} />}</span>
            {ids.length > 1 ? (
              <label className={styles.selectWrap}>
                <span>{kind === 'CAISSE' ? 'Caisse' : 'Compte'}</span>
                <select value={idCourant} onChange={(e) => choisir(e.target.value)}>
                  <option value={CONTEXTE_TOUS}>{kind === 'CAISSE' ? 'Toutes les caisses' : 'Tous les comptes'}</option>
                  {kind === 'CAISSE'
                    ? caisses.map((c) => (
                      <option key={c.id} value={c.id}>{c.nom}{c.is_default ? ' (par défaut)' : ''}</option>
                    ))
                    : comptes.map((c) => (
                      <option key={c.id} value={c.id}>
                        {libelleCompteBancaire(c)}
                      </option>
                    ))}
                </select>
              </label>
            ) : (
              <div className={styles.identityText}>
                <strong>{caisse ? caisse.nom : compte?.banque?.nom || 'Banque'}</strong>
                <span>
                  {caisse
                    ? 'Caisse'
                    : [compte?.intitule, deviseCompte, finNumeroCompte(compte?.numero_compte)].filter(Boolean).join(' · ')}
                </span>
              </div>
            )}
          </div>

          <div className={styles.soldes}>
            {tous && kind === 'CAISSE' ? (
              <>
                <div><span>Total USD</span><strong>{money(data?.caisse?.solde_usd, 'USD')}</strong></div>
                <div><span>Total CDF</span><strong>{money(data?.caisse?.solde_cdf, 'CDF')}</strong></div>
              </>
            ) : tous ? (
              Object.entries(soldesComptes).map(([devise, total]) => (
                <div key={devise}><span>Total {devise}</span><strong>{money(total, devise)}</strong></div>
              ))
            ) : caisse ? (
              <>
                <div><span>Solde USD</span><strong>{money(caisse.solde_usd, 'USD')}</strong></div>
                <div><span>Solde CDF</span><strong>{money(caisse.solde_cdf, 'CDF')}</strong></div>
              </>
            ) : (
              <div><span>Solde {deviseCompte}</span><strong>{money(compte?.solde_actuel, deviseCompte)}</strong></div>
            )}
          </div>

          {/* L'état de la caisse vit dans sa carte : une bande de moins au-dessus des onglets. */}
          {kind === 'CAISSE' && pret && !tous && (
            <div className={styles.session}>
              <CaisseSessionBanner key={idCourant} variante="compact" caisseId={Number(idCourant)} onChanged={() => void charger()} />
            </div>
          )}

          <div className={styles.liens}>
            {/* Le lien « Ouverture / clôture » qui suivait ne s'affichait que sans
                onglet Clôture, or une caisse précise avec la permission a toujours
                cet onglet : l'onglet est l'unique accès à la clôture. */}
            <Link to={`/rapports/journal${query}`}><BookOpen size={16} aria-hidden="true" /> Journal</Link>
          </div>
        </section>
      )}

      {pret && onglets.length > 0 && (
        <>
          <nav ref={navOngletsRef} className={styles.tabs} aria-label="Opérations">
            <div className={styles.tabList}>
              {onglets.includes('mouvements') && (
                <button
                  type="button"
                  className={onglet === 'mouvements' ? styles.tabActive : styles.tab}
                  aria-current={onglet === 'mouvements' ? 'page' : undefined}
                  onClick={() => changerOnglet('mouvements')}
                >
                  <ListOrdered size={16} aria-hidden="true" /> Mouvements
                </button>
              )}
              {onglets.includes('encaissements') && (
                <button
                  type="button"
                  className={onglet === 'encaissements' ? styles.tabActive : styles.tab}
                  data-ton="entree"
                  aria-current={onglet === 'encaissements' ? 'page' : undefined}
                  onClick={() => changerOnglet('encaissements')}
                >
                  <span className={styles.tabPastille} aria-hidden="true"><ArrowDownLeft size={14} strokeWidth={2.4} /></span> Encaissements
                </button>
              )}
              {onglets.includes('sorties') && (
                <button
                  type="button"
                  className={onglet === 'sorties' ? styles.tabActive : styles.tab}
                  data-ton="sortie"
                  aria-current={onglet === 'sorties' ? 'page' : undefined}
                  onClick={() => changerOnglet('sorties')}
                >
                  <span className={styles.tabPastille} aria-hidden="true"><ArrowUpRight size={14} strokeWidth={2.4} /></span> Sorties
                </button>
              )}
              {onglets.includes('fonds-tiers') && (
                <button
                  type="button"
                  className={onglet === 'fonds-tiers' ? styles.tabActive : styles.tab}
                  aria-current={onglet === 'fonds-tiers' ? 'page' : undefined}
                  onClick={() => changerOnglet('fonds-tiers')}
                >
                  <HandCoins size={16} aria-hidden="true" /> Fonds de tiers
                </button>
              )}
              {onglets.includes('recettes-a-identifier') && (
                <button
                  type="button"
                  className={onglet === 'recettes-a-identifier' ? styles.tabActive : styles.tab}
                  aria-current={onglet === 'recettes-a-identifier' ? 'page' : undefined}
                  onClick={() => changerOnglet('recettes-a-identifier')}
                >
                  <FileQuestion size={16} aria-hidden="true" /> Recettes à identifier
                </button>
              )}
              {onglets.includes('cloture') && (
                <button
                  type="button"
                  className={`${onglet === 'cloture' ? styles.tabActive : styles.tab}${clotureEnRetard ? ` ${styles.tabAlerte}` : ''}`}
                  aria-current={onglet === 'cloture' ? 'page' : undefined}
                  title={clotureEnRetard ? `Caisse non clôturée depuis plus de ${SEUIL_ALERTE_HEURES} heures` : undefined}
                  onClick={() => changerOnglet('cloture')}
                >
                  <LockKeyhole size={16} aria-hidden="true" /> Clôture
                </button>
              )}
            </div>
            {/* Les filtres de l'onglet Mouvements montent ici, sur la ligne des onglets. */}
            {onglet === 'mouvements' && <div id={ID_EMPLACEMENT_FILTRES_ONGLETS} className={styles.tabsOutils} />}
          </nav>

          <Suspense fallback={<div className={styles.loading}>Chargement…</div>}>
            {/* La clé remonte la liste quand le contexte change : ses filtres
                partent de la caisse ou du compte choisi, pas du précédent. */}
            {onglet === 'mouvements' && (caisse || compte || tous) && (
              <MouvementsTresorerie
                key={`mvt-${kind}-${idCourant}`}
                canal={kind}
                caisseId={caisse ? caisse.id : undefined}
                compteId={compte ? compte.id : undefined}
                deviseCompte={compte ? deviseCompte : undefined}
                nomCompte={tous ? (kind === 'CAISSE' ? 'Toutes les caisses' : 'Tous les comptes') : caisse ? caisse.nom : libelleCompteBancaire(compte, { numero: false })}
              />
            )}
            {onglet === 'encaissements' && <Encaissements key={`enc-${kind}-${idCourant}`} embedded />}
            {onglet === 'sorties' && <SortiesFonds key={`sor-${kind}-${idCourant}`} embedded />}
            {onglet === 'fonds-tiers' && <FondsTiers key={`ft-${kind}-${idCourant}`} embedded />}
            {onglet === 'recettes-a-identifier' && <RecettesAIdentifier key={`rai-${kind}-${idCourant}`} embedded />}
            {onglet === 'cloture' && <ClotureCaisse key={`clo-${idCourant}`} embedded />}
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

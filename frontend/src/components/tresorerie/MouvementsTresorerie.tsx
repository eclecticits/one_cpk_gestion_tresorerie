import { useCallback, useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { ArrowDownLeft, ArrowUpRight, FileDown, FileSpreadsheet, Search, X } from 'lucide-react'
import { ID_EMPLACEMENT_FILTRES_ONGLETS } from './emplacementFiltres'
import { format } from 'date-fns'
import { apiRequest } from '../../lib/apiClient'
import { useAuth } from '../../contexts/AuthContext'
import { toNumber } from '../../utils/amount'
import { libelleJournalComplet } from '../../utils/journalLibelle'
import { alerteAValoir, bilanAValoir, libelleAvecAValoir, tonAValoir, tonAlerteAValoir } from '../../utils/journalAValoir'
import type { ReportJournalLine, ReportJournalResponse } from '../../types/reports'
import styles from './MouvementsTresorerie.module.css'

/**
 * Page d'arrivée de l'espace Caisse ou Banque : toutes les entrées et sorties
 * de la caisse ou du compte, avec le solde progressif. C'est le journal de
 * trésorerie (`/reports/journal-tresorerie`), filtré et exporté sur place.
 */

type Periode = 'jour' | 'semaine' | 'mois' | 'mois_precedent' | 'annee'
type Sens = 'tous' | 'entrees' | 'sorties'
type Pointage = 'tous' | 'pointes' | 'non_pointes'

const PERIODES: { valeur: Periode; libelle: string }[] = [
  { valeur: 'jour', libelle: "Aujourd'hui" },
  { valeur: 'semaine', libelle: 'Cette semaine' },
  { valeur: 'mois', libelle: 'Ce mois' },
  { valeur: 'mois_precedent', libelle: 'Mois précédent' },
  { valeur: 'annee', libelle: 'Cette année' },
]

const TAILLE_PAGE = 50

const iso = (d: Date) => format(d, 'yyyy-MM-dd')

function bornes(periode: Periode): [string, string] {
  const auj = new Date()
  switch (periode) {
    case 'jour':
      return [iso(auj), iso(auj)]
    case 'semaine': {
      const lundi = new Date(auj)
      lundi.setDate(auj.getDate() - ((auj.getDay() + 6) % 7))
      return [iso(lundi), iso(auj)]
    }
    case 'mois_precedent': {
      const debut = new Date(auj.getFullYear(), auj.getMonth() - 1, 1)
      const fin = new Date(auj.getFullYear(), auj.getMonth(), 0)
      return [iso(debut), iso(fin)]
    }
    case 'annee':
      return [iso(new Date(auj.getFullYear(), 0, 1)), iso(auj)]
    default:
      return [iso(new Date(auj.getFullYear(), auj.getMonth(), 1)), iso(auj)]
  }
}

/** Recherche comme à l'encaissement : mots dans n'importe quel ordre, sans accents. */
const sansAccents = (texte: string) =>
  texte.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()

const jourFr = (valeur: string) => {
  const d = new Date(valeur.length <= 10 ? `${valeur}T00:00:00` : valeur)
  return Number.isNaN(d.getTime()) ? valeur : d.toLocaleDateString('fr-FR')
}

type Props = {
  canal: 'CAISSE' | 'BANQUE'
  caisseId?: number
  compteId?: number
  /** Devise imposée (compte bancaire) ; une caisse tient USD et CDF. */
  deviseCompte?: string
  nomCompte: string
  /** Listes des encaissements et des sorties de l'espace : on y crée aussi. */
}

export default function MouvementsTresorerie({
  canal, caisseId, compteId, deviseCompte, nomCompte,
}: Props) {
  const { user } = useAuth()
  // Les dates sont toujours modifiables ; un raccourci de période les remplit.
  const [dateDebut, setDateDebut] = useState(() => bornes('mois')[0])
  const [dateFin, setDateFin] = useState(() => bornes('mois')[1])
  const [deviseCaisse, setDeviseCaisse] = useState<'USD' | 'CDF'>('USD')
  const [sens, setSens] = useState<Sens>('tous')
  const [pointage, setPointage] = useState<Pointage>('tous')
  const [aValoirSeul, setAValoirSeul] = useState(false)
  const [recherche, setRecherche] = useState('')
  const [page, setPage] = useState(1)
  const [donnees, setDonnees] = useState<ReportJournalResponse | null>(null)
  const [chargement, setChargement] = useState(false)
  const [erreur, setErreur] = useState<string | null>(null)
  const [export_, setExport] = useState<'' | 'pdf' | 'xlsx'>('')

  const devise = (deviseCompte || deviseCaisse).toUpperCase()
  const periodeCourante = PERIODES.find((p) => {
    const [debut, fin] = bornes(p.valeur)
    return debut === dateDebut && fin === dateFin
  })?.valeur
  const choisirPeriode = (p: Periode) => {
    const [debut, fin] = bornes(p)
    setDateDebut(debut)
    setDateFin(fin)
  }
  const periodeValide = Boolean(dateDebut && dateFin && dateDebut <= dateFin)

  const charger = useCallback(async () => {
    if (!periodeValide) return
    setChargement(true)
    setErreur(null)
    try {
      const params: Record<string, string | number> = { canal, devise, date_debut: dateDebut, date_fin: dateFin }
      if (canal === 'CAISSE' && caisseId) params.caisse_id = caisseId
      if (canal === 'BANQUE' && compteId) params.compte_bancaire_id = compteId
      setDonnees(await apiRequest<ReportJournalResponse>('GET', '/reports/journal-tresorerie', { params }))
    } catch (raison: any) {
      setDonnees(null)
      setErreur(raison?.payload?.detail || raison?.message || 'Impossible de charger les mouvements.')
    } finally {
      setChargement(false)
    }
  }, [caisseId, canal, compteId, dateDebut, dateFin, devise, periodeValide])

  useEffect(() => { void charger() }, [charger])
  useEffect(() => {
    // Une opération enregistrée ailleurs dans l'espace change le journal.
    const rafraichir = () => void charger()
    window.addEventListener('cash-closure-updated', rafraichir)
    return () => window.removeEventListener('cash-closure-updated', rafraichir)
  }, [charger])
  useEffect(() => { setPage(1) }, [sens, pointage, aValoirSeul, recherche, dateDebut, dateFin, devise])

  // Tous les filtres sauf le sens : les cartes Entrées et Sorties, qui portent ce
  // filtre, gardent ainsi leurs deux totaux quand l'une des deux est choisie.
  const lignesHorsSens = useMemo(() => {
    const mots = sansAccents(recherche).split(/\s+/).filter(Boolean)
    return (donnees?.lignes || []).filter((ligne) => {
      if (pointage === 'pointes' && !ligne.is_reconciled) return false
      if (pointage === 'non_pointes' && ligne.is_reconciled) return false
      if (aValoirSeul && !ligne.a_valoir && !ligne.retour_a_valoir) return false
      if (mots.length) {
        const texte = sansAccents([
          ligne.libelle, ligne.libelle_base, ligne.precision, ligne.tiers, ligne.reference, ligne.type_operation,
        ].filter(Boolean).join(' '))
        if (!mots.every((mot) => texte.includes(mot))) return false
      }
      return true
    })
  }, [aValoirSeul, donnees, pointage, recherche])

  const lignes = useMemo(() => lignesHorsSens.filter((ligne) => {
    if (sens === 'entrees') return toNumber(ligne.entree) > 0
    if (sens === 'sorties') return toNumber(ligne.sortie) > 0
    return true
  }), [lignesHorsSens, sens])

  const filtreHorsSens = pointage !== 'tous' || aValoirSeul || recherche.trim() !== ''
  const filtre = sens !== 'tous' || filtreHorsSens
  const carteEntrees = lignesHorsSens.reduce((t, l) => t + toNumber(l.entree), 0)
  const carteSorties = lignesHorsSens.reduce((t, l) => t + toNumber(l.sortie), 0)
  // Les exports, eux, suivent tous les filtres, sens compris (inchangé).
  const totalEntrees = lignes.reduce((t, l) => t + toNumber(l.entree), 0)
  const totalSorties = lignes.reduce((t, l) => t + toNumber(l.sortie), 0)
  const nbPages = Math.max(1, Math.ceil(lignes.length / TAILLE_PAGE))
  const lignesPage = lignes.slice((page - 1) * TAILLE_PAGE, page * TAILLE_PAGE)
  const montant = (v: unknown) =>
    new Intl.NumberFormat('fr-FR', { style: 'currency', currency: devise }).format(toNumber(v as any))

  const libellePeriode = `du ${jourFr(dateDebut)} au ${jourFr(dateFin)}`
  const libelleFiltres = [
    sens === 'entrees' ? 'entrées seulement' : sens === 'sorties' ? 'sorties seulement' : '',
    pointage === 'pointes' ? 'pointées' : pointage === 'non_pointes' ? 'non pointées' : '',
    aValoirSeul ? 'à valoir' : '',
    recherche.trim() ? `« ${recherche.trim()} »` : '',
  ].filter(Boolean).join(', ')
  const nomFichier = `Mouvements_${nomCompte}_${devise}_${dateDebut}_${dateFin}`.replace(/[\\/:*?"<>|\s]+/g, '_')

  const exporterExcel = async () => {
    if (!donnees) return
    setExport('xlsx')
    try {
      const mod = await import('xlsx')
      const XLSX = ((mod as any).utils ? mod : (mod as any).default) as typeof import('xlsx')
      const { createReportListSheet, jourExcel, telechargerClasseur } = await import('../../utils/reportExcelStyles')
      const bilan = bilanAValoir(lignes)
      const colonnes = canal === 'BANQUE'
        ? ['Date', 'Libellé', 'Entrée', 'Sortie', 'Solde', 'Pointé']
        : ['Date', 'Libellé', 'Entrée', 'Sortie', 'Solde']
      const rows = lignes.map((l) => {
        const base: (string | number)[] = [
          jourExcel(l.date), libelleAvecAValoir(l, libelleJournalComplet(l)),
          toNumber(l.entree), toNumber(l.sortie), toNumber(l.solde),
        ]
        return canal === 'BANQUE' ? [...base, l.is_reconciled ? 'Oui' : 'Non'] : base
      })
      const sheet = createReportListSheet(XLSX, {
        title: `MOUVEMENTS — ${nomCompte}`,
        organisation: user?.organisation_name || 'ONEC',
        subtitle: `Période ${libellePeriode} | Devise : ${devise}${libelleFiltres ? ` | Filtre : ${libelleFiltres}` : ''} | Généré le ${format(new Date(), "dd/MM/yyyy 'à' HH:mm")}`,
        headers: colonnes,
        rows,
        widths: canal === 'BANQUE' ? [16, 58, 18, 18, 18, 10] : [16, 58, 18, 18, 18],
        moneyColumns: [2, 3, 4],
        summaryCards: [
          { label: 'Solde initial', value: toNumber(donnees.solde_initial), format: 'money' },
          { label: 'Total entrées', value: totalEntrees, tone: 'positive', format: 'money' },
          { label: 'Total sorties', value: totalSorties, tone: 'warning', format: 'money' },
          {
            label: 'Solde final', value: toNumber(donnees.solde_final),
            tone: toNumber(donnees.solde_final) < 0 ? 'negative' : 'positive', format: 'money',
          },
          bilan.nombre
            ? { label: `À valoir (${bilan.nombre})`, value: bilan.reste, tone: 'bordeaux', format: 'money' }
            : { label: 'Mouvements', value: rows.length, format: 'integer' },
        ],
        notice: { text: alerteAValoir(bilan, devise), tone: tonAlerteAValoir(bilan) },
        rowTone: (_row: unknown, index: number) => tonAValoir(lignes[index]),
        cellComment: (index: number, colonne: number) => (colonne === 1 ? lignes[index]?.a_valoir_alerte : undefined),
        footerRow: canal === 'BANQUE'
          ? ['TOTAL', '', totalEntrees, totalSorties, toNumber(donnees.solde_final), '']
          : ['TOTAL', '', totalEntrees, totalSorties, toNumber(donnees.solde_final)],
        wrapColumns: [1],
        dateColumns: [0],
      } as any)
      const wb = XLSX.utils.book_new()
      wb.Props = { Title: `Mouvements — ${nomCompte}`, Subject: libellePeriode, Company: user?.organisation_name || 'ONEC' }
      XLSX.utils.book_append_sheet(wb, sheet, 'Mouvements')
      telechargerClasseur(XLSX, wb, `${nomFichier}.xlsx`)
    } finally {
      setExport('')
    }
  }

  const exporterPdf = async () => {
    if (!donnees) return
    setExport('pdf')
    try {
      const { generateJournalPDF } = await import('../../utils/pdfJournalGenerator')
      await generateJournalPDF(lignes, {
        nom_compte: `${nomCompte} (${devise})${libelleFiltres ? ` — ${libelleFiltres}` : ''}`,
        date_debut: dateDebut,
        date_fin: dateFin,
        devise,
        solde_initial: donnees.solde_initial,
        total_entrees: totalEntrees,
        total_sorties: totalSorties,
        solde_final: donnees.solde_final,
        user_name: user ? `${user.prenom || ''} ${user.nom || ''}`.trim() : '',
      })
    } finally {
      setExport('')
    }
  }

  const effacer = () => {
    setSens('tous')
    setPointage('tous')
    setAValoirSeul(false)
    setRecherche('')
  }

  // L'espace de trésorerie réserve une place à droite de ses onglets ; ailleurs, les
  // filtres restent dans le panneau.
  const [emplacementFiltres, setEmplacementFiltres] = useState<HTMLElement | null>(null)
  useEffect(() => {
    setEmplacementFiltres(document.getElementById(ID_EMPLACEMENT_FILTRES_ONGLETS))
  }, [])
  const boutonEffacer = filtre ? (
    <button type="button" className={styles.effacer} onClick={effacer}><X size={13} aria-hidden="true" /> Effacer les filtres</button>
  ) : null
  const placerFiltres = (contenu: JSX.Element) =>
    emplacementFiltres ? createPortal(contenu, emplacementFiltres) : <div className={styles.barre}>{contenu}</div>

  const ligneTon = (l: ReportJournalLine) =>
    l.a_valoir ? styles.ligneAValoir : l.retour_a_valoir ? styles.ligneRetour : undefined

  return (
    <section className={styles.panneau} aria-label="Mouvements">
      {/* Étage 1 — à gauche la période (dates et raccourcis), à droite les exports. */}
      <div className={styles.barre}>
        <div className={styles.gauche}>
          <div className={styles.dates}>
            <label>Du <input type="date" value={dateDebut} max={dateFin || undefined} onChange={(e) => setDateDebut(e.target.value)} /></label>
            <label>au <input type="date" value={dateFin} min={dateDebut || undefined} onChange={(e) => setDateFin(e.target.value)} /></label>
          </div>
          <div className={styles.periodes} role="group" aria-label="Période">
            {PERIODES.map((p) => (
              <button
                key={p.valeur}
                type="button"
                className={periodeCourante === p.valeur ? styles.puceActive : styles.puce}
                aria-pressed={periodeCourante === p.valeur}
                onClick={() => choisirPeriode(p.valeur)}
              >
                {p.libelle}
              </button>
            ))}
          </div>
        </div>
        {/* Les exports suivent la période et les filtres. Les listes Encaissements et
            Sorties s'ouvrent par leurs onglets, juste au-dessus : pas de doublon ici. */}
        <div className={styles.droite}>
          {/* Sans synthèse à afficher, « Effacer » se replie ici. */}
          {emplacementFiltres && !donnees && boutonEffacer}
          <button type="button" className={styles.boutonSecondaire} onClick={() => void exporterExcel()} disabled={!donnees || export_ !== ''}>
            <FileSpreadsheet size={14} /> {export_ === 'xlsx' ? 'Export…' : 'Excel'}
          </button>
          <button type="button" className={styles.boutonSecondaire} onClick={() => void exporterPdf()} disabled={!donnees || export_ !== ''}>
            <FileDown size={14} /> {export_ === 'pdf' ? 'Export…' : 'PDF'}
          </button>
        </div>
      </div>

      {/* Étage 2 — les filtres. Dans l'espace de trésorerie, ils montent sur la ligne
          des onglets, à droite de « Mouvements » (emplacement prévu par l'espace).
          Le sens (entrées / sorties) n'y figure plus : il se choisit sur les cartes
          de synthèse, plus bas, pour ne pas répéter les mêmes mots trois fois. */}
      {placerFiltres(
        <div className={emplacementFiltres ? styles.filtresOnglets : styles.gauche}>
          {!deviseCompte && (
            <div className={styles.segment} role="group" aria-label="Devise">
              {(['USD', 'CDF'] as const).map((d) => (
                <button
                  key={d}
                  type="button"
                  className={deviseCaisse === d ? styles.segmentActif : styles.segmentBouton}
                  aria-pressed={deviseCaisse === d}
                  onClick={() => setDeviseCaisse(d)}
                >
                  {d}
                </button>
              ))}
            </div>
          )}
          {canal === 'BANQUE' && (
            <select className={styles.select} value={pointage} onChange={(e) => setPointage(e.target.value as Pointage)} aria-label="Pointage">
              <option value="tous">Pointées ou non</option>
              <option value="pointes">Pointées</option>
              <option value="non_pointes">Non pointées</option>
            </select>
          )}
          {/* Bouton à bascule, à la hauteur des segments voisins (et non une case brute). */}
          <button
            type="button"
            className={aValoirSeul ? styles.basculeActive : styles.bascule}
            aria-pressed={aValoirSeul}
            onClick={() => setAValoirSeul((v) => !v)}
          >
            À valoir
          </button>
          <div className={styles.recherche}>
            <Search size={15} aria-hidden="true" className={styles.rechercheIcone} />
            <input
              type="search"
              value={recherche}
              onChange={(e) => setRecherche(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Escape') setRecherche('') }}
              placeholder="Libellé, tiers, référence…"
              aria-label="Rechercher un mouvement"
            />
            {recherche && (
              <button type="button" className={styles.rechercheVider} onClick={() => setRecherche('')} aria-label="Vider la recherche" title="Vider la recherche">
                <X size={14} />
              </button>
            )}
          </div>
          {!emplacementFiltres && boutonEffacer}
        </div>,
      )}

      {!periodeValide && <div className={styles.erreur}>La date de début doit précéder la date de fin.</div>}
      {erreur && <div className={styles.erreur}>{erreur}</div>}

      {donnees && (
        <div className={styles.cartes}>
          <div className={styles.carte}><span>Solde au {jourFr(dateDebut)}</span><strong>{montant(donnees.solde_initial)}</strong></div>
          {/* Ces deux cartes portent le filtre de sens : un clic n'affiche que leurs
              mouvements, un second clic les remet tous. Leurs montants ignorent le
              sens choisi, pour que l'autre carte ne tombe pas à zéro. */}
          <button
            type="button"
            className={`${styles.carte} ${styles.carteFiltre} ${styles.carteEntree} ${sens === 'entrees' ? styles.carteChoisie : ''}`}
            onClick={() => setSens(sens === 'entrees' ? 'tous' : 'entrees')}
            aria-pressed={sens === 'entrees'}
            title={sens === 'entrees' ? 'Afficher tous les mouvements' : 'Afficher les entrées seulement'}
          >
            <span><ArrowDownLeft size={13} aria-hidden="true" /> Entrées{filtreHorsSens ? ' (sélection)' : ''}</span>
            <strong>{montant(carteEntrees)}</strong>
            {sens === 'entrees' && <X size={14} aria-hidden="true" className={styles.carteRetirer} />}
          </button>
          <button
            type="button"
            className={`${styles.carte} ${styles.carteFiltre} ${styles.carteSortie} ${sens === 'sorties' ? styles.carteChoisie : ''}`}
            onClick={() => setSens(sens === 'sorties' ? 'tous' : 'sorties')}
            aria-pressed={sens === 'sorties'}
            title={sens === 'sorties' ? 'Afficher tous les mouvements' : 'Afficher les sorties seulement'}
          >
            <span><ArrowUpRight size={13} aria-hidden="true" /> Sorties{filtreHorsSens ? ' (sélection)' : ''}</span>
            <strong>{montant(carteSorties)}</strong>
            {sens === 'sorties' && <X size={14} aria-hidden="true" className={styles.carteRetirer} />}
          </button>
          <div className={styles.carte}>
            <span>Solde au {jourFr(dateFin)}</span>
            <strong className={toNumber(donnees.solde_final) < 0 ? styles.negatif : undefined}>{montant(donnees.solde_final)}</strong>
          </div>
          {/* « Effacer les filtres » loge dans cette case quand les filtres sont montés
              sur la ligne des onglets : son apparition ne décale ni la barre des
              onglets ni la rangée période (les cartes ne bougent pas sous le clic). */}
          <div className={`${styles.carte} ${styles.carteMouvements}`}>
            <span>Mouvements</span>
            <strong>{lignes.length}</strong>
            {emplacementFiltres && boutonEffacer}
          </div>
        </div>
      )}

      <div className={styles.tableau}>
        <table>
          <colgroup>
            <col className={styles.colDate} />
            <col className={styles.colLibelle} />
            <col className={styles.colTiers} />
            <col className={styles.colReference} />
            <col className={styles.colMontant} />
            <col className={styles.colMontant} />
            <col className={styles.colMontant} />
            {canal === 'BANQUE' && <col className={styles.colPointe} />}
          </colgroup>
          <thead>
            <tr>
              <th>Date</th>
              <th>Libellé</th>
              <th>Tiers</th>
              <th>Référence</th>
              <th className={styles.nombre}>Entrée</th>
              <th className={styles.nombre}>Sortie</th>
              <th className={styles.nombre}>Solde</th>
              {canal === 'BANQUE' && <th>Pointé</th>}
            </tr>
          </thead>
          <tbody>
            {chargement && !donnees && (
              <tr><td colSpan={canal === 'BANQUE' ? 8 : 7} className={styles.vide}>Chargement…</td></tr>
            )}
            {donnees && page === 1 && !filtre && (
              <tr className={styles.ligneInitiale}>
                <td>{jourFr(dateDebut)}</td>
                <td colSpan={5}>Solde initial</td>
                <td className={styles.nombre}>{montant(donnees.solde_initial)}</td>
                {canal === 'BANQUE' && <td />}
              </tr>
            )}
            {lignesPage.map((l, index) => (
              <tr key={`${l.transaction_type}-${l.transaction_id}-${index}`} className={ligneTon(l)} title={l.a_valoir_alerte || undefined}>
                <td className={styles.date}>{jourFr(l.date)}</td>
                <td className={styles.texte}>
                  <span className={styles.libelle}>{l.libelle_base || l.libelle || '—'}</span>
                  {l.a_valoir && <span className={styles.badgeAValoir}>À valoir{l.a_valoir_statut === 'EN_RETARD' ? ' · en retard' : ''}</span>}
                  {l.retour_a_valoir && <span className={styles.badgeRetour}>Retour à valoir</span>}
                  {l.precision && <div className={styles.precision}>{l.precision}</div>}
                </td>
                <td className={styles.texte}>{l.tiers || '—'}</td>
                <td className={styles.reference}>{l.reference || '—'}</td>
                <td className={`${styles.nombre} ${styles.entree}`}>{toNumber(l.entree) > 0 ? montant(l.entree) : ''}</td>
                <td className={`${styles.nombre} ${styles.sortie}`}>{toNumber(l.sortie) > 0 ? montant(l.sortie) : ''}</td>
                <td className={styles.nombre}>{montant(l.solde)}</td>
                {canal === 'BANQUE' && <td>{l.is_reconciled ? 'Oui' : 'Non'}</td>}
              </tr>
            ))}
            {donnees && lignes.length === 0 && (
              <tr>
                <td colSpan={canal === 'BANQUE' ? 8 : 7} className={styles.vide}>
                  {filtre ? 'Aucun mouvement ne répond aux filtres.' : `Aucun mouvement ${libellePeriode}.`}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {nbPages > 1 && (
        <div className={styles.pagination}>
          <button type="button" className={styles.boutonSecondaire} disabled={page <= 1} onClick={() => setPage(page - 1)}>Précédent</button>
          <span>Page {page} sur {nbPages}</span>
          <button type="button" className={styles.boutonSecondaire} disabled={page >= nbPages} onClick={() => setPage(page + 1)}>Suivant</button>
        </div>
      )}
    </section>
  )
}

import { Fragment, useCallback, useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { AlertTriangle, ArrowLeftRight, BarChart2, Bot, CheckCircle2, ChevronLeft, CircleHelp, ChevronRight, Columns3, Download, FileSpreadsheet, FileText, Gavel, GitCompare, Layers, Pencil, Power, PowerOff, RefreshCw, Save, Search, Send, Settings, Table2, UserX, X, XCircle } from 'lucide-react'
import TableauAssistantChat from '../components/TableauAssistantChat'
import SortieMembreModal, { type MembreSortie } from '../components/SortieMembreModal'
import RowActionsMenu, { type ActionLigne } from '../components/RowActionsMenu'
import DeliberationMembreModal, { type MembreDeliberation } from '../components/DeliberationMembreModal'
import ExplicationMembreModal from '../components/ExplicationMembreModal'
import DeliberationLotModal from '../components/DeliberationLotModal'
import StatutActifModal, { type MembreStatutActif } from '../components/StatutActifModal'
import CorrectionMembreModal, { type MembreCorrection } from '../components/CorrectionMembreModal'
import ReleveSituationModal, { type MembreReleve } from '../components/ReleveSituationModal'
import RelevesLotModal from '../components/RelevesLotModal'
import ImportsParSource from '../components/ImportsParSource'
import PaliersFormation, { PALIERS_PAR_DEFAUT, RETOUR_PAR_DEFAUT, RETOUR_ANNEES_PAR_DEFAUT } from '../components/PaliersFormation'
import TableauDashboardCharts from '../components/TableauDashboardCharts'
import BackButton from '../components/BackButton'
import { ApiError } from '../lib/apiClient'
import { usePermissions } from '../hooks/usePermissions'
import { useDebouncedValue } from '../hooks/useDebouncedValue'
import { useEnteteFlottant } from '../hooks/useEnteteFlottant'
import { useAuth } from '../contexts/AuthContext'
import {
  compareTableauExercices,
  correctTableauDossier,
  getTableauAnalyse,
  downloadTableauReportPdf,
  generateTableauPV,
  generateTableauReport,
  getTableauBase,
  getTableauDerniersReleves,
  getTableauReglages,
  listTableauAudit,
  TABLEAU_CATEGORIES,
  LIBELLES_SITUATION_SORTIE,
  type TableauDernierReleve,
  type TableauSortie,
  type TableauDeliberation,
  type TableauStatutActif,
  type TableauCorrectionChamp,
  runTableauAnalyseBase,
  getTableauStats,
  FILTRE_STATS_DEFAUT,
  type RapportActif,
  type StatsActif,
  type StatsPersonne,
  listTableauAnomalies,
  listTableauImports,
  listTableauReports,
  runTableauAnalyse,
  updateTableauReglages,
  downloadTableauExport,
  downloadTableauRapportComplet,
  type TableauAuditEntry,
  type TableauReglages,
  type TableauAnalyse,
  type TableauBase,
  type TableauAnomalie,
  type TableauComparison,
  type CritereTableau,
  type SituationGerant,
  type DefinitionsCategorie,
  type TrancheFormationAction,
  type FiltresRegles,
  type ModeCritere,
  type TableauCotisationNotes,
  type TableauDossier,
  type TableauFormationDetail,
  type TableauImport,
  type TableauReport,
  type TableauStats,
} from '../api/tableau'
import styles from './TableauModulePage.module.css'
import PostesCotisation from '../components/tableau/PostesCotisation'
import TableauSignatureSceau from '../components/tableau/TableauSignatureSceau'
import TableauTransferts from '../components/tableau/TableauTransferts'
import { anneeDeStage, DUREE_STAGE_ANNEES, formatDateCourte } from '../utils/stage'

type TabKey = 'dashboard' | 'base' | 'import' | 'analyse' | 'anomalies' | 'comparaison' | 'rapports' | 'reglages' | 'signature' | 'transferts' | 'journal'

/** Chaque écran du module a son adresse : le menu de gauche y mène, et un lien
 *  vers une anomalie ou un rapport reste partageable. */
const CHEMINS: Record<TabKey, string> = {
  dashboard: '/tableau',
  base: '/tableau/base',
  import: '/tableau/imports',
  analyse: '/tableau/analyse',
  anomalies: '/tableau/anomalies',
  comparaison: '/tableau/comparaison',
  rapports: '/tableau/rapports',
  reglages: '/tableau/reglages',
  signature: '/tableau/signature',
  transferts: '/tableau/transferts',
  journal: '/tableau/journal',
}
const ONGLETS: Record<string, TabKey> = Object.fromEntries(
  Object.entries(CHEMINS).map(([onglet, chemin]) => [chemin, onglet as TabKey]),
)

const baseTableStyle: React.CSSProperties = {
  width: '100%',
  borderCollapse: 'separate',
  borderSpacing: 0,
  fontSize: '13px',
  background: '#fff',
  // Chiffres à chasse fixe : rangs et NHV restent alignés d'une ligne à l'autre.
  fontVariantNumeric: 'tabular-nums',
}

const baseThStyle: React.CSSProperties = {
  textAlign: 'left',
  padding: '10px 12px',
  // Les libellés des colonnes portent la couleur du thème du conseil.
  borderBottom: '1px solid color-mix(in srgb, var(--tenant-primary, #1f6b5c) 80%, #000)',
  color: '#fff',
  fontWeight: 600,
  letterSpacing: '.01em',
  whiteSpace: 'nowrap',
  // L'en-tête reste visible quand on fait défiler une longue page de membres.
  position: 'sticky',
  top: 0,
  zIndex: 1,
  background: 'var(--tenant-primary, #1f6b5c)',
}

const baseTdStyle: React.CSSProperties = {
  padding: '10px 12px',
  borderBottom: '1px solid #f1f2f4',
  color: '#374151',
}

const TITRES: Record<TabKey, string> = {
  dashboard: "Tableau de l'Ordre",
  base: 'Base Tableau',
  import: 'Imports Excel',
  analyse: 'Analyse réglementaire',
  anomalies: 'Anomalies',
  comparaison: 'Comparaison d\'exercices',
  rapports: 'Rapports & procès-verbaux',
  reglages: 'Règles de délibération',
  signature: 'Signature et sceau',
  transferts: 'Transferts',
  journal: 'Journal des actions',
}

const LIBELLES_AUDIT: Record<string, string> = {
  'tableau.dossier.correct': 'Correction d\'un dossier',
  'tableau.decision.create': 'Décision de commission',
  'tableau.deliberation.create': 'Délibération sur un membre',
  'tableau.deliberation.revoke': 'Délibération révoquée',
  'tableau.statut_actif.declare': 'Statut « En exercice » déclaré',
  'tableau.statut_actif.annule': 'Statut « En exercice » annulé',
  'tableau.assistant.chat': 'Question à l\'assistant',
  'tableau.signature.update': 'Signataire des rapports modifié',
  'tableau.transfert.cree': 'Transfert créé',
  'tableau.transfert.accepte': 'Transfert accepté',
  'tableau.transfert.refuse': 'Transfert refusé',
  'tableau.transfert.valide': 'Transfert validé',
  'tableau.transfert.annule': 'Transfert annulé',
  'tableau.signature.disposition': 'Disposition de la signature et du sceau modifiée',
  'tableau.signature.upload': 'Signature du président envoyée',
  'tableau.signature.delete': 'Signature du président retirée',
  'tableau.sceau.upload': 'Sceau envoyé',
  'tableau.sceau.delete': 'Sceau retiré',
}

/** Ce que l'entrée dit en une ligne, sans étaler le contenu du journal. */
function resumerAudit(entree: TableauAuditEntry): string {
  const meta = entree.metadata_json || {}
  const morceaux: string[] = []
  if (typeof meta.numero_ordre === 'string') morceaux.push(meta.numero_ordre)
  if (Array.isArray(meta.champs) && meta.champs.length) morceaux.push(`champs : ${meta.champs.join(', ')}`)
  if (typeof meta.decision === 'string') morceaux.push(meta.decision)
  if (typeof meta.motif === 'string') morceaux.push(`« ${meta.motif} »`)
  if (Array.isArray(meta.outils) && meta.outils.length) morceaux.push(`outils : ${meta.outils.join(', ')}`)
  return morceaux.join(' · ') || '—'
}

// Couleur du NHV d'après le réglage « Heures de formation min » : bleu à partir du
// minimum, rouge sous 60 % de ce minimum, sans couleur entre les deux.
const PART_NHV_ROUGE = 0.6
const COULEUR_NHV_ATTEINT = '#1d4ed8'
const COULEUR_NHV_FAIBLE = '#b91c1c'

const COULEUR_NHV_DELIBERER = '#b45309'

/**
 * La couleur du NHV suit son jugement : le serveur dit si le minimum du membre
 * (palier d'ancienneté compris) est atteint et dans quelle tranche il tombe.
 * Sans tranche réglée, rouge sous 60 % du minimum du membre ; avec une tranche,
 * rouge pour tout ce qui reste hors tranche sous le minimum.
 */
/**
 * Bouton « Pourquoi ? » : plein, à la couleur de la conclusion, point
 * d'interrogation blanc. On repère les lignes sans lire la colonne Conclusion.
 */
function couleurPourquoi(conclusion: string | null | undefined): string {
  return conclusion === 'INSCRIT' ? '#2563eb'
    : conclusion === 'NON INSCRIT' ? '#dc2626'
    : conclusion === 'À DÉLIBÉRER' ? '#d97706'
    : '#64748b'
}

const heuresCourtes = (valeur: number) => `${Number.isInteger(valeur) ? valeur : String(valeur).replace('.', ',')} h`

/**
 * NHV de la Base : le Σ des heures déclarées, tel qu'importé. Dessous, en gris :
 * quand des années sont écartées (nouveau membre, retour), celles que la règle
 * retient, pourquoi, et les heures retenues ; chaque année sous le minimum annuel.
 * Le détail année par année au survol.
 */
function nhvRetenu(nhv: number | null, detail: TableauFormationDetail | null | undefined): React.ReactNode {
  if (!detail) return nhv ?? '—'
  const note = (texte: string) => <span key={texte} style={{ display: 'block', fontSize: '11px', color: '#6b7280', fontWeight: 400 }}>{texte}</span>
  const retenu = detail.ecartees.length ? detail.total : nhv
  const lignes: React.ReactNode[] = []
  const different = nhv != null && retenu != null && Math.abs(nhv - retenu) > 1e-6
  if (detail.ecartees.length) {
    const annees = detail.annees.map(a => a.annee)
    lignes.push(note(`${annees.join(', ')} ${annees.length > 1 ? 'seules retenues' : 'seule retenue'}${detail.origine ? ` (${detail.origine})` : ''}`))
    if (different) lignes.push(note(`retenu : ${heuresCourtes(retenu!)}`))
  }
  // Dites seulement quand le minimum annuel se vérifie sur d'autres heures que les validées.
  const natureAnnuelle = detail.minimum_sur === 'declarees' ? ' déclarées' : detail.minimum_sur === 'retenues' ? ' retenues' : ''
  for (const annee of detail.annees) {
    if (annee.conforme === false && annee.minimum != null) lignes.push(note(`${annee.annee} : ${heuresCourtes(annee.jugees)}${natureAnnuelle}, moins de ${heuresCourtes(annee.minimum)}`))
  }
  if (detail.mode === 2) lignes.push(note('heures retenues (mode 2)'))
  const survol = [
    ...detail.ecartees.map(a => `${a.annee} : ${heuresCourtes(a.heures)} (non retenue)`),
    ...detail.annees.map(a => `${a.annee} : ${heuresCourtes(a.jugees)}${natureAnnuelle}${a.minimum != null ? ` sur ${heuresCourtes(a.minimum)} minimum` : ''}`),
  ].join('\n')
  return <span title={survol}>{nhv ?? '—'}{lignes}</span>
}

function styleNhv(
  valeur: number | null | undefined,
  minimum: number,
  formation?: { etat?: string | null; tranche?: TrancheFormationAction | null; trancheReglee: boolean },
): React.CSSProperties {
  if (valeur == null) return {}
  const gras = (color: string): React.CSSProperties => ({ color, fontWeight: 600 })
  if (!formation?.etat) {
    // Réponse sans jugement : comparaison au minimum seul.
    if (valeur >= minimum) return gras(COULEUR_NHV_ATTEINT)
    return valeur < minimum * PART_NHV_ROUGE ? gras(COULEUR_NHV_FAIBLE) : {}
  }
  if (formation.etat === 'atteint') return gras(COULEUR_NHV_ATTEINT)
  if (formation.etat !== 'insuffisant') return {}
  if (formation.tranche === 'inscrit') return gras(COULEUR_NHV_ATTEINT)
  if (formation.tranche === 'a_deliberer') return gras(COULEUR_NHV_DELIBERER)
  if (formation.tranche === 'non_inscrit' || formation.trancheReglee) return gras(COULEUR_NHV_FAIBLE)
  return valeur < minimum * PART_NHV_ROUGE ? gras(COULEUR_NHV_FAIBLE) : {}
}

const LIBELLE_TRANCHE_NHV: Record<TrancheFormationAction, string> = {
  a_deliberer: 'dans la tranche : à délibérer',
  inscrit: 'dans la tranche : délibéré en règle',
  non_inscrit: 'dans la tranche : non en règle',
  aucune: '',
}

// Ce qui remplace le NHV quand il n'y a pas d'heures à lire : une personne morale n'en a
// pas besoin (« — », même inscrite cette année), un nouveau en est exempté (« N/A »).
function nhvSansObjet(categorie: string | null | undefined, anciennete: string | null | undefined): '—' | 'N/A' | null {
  if (categorie === 'Société' || categorie === 'SEC') return '—'
  return anciennete === 'Nouveau' ? 'N/A' : null
}

type ColonneBase =
  | 'rang' | 'numero_ordre' | 'nom' | 'conseil' | 'categorie' | 'province' | 'sexe' | 'actif'
  | 'telephone' | 'email' | 'cabinet' | 'nif' | 'chiffre_affaires'
  | 'raison_sociale' | 'associe_gerant' | 'anciennete' | 'nhv' | 'formation'
  | 'cotisation' | 'assurance' | 'conclusion' | 'situation' | 'action'
  | 'maitre_stage' | 'debut_stage' | 'annee_stage'

const LIBELLES_COLONNES_BASE: Record<ColonneBase, string> = {
  rang: 'N°',
  numero_ordre: "N° d'ordre",
  nom: 'Nom',
  conseil: 'Conseil',
  categorie: 'Catégorie',
  province: 'Province',
  sexe: 'Sexe',
  actif: 'En exercice',
  telephone: 'N° téléphone',
  email: 'E-mail',
  cabinet: "Cabinet d'attache",
  nif: 'NIF',
  chiffre_affaires: "Chiffre d'affaires",
  raison_sociale: 'Raison sociale',
  associe_gerant: 'Associé gérant',
  anciennete: 'Ancienneté',
  nhv: 'HEURES',
  formation: 'H.Formation',
  cotisation: 'Cotisation',
  assurance: 'Assurance',
  conclusion: 'Conclusion',
  situation: 'Situation',
  action: 'Action',
  maitre_stage: 'Maître de stage',
  debut_stage: 'Début du stage',
  annee_stage: 'Année de stage',
}

const COLONNES_BASE_DEFAUT: ColonneBase[] = [
  'rang', 'numero_ordre', 'nom', 'conseil', 'categorie', 'province', 'sexe', 'actif',
  'anciennete', 'cotisation', 'nhv', 'assurance', 'conclusion', 'situation', 'action',
]

// Colonnes que l'utilisateur peut masquer ; l'identité du membre et l'action restent.
const COLONNES_BASE_FIXES: ColonneBase[] = ['numero_ordre', 'nom', 'action']
// Masquées tant que l'utilisateur n'a rien choisi ; son choix est gardé par navigateur,
// vue par vue. « Toutes » (clé vide) reste courte : identité, sexe, actif, ancienneté et
// conclusion. Une vue de catégorie garde ses colonnes de situation.
const COLONNES_BASE_MASQUEES_TOUTES: ColonneBase[] = ['conseil', 'province', 'nhv', 'cotisation', 'assurance', 'situation']
const COLONNES_BASE_MASQUEES_CATEGORIE: ColonneBase[] = ['sexe', 'actif', 'telephone', 'email', 'cabinet', 'anciennete']
const CLE_COLONNES_BASE_MASQUEES = 'tableau.base.colonnesMasqueesParVue'

const colonnesMasqueesDefaut = (vue: string): ColonneBase[] =>
  vue ? COLONNES_BASE_MASQUEES_CATEGORIE : COLONNES_BASE_MASQUEES_TOUTES

function lireColonnesBaseMasquees(): Record<string, ColonneBase[]> {
  const choix: Record<string, ColonneBase[]> = {}
  try {
    const lu = JSON.parse(localStorage.getItem(CLE_COLONNES_BASE_MASQUEES) || 'null')
    if (lu && typeof lu === 'object' && !Array.isArray(lu)) {
      for (const [vue, colonnes] of Object.entries(lu)) {
        if (!Array.isArray(colonnes)) continue
        choix[vue] = colonnes.filter((c): c is ColonneBase => c in LIBELLES_COLONNES_BASE && !COLONNES_BASE_FIXES.includes(c))
      }
    }
  } catch { /* préférence illisible : les colonnes par défaut */ }
  return choix
}

/**
 * Vues de la base propres à une catégorie : seules ces colonnes s'affichent
 * quand le filtre « Catégorie » vaut la clé. « conseil » et « action » n'y
 * apparaissent que si la vue est nationale ou l'utilisateur peut corriger.
 */
const COLONNES_BASE_PAR_CATEGORIE: Partial<Record<string, ColonneBase[]>> = {
  'EC Cabinet': [
    'rang', 'numero_ordre', 'nom', 'conseil', 'sexe', 'actif', 'telephone', 'email', 'cabinet',
    'anciennete', 'cotisation', 'formation', 'conclusion', 'action',
  ],
  'EC Indépendant': [
    'rang', 'numero_ordre', 'nom', 'conseil', 'sexe', 'actif', 'telephone', 'email', 'nif',
    'anciennete', 'cotisation', 'assurance', 'nhv', 'chiffre_affaires', 'conclusion', 'action',
  ],
  'EC Salarié': [
    'rang', 'numero_ordre', 'nom', 'conseil', 'sexe', 'actif', 'telephone', 'email',
    'anciennete', 'cotisation', 'nhv', 'conclusion', 'action',
  ],
  'Société': [
    'rang', 'numero_ordre', 'nom', 'conseil', 'raison_sociale', 'telephone', 'email', 'associe_gerant',
    'anciennete', 'cotisation', 'chiffre_affaires', 'assurance', 'conclusion', 'action',
  ],
  // Comme la liste des stagiaires de la trésorerie : le stage avant la situation.
  Stagiaire: [
    'rang', 'numero_ordre', 'nom', 'conseil', 'sexe', 'actif', 'telephone', 'email',
    'maitre_stage', 'cabinet', 'debut_stage', 'annee_stage', 'cotisation', 'conclusion', 'action',
  ],
}

/** Libellés propres à une vue de catégorie, repris du classeur. */
const LIBELLES_BASE_PAR_CATEGORIE: Partial<Record<string, Partial<Record<ColonneBase, string>>>> = {
  'EC Cabinet': { nom: 'Nom, post-noms et prénoms' },
  'EC Indépendant': { nom: 'Nom, post-noms et prénoms' },
  'EC Salarié': { nom: 'Nom, post-noms et prénoms' },
  'Société': { nom: 'Dénomination' },
  Stagiaire: { cabinet: 'Cabinet de stage' },
}

/** « NOM, POST NOMS ET PRENOMS » : le prénom n'est ajouté que s'il n'y figure pas déjà. */
function nomComplet(nom: string, prenom: string | null | undefined) {
  const p = (prenom || '').trim()
  if (!p || nom.toLowerCase().includes(p.toLowerCase())) return nom
  return `${nom} ${p}`
}

/** Valeurs enregistrées (INSCRIT…) → ce que lit l'utilisateur. */
const LIBELLES_CONCLUSION: Record<string, string> = {
  'INSCRIT': 'En règle',
  'NON INSCRIT': 'Non en règle',
  'À DÉLIBÉRER': 'À délibérer',
}

function libelleConclusion(conclusion: string | null | undefined): string | null {
  if (!conclusion) return null
  return LIBELLES_CONCLUSION[conclusion.trim().toUpperCase()] ?? conclusion
}

const usd = (valeur: string) =>
  new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'USD' }).format(Number(valeur) || 0)

/**
 * Cotisation : En règle, Partiel ou Non en règle. Les notes de débit font foi
 * quand le membre en a — c'est ce que la trésorerie a réellement encaissé ;
 * sinon, ce que disait l'import (le détail est dans l'infobulle).
 */
function cotisationStatus(notes: TableauCotisationNotes | null | undefined, valeurImport: boolean | null) {
  const etat = notes ? notes.etat : valeurImport === true ? 'payee' : valeurImport === false ? 'non_payee' : null
  if (etat === null) return <span style={{ color: '#6b7280' }}>—</span>
  const detail = notes
    ? [
        `Notes de débit (${notes.nb_notes})`,
        `Cotisation N : ${usd(notes.du_n)} dû, ${usd(notes.reste_n)} restant`,
        Number(notes.du_anterieur) > 0 && `Arriérés : ${usd(notes.du_anterieur)} dû, ${usd(notes.reste_anterieur)} restant`,
      ].filter(Boolean).join('\n')
    : 'Aucune note de débit de cotisation : valeur du fichier importé'
  const { libelle, couleur } = {
    payee: { libelle: 'En règle', couleur: '#166534' },
    partielle: { libelle: 'Partiel', couleur: '#b45309' },
    non_payee: { libelle: 'Non en règle', couleur: '#991b1b' },
  }[etat]
  return <span title={detail} style={{ color: couleur, fontWeight: 600, whiteSpace: 'nowrap' }}>{libelle}</span>
}

/** Ce que dit chaque condition, dans la phrase « Pour être en règle, il faut : … ». */
const CONDITIONS: Record<CritereTableau, string> = {
  cotisation: 'être en règle avec la cotisation',
  formation: "avoir le nombre d'heures de formation requis (NHV)",
  assurance: 'avoir une assurance en cours',
  chiffre_affaires: "avoir déclaré le chiffre d'affaires",
  gerant: 'avoir un associé gérant lui-même en règle',
}

const MODES_CRITERE: Array<{ valeur: ModeCritere; libelle: string; couleur: string }> = [
  { valeur: 'bloquant', libelle: 'sinon Non en règle', couleur: '#991b1b' },
  { valeur: 'a_deliberer', libelle: 'sinon À délibérer', couleur: '#92400e' },
  { valeur: 'ignore', libelle: 'non exigé', couleur: '#6b7280' },
]

const ACTIONS_TRANCHE: Array<{ valeur: TrancheFormationAction; libelle: string }> = [
  { valeur: 'a_deliberer', libelle: 'Marquer « À délibérer »' },
  { valeur: 'inscrit', libelle: 'Délibérer (En règle)' },
  { valeur: 'non_inscrit', libelle: 'Marquer « Non en règle »' },
  { valeur: 'aucune', libelle: 'Ne rien changer (suivre le « sinon »)' },
]

/**
 * « de [80] à [119] heures : [conclusion] », sous le minimum d'heures. Sans
 * « de », la ligne ne compte pas ; sans « à », elle va jusqu'au minimum.
 */
function TrancheFormation({
  categorie,
  definition,
  minimum,
  sinon,
  modifiable,
  onChange,
}: {
  categorie: string
  definition: DefinitionsCategorie
  minimum: number
  sinon: ModeCritere | undefined
  modifiable: boolean
  onChange: (modif: DefinitionsCategorie) => void
}) {
  const de = definition.formation_tranche_de
  const a = definition.formation_tranche_a
  const action = definition.formation_tranche_action ?? 'a_deliberer'
  const nombre = (valeur: string) => (valeur === '' ? undefined : Number(valeur))
  const champ = (rempli: boolean): React.CSSProperties => ({
    width: '64px', padding: '3px 6px', borderRadius: '5px', fontSize: '12px',
    border: rempli ? '2px solid var(--tenant-primary, #1f6b5c)' : '1px solid #d1d5db',
  })
  let note: string | null = null
  if (de === undefined) note = 'vide : la ligne ne compte pas'
  else if (de >= minimum) note = `sans effet : « de » doit être sous les ${minimum} h`
  else if (a !== undefined && a < de) note = '« à » est sous « de » : la ligne va jusqu\'au minimum'
  else if (action === 'aucune') note = 'le « sinon » décide'
  else if (action === sinon || (action === 'non_inscrit' && sinon === 'bloquant')) note = 'même conclusion que le « sinon »'
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: '6px', flexWrap: 'wrap', marginTop: '3px', fontSize: '12px', color: '#374151' }}>
      de
      <input
        type="number" min={0} disabled={!modifiable} value={de ?? ''} placeholder="—"
        onChange={event => onChange({ formation_tranche_de: nombre(event.target.value) })}
        aria-label={`${categorie} — tranche d'heures, de`}
        style={champ(de !== undefined)}
      />
      à
      <input
        type="number" min={0} disabled={!modifiable} value={a ?? ''} placeholder={String(minimum)}
        title={`Vide : jusqu'au minimum (${minimum} h exclues)`}
        onChange={event => onChange({ formation_tranche_a: nombre(event.target.value) })}
        aria-label={`${categorie} — tranche d'heures, à`}
        style={champ(a !== undefined)}
      />
      heures :
      <select
        disabled={!modifiable} value={action}
        onChange={event => onChange({ formation_tranche_action: event.target.value as TrancheFormationAction })}
        aria-label={`${categorie} — conclusion de la tranche d'heures`}
        style={{
          padding: '3px 6px', borderRadius: '5px', fontSize: '12px',
          border: action !== 'a_deliberer' ? '2px solid var(--tenant-primary, #1f6b5c)' : '1px solid #d1d5db',
        }}
      >
        {ACTIONS_TRANCHE.map(item => <option key={item.valeur} value={item.valeur}>{item.libelle}</option>)}
      </select>
      {note && <span style={{ color: '#6b7280' }}>({note})</span>}
    </div>
  )
}

/**
 * Règles de délibération, une carte par catégorie : « Pour être en règle, il
 * faut : … ». Chaque condition porte sur une colonne de situation de la vue de
 * la catégorie ; on choisit ce qu'entraîne son défaut. Seuls les écarts au
 * barème sont enregistrés.
 */
function ReglesParCategorie({
  reglages,
  modifiable,
  onChange,
}: {
  reglages: TableauReglages
  modifiable: boolean
  onChange: (modif: Partial<TableauReglages>) => void
}) {
  const bareme = reglages.bareme
  if (!bareme) return null
  const ecarts = reglages.criteres_par_categorie || {}
  const definitions = reglages.definitions_par_categorie || {}
  const minimumGeneral = reglages.heures_formation_min ?? 120
  const definir = (categorie: string, modif: DefinitionsCategorie) => {
    const ligne: DefinitionsCategorie = { ...(definitions[categorie] || {}), ...modif }
    // Ne garder que ce qui s'écarte des définitions par défaut.
    if (ligne.heures_formation_min === undefined || ligne.heures_formation_min === minimumGeneral) delete ligne.heures_formation_min
    if (ligne.cotisation_arrieres !== false) delete ligne.cotisation_arrieres
    if (ligne.cotisation_penalites !== false) delete ligne.cotisation_penalites
    if (ligne.cotisation_partielle !== 'bloquant') delete ligne.cotisation_partielle
    if (ligne.formation_tranche_de === undefined) delete ligne.formation_tranche_de
    if (ligne.formation_tranche_a === undefined) delete ligne.formation_tranche_a
    if (!ligne.formation_tranche_action || ligne.formation_tranche_action === 'a_deliberer') delete ligne.formation_tranche_action
    if (!ligne.assurance_fin_min) delete ligne.assurance_fin_min
    if (!ligne.ca_declaration_min) delete ligne.ca_declaration_min
    const suivant = { ...definitions }
    if (Object.keys(ligne).length) suivant[categorie] = ligne
    else delete suivant[categorie]
    onChange({ definitions_par_categorie: suivant })
  }
  const changer = (categorie: string, critere: CritereTableau, mode: ModeCritere) => {
    const ligne = { ...(ecarts[categorie] || {}) }
    if (mode === bareme[categorie][critere]) delete ligne[critere]
    else ligne[critere] = mode
    const suivant = { ...ecarts }
    if (Object.keys(ligne).length) suivant[categorie] = ligne
    else delete suivant[categorie]
    onChange({ criteres_par_categorie: suivant })
  }
  const nbEcarts = [...Object.values(ecarts), ...Object.values(definitions)]
    .reduce((total, ligne) => total + Object.keys(ligne || {}).length, 0)
  return (
    <div style={{ marginTop: '20px' }}>
      <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: '12px', flexWrap: 'wrap' }}>
        <h3 style={{ fontSize: '14px', fontWeight: 700, color: '#111827', margin: 0 }}>Conditions pour être en règle</h3>
        {modifiable && nbEcarts > 0 && (
          <button type="button" className={styles.secondaryButton} onClick={() => onChange({ criteres_par_categorie: {}, definitions_par_categorie: {} })}>
            Revenir au barème ({nbEcarts} modification{nbEcarts > 1 ? 's' : ''})
          </button>
        )}
      </div>
      <p style={{ fontSize: '12px', color: '#6b7280', margin: '4px 0 12px' }}>
        Chaque condition porte sur une colonne affichée pour la catégorie et se définit pour elle :
        ce qu'est être en règle avec la cotisation, le minimum d'heures de formation. Une donnée
        manquante donne toujours « Non en règle ».
      </p>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 300px), 1fr))', gap: '12px' }}>
        {Object.entries(bareme).map(([categorie, criteres]) => {
          const liste = Object.keys(criteres) as CritereTableau[]
          return (
            <div key={categorie} style={{ border: '1px solid #e5e7eb', borderRadius: '8px', padding: '12px 14px', background: '#fff' }}>
              <div style={{ fontWeight: 700, fontSize: '13px', color: '#111827' }}>{categorie}</div>
              <div style={{ fontSize: '12px', color: '#6b7280', margin: '2px 0 8px' }}>Pour être en règle, il faut :</div>
              <ol style={{ margin: 0, paddingLeft: '18px', display: 'grid', gap: '8px' }}>
                {liste.map(critere => {
                  const origine = criteres[critere]
                  const mode = ecarts[categorie]?.[critere] ?? origine
                  const actif = mode !== 'ignore'
                  const modifie = mode !== origine
                  const style = MODES_CRITERE.find(m => m.valeur === mode)!
                  return (
                    <li key={critere} style={{ fontSize: '13px', color: actif ? '#111827' : '#9ca3af' }}>
                      <span style={{ textDecoration: actif ? 'none' : 'line-through' }}>{CONDITIONS[critere]}</span>
                      {actif && critere === 'formation' && (
                        <label style={{ display: 'flex', alignItems: 'center', gap: '6px', marginTop: '3px', fontSize: '12px', color: '#374151' }}>
                          au moins
                          <input
                            type="number"
                            min={0}
                            disabled={!modifiable}
                            value={definitions[categorie]?.heures_formation_min ?? minimumGeneral}
                            onChange={event => definir(categorie, {
                              heures_formation_min: event.target.value === '' ? undefined : Number(event.target.value),
                            })}
                            aria-label={`${categorie} — minimum d'heures de formation`}
                            style={{
                              width: '72px', padding: '3px 6px', borderRadius: '5px', fontSize: '12px',
                              border: definitions[categorie]?.heures_formation_min !== undefined
                                ? '2px solid var(--tenant-primary, #1f6b5c)' : '1px solid #d1d5db',
                            }}
                          />
                          heures (NHV)
                        </label>
                      )}
                      {actif && critere === 'formation' && (
                        <TrancheFormation
                          categorie={categorie}
                          definition={definitions[categorie] || {}}
                          minimum={definitions[categorie]?.heures_formation_min ?? minimumGeneral}
                          sinon={mode}
                          modifiable={modifiable}
                          onChange={modif => definir(categorie, modif)}
                        />
                      )}
                      {actif && critere === 'assurance' && (
                        <label style={{ display: 'flex', alignItems: 'center', gap: '6px', flexWrap: 'wrap', marginTop: '3px', fontSize: '12px', color: '#374151' }}>
                          couverture au moins jusqu'au
                          <input
                            type="date"
                            disabled={!modifiable}
                            value={definitions[categorie]?.assurance_fin_min ?? ''}
                            onChange={event => definir(categorie, { assurance_fin_min: event.target.value || undefined })}
                            aria-label={`${categorie} — date minimale de couverture de l'assurance`}
                            style={{
                              padding: '3px 6px', borderRadius: '5px', fontSize: '12px',
                              border: definitions[categorie]?.assurance_fin_min ? '2px solid var(--tenant-primary, #1f6b5c)' : '1px solid #d1d5db',
                            }}
                          />
                          {!definitions[categorie]?.assurance_fin_min && <span style={{ color: '#6b7280' }}>(vide : date de situation du fichier)</span>}
                        </label>
                      )}
                      {actif && critere === 'chiffre_affaires' && (
                        <label style={{ display: 'flex', alignItems: 'center', gap: '6px', flexWrap: 'wrap', marginTop: '3px', fontSize: '12px', color: '#374151' }}>
                          déclaration à partir du
                          <input
                            type="date"
                            disabled={!modifiable}
                            value={definitions[categorie]?.ca_declaration_min ?? ''}
                            onChange={event => definir(categorie, { ca_declaration_min: event.target.value || undefined })}
                            aria-label={`${categorie} — date à partir de laquelle la déclaration du chiffre d'affaires compte`}
                            style={{
                              padding: '3px 6px', borderRadius: '5px', fontSize: '12px',
                              border: definitions[categorie]?.ca_declaration_min ? '2px solid var(--tenant-primary, #1f6b5c)' : '1px solid #d1d5db',
                            }}
                          />
                          {definitions[categorie]?.ca_declaration_min
                            ? <span style={{ color: '#6b7280' }}>(une déclaration plus ancienne ne compte pas)</span>
                            : <span style={{ color: '#6b7280' }}>(facultatif — vide : toute déclaration de l'exercice)</span>}
                        </label>
                      )}
                      {actif && critere === 'gerant' && (
                        <div style={{ marginTop: '3px', fontSize: '12px', color: '#6b7280' }}>
                          La conclusion du gérant compte, délibération comprise. S'il est à délibérer, ou si son
                          nom ne se retrouve pas parmi les membres, la société passe « À délibérer ». Sorti du
                          Tableau, il compte comme non en règle.
                        </div>
                      )}
                      {actif && critere === 'cotisation' && (
                        <div style={{ display: 'grid', gap: '3px', marginTop: '3px', fontSize: '12px', color: '#374151' }}>
                          <label style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                            <input
                              type="checkbox"
                              disabled={!modifiable}
                              checked={definitions[categorie]?.cotisation_arrieres !== false}
                              onChange={event => definir(categorie, { cotisation_arrieres: event.target.checked })}
                            />
                            cotisation de l'exercice et arriérés de cotisation soldés
                          </label>
                          <label style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                            <input
                              type="checkbox"
                              disabled={!modifiable}
                              checked={definitions[categorie]?.cotisation_penalites !== false}
                              onChange={event => definir(categorie, { cotisation_penalites: event.target.checked })}
                            />
                            pénalités soldées
                            <span style={{ color: '#6b7280' }}>
                              {definitions[categorie]?.cotisation_penalites !== false
                                ? '(des pénalités dues rendent non en règle)'
                                : '(les pénalités dues ne comptent pas)'}
                            </span>
                          </label>
                          <label style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                            si partiellement réglée :
                            <select
                              disabled={!modifiable}
                              value={definitions[categorie]?.cotisation_partielle ?? 'a_deliberer'}
                              onChange={event => definir(categorie, { cotisation_partielle: event.target.value as 'a_deliberer' | 'bloquant' })}
                              style={{ padding: '3px 6px', borderRadius: '5px', fontSize: '12px', border: '1px solid #d1d5db' }}
                            >
                              <option value="a_deliberer">À délibérer</option>
                              <option value="bloquant">Non en règle</option>
                            </select>
                          </label>
                        </div>
                      )}
                      <div style={{ display: 'flex', alignItems: 'center', gap: '6px', marginTop: '3px' }}>
                        <select
                          value={mode}
                          disabled={!modifiable}
                          aria-label={`${categorie} — ${CONDITIONS[critere]}`}
                          title={modifie ? `Barème : ${MODES_CRITERE.find(m => m.valeur === origine)!.libelle}` : undefined}
                          onChange={event => changer(categorie, critere, event.target.value as ModeCritere)}
                          style={{
                            padding: '4px 6px', borderRadius: '5px', fontSize: '12px', fontWeight: 600, color: style.couleur,
                            background: '#fff', border: modifie ? '2px solid var(--tenant-primary, #1f6b5c)' : '1px solid #d1d5db',
                          }}
                        >
                          {MODES_CRITERE.map(m => <option key={m.valeur} value={m.valeur}>{m.libelle}</option>)}
                        </select>
                        {modifie && <span style={{ fontSize: '11px', color: '#6b7280' }}>modifié</span>}
                      </div>
                    </li>
                  )
                })}
              </ol>
            </div>
          )
        })}
      </div>
    </div>
  )
}

/** Colonnes de situation de chaque catégorie, comme côté serveur (`CRITERES_APPLICABLES`). */
const CONDITIONS_PAR_DEFAUT: Record<string, CritereTableau[]> = {
  'Société': ['cotisation', 'chiffre_affaires', 'assurance'],
  'EC Indépendant': ['cotisation', 'formation', 'assurance', 'chiffre_affaires'],
  'EC Cabinet': ['cotisation', 'formation'],
  'EC Salarié': ['cotisation', 'formation'],
  'Stagiaire': ['cotisation'],
}

/**
 * Les conditions exigées pour une catégorie selon les règles de délibération.
 * Sans catégorie : celles exigées par au moins une catégorie.
 */
function conditionsActives(categorie: string, reglages: TableauReglages): CritereTableau[] {
  const pour = (cat: string): CritereTableau[] => {
    const bareme = reglages.bareme?.[cat]
    const liste = bareme ? (Object.keys(bareme) as CritereTableau[]) : (CONDITIONS_PAR_DEFAUT[cat] || [])
    return liste.filter(critere => (reglages.criteres_par_categorie?.[cat]?.[critere] ?? bareme?.[critere] ?? 'bloquant') !== 'ignore')
  }
  if (categorie) return pour(categorie)
  const toutes = new Set(Object.keys(reglages.bareme || CONDITIONS_PAR_DEFAUT).flatMap(pour))
  return (['cotisation', 'formation', 'assurance', 'chiffre_affaires', 'gerant'] as CritereTableau[]).filter(c => toutes.has(c))
}

const OPTIONS_FILTRE: Record<CritereTableau, { libelle: string; options: Array<[string, string]> }> = {
  cotisation: { libelle: 'Cotisation', options: [['payee', 'En règle'], ['partielle', 'Partiel'], ['non_payee', 'Non en règle'], ['inconnue', 'Inconnue']] },
  formation: { libelle: 'HEURES', options: [['atteint', 'Minimum atteint'], ['insuffisant', 'Sous le minimum'], ['non_requis', 'Non requis'], ['inconnu', 'Non renseigné']] },
  assurance: { libelle: 'Assurance', options: [['oui', 'Valide'], ['non', 'Non valide'], ['inconnu', 'Non renseignée']] },
  chiffre_affaires: { libelle: "Chiffre d'affaires", options: [['oui', 'Déclaré'], ['non', 'Non déclaré'], ['inconnu', 'Non renseigné']] },
  gerant: { libelle: 'Associé gérant', options: [['en_regle', 'En règle'], ['non_en_regle', 'Non en règle'], ['a_deliberer', 'À délibérer'], ['introuvable', 'À identifier']] },
}

/**
 * Filtres de la Base qui suivent les règles de délibération : la conclusion,
 * puis une liste par condition exigée pour la catégorie choisie.
 */
function FiltresConditions({
  categorie,
  reglages,
  valeurs,
  onChange,
}: {
  categorie: string
  reglages: TableauReglages
  valeurs: FiltresRegles
  onChange: (valeurs: FiltresRegles) => void
}) {
  const style = { padding: '7px 9px', border: '1px solid #c9ccd2', borderRadius: '5px' }
  return (
    <>
      <label style={{ display: 'grid', gap: '4px', fontSize: '12px' }}>
        Conclusion
        <select value={valeurs.conclusion || ''} onChange={event => onChange({ ...valeurs, conclusion: event.target.value as FiltresRegles['conclusion'] })} style={style}>
          <option value="">Toutes</option>
          <option value="INSCRIT">En règle</option>
          <option value="NON INSCRIT">Non en règle</option>
          <option value="À DÉLIBÉRER">À délibérer</option>
          <option value="SANS">Sans conclusion</option>
        </select>
      </label>
      <label style={{ display: 'grid', gap: '4px', fontSize: '12px' }}>
        Délibération
        <select value={valeurs.deliberation || ''} onChange={event => onChange({ ...valeurs, deliberation: event.target.value as FiltresRegles['deliberation'] })} style={style}>
          <option value="">Tous</option>
          <option value="oui">Délibérés par la commission</option>
          <option value="non">Non délibérés</option>
        </select>
      </label>
      {conditionsActives(categorie, reglages).map(critere => (
        <label key={critere} style={{ display: 'grid', gap: '4px', fontSize: '12px' }}>
          {OPTIONS_FILTRE[critere].libelle}
          <select
            value={valeurs[critere] || ''}
            onChange={event => onChange({ ...valeurs, [critere]: event.target.value })}
            style={style}
          >
            <option value="">Tous</option>
            {OPTIONS_FILTRE[critere].options.map(([valeur, libelle]) => <option key={valeur} value={valeur}>{libelle}</option>)}
          </select>
        </label>
      ))}
    </>
  )
}

const SITUATIONS_PHYSIQUES = ['DECEDE', 'DEMISSIONNAIRE', 'RADIE', 'OMIS']
/** Base du Tableau : ouverte sur les personnes physiques inscrites et en exercice. */
const BASE_PERSONNE_DEFAUT = 'physique'
const BASE_ACTIF_DEFAUT = 'true'
const STYLE_LIGNE_SORTIE: React.CSSProperties = { background: '#f3f4f6', color: '#6b7280' }

/** À la place de la conclusion : un membre sorti du Tableau n'est plus jugé. */
function BadgeSortie({ sortie }: { sortie: TableauSortie }) {
  return (
    <span title={[sortie.libelle, sortie.observation].filter(Boolean).join(' — ')} style={{ display: 'inline-flex', flexDirection: 'column', gap: '2px' }}>
      <span style={{ fontWeight: 600, color: '#374151' }}>{LIBELLES_SITUATION_SORTIE[sortie.situation]}</span>
      <span style={{ fontSize: '12px', color: '#6b7280' }}>{sortie.libelle.slice(LIBELLES_SITUATION_SORTIE[sortie.situation].length).trim()}</span>
    </span>
  )
}

const COULEURS_CONCLUSION: Record<string, string> = { INSCRIT: '#166534', 'NON INSCRIT': '#991b1b', 'À DÉLIBÉRER': '#92400e' }

/** Conclusion fixée par la commission : le libellé, la mention « délibéré », et l'alerte si le calcul a changé. */
function BadgeDeliberation({ deliberation }: { deliberation: TableauDeliberation }) {
  const titre = [
    deliberation.libelle,
    `Calcul automatique : ${libelleConclusion(deliberation.verdict_automatique) || 'sans conclusion'}`,
    deliberation.observation,
  ].filter(Boolean).join(' — ')
  return (
    <span title={titre} style={{ display: 'inline-flex', flexDirection: 'column', gap: '2px' }}>
      <span style={{ fontWeight: 600, color: COULEURS_CONCLUSION[deliberation.conclusion] }}>{libelleConclusion(deliberation.conclusion)}</span>
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', fontSize: '11px', color: '#4338ca' }}>
        <Gavel size={11} /> Délibéré
        {deliberation.diverge && <span style={{ color: '#92400e', display: 'inline-flex', alignItems: 'center', gap: '2px' }}><AlertTriangle size={11} /> à revoir</span>}
      </span>
    </span>
  )
}

/** Membre coché pour l'envoi groupé, désigné par son n° d'ordre normalisé. */
interface MembreCoche {
  numero: string
  nom: string
  categorie: string
}

function booleanStatus(value: boolean | null) {
  if (value === true) return <span style={{ color: '#166534', fontWeight: 600 }}>Oui</span>
  if (value === false) return <span style={{ color: '#991b1b', fontWeight: 600 }}>Non</span>
  return <span style={{ color: '#6b7280' }}>Non renseigné</span>
}

function AnalyseObsolete({ scope, onRelancer }: { scope: 'import' | 'base'; onRelancer?: () => void }) {
  return (
    <div role="status" style={{
      display: 'flex', alignItems: 'center', gap: '12px', flexWrap: 'wrap',
      background: '#fffbeb', border: '1px solid #fcd34d', borderRadius: '8px',
      padding: '12px 14px', marginBottom: '16px', fontSize: '13px', color: '#92400e',
    }}>
      <AlertTriangle size={18} style={{ flexShrink: 0 }} />
      <span style={{ flex: 1, minWidth: '240px' }}>
        <strong>Analyse obsolète.</strong> Un import, une correction, une décision ou un changement de
        réglages a modifié {scope === 'base' ? 'la base consolidée' : 'cet import'} depuis ce calcul.
        Les chiffres ci-dessous datent d'avant ; l'export, le rapport et le PV resteront refusés tant que
        l'analyse n'aura pas été relancée.
      </span>
      {onRelancer && (
        <button type="button" className={styles.secondaryButton} onClick={onRelancer}>
          <RefreshCw size={14} />
          Relancer l'analyse
        </button>
      )}
    </div>
  )
}

function StatCard({
  value,
  label,
  icon,
  hint,
  tone = 'primary',
}: {
  value: number | string
  label: string
  icon: React.ReactNode
  hint?: string
  tone?: 'primary' | 'info' | 'warning' | 'danger' | 'success'
}) {
  return (
    <div className={`${styles.statCard} ${styles[`stat${tone[0].toUpperCase()}${tone.slice(1)}`]}`}>
      <div className={styles.statIcon}>{icon}</div>
      <div className={styles.statValue}>{typeof value === 'number' ? value.toLocaleString('fr-FR') : value}</div>
      <div className={styles.statLabel}>{label}</div>
      {hint && <div className={styles.statHint}>{hint}</div>}
    </div>
  )
}

const CLE_EXERCICE = 'tableau.exercice'

/** « 2026 → Tableau 2027 » : les données de l'exercice X préparent le Tableau de X+1. */
const libelleExercice = (exercice: string) => {
  const annee = exercice.match(/(?:19|20)\d{2}/)?.[0]
  return annee ? `${exercice} → Tableau ${Number(annee) + 1}` : exercice
}

export default function TableauModulePage() {
  const { hasPermission } = usePermissions()
  const { user } = useAuth()
  const canImport = hasPermission('tableau.import')
  const canAnalyze = hasPermission('tableau.analyze')
  const canReport = hasPermission('tableau.generate_report')
  const canGeneratePv = hasPermission('tableau.generate_pv')
  const canExport = hasPermission('tableau.export')
  const canCorrect = hasPermission('tableau.correct')
  const canDecide = hasPermission('tableau.decide')
  const canNotify = hasPermission('tableau.notify')
  const canSettings = hasPermission('tableau.settings')
  const canUseAssistant = hasPermission('tableau.use_assistant')
  const canViewAudit = hasPermission('tableau.view_audit_logs')
  const canNational = user?.role?.toLowerCase() === 'super_admin'
    || (user?.role?.toLowerCase() === 'admin' && user?.organisation_slug?.toLowerCase() === 'cn')
  const location = useLocation()
  const navigate = useNavigate()
  const activeTab: TabKey = ONGLETS[location.pathname.replace(/\/+$/, '') || '/tableau'] ?? 'dashboard'
  const setActiveTab = (tab: TabKey) => navigate(CHEMINS[tab])
  const [base, setBase] = useState<TableauBase | null>(null)
  const [baseLoading, setBaseLoading] = useState(false)
  const [baseNational, setBaseNational] = useState(false)
  const [baseError, setBaseError] = useState<string | null>(null)
  const [baseAnalyse, setBaseAnalyse] = useState<string | null>(null)
  // L'exercice de travail, commun à tous les onglets et retenu sur ce poste. Vide
  // tant que rien n'a été choisi : le serveur prend alors le dernier qui ait des membres.
  const [exerciceChoisi, setExerciceChoisi] = useState(() => {
    try { return localStorage.getItem(CLE_EXERCICE) || '' } catch { return '' }
  })
  const [baseSearch, setBaseSearch] = useState('')
  const [baseCategorie, setBaseCategorie] = useState('')
  const [basePersonne, setBasePersonne] = useState(BASE_PERSONNE_DEFAUT)
  const [baseProvince, setBaseProvince] = useState('')
  const [baseSexe, setBaseSexe] = useState('')
  const [baseAnciennete, setBaseAnciennete] = useState('')
  // Par défaut : les inscrits en exercice. Les sortis du Tableau (décès,
  // cessation…) et les inactifs sont écartés.
  const [baseActif, setBaseActif] = useState(BASE_ACTIF_DEFAUT)
  const [baseSituation, setBaseSituation] = useState('en_exercice')
  const [colonnesMasqueesParVue, setColonnesMasqueesParVue] = useState(lireColonnesBaseMasquees)
  const [menuColonnesOuvert, setMenuColonnesOuvert] = useState(false)
  const colonnesMasquees = colonnesMasqueesParVue[baseCategorie] ?? colonnesMasqueesDefaut(baseCategorie)
  const choisirColonnesMasquees = (masquees: ColonneBase[]) => {
    const suivant = { ...colonnesMasqueesParVue, [baseCategorie]: masquees }
    setColonnesMasqueesParVue(suivant)
    try { localStorage.setItem(CLE_COLONNES_BASE_MASQUEES, JSON.stringify(suivant)) } catch { /* sans effet */ }
  }
  const [sortieMembre, setSortieMembre] = useState<MembreSortie | null>(null)
  const [deliberationMembre, setDeliberationMembre] = useState<MembreDeliberation | null>(null)
  // « Pourquoi ? » : l'explication d'une conclusion, avec la ligne pour les raccourcis.
  const [explicationMembre, setExplicationMembre] = useState<{ designation: MembreDeliberation; dossier?: TableauDossier } | null>(null)
  const [statutActifMembre, setStatutActifMembre] = useState<MembreStatutActif | null>(null)
  const [correctionMembre, setCorrectionMembre] = useState<MembreCorrection | null>(null)
  const [releveMembre, setReleveMembre] = useState<MembreReleve | null>(null)
  const [derniersReleves, setDerniersReleves] = useState<Record<string, TableauDernierReleve>>({})
  const [relevesRefresh, setRelevesRefresh] = useState(0)
  // Envoi groupé : des membres cochés (n° d'ordre → nom, conservés d'une page à
  // l'autre), ou tous les membres du filtre courant.
  const [selectionReleves, setSelectionReleves] = useState<Map<string, Omit<MembreCoche, 'numero'>>>(new Map())
  const [selectionFiltre, setSelectionFiltre] = useState(false)
  const [lotOuvert, setLotOuvert] = useState(false)
  const [lotDeliberationOuvert, setLotDeliberationOuvert] = useState(false)
  const rafraichirReleves = useCallback(() => setRelevesRefresh(valeur => valeur + 1), [])
  const [baseRegles, setBaseRegles] = useState<FiltresRegles>({})
  const baseReglesCle = JSON.stringify(baseRegles)
  const [baseOrganisationId, setBaseOrganisationId] = useState('')
  const [basePage, setBasePage] = useState(1)
  const [basePageSize, setBasePageSize] = useState(15)
  const baseCadreRef = useRef<HTMLDivElement>(null)
  const baseEnteteRef = useRef<HTMLTableSectionElement>(null)
  const [baseRefresh, setBaseRefresh] = useState(0)
  // La base est consolidée à chaque requête : on n'interroge le serveur qu'une
  // fois la frappe stabilisée.
  const baseSearchDiffere = useDebouncedValue(baseSearch)
  const [stats, setStats] = useState<TableauStats | null>(null)
  // Filtres du tableau de bord, retenus d'une visite à l'autre sur ce poste.
  const [filtreStats, setFiltreStats] = useState<{ personne: StatsPersonne; actif: StatsActif }>(() => {
    try {
      const lu = JSON.parse(localStorage.getItem('tableau.filtreStats') || 'null')
      if (lu && ['toutes', 'physique', 'morale'].includes(lu.personne) && ['tous', 'oui_retour', 'oui', 'retour', 'non', 'inconnu'].includes(lu.actif)) return lu
    } catch { /* stockage indisponible : on reprend le défaut */ }
    return FILTRE_STATS_DEFAUT
  })
  const filtreStatsRef = useRef(filtreStats)
  filtreStatsRef.current = filtreStats
  const exerciceChoisiRef = useRef(exerciceChoisi)
  exerciceChoisiRef.current = exerciceChoisi
  const [statsErreur, setStatsErreur] = useState<string | null>(null)
  const demandeStats = useRef(0)
  // Seule la dernière demande compte : changer vite d'exercice ne doit pas laisser
  // à l'écran les chiffres du précédent. Un échec se dit, il ne s'affiche pas « 0 ».
  const chargerStats = useCallback(async () => {
    const demande = ++demandeStats.current
    try {
      const recues = await getTableauStats(filtreStatsRef.current, exerciceChoisiRef.current || undefined)
      if (demande !== demandeStats.current) return
      setStats(recues)
      setStatsErreur(null)
    } catch (err) {
      if (demande !== demandeStats.current) return
      setStats(null)
      setStatsErreur(err instanceof Error && err.message ? err.message : 'erreur inconnue')
    }
  }, [])
  const premierFiltreStats = useRef(true)
  useEffect(() => {
    try { localStorage.setItem('tableau.filtreStats', JSON.stringify(filtreStats)) } catch { /* sans effet */ }
    // Le premier chargement passe par loadAll ; ensuite, chaque changement recharge les chiffres.
    if (premierFiltreStats.current) { premierFiltreStats.current = false; return }
    void chargerStats()
  }, [filtreStats, chargerStats])
  const [imports, setImports] = useState<TableauImport[]>([])
  const [anomalies, setAnomalies] = useState<TableauAnomalie[]>([])
  const [reports, setReports] = useState<TableauReport[]>([])
  const [comparison, setComparison] = useState<TableauComparison | null>(null)
  const [comparisonPage, setComparisonPage] = useState(1)
  const [comparisonPageSize, setComparisonPageSize] = useState(50)
  const [analyse, setAnalyse] = useState<TableauAnalyse | null>(null)
  const [selectedImport, setSelectedImport] = useState<TableauImport | null>(null)
  const [selectedReport, setSelectedReport] = useState<TableauReport | null>(null)
  const [analysisScope, setAnalysisScope] = useState<'import' | 'base'>('import')
  const [correctionDossier, setCorrectionDossier] = useState<TableauDossier | null>(null)
  const [journal, setJournal] = useState<TableauAuditEntry[]>([])
  const [journalLoading, setJournalLoading] = useState(false)
  const [correctionForm, setCorrectionForm] = useState({
    numero_ordre: '', nom: '', categorie: '', email: '', telephone: '',
    cotisation: '', assurance: '', motif: '',
  })

  const [loading, setLoading] = useState(false)
  const [actionLoading, setActionLoading] = useState<string | null>(null)
  // Rapport limité à une catégorie ; vide : toutes.
  const [rapportCategorie, setRapportCategorie] = useState('')
  // Une seule colonne NHV : les heures validées ou OUI/NON, au choix.
  const [rapportFormation, setRapportFormation] = useState<'heures' | 'oui_non'>('heures')
  // Projet par défaut : le définitif se coche à chaque fois, il n'est jamais retenu.
  const [rapportDefinitif, setRapportDefinitif] = useState(false)
  // Excel : heures du bilan Forco année par année, seulement à la demande.
  const [rapportDetailsForco, setRapportDetailsForco] = useState(false)
  // Mêmes filtres que le tableau de bord, et même défaut : personnes physiques actives.
  const [rapportPersonne, setRapportPersonne] = useState<StatsPersonne>(FILTRE_STATS_DEFAUT.personne)
  // Par défaut, la liste du Tableau à imprimer : en exercice, et les membres revenus cette année.
  const [rapportActif, setRapportActif] = useState<RapportActif>('oui_retour')
  // Effectifs du filtre Statut du rapport, lus sur la Base (mêmes règles de retour).
  const [rapportEffectifs, setRapportEffectifs] = useState<Record<string, number> | null>(null)
  // La base est le périmètre qui fait foi dès que l'exercice s'étale sur plusieurs fichiers.
  const [rapportPerimetre, setRapportPerimetre] = useState<'import' | 'base'>('base')
  // L'onglet Rapports a son propre périmètre (la base par défaut) : il ne dépend pas
  // de l'import sélectionné ailleurs, qui n'a souvent pas d'analyse à lui.
  const [analyseRapports, setAnalyseRapports] = useState<TableauAnalyse | null>(null)
  const [error, setError] = useState<string | null>(null)

  const importsMembres = imports.filter(item => ['tableau', 'personnes_physiques', 'personnes_morales'].includes(item.source_type || 'tableau'))
  const exerciceConnu = exerciceChoisi || stats?.last_exercice || (importsMembres[0] || imports[0])?.exercice || ''
  const exerciceTravail = exerciceConnu || String(new Date().getFullYear())
  const importsExercice = imports.filter(item => item.exercice === exerciceTravail)
  const exercicesProposes = [...new Set([
    exerciceTravail,
    ...imports.map(item => item.exercice),
    String(new Date().getFullYear()),
    String(new Date().getFullYear() - 1),
  ])].sort((a, b) => b.localeCompare(a))
  // Le prochain import : l'exercice de travail, sauf si le formulaire en dit un autre.
  const [exerciceImport, setExerciceImport] = useState(exerciceTravail)
  useEffect(() => { setExerciceImport(exerciceTravail) }, [exerciceTravail])
  const [compareExerciceA, setCompareExerciceA] = useState('')
  const [compareExerciceB, setCompareExerciceB] = useState('')
  const [reportTitle, setReportTitle] = useState('')
  const [reportInstructions, setReportInstructions] = useState('')
  const [pvInstructions, setPvInstructions] = useState('')

  const [reglages, setReglages] = useState<TableauReglages>({
    heures_formation_min: 120,
    age_seuil: 60,
    age_action: 'a_deliberer',
    nouveau_anciennete_ans: 3,
    exempter_nouveaux: true,
  })

  const apiErr = (err: unknown, fallback: string) =>
    err instanceof ApiError ? err.message : fallback

  const loadAll = async () => {
    setLoading(true)
    setError(null)
    try {
      const [, importsData, reportsData] = await Promise.all([
        chargerStats(),
        listTableauImports(),
        listTableauReports().catch(() => []),
      ])
      setImports(importsData)
      setReports(reportsData)
      // Le premier import se choisit selon l'exercice de travail (voir l'effet plus bas).
      if (selectedImport) {
        await loadImportDetails(selectedImport.id)
      }
    } catch (err) {
      setError(apiErr(err, 'Erreur de chargement.'))
    } finally {
      setLoading(false)
    }
  }

  const loadImportDetails = async (importId: number, scope: 'import' | 'base' = 'import') => {
    // L'analyse est relue avec le reste : c'est elle qui dit si le calcul
    // affiché vaut encore, ou s'il a été rendu obsolète depuis.
    const [anomaliesData, analyseData] = await Promise.all([
      listTableauAnomalies({ import_id: importId, scope }).catch(() => []),
      getTableauAnalyse(importId, scope).catch(() => null),
    ])
    setAnomalies(anomaliesData)
    setAnalyse(analyseData)
  }

  const choisirExercice = (valeur: string) => {
    if (valeur === exerciceChoisi) return
    exerciceChoisiRef.current = valeur
    setExerciceChoisi(valeur)
    try { localStorage.setItem(CLE_EXERCICE, valeur) } catch { /* sans effet */ }
    if (valeur !== exerciceTravail) {
      setStats(null)
      setBase(null)
      setBasePage(1)
      setBaseAnalyse(null)
    }
    void chargerStats()
  }

  const handleSelectImport = async (imp: TableauImport) => {
    setSelectedImport(imp)
    setAnalysisScope('import')
    setLoading(true)
    try {
      await loadImportDetails(imp.id, 'import')
    } finally {
      setLoading(false)
    }
  }

  const handleImported = async (importId: number | null) => {
    setError(null)
    await loadAll()
    if (importId != null) {
      const imps = await listTableauImports()
      const imp = imps.find(i => i.id === importId) || null
      if (imp) {
        // L'écran suit l'exercice qui vient d'être importé.
        if (imp.exercice !== exerciceTravail) choisirExercice(imp.exercice)
        setSelectedImport(imp)
        await loadImportDetails(imp.id)
      }
    }
  }

  const handleAnalyse = async (choisi?: TableauImport) => {
    const cible = choisi || selectedImport
    if (!cible) return
    if (choisi) setSelectedImport(choisi)
    setActionLoading('analyse')
    setError(null)
    try {
      const result = await runTableauAnalyse(cible.id)
      setAnalyse(result)
      setAnalysisScope('import')
      await loadImportDetails(cible.id)
      await chargerStats()
      setActiveTab('analyse')
    } catch (err) {
      setError(apiErr(err, "Erreur lors de l'analyse."))
    } finally {
      setActionLoading(null)
    }
  }

  const handleCompare = async () => {
    if (!compareExerciceA.trim() || !compareExerciceB.trim()) {
      setError('Veuillez renseigner les deux exercices à comparer.')
      return
    }
    setActionLoading('compare')
    setError(null)
    try {
      const result = await compareTableauExercices(compareExerciceA.trim(), compareExerciceB.trim())
      setComparison(result)
      setComparisonPage(1)
    } catch (err) {
      setError(apiErr(err, 'Erreur lors de la comparaison.'))
    } finally {
      setActionLoading(null)
    }
  }

  const handleGenerateReport = async (scope: 'import' | 'base' = analysisScope) => {
    if (!selectedImport) return
    setActionLoading('report')
    setError(null)
    try {
      const r = await generateTableauReport({
        import_id: selectedImport.id,
        exercice: selectedImport.exercice,
        scope,
        titre: reportTitle.trim() || `Rapport d'analyse Tableau ${selectedImport.exercice}`,
        instructions: reportInstructions.trim() || undefined,
      })
      setSelectedReport(r)
      setReports(prev => [r, ...prev])
      setActiveTab('rapports')
    } catch (err) {
      setError(apiErr(err, 'Erreur lors de la génération du rapport.'))
    } finally {
      setActionLoading(null)
    }
  }

  const handleGeneratePV = async (scope: 'import' | 'base' = analysisScope) => {
    if (!selectedImport) return
    setActionLoading('pv')
    setError(null)
    try {
      const r = await generateTableauPV({
        import_id: selectedImport.id,
        exercice: selectedImport.exercice,
        scope,
        instructions: pvInstructions.trim() || undefined,
      })
      setSelectedReport(r)
      setReports(prev => [r, ...prev])
      setActiveTab('rapports')
      // Le PV se diffuse en PDF : il part aussitôt, le texte reste consultable à l'écran.
      await downloadTableauReportPdf(r).catch(err => setError(apiErr(err, "PV enregistré, mais son PDF n'a pas pu être téléchargé : réessayez avec « Télécharger le PDF ».")))
    } catch (err) {
      setError(apiErr(err, 'Erreur lors de la génération du PV.'))
    } finally {
      setActionLoading(null)
    }
  }

  const handleSaveReglages = async () => {
    if (!selectedImport) return
    setActionLoading('reglages')
    setError(null)
    try {
      await updateTableauReglages(selectedImport.id, reglages)
      // Les réglages sont ceux du conseil, communs à tous les exercices : recalculer le même périmètre.
      if (analysisScope === 'base') {
        const result = await runTableauAnalyseBase(selectedImport.exercice)
        setAnalyse(result.analyses[0] || null)
        setAnomalies(await listTableauAnomalies({ import_id: selectedImport.id, scope: 'base' }))
      } else {
        const result = await runTableauAnalyse(selectedImport.id)
        setAnalyse(result)
        await loadImportDetails(selectedImport.id)
      }
    } catch (err) {
      setError(apiErr(err, 'Erreur lors de l\'enregistrement des réglages.'))
    } finally {
      setActionLoading(null)
    }
  }

  const handleExportTableau = async () => {
    if (!selectedImport) return
    setActionLoading('export-xlsx')
    setError(null)
    try {
      await downloadTableauExport(selectedImport.id, analysisScope)
    } catch (err) {
      setError(apiErr(err, 'Erreur lors de l\'export du tableau.'))
    } finally {
      setActionLoading(null)
    }
  }

  // Les sociétés n'ont pas d'heures de formation : le détail Forco ne les concerne pas.
  const rapportSansFormation = rapportPersonne === 'morale' || rapportCategorie === 'Société'

  const handleRapportComplet = async (format: 'pdf' | 'xlsx') => {
    if (!selectedImport) return
    setActionLoading(`rapport-${format}`)
    setError(null)
    try {
      await downloadTableauRapportComplet(selectedImport.id, {
        format,
        scope: rapportPerimetre,
        exercice: selectedImport.exercice,
        categorie: rapportCategorie || undefined,
        formation: rapportFormation,
        personne: rapportPersonne,
        actif: rapportActif,
        definitif: rapportDefinitif,
        detailsForco: format === 'xlsx' && rapportDetailsForco && !rapportSansFormation,
      })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Erreur lors de la génération du rapport complet.')
    } finally {
      setActionLoading(null)
    }
  }

  const handleReportPdf = async (report: TableauReport) => {
    setActionLoading(`pdf-${report.id}`)
    setError(null)
    try {
      await downloadTableauReportPdf(report)
    } catch (err) {
      setError(apiErr(err, 'Erreur lors de la génération du PDF.'))
    } finally {
      setActionLoading(null)
    }
  }

  const handleExport = () => {
    if (!selectedReport?.contenu) return
    const blob = new Blob([selectedReport.contenu], { type: 'text/plain;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${selectedReport.titre.replace(/\s+/g, '_')}.txt`
    a.click()
    URL.revokeObjectURL(url)
  }

  useEffect(() => { void loadAll() }, [])

  // Analyse, rapports et règles portent sur un import de l'exercice de travail :
  // changer d'exercice en change, ou n'en laisse aucun s'il n'y en a pas.
  useEffect(() => {
    if (!imports.length || selectedImport?.exercice === exerciceTravail) return
    const imp = imports.find(item => item.exercice === exerciceTravail)
    if (imp) {
      void handleSelectImport(imp)
      return
    }
    setSelectedImport(null)
    setAnomalies([])
    setAnalyse(null)
    setAnalyseRapports(null)
  // eslint-disable-next-line react-hooks/exhaustive-deps -- handleSelectImport est recréé à chaque rendu
  }, [imports, exerciceTravail, selectedImport?.exercice])

  useEffect(() => {
    if (activeTab !== 'rapports' || !selectedImport) return
    let annule = false
    getTableauBase({
      exercice: selectedImport.exercice, personne: rapportPersonne === 'toutes' ? undefined : rapportPersonne,
      categorie: rapportCategorie || undefined, limit: 1,
    })
      .then(valeur => { if (!annule) setRapportEffectifs(valeur.effectifs_situation ?? null) })
      .catch(() => { if (!annule) setRapportEffectifs(null) })
    return () => { annule = true }
  }, [activeTab, selectedImport?.id, selectedImport?.exercice, rapportPersonne, rapportCategorie])

  useEffect(() => {
    if (activeTab !== 'rapports' || !selectedImport) return
    let annule = false
    getTableauAnalyse(selectedImport.id, rapportPerimetre)
      .then(valeur => { if (!annule) setAnalyseRapports(valeur) })
      .catch(() => { if (!annule) setAnalyseRapports(null) })
    return () => { annule = true }
    // `analyse` : une analyse relancée depuis cet onglet se relit aussitôt.
  }, [activeTab, selectedImport?.id, rapportPerimetre, analyse])

  // Les règles en vigueur se lisent sur le serveur : les valeurs par défaut du
  // code ne disent pas ce qui gouverne l'exercice.
  useEffect(() => {
    if (!selectedImport) return
    let annule = false
    getTableauReglages(selectedImport.id)
      .then(valeurs => { if (!annule && valeurs) setReglages(valeurs) })
      .catch(() => undefined)
    return () => { annule = true }
  }, [selectedImport?.id])

  // Le journal ne se charge qu'à l'ouverture de son écran : il n'entre dans
  // aucun autre calcul de la page.
  useEffect(() => {
    if (activeTab !== 'journal' || !canViewAudit) return
    let annule = false
    setJournalLoading(true)
    listTableauAudit({ limit: 100 })
      .then(entrees => { if (!annule) setJournal(entrees) })
      .catch(() => { if (!annule) setJournal([]) })
      .finally(() => { if (!annule) setJournalLoading(false) })
    return () => { annule = true }
  }, [activeTab, canViewAudit])

  const anomaliesHigh = anomalies.filter(a => a.gravite === 'high')
  const anomaliesMedium = anomalies.filter(a => a.gravite === 'medium')
  const anomaliesLow = anomalies.filter(a => a.gravite === 'low')

  const exerciceBaseDemande = exerciceChoisi || (baseNational ? exerciceConnu : '')
  useEffect(() => {
    if (activeTab !== 'base') return
    let annule = false
    setBaseLoading(true)
    setBaseError(null)
    getTableauBase({
      // Sans choix, le serveur décide ; à l'échelle nationale, on garde l'exercice affiché.
      exercice: exerciceBaseDemande || undefined,
      national: baseNational,
      q: baseSearchDiffere || undefined,
      categorie: baseCategorie || undefined,
      organisationId: baseOrganisationId ? Number(baseOrganisationId) : undefined,
      personne: basePersonne || undefined,
      province: baseProvince || undefined,
      sexe: baseSexe || undefined,
      anciennete: baseAnciennete || undefined,
      actif: baseActif || undefined,
      situation: baseSituation,
      regles: baseRegles,
      limit: basePageSize,
      offset: (basePage - 1) * basePageSize,
    })
      .then(data => {
        if (annule) return
        // L'exercice trouvé n'est pas recopié dans le champ : il s'y verrait
        // comme une saisie, et relancerait aussitôt la même requête.
        setBase(data)
      })
      .catch((error: any) => {
        if (annule) return
        setBase(null)
        setBaseError(error?.message || 'Impossible de charger la base du Tableau.')
      })
      .finally(() => { if (!annule) setBaseLoading(false) })
    return () => { annule = true }
  // eslint-disable-next-line react-hooks/exhaustive-deps -- baseRegles suivi par sa clé
  }, [activeTab, baseNational, exerciceBaseDemande, baseSearchDiffere, baseCategorie, baseOrganisationId, basePersonne, baseProvince, baseSexe, baseAnciennete, baseActif, baseSituation, baseReglesCle, basePage, basePageSize, baseRefresh])

  // Date du dernier relevé envoyé, sous le bouton de chaque membre.
  const exerciceBase = base?.exercice || ''
  useEffect(() => {
    if (!canNotify || baseNational || !exerciceBase) {
      setDerniersReleves({})
      return
    }
    let annule = false
    getTableauDerniersReleves(exerciceBase)
      .then(data => { if (!annule) setDerniersReleves(data) })
      .catch(() => { if (!annule) setDerniersReleves({}) })
    return () => { annule = true }
  }, [canNotify, baseNational, exerciceBase, relevesRefresh])
  // « Tous les membres du filtre » vaut pour le filtre affiché : il tombe dès qu'il change.
  useEffect(() => {
    setSelectionFiltre(false)
  }, [exerciceBaseDemande, baseSearchDiffere, baseCategorie, basePersonne, baseProvince, baseSexe, baseAnciennete, baseActif, baseSituation, baseReglesCle])
  // Les membres cochés l'ont été devant la situation d'un exercice : un autre
  // exercice affiché, et la sélection tombe (le lot partirait pour celui-ci).
  useEffect(() => {
    setSelectionReleves(new Map())
  }, [exerciceBase, baseNational])
  const selectionPossible = (canNotify || canDecide) && !baseNational
  // « En exercice (403) » : l'effectif de chaque choix, les autres filtres appliqués.
  const avecEffectif = (valeur: string, libelle: string) => {
    const effectif = base?.effectifs_situation?.[valeur]
    return effectif === undefined ? libelle : `${libelle} (${effectif})`
  }
  // Les valeurs par défaut (personne physique, en exercice) ne comptent pas comme des filtres posés.
  const filtresBaseActifs = [
    baseSearch, baseCategorie, baseProvince, baseSexe, baseAnciennete,
    basePersonne !== BASE_PERSONNE_DEFAUT,
    baseSituation !== 'en_exercice' || baseActif !== BASE_ACTIF_DEFAUT,
    ...Object.values(baseRegles),
  ].filter(Boolean).length
  const effacerFiltresBase = () => {
    setBaseSearch('')
    setBaseCategorie('')
    setBasePersonne(BASE_PERSONNE_DEFAUT)
    setBaseProvince('')
    setBaseSexe('')
    setBaseAnciennete('')
    setBaseActif(BASE_ACTIF_DEFAUT)
    setBaseSituation('en_exercice')
    setBaseRegles({})
    setBasePage(1)
  }
  const cleNumero = (numero: string) => numero.trim().toUpperCase().replace(/\s+/g, '')
  const basculerSelection = (membres: MembreCoche[], coche: boolean) => {
    setSelectionReleves(courante => {
      const suivante = new Map(courante)
      for (const { numero, nom, categorie } of membres) {
        if (coche) suivante.set(cleNumero(numero), { nom, categorie })
        else suivante.delete(cleNumero(numero))
      }
      return suivante
    })
  }
  const selectionnablesPage: MembreCoche[] = base
    ? [
        ...base.dossiers.filter(d => d.numero_ordre && !d.sortie).map(d => ({ numero: cleNumero(d.numero_ordre!), nom: nomComplet(d.nom, d.prenom), categorie: d.categorie })),
        ...base.membres_a_completer.filter(m => m.numero_ordre && !m.sortie).map(m => ({ numero: cleNumero(m.numero_ordre!), nom: m.nom, categorie: m.categorie })),
      ]
    : []
  const pageEntierementCochee = selectionnablesPage.length > 0 && selectionnablesPage.every(m => selectionReleves.has(m.numero))
  const libelleSelection = selectionFiltre
    ? `Tous les membres du filtre (${base?.total_membres ?? 0})`
    : `${selectionReleves.size} membre(s) sélectionné(s)`
  const filtresReleves = {
    q: baseSearchDiffere || undefined,
    categorie: baseCategorie || undefined,
    personne: basePersonne || undefined,
    province: baseProvince || undefined,
    sexe: baseSexe || undefined,
    anciennete: baseAnciennete || undefined,
    actif: baseActif === '' ? undefined
      : baseActif === 'inconnu' || baseActif === 'retour' || baseActif === 'sans_retour'
        ? baseActif as 'inconnu' | 'retour' | 'sans_retour'
      : baseActif === 'true',
    situation: baseSituation,
    ...Object.fromEntries(Object.entries(baseRegles).filter(([, valeur]) => valeur)),
  }
  // Catégorie commune à la sélection : elle choisit les motifs et les critères proposés au lot.
  const categoriesCochees = selectionFiltre
    ? (baseCategorie ? [baseCategorie] : basePersonne === 'morale' ? ['Société'] : [])
    : [...new Set([...selectionReleves.values()].map(m => (m.categorie === 'SEC' ? 'Société' : m.categorie)))]
  const categorieLot = categoriesCochees.length === 1 ? categoriesCochees[0] : ''
  const ligneCochee = (numero: string | null | undefined) =>
    selectionPossible && !!numero && (selectionFiltre || selectionReleves.has(cleNumero(numero)))
  const caseSelection = (numero: string | null | undefined, nom: string, sortie: TableauSortie | null | undefined, categorie: string) => (
    <td style={{ ...baseTdStyle, width: '28px' }}>
      {numero && !sortie && (
        <input
          type="checkbox"
          checked={ligneCochee(numero)}
          disabled={selectionFiltre}
          onChange={event => basculerSelection([{ numero, nom, categorie }], event.target.checked)}
          aria-label={`Sélectionner ${nom}`}
        />
      )}
    </td>
  )
  const dernierReleve = (numero: string | null | undefined) =>
    numero ? derniersReleves[cleNumero(numero)] : undefined

  useEffect(() => {
    setBasePage(1)
  }, [baseNational, exerciceBaseDemande, baseSearchDiffere, baseCategorie, baseOrganisationId, basePersonne, baseProvince, baseSexe, baseAnciennete, baseActif, baseSituation, baseReglesCle, basePageSize])

  // Une condition que la catégorie choisie n'exige pas ne filtre plus rien.
  useEffect(() => {
    setBaseRegles(courant => {
      const permis = new Set(conditionsActives(baseCategorie, reglages))
      const suivant: FiltresRegles = { conclusion: courant.conclusion }
      for (const critere of ['cotisation', 'formation', 'assurance', 'chiffre_affaires', 'gerant'] as const) {
        if (permis.has(critere) && courant[critere]) (suivant as Record<string, string>)[critere] = courant[critere] as string
      }
      return JSON.stringify(suivant) === JSON.stringify(courant) ? courant : suivant
    })
  }, [baseCategorie, reglages])

  const handleBaseAnalyse = async () => {
    if (!base?.exercice) return
    setActionLoading('analyse-base')
    setBaseAnalyse(null)
    try {
      const result = await runTableauAnalyseBase(base.exercice, baseNational)
      // Une analyse nationale n'est pas tout ou rien : on nomme les conseils
      // en échec plutôt que d'annoncer un succès global qui n'en est pas un.
      const echecs = result.resultats.filter(item => item.status === 'erreur')
      setBaseAnalyse([
        `${result.total_dossiers} membre(s) analysé(s) dans ${result.analyses_count} conseil(s).`,
        echecs.length
          ? `${echecs.length} conseil(s) en échec, sans effet sur les autres : ${echecs
              .map(item => `${item.organisation_nom || `#${item.organisation_id}`} (${item.detail || 'erreur'})`)
              .join(' ; ')}`
          : '',
      ].filter(Boolean).join(' '))
      if (!baseNational && result.analyses[0]) {
        setAnalyse(result.analyses[0])
        setAnalysisScope('base')
        const imp = imports.find(item => item.id === result.analyses[0].import_id)
        if (imp) {
          setSelectedImport(imp)
          const anomaliesData = await listTableauAnomalies({ import_id: imp.id, scope: 'base' })
          setAnomalies(anomaliesData)
        }
      }
      setBaseRefresh(value => value + 1)
      await chargerStats()
    } catch (err) {
      setBaseAnalyse(apiErr(err, "L'analyse de la base a échoué."))
    } finally {
      setActionLoading(null)
    }
  }

  const openCorrection = (dossier: TableauDossier) => {
    setCorrectionDossier(dossier)
    setCorrectionForm({
      numero_ordre: dossier.numero_ordre || '',
      nom: dossier.nom,
      categorie: dossier.categorie,
      email: dossier.email || '',
      telephone: dossier.telephone || '',
      cotisation: '',
      assurance: '',
      motif: '',
    })
  }

  const handleCorrection = async () => {
    if (!correctionDossier || correctionForm.motif.trim().length < 3) return
    setActionLoading('correction')
    setBaseError(null)
    try {
      const changes: Record<string, unknown> = {}
      const clearFields: string[] = []
      for (const field of ['numero_ordre', 'nom', 'categorie', 'email', 'telephone'] as const) {
        const next = correctionForm[field].trim()
        const previous = String(correctionDossier[field] || '')
        if (!next && previous && (field === 'email' || field === 'telephone' || field === 'numero_ordre')) {
          clearFields.push(field)
        } else if (next !== previous) {
          changes[field] = next
        }
      }
      for (const [field, value] of [['cotisation_payee', correctionForm.cotisation], ['assurance', correctionForm.assurance]] as const) {
        if (value === 'clear') clearFields.push(field)
        else if (value === 'true' || value === 'false') changes[field] = value === 'true'
      }
      await correctTableauDossier(correctionDossier.id, {
        changes,
        clear_fields: clearFields,
        motif: correctionForm.motif.trim(),
      })
      setCorrectionDossier(null)
      setBaseRefresh(value => value + 1)
      // La correction rend l'analyse obsolète : on la relit pour l'annoncer,
      // plutôt que de la masquer comme si elle n'avait jamais existé.
      if (selectedImport) await loadImportDetails(selectedImport.id, analysisScope)
      await chargerStats()
    } catch (err) {
      setBaseError(apiErr(err, 'La correction a échoué.'))
    } finally {
      setActionLoading(null)
    }
  }

  // Une analyse ne vaut que si elle est à jour : le backend refuse export, rapport
  // et PV dès qu'elle est marquée obsolète.
  const exercicesConnus = [...new Set(imports.map(item => item.exercice))]
  const analyseObsolete = analyse?.status === 'stale'
  const analysePrete = analyse?.status === 'completed'
  const categoriesCorrection = correctionDossier && correctionDossier.categorie
    && !(TABLEAU_CATEGORIES as readonly string[]).includes(correctionDossier.categorie)
    ? [correctionDossier.categorie, ...TABLEAU_CATEGORIES]
    : [...TABLEAU_CATEGORIES]
  const relancerAnalyse = canAnalyze && selectedImport
    ? () => void (analysisScope === 'base' ? handleBaseAnalyse() : handleAnalyse())
    : undefined
  // Depuis l'onglet Rapports : analyse du périmètre choisi pour le conseil, sans quitter l'onglet.
  const analyserPerimetreRapports = async () => {
    if (!selectedImport) return
    setActionLoading('analyse')
    setError(null)
    try {
      if (rapportPerimetre === 'base') {
        const result = await runTableauAnalyseBase(selectedImport.exercice, false)
        const echec = result.resultats.find(item => item.status === 'erreur')
        if (echec) throw new Error(echec.detail || "L'analyse de la base a échoué.")
      } else {
        await runTableauAnalyse(selectedImport.id)
      }
      setAnalyseRapports(await getTableauAnalyse(selectedImport.id, rapportPerimetre))
      setBaseRefresh(value => value + 1)
      await chargerStats()
    } catch (err) {
      setError(apiErr(err, "L'analyse a échoué."))
    } finally {
      setActionLoading(null)
    }
  }
  const relancerAnalyseRapports = canAnalyze && selectedImport ? () => void analyserPerimetreRapports() : undefined
  const analyseRapportsPrete = analyseRapports?.status === 'completed'

  const nhvMinimum = reglages.heures_formation_min ?? 120
  /** Le minimum d'heures de la catégorie, à défaut le minimum général. */
  const nhvMinimumDe = (categorie: string | null | undefined): number =>
    (categorie ? reglages.definitions_par_categorie?.[categorie]?.heures_formation_min : undefined) ?? nhvMinimum
  /** Une tranche « de … à … heures » compte-t-elle pour la catégorie ? */
  const trancheNhvReglee = (categorie: string | null | undefined): boolean => {
    const definition = categorie ? reglages.definitions_par_categorie?.[categorie] : undefined
    return definition?.formation_tranche_de != null && definition.formation_tranche_action !== 'aucune'
  }
  // Hooks avant tout retour anticipé : le cadre n'existe qu'une fois la base chargée.
  useEnteteFlottant(baseCadreRef, baseEnteteRef, activeTab === 'base' && !!base && base.total_membres > 0)
  const colonnesVue = (COLONNES_BASE_PAR_CATEGORIE[baseCategorie] || COLONNES_BASE_DEFAUT).filter(colonne => {
    if (colonne === 'conseil') return !!base?.national
    if (colonne === 'action') return (canCorrect || canNotify) && !baseNational
    return true
  })
  const colonnesMasquables = colonnesVue.filter(colonne => !COLONNES_BASE_FIXES.includes(colonne))
  const colonnesBase = colonnesVue.filter(colonne => !colonnesMasquees.includes(colonne))
  const nbColonnesMasquees = colonnesVue.length - colonnesBase.length
  const libelleColonneBase = (colonne: ColonneBase) =>
    LIBELLES_BASE_PAR_CATEGORIE[baseCategorie]?.[colonne] ?? LIBELLES_COLONNES_BASE[colonne]
  /** Toutes les actions d'une ligne de la Base, dans le menu « … » ; la date du dernier relevé reste visible. */
  const celluleActions = (
    membre: {
      numero_ordre: string | null
      nom: string
      categorie: string
      conclusion?: string | null
      actif?: boolean | null
      sortie?: TableauSortie | null
      deliberation?: TableauDeliberation | null
      regle_deliberation?: TableauDossier['regle_deliberation']
    },
    dossier?: TableauDossier,
  ) => {
    const numero = membre.numero_ordre
    const morale = membre.categorie === 'Société' || membre.categorie === 'SEC'
    const sansNumero = numero ? undefined : "Sans N° d'ordre : corrigez-le d'abord"
    const dernier = dernierReleve(numero)
    const designation = { numero_ordre: numero, nom: membre.nom, categorie: membre.categorie }
    const items: ActionLigne[] = []
    if (dossier && canCorrect) {
      items.push({ cle: 'corriger', libelle: 'Corriger le dossier', icone: <Pencil size={15} />, onSelect: () => openCorrection(dossier) })
    } else if (canCorrect) {
      items.push({
        cle: 'modifier',
        libelle: 'Modifier les informations',
        icone: <Pencil size={15} />,
        onSelect: () => setCorrectionMembre(designation),
        disabled: !numero,
        description: sansNumero ?? "Nom, contacts, catégorie… sauf le N° d'ordre",
      })
    }
    if (canNotify && !membre.sortie) {
      items.push({
        cle: 'releve',
        libelle: 'Envoyer sa situation',
        icone: <Send size={15} />,
        onSelect: () => { if (numero) setReleveMembre({ numero_ordre: numero, nom: membre.nom }) },
        disabled: !numero,
        description: sansNumero ?? (dernier ? `Dernier envoi le ${new Date(dernier.date).toLocaleDateString('fr-FR')}` : undefined),
      })
    }
    if (canDecide && !membre.sortie) {
      items.push({
        cle: 'deliberer',
        libelle: membre.deliberation
          ? 'Revoir la délibération'
          : membre.conclusion === 'INSCRIT' ? 'Délibérer : retirer du Tableau' : 'Délibérer : déclarer en règle',
        icone: <Gavel size={15} />,
        onSelect: () => setDeliberationMembre(designation),
        disabled: !numero,
        description: sansNumero ?? (membre.deliberation ? `Délibéré : ${libelleConclusion(membre.deliberation.conclusion)}` : undefined),
      })
    }
    if (canCorrect && !membre.sortie) {
      const inactif = membre.actif === false
      items.push({
        cle: 'statut-actif',
        libelle: inactif
          ? (morale ? 'Réactiver la société' : 'Remettre le membre en exercice')
          : (morale ? 'Déclarer la société inactive' : 'Déclarer le membre inactif'),
        icone: inactif ? <Power size={15} /> : <PowerOff size={15} />,
        onSelect: () => setStatutActifMembre(designation),
        disabled: !numero,
        description: sansNumero,
      })
    }
    if (canCorrect && numero && !membre.sortie) {
      items.push({
        cle: 'transfert',
        libelle: morale ? 'Transférer la société vers un autre conseil' : 'Transférer vers un autre conseil',
        icone: <ArrowLeftRight size={15} />,
        // L'onglet Transferts s'ouvre avec le membre déjà rempli, au départ de ce conseil.
        onSelect: () => navigate(`${CHEMINS.transferts}?${new URLSearchParams({
          numero, nom: membre.nom || '', categorie: membre.categorie || '',
        })}`),
        description: 'Le membre change de conseil',
      })
    }
    if (canCorrect && membre.sortie?.situation === 'TRANSFERE') {
      items.push({
        cle: 'sortie',
        libelle: 'Transféré : voir le transfert',
        icone: <UserX size={15} />,
        onSelect: () => setActiveTab('transferts'),
        description: membre.sortie.libelle,
      })
    } else if (canCorrect) {
      items.push({
        cle: 'sortie',
        libelle: membre.sortie
          ? 'Modifier la sortie du Tableau'
          : morale ? "Déclarer que la société a cessé d'exister" : 'Déclarer une sortie du Tableau',
        icone: <UserX size={15} />,
        onSelect: () => setSortieMembre({ ...designation, sortie: membre.sortie }),
        disabled: !numero,
        description: sansNumero ?? (membre.sortie ? undefined : morale ? 'Dissolution, fusion, radiation' : 'Décès, démission, radiation, omission'),
        // Une sortie retire le membre du Tableau : à part, en rouge, comme les actions graves ailleurs.
        destructive: !membre.sortie,
      })
    }
    // « Pourquoi ? » sur ce qui demande une explication : pas en règle, ou en règle par décision.
    const aExpliquer = !!numero && !membre.sortie && (
      membre.conclusion !== 'INSCRIT' || !!membre.deliberation || !!membre.regle_deliberation
    )
    return (
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
        {aExpliquer && (
          <button
            type="button"
            onClick={() => setExplicationMembre({ designation, dossier })}
            title={membre.conclusion === 'INSCRIT' ? 'Pourquoi en règle ?' : 'Pourquoi pas en règle ?'}
            aria-label={`Pourquoi cette conclusion pour ${membre.nom}`}
            className={styles.boutonPourquoi}
            style={{ '--pourquoi': couleurPourquoi(membre.conclusion) } as React.CSSProperties}
          >
            <CircleHelp size={17} strokeWidth={2.25} aria-hidden="true" />
          </button>
        )}
        <RowActionsMenu
          items={items}
          libelle={`Actions pour ${membre.nom}`}
          vertical
          teinte
          // La date du dernier envoi : un point discret, le détail au survol et dans le menu.
          pastille={dernier && !membre.sortie ? `relevé envoyé le ${new Date(dernier.date).toLocaleDateString('fr-FR')}` : undefined}
        />
      </span>
    )
  }

  const cellulesBase = (ligne: {
    rang: number
    numero_ordre: string | null
    nom: string
    prenom: string | null
    signalements?: string[]
    organisation: string
    categorie: string
    province: string | null | undefined
    sexe: string | null
    actif: boolean | null
    statut_actif?: TableauStatutActif | null
    telephone: string | null
    email: string | null
    cabinet: string | null
    nif: string | null
    chiffre_affaires: React.ReactNode
    raison_sociale: string | null | undefined
    associe_gerant: string | null | undefined
    gerant_situation?: SituationGerant | null
    maitre_stage?: string | null
    date_debut_stage?: string | null
    anciennete: string | null | undefined
    annee_inscription: number | null
    nhv: number | null
    formation_etat?: string | null
    formation_minimum?: number | null
    formation_tranche?: TrancheFormationAction | null
    annee_retour?: number | null
    cotisation: React.ReactNode
    assurance: boolean | null
    conclusion: React.ReactNode
    date_situation: string | null | undefined
    source_file_name: string | null | undefined
    corrections?: Record<string, TableauCorrectionChamp>
    deliberation?: TableauDeliberation | null
    regle_deliberation?: TableauDossier['regle_deliberation']
    formation_detail?: TableauFormationDetail | null
    action: React.ReactNode
  }): Record<ColonneBase, React.ReactNode> => {
    // Critère visé par une délibération : une mention grise sous la valeur, le détail au survol.
    // Sans critère coché, la décision porte sur toute la situation : chaque colonne le rappelle.
    const delibere = (critere: CritereTableau) => {
      const deliberation = ligne.deliberation
      const regle = ligne.regle_deliberation
      if (!deliberation && regle?.critere === critere) {
        return (
          <span style={{ display: 'block', fontSize: '11px', color: '#6b7280', fontWeight: 400 }}
            title={`Délibéré par la commission : ${regle.libelle}`}>
            (délibéré par la commission)
          </span>
        )
      }
      if (!deliberation) return null
      if (deliberation.criteres.length && !deliberation.criteres.includes(critere)) return null
      const mention = deliberation.conclusion === 'INSCRIT'
        ? (deliberation.portee === 'derogation' ? 'dérogation' : deliberation.portee === 'justifiee' ? 'justifié par délibération' : 'délibéré')
        : deliberation.conclusion === 'NON INSCRIT' ? 'retenu par délibération' : 'à délibérer'
      return (
        <span style={{ display: 'block', fontSize: '11px', color: '#6b7280', fontWeight: 400 }} title={deliberation.libelle}>
          ({mention})
        </span>
      )
    }
    // Valeur corrigée à la main : signalée sous la valeur, le détail au survol.
    const corrige = (champ: string) => {
      const correction = ligne.corrections?.[champ]
      if (!correction?.applique) return null
      const detail = `Corrigé le ${new Date(correction.le).toLocaleDateString('fr-FR')}${correction.par ? ` par ${correction.par}` : ''} : ${correction.motif}\nFichier : ${correction.valeur_fichier || 'vide'}`
      return <span title={detail} style={{ display: 'block', fontSize: '11px', color: '#1f6b5c' }}>corrigé</span>
    }
    // La condition « associé gérant en règle » est exigée : où en est le gérant, le détail au survol.
    const gerant = ligne.gerant_situation
    const situationGerant = gerant && (
      <span
        title={gerant.libelle}
        style={{ display: 'block', fontSize: '11px', fontWeight: 600, color: gerant.etat === 'en_regle' ? '#166534' : gerant.etat === 'non_en_regle' ? '#991b1b' : '#92400e' }}
      >
        {OPTIONS_FILTRE.gerant.options.find(([valeur]) => valeur === gerant.etat)?.[1]}
      </span>
    )
    const aCompleter = <span style={{ color: '#b91c1c' }}>à compléter</span>
    const sansObjet = nhvSansObjet(ligne.categorie, ligne.anciennete)
    const minimumNhv = ligne.formation_minimum ?? nhvMinimumDe(ligne.categorie)
    const heures = sansObjet
      ? <td style={{ ...baseTdStyle, color: '#9ca3af' }} title="Heures non applicables">{sansObjet}</td>
      : <td
          style={{ ...baseTdStyle, ...styleNhv(ligne.nhv, minimumNhv, {
            etat: ligne.formation_etat, tranche: ligne.formation_tranche, trancheReglee: trancheNhvReglee(ligne.categorie),
          }) }}
          title={[`Minimum ${minimumNhv} h`, ligne.formation_tranche ? LIBELLE_TRANCHE_NHV[ligne.formation_tranche] : ''].filter(Boolean).join(' — ')}
        >{nhvRetenu(ligne.nhv, ligne.formation_detail)}{delibere('formation')}</td>
    const signale = !!ligne.signalements?.length
    return {
      rang: <td style={{ ...baseTdStyle, color: '#6b7280' }}>{ligne.rang}</td>,
      numero_ordre: <td style={baseTdStyle}>{ligne.numero_ordre || aCompleter}</td>,
      nom: (
        <td style={baseTdStyle}>
          {ligne.nom ? nomComplet(ligne.nom, ligne.prenom) : aCompleter}
          {corrige('nom')}
          {signale && <div style={{ color: '#991b1b', fontSize: '12px' }}>{ligne.signalements!.join(' ; ')}</div>}
        </td>
      ),
      conseil: <td style={baseTdStyle}>{ligne.organisation}</td>,
      categorie: <td style={baseTdStyle}>{ligne.categorie}{corrige('categorie')}</td>,
      province: <td style={baseTdStyle}>{ligne.province || '—'}{corrige('province')}</td>,
      sexe: <td style={baseTdStyle}>{ligne.sexe || '—'}{corrige('sexe')}</td>,
      actif: (
        <td style={baseTdStyle} title={ligne.statut_actif?.libelle}>
          {/* Revenu cette année : inactif dans le fichier, mais compté en exercice. */}
          {ligne.actif === false && ligne.annee_retour != null && String(ligne.annee_retour) === base?.exercice
            ? <span style={{ color: '#1d4ed8', fontWeight: 600 }} title={`Inactif, revenu au Tableau en ${ligne.annee_retour} : cotisation soldée`}>De retour</span>
            : booleanStatus(ligne.actif)}
          {ligne.statut_actif && <span style={{ display: 'block', fontSize: '11px', color: '#6b7280' }}>déclaré</span>}
        </td>
      ),
      telephone: (
        <td style={{ ...baseTdStyle, whiteSpace: 'nowrap' }}>
          {ligne.telephone ? <a href={`tel:${ligne.telephone.replace(/[^\d+]/g, '')}`}>{ligne.telephone}</a> : '—'}
          {corrige('telephone')}
        </td>
      ),
      email: <td style={baseTdStyle}>{ligne.email ? <a href={`mailto:${ligne.email}`}>{ligne.email}</a> : '—'}{corrige('email')}</td>,
      cabinet: <td style={baseTdStyle}>{ligne.cabinet || '—'}{corrige('cabinet')}</td>,
      nif: <td style={{ ...baseTdStyle, whiteSpace: 'nowrap' }}>{ligne.nif || '—'}{corrige('nif')}</td>,
      chiffre_affaires: <td style={baseTdStyle}>{ligne.chiffre_affaires}{delibere('chiffre_affaires')}</td>,
      raison_sociale: <td style={baseTdStyle}>{ligne.raison_sociale || '—'}{corrige('raison_sociale')}</td>,
      associe_gerant: <td style={baseTdStyle}>{ligne.associe_gerant || '—'}{situationGerant}{corrige('associe_gerant')}{delibere('gerant')}</td>,
      maitre_stage: <td style={baseTdStyle}>{ligne.maitre_stage || '—'}</td>,
      debut_stage: (
        <td style={{ ...baseTdStyle, whiteSpace: 'nowrap' }}>
          {ligne.date_debut_stage ? formatDateCourte(ligne.date_debut_stage) : '—'}
        </td>
      ),
      annee_stage: (() => {
        const annee = anneeDeStage(ligne.date_debut_stage)
        return (
          <td
            style={{ ...baseTdStyle, whiteSpace: 'nowrap', ...(annee?.terme ? { color: '#92400e', fontWeight: 600 } : {}) }}
            title={annee?.terme ? `Stage de ${DUREE_STAGE_ANNEES} ans accompli : en attente d'inscription au Tableau` : undefined}
          >
            {annee?.label || '—'}
          </td>
        )
      })(),
      anciennete: (
        <td style={baseTdStyle}>
          {ligne.anciennete || '—'}
          {ligne.annee_inscription != null && ligne.anciennete !== 'À vérifier' && (
            <div style={{ color: '#6b7280', fontSize: '12px' }}>inscrit en {ligne.annee_inscription}</div>
          )}
          {ligne.annee_retour != null && (
            <div style={{ color: '#1f6b5c', fontSize: '12px', fontWeight: 600 }}
              title="Formation jugée depuis le retour (réglage « De retour »)">de retour en {ligne.annee_retour}</div>
          )}
        </td>
      ),
      nhv: heures,
      formation: heures,
      cotisation: <td style={baseTdStyle}>{ligne.cotisation}{delibere('cotisation')}</td>,
      assurance: <td style={baseTdStyle}>{booleanStatus(ligne.assurance)}{delibere('assurance')}</td>,
      conclusion: <td style={baseTdStyle}>{ligne.conclusion}</td>,
      situation: (
        <td style={{ ...baseTdStyle, whiteSpace: 'nowrap' }} title={ligne.source_file_name || undefined}>
          {ligne.date_situation ? new Date(`${ligne.date_situation}T00:00:00`).toLocaleDateString('fr-FR') : '—'}
        </td>
      ),
      action: <td style={baseTdStyle} className={styles.baseActionCell}>{ligne.action}</td>,
    }
  }
  const baseTotalPages = Math.max(1, Math.ceil((base?.total_membres || 0) / basePageSize))
  const baseImport = imports.find(item => item.id === base?.analysis_import_id) || null
  const comparisonTotalPages = Math.max(1, Math.ceil((comparison?.details.length || 0) / comparisonPageSize))
  const comparisonDetailsAffiches = (comparison?.details || []).slice(
    (comparisonPage - 1) * comparisonPageSize,
    comparisonPage * comparisonPageSize,
  )

  return (
    <div className={styles.page}>
      {canUseAssistant && <TableauAssistantChat />}

      <div className={styles.controlPanel}>
        <div className={styles.topRow}>
          <div>
            <div className={styles.breadcrumb}>Tableau de l'Ordre</div>
            <h1 className={styles.title}>
              <span className={styles.iconBox}><Table2 size={19} /></span>
              {TITRES[activeTab]}
            </h1>
          </div>
          <div className={styles.actions}>
            <label className={styles.choixExercice}>
              <span>Exercice</span>
              <select
                value={exerciceTravail}
                onChange={event => choisirExercice(event.target.value)}
                title="Exercice de travail, commun à tous les onglets du Tableau et retenu sur ce poste"
              >
                {exercicesProposes.map(ex => <option key={ex} value={ex}>{libelleExercice(ex)}</option>)}
              </select>
            </label>
            <BackButton fallback="/tableau" />
            <button type="button" className={styles.secondaryButton} onClick={() => void loadAll()} disabled={loading}>
              <RefreshCw size={15} />
              Actualiser
            </button>
          </div>
        </div>

      </div>

      <div className={styles.content}>
        {error && (
          <div className={styles.errorBox} style={{ marginBottom: '16px' }}>
            <XCircle size={15} style={{ display: 'inline', marginRight: '6px' }} />
            {error}
          </div>
        )}

        {!loading && imports.length > 0 && importsExercice.length === 0 && (
          <div className={styles.notice} role="status" style={{ marginBottom: '16px' }}>
            <AlertTriangle size={17} aria-hidden="true" />
            <span>
              Aucun import pour l'exercice {exerciceTravail}. Choisissez un autre exercice en haut de la page,
              ou chargez un fichier depuis l'onglet « Import Excel ».
            </span>
          </div>
        )}

        {activeTab === 'dashboard' && (
          <section>
            {statsErreur && (
              <div className={styles.errorBox} role="alert" style={{ marginBottom: '16px' }}>
                <XCircle size={15} style={{ display: 'inline', marginRight: '6px' }} />
                Les chiffres de l'exercice {exerciceTravail} n'ont pas pu être chargés ({statsErreur}). Vos imports
                ne sont pas perdus : réessayez avec « Actualiser ».
              </div>
            )}
            <div className={styles.dashboardIntro}>
              <div>
                <div className={styles.dashboardKicker}>Pilotage de la commission</div>
                <h2 className={styles.sectionTitle}>Vue d'ensemble Commission Tableau</h2>
                <p className={styles.sectionSubtitle}>Suivez la qualité de la base et accédez aux opérations courantes.</p>
              </div>
              <div className={styles.dashboardFiltres} role="group" aria-label="Filtres du tableau de bord">
                <div className={styles.filtreGroupe}>
                  <span className={styles.filtreLibelle}>Personne</span>
                  <div className={styles.segment}>
                    {([['toutes', 'Toutes'], ['physique', 'Physiques'], ['morale', 'Morales']] as const).map(([valeur, libelle]) => (
                      <button
                        key={valeur}
                        type="button"
                        aria-pressed={filtreStats.personne === valeur}
                        className={filtreStats.personne === valeur ? styles.segmentActif : undefined}
                        onClick={() => setFiltreStats(f => ({ ...f, personne: valeur }))}
                      >
                        {libelle}
                      </button>
                    ))}
                  </div>
                </div>
                <div className={styles.filtreGroupe}>
                  <span className={styles.filtreLibelle}>Statut</span>
                  {/* Une société sans statut déclaré compte parmi les actives. */}
                  <div className={styles.segment}>
                    {/* Mêmes choix que la Base et le rapport : les membres de retour comptent en exercice. */}
                    {([['tous', 'Tous'], ['oui_retour', 'En exercice et de retour'], ['oui', 'En exercice'], ['retour', 'De retour'], ['non', 'Inactifs'], ['inconnu', 'Non renseigné']] as const).map(([valeur, libelle]) => (
                      <button
                        key={valeur}
                        type="button"
                        aria-pressed={filtreStats.actif === valeur}
                        className={filtreStats.actif === valeur ? styles.segmentActif : undefined}
                        onClick={() => setFiltreStats(f => ({ ...f, actif: valeur }))}
                      >
                        {libelle}
                      </button>
                    ))}
                  </div>
                </div>
                {(filtreStats.personne !== FILTRE_STATS_DEFAUT.personne || filtreStats.actif !== FILTRE_STATS_DEFAUT.actif) && (
                  <button type="button" className={styles.filtreReset} onClick={() => setFiltreStats(FILTRE_STATS_DEFAUT)}>
                    Revenir au défaut
                  </button>
                )}
              </div>
            </div>
            {stats && (
              <p className={styles.filtrePortee}>
                {stats.membres_base} membre{stats.membres_base === 1 ? '' : 's'} sur {stats.membres_total ?? stats.membres_base} dans la base
                {filtreStats.personne === 'toutes' && filtreStats.actif !== 'tous' ? ' · le statut ne filtre que les personnes physiques' : ''}
                {stats.hors_filtre_actif_inconnu ? ` · ${stats.hors_filtre_actif_inconnu} personne${stats.hors_filtre_actif_inconnu > 1 ? 's' : ''} physique${stats.hors_filtre_actif_inconnu > 1 ? 's' : ''} sans statut renseigné, hors du filtre` : ''}
              </p>
            )}

            <div className={styles.statsGrid}>
              <StatCard
                value={stats?.membres_base ?? (stats ? 0 : '—')}
                label="Membres dans la base"
                icon={<FileSpreadsheet size={18} />}
                hint={stats?.membres_sortis ? `${stats.membres_sortis} sorti(s) du Tableau non comptés` : undefined}
                tone="primary"
              />
              <StatCard value={stats?.en_regle ?? (stats ? 0 : '—')} label="En règle" icon={<CheckCircle2 size={18} />} tone="success" />
              <StatCard value={stats?.non_en_regle ?? (stats ? 0 : '—')} label="Non en règle" icon={<XCircle size={18} />} tone="danger" />
              <StatCard
                value={stats?.a_deliberer ?? (stats ? 0 : '—')}
                label="À délibérer"
                icon={<AlertTriangle size={18} />}
                hint={stats?.sans_conclusion ? `${stats.sans_conclusion} sans conclusion` : undefined}
                tone="warning"
              />
              <StatCard value={stats?.membres_signales ?? (stats ? 0 : '—')} label="Lignes signalées à l'import" icon={<Bot size={18} />} tone="info" />
              <StatCard value={stats?.decisions_a_valider ?? (stats ? 0 : '—')} label="Décisions enregistrées" icon={<CheckCircle2 size={18} />} tone="success" />
            </div>

            {stats?.last_exercice && stats.dossiers_importes > 0 && stats.analyse_base_status !== 'completed' && (
              <div className={styles.notice}>
                <AlertTriangle size={17} aria-hidden="true" />
                <span>
                  {stats.analyse_base_status === 'stale'
                    ? `L'analyse de la base ${stats.last_exercice} est obsolète : les chiffres qui en dépendent datent d'avant le dernier changement.`
                    : `Aucune analyse de la base ${stats.last_exercice} : les chiffres qui en dépendent ne peuvent pas être établis.`}
                  {canAnalyze ? ' Lancez-la depuis l\'onglet « Base Tableau ».' : ''}
                </span>
              </div>
            )}

            <div className={styles.intro}>
              <section className={styles.panel}>
                <p className={styles.description}>
                  L'Agent Tableau assiste la Commission Tableau dans l'analyse des dossiers d'inscription,
                  de changement de catégorie, de conformité et de suivi des experts-comptables.
                  Importez un fichier Excel, lancez l'analyse réglementaire, détectez les anomalies et générez rapports et PV.
                </p>
              </section>
              <aside className={styles.statusPanel}>
                <span className={styles.statusLabel}>Exercice actif</span>
                <span className={styles.statusValue}>{exerciceConnu || 'Aucun import'}</span>
                <span className={styles.pill}>{importsExercice.length} import(s) chargé(s)</span>
              </aside>
            </div>

            {stats && <TableauDashboardCharts stats={stats} />}
          </section>
        )}

        {activeTab === 'base' && (
          <section className={styles.managerWorkspace}>
            <div className={styles.mailToolbar}>
              <div>
                <h2 className={styles.sectionTitle}>Base Tableau</h2>
                <p className={styles.sectionSubtitle}>
                  La situation qui fait foi pour chaque membre, tous imports de l'exercice confondus.
                  Réimporter un fichier plus ancien ne fait pas reculer la base.
                </p>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '16px', flexWrap: 'wrap' }}>
                {canAnalyze && (
                  <button
                    type="button"
                    className={styles.secondaryButton}
                    disabled={baseLoading || actionLoading === 'analyse-base' || !base || base.total_membres === 0}
                    onClick={() => void handleBaseAnalyse()}
                    style={{ background: 'var(--tenant-primary, #1f6b5c)', color: '#fff', borderColor: 'var(--tenant-primary, #1f6b5c)' }}
                  >
                    <Bot size={15} />
                    {actionLoading === 'analyse-base' ? 'Analyse...' : 'Analyser la base'}
                  </button>
                )}
                {canExport && !baseNational && baseImport && !!base?.total_membres && (
                  <button
                    type="button"
                    className={styles.secondaryButton}
                    disabled={actionLoading === 'export-base'}
                    onClick={() => {
                      setActionLoading('export-base')
                      downloadTableauExport(baseImport.id, 'base')
                        .catch(err => setBaseError(apiErr(err, "L'export de la base a échoué.")))
                        .finally(() => setActionLoading(null))
                    }}
                  >
                    <Download size={15} />
                    Exporter la base
                  </button>
                )}
                {canNational && (
                  <label style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '13px', color: '#374151' }}>
                    <input
                      type="checkbox"
                      checked={baseNational}
                      onChange={(event) => {
                        setBaseNational(event.target.checked)
                        setBaseOrganisationId('')
                      }}
                      disabled={baseLoading}
                    />
                    Tous les conseils
                  </label>
                )}
              </div>
            </div>

            <div className={styles.baseFiltres}>
              <label style={{ display: 'grid', gap: '4px', fontSize: '12px' }}>
                Recherche
                <span style={{ position: 'relative' }}>
                  <Search size={14} style={{ position: 'absolute', left: '9px', top: '9px', color: '#6b7280' }} />
                  <input
                    type="search"
                    value={baseSearch}
                    onChange={event => setBaseSearch(event.target.value)}
                    placeholder="N° d'ordre, nom, e-mail, NIF ou cabinet"
                    style={{ width: '100%', padding: '7px 9px 7px 30px', border: '1px solid #c9ccd2', borderRadius: '5px' }}
                  />
                </span>
              </label>
              <label style={{ display: 'grid', gap: '4px', fontSize: '12px' }}>
                Exercice
                <select
                  value={exerciceTravail}
                  onChange={event => choisirExercice(event.target.value)}
                  title="Le même choix que l'exercice en haut de la page."
                  style={{ padding: '7px 9px', border: '1px solid #c9ccd2', borderRadius: '5px' }}
                >
                  {exercicesProposes.map(ex => <option key={ex} value={ex}>{ex}</option>)}
                </select>
              </label>
              <label style={{ display: 'grid', gap: '4px', fontSize: '12px' }}>
                Personne
                <select
                  value={basePersonne}
                  // Filtré par défaut (personnes physiques) : coloré tant que ce n'est pas « Toutes ».
                  data-filtre-tous=""
                  onChange={event => {
                    const personne = event.target.value
                    setBasePersonne(personne)
                    // Une catégorie, un sexe ou un statut sans rapport viderait la liste sans dire pourquoi.
                    if (personne === 'morale') {
                      setBaseSexe('')
                      if (baseCategorie !== 'Société') setBaseCategorie('')
                      if (SITUATIONS_PHYSIQUES.includes(baseSituation)) setBaseSituation('sortis')
                      if (baseActif === 'inconnu' || baseActif === 'retour') setBaseActif('')
                      // Une société n'a pas de retour : « sans retour » revient à « en activité ».
                      if (baseActif === 'sans_retour') setBaseActif('true')
                    } else if (personne === 'physique') {
                      if (baseCategorie === 'Société') setBaseCategorie('')
                      if (baseSituation === 'CESSE') setBaseSituation('sortis')
                    }
                  }}
                  style={{ padding: '7px 9px', border: '1px solid #c9ccd2', borderRadius: '5px' }}
                >
                  <option value="">Toutes</option>
                  <option value="morale">Personne morale</option>
                  <option value="physique">Personne physique</option>
                </select>
              </label>
              <label style={{ display: 'grid', gap: '4px', fontSize: '12px' }}>
                Catégorie
                <select value={baseCategorie} onChange={event => setBaseCategorie(event.target.value)} style={{ padding: '7px 9px', border: '1px solid #c9ccd2', borderRadius: '5px' }}>
                  <option value="">Toutes</option>
                  {TABLEAU_CATEGORIES
                    .filter(item => !basePersonne || (basePersonne === 'morale') === (item === 'Société'))
                    .map(item => <option key={item} value={item}>{item}</option>)}
                </select>
              </label>
              <label style={{ display: 'grid', gap: '4px', fontSize: '12px' }}>
                Province
                <select value={baseProvince} onChange={event => setBaseProvince(event.target.value)} style={{ padding: '7px 9px', border: '1px solid #c9ccd2', borderRadius: '5px' }}>
                  <option value="">Toutes</option>
                  {(base?.province_options || []).map(item => <option key={item} value={item}>{item}</option>)}
                </select>
              </label>
              <label style={{ display: 'grid', gap: '4px', fontSize: '12px' }}>
                Sexe
                <select value={baseSexe} onChange={event => setBaseSexe(event.target.value)} disabled={basePersonne === 'morale'} style={{ padding: '7px 9px', border: '1px solid #c9ccd2', borderRadius: '5px' }}>
                  <option value="">Tous</option>
                  <option value="M">M</option>
                  <option value="F">F</option>
                </select>
              </label>
              <label style={{ display: 'grid', gap: '4px', fontSize: '12px' }}>
                Situation au Tableau
                {/* Le statut « Actif » ne se dit que d'un inscrit : il précise les inscrits,
                    et « sorti + actif » ne peut plus se choisir. */}
                <select
                  value={baseSituation === 'en_exercice' && baseActif ? `en_exercice:${baseActif}` : baseSituation}
                  // Filtré par défaut (en exercice) : coloré tant que ce n'est pas « Tous ».
                  data-filtre-tous="tous"
                  onChange={event => {
                    const [situation, actif = ''] = event.target.value.split(':')
                    setBaseSituation(situation)
                    setBaseActif(actif)
                  }}
                  style={{ padding: '7px 9px', border: '1px solid #c9ccd2', borderRadius: '5px' }}
                >
                  <optgroup label={basePersonne === 'morale' ? 'Sociétés inscrites' : 'Inscrits au Tableau'}>
                    <option value="en_exercice">{avecEffectif('en_exercice', basePersonne === 'morale' ? 'Toutes les sociétés inscrites' : 'Tous les inscrits')}</option>
                    {/* Mêmes choix que le rapport : les membres de retour comptent en exercice,
                        « En exercice » seul les écarte, « De retour » ne garde qu'eux. */}
                    <option value="en_exercice:true">{avecEffectif('en_exercice:true', basePersonne === 'morale' ? 'En activité' : basePersonne === 'physique' ? 'En exercice et de retour' : 'En exercice et de retour / en activité')}</option>
                    {basePersonne !== 'morale' && <option value="en_exercice:sans_retour">{avecEffectif('en_exercice:sans_retour', 'En exercice')}</option>}
                    {/* Revenus cette année : inactifs dans le fichier, cotisation soldée. Comptés en exercice. */}
                    {basePersonne !== 'morale' && <option value="en_exercice:retour">{avecEffectif('en_exercice:retour', `De retour en ${base?.exercice || "l'exercice"}`)}</option>}
                    <option value="en_exercice:false">{avecEffectif('en_exercice:false', basePersonne === 'morale' ? 'Inactives' : 'Inactifs')}</option>
                    {/* Une société sans statut déclaré compte parmi les actives : rien à isoler. */}
                    {basePersonne !== 'morale' && <option value="en_exercice:inconnu">{avecEffectif('en_exercice:inconnu', 'Statut non renseigné')}</option>}
                  </optgroup>
                  <optgroup label="Sortis du Tableau">
                    <option value="sortis">{avecEffectif('sortis', 'Tous les sortis')}</option>
                    {basePersonne !== 'morale' && (
                      <>
                        <option value="DECEDE">{avecEffectif('DECEDE', 'Décédés')}</option>
                        <option value="DEMISSIONNAIRE">{avecEffectif('DEMISSIONNAIRE', 'Démissionnaires')}</option>
                        <option value="RADIE">{avecEffectif('RADIE', 'Radiés')}</option>
                        <option value="OMIS">{avecEffectif('OMIS', 'Omis')}</option>
                      </>
                    )}
                    {basePersonne !== 'physique' && <option value="CESSE">{avecEffectif('CESSE', 'Sociétés ayant cessé d\'exister')}</option>}
                    <option value="TRANSFERE">{avecEffectif('TRANSFERE', 'Transférés vers un autre conseil')}</option>
                  </optgroup>
                  <option value="tous">{avecEffectif('tous', 'Tous (inscrits et sortis)')}</option>
                </select>
              </label>
              <label style={{ display: 'grid', gap: '4px', fontSize: '12px' }}>
                Ancienneté
                <select value={baseAnciennete} onChange={event => setBaseAnciennete(event.target.value)} style={{ padding: '7px 9px', border: '1px solid #c9ccd2', borderRadius: '5px' }}>
                  <option value="">Toutes</option>
                  <option value="Ancien">Ancien</option>
                  <option value="Nouveau">Nouveau</option>
                </select>
              </label>
              <FiltresConditions
                categorie={baseCategorie}
                reglages={reglages}
                valeurs={baseRegles}
                onChange={setBaseRegles}
              />
              {baseNational && (
                <label style={{ display: 'grid', gap: '4px', fontSize: '12px' }}>
                  Conseil
                  <select value={baseOrganisationId} onChange={event => setBaseOrganisationId(event.target.value)} style={{ padding: '7px 9px', border: '1px solid #c9ccd2', borderRadius: '5px' }}>
                    <option value="">Tous</option>
                    {(base?.organisation_options || []).map(item => <option key={item.id} value={item.id}>{item.nom}</option>)}
                  </select>
                </label>
              )}
              {filtresBaseActifs > 0 && (
                <div style={{ display: 'flex', alignItems: 'flex-end' }}>
                  <button type="button" className={styles.secondaryButton} onClick={effacerFiltresBase} title="Revenir à la base complète de l'exercice">
                    <X size={14} /> Effacer les filtres ({filtresBaseActifs})
                  </button>
                </div>
              )}
            </div>

            {baseAnalyse && (
              <div className={styles.resultSummary} style={{ marginBottom: '12px' }}>
                <p style={{ fontSize: '13px' }}>{baseAnalyse}</p>
              </div>
            )}

            {baseError ? (
              <div className={styles.emptyBox}>{baseError}</div>
            ) : baseLoading && !base ? (
              <div className={styles.emptyBox} role="status">Chargement de la base...</div>
            ) : !base || base.total_membres === 0 ? (
              <div className={styles.emptyBox} role={baseLoading ? 'status' : undefined}>
                {baseLoading
                  ? 'Chargement de la base...'
                  : filtresBaseActifs > 0
                    ? (
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
                        Aucun membre ne correspond à ces filtres.
                        <button type="button" className={styles.secondaryButton} onClick={effacerFiltresBase}>
                          <X size={14} /> Effacer les filtres
                        </button>
                      </span>
                    )
                    : "Aucun import pour l'instant. Chargez un fichier depuis l'onglet « Import Excel »."}
              </div>
            ) : (
              // Pendant un rechargement, la page reste affichée, estompée : pas de saut
              // de mise en page, et la position de défilement est conservée.
              <div aria-busy={baseLoading} style={{ opacity: baseLoading ? 0.55 : 1, transition: 'opacity 150ms ease', pointerEvents: baseLoading ? 'none' : undefined }}>
                <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap', marginBottom: '20px' }}>
                  <StatCard value={base.total_membres} label={`Membres - exercice ${base.exercice}`} icon={<Table2 size={18} />} />
                  <StatCard value={base.imports_couverts.length} label="Imports consolidés" icon={<Layers size={18} />} />
                  <StatCard value={base.membres_sans_numero} label="Sans n° d'ordre" icon={<AlertTriangle size={18} />} />
                  {base.total_a_completer > 0 && (
                    <StatCard value={base.total_a_completer} label="À compléter" icon={<AlertTriangle size={18} />} />
                  )}
                  {base.national && (
                    <StatCard value={base.organisations.length} label="Conseils" icon={<BarChart2 size={18} />} />
                  )}
                </div>

                {base.total_a_completer > 0 && (
                  <div style={{ background: '#fef3c7', border: '1px solid #fde68a', borderRadius: '6px', color: '#92400e', fontSize: '13px', lineHeight: 1.4, marginBottom: '16px', padding: '10px 14px' }}>
                    {base.total_a_completer} membre(s) viennent des fichiers personnes physiques ou morales, sans dossier
                    du classeur Tableau. Leur conclusion applique les règles de délibération à ce que l'on sait d'eux :
                    cotisation des notes de débit, déclarations d'assurance et de chiffre d'affaires, heures de formation. Une donnée
                    absente donne « Non en règle » ; le motif s'affiche au survol de la conclusion.
                  </div>
                )}

                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '12px', flexWrap: 'wrap', marginBottom: '8px' }}>
                  <p style={{ color: '#6b7280', fontSize: '12px', margin: 0 }}>
                    HEURES : <strong style={{ color: COULEUR_NHV_ATTEINT }}>bleu</strong> quand le minimum du membre est atteint
                    (selon son ancienneté, {nhvMinimum} h par défaut) ou que sa tranche le délibère en règle,{' '}
                    <strong style={{ color: COULEUR_NHV_DELIBERER }}>orange</strong> dans une tranche à délibérer,{' '}
                    <strong style={{ color: COULEUR_NHV_FAIBLE }}>rouge</strong> hors tranche ou dans une tranche non en règle
                    (sans tranche : sous 60 % du minimum), N/A pour les nouveaux, — pour les sociétés.
                  </p>
                  <div style={{ position: 'relative' }}>
                    <button
                      type="button"
                      className={styles.secondaryButton}
                      onClick={() => setMenuColonnesOuvert(ouvert => !ouvert)}
                      aria-expanded={menuColonnesOuvert}
                      aria-haspopup="true"
                      title="Choisir les colonnes affichées"
                    >
                      <Columns3 size={14} /> Colonnes{nbColonnesMasquees > 0 ? ` (${nbColonnesMasquees} masquée${nbColonnesMasquees > 1 ? 's' : ''})` : ''}
                    </button>
                    {menuColonnesOuvert && (
                      <>
                        {/* Un clic en dehors referme le menu. */}
                        <div onClick={() => setMenuColonnesOuvert(false)} style={{ position: 'fixed', inset: 0, zIndex: 9 }} />
                        <div
                          role="group"
                          aria-label="Colonnes affichées"
                          onKeyDown={event => { if (event.key === 'Escape') setMenuColonnesOuvert(false) }}
                          // Ancré à gauche, sous le bouton : le bouton est au bord gauche du
                          // cadre, un menu ancré à droite en débordait et coupait ses cases.
                          style={{ position: 'absolute', left: 0, top: 'calc(100% + 6px)', zIndex: 10, width: 'min(440px, calc(100vw - 48px))', maxHeight: '60vh', overflowY: 'auto', padding: '12px 14px', background: '#ffffff', border: '1px solid #c9ccd2', borderRadius: '8px', boxShadow: '0 10px 24px rgba(15, 23, 42, 0.14)', fontSize: '13px' }}
                        >
                          <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: '12px', marginBottom: '8px' }}>
                            <strong style={{ fontSize: '13px', color: '#1f2937' }}>Colonnes affichées</strong>
                            <span style={{ fontSize: '12px', color: '#6b7280' }}>
                              {colonnesBase.length} sur {colonnesVue.length}
                            </span>
                          </div>
                          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(180px, 1fr))', columnGap: '12px' }}>
                            {colonnesMasquables.map(colonne => {
                              const affichee = !colonnesMasquees.includes(colonne)
                              return (
                                <label key={colonne} style={{ display: 'flex', alignItems: 'center', gap: '8px', padding: '5px 4px', borderRadius: '4px', cursor: 'pointer', color: affichee ? '#1f2937' : '#9ca3af' }}>
                                  <input
                                    type="checkbox"
                                    checked={affichee}
                                    onChange={event => choisirColonnesMasquees(
                                      event.target.checked
                                        ? colonnesMasquees.filter(c => c !== colonne)
                                        : [...colonnesMasquees, colonne],
                                    )}
                                    style={{ width: '16px', height: '16px', minWidth: '16px', margin: 0, padding: 0, flex: '0 0 auto', accentColor: '#0f7b62', cursor: 'pointer' }}
                                  />
                                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{libelleColonneBase(colonne)}</span>
                                </label>
                              )
                            })}
                          </div>
                          <p style={{ margin: '8px 0 0', fontSize: '12px', color: '#6b7280' }}>
                            N° d'ordre, nom et action restent toujours affichés.
                          </p>
                          <div style={{ display: 'flex', gap: '8px', marginTop: '10px', paddingTop: '10px', borderTop: '1px solid #eef0f3' }}>
                            <button type="button" className={styles.secondaryButton} onClick={() => choisirColonnesMasquees([])} disabled={colonnesMasquees.length === 0}>
                              Tout afficher
                            </button>
                            <button type="button" className={styles.secondaryButton} onClick={() => choisirColonnesMasquees(colonnesMasqueesDefaut(baseCategorie))}>
                              Par défaut
                            </button>
                          </div>
                        </div>
                      </>
                    )}
                  </div>
                </div>
                {selectionPossible && base.total_membres > 0 && (
                  <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap', padding: '8px 12px', marginBottom: '8px', border: '1px solid #d9eee7', borderRadius: '6px', background: '#f2fbf8', fontSize: '13px' }}>
                    <span style={{ fontWeight: 600 }} aria-live="polite">
                      {selectionFiltre || selectionReleves.size
                        ? libelleSelection
                        : 'Cochez des membres, ou envoyez à tout le filtre'}
                    </span>
                    {!selectionFiltre && (
                      <button type="button" className={styles.secondaryButton} onClick={() => setSelectionFiltre(true)}>
                        Sélectionner les {base.total_membres} membres du filtre
                      </button>
                    )}
                    {(selectionFiltre || selectionReleves.size > 0) && (
                      <>
                        {canNotify && (
                          <button type="button" className={styles.secondaryButton} style={{ background: '#0f7b62', borderColor: '#0f7b62', color: '#ffffff' }} onClick={() => setLotOuvert(true)}>
                            <Send size={14} /> Envoyer leur situation
                          </button>
                        )}
                        {canDecide && (
                          <button type="button" className={styles.secondaryButton} style={{ color: '#4338ca', borderColor: '#c7d2fe' }} onClick={() => setLotDeliberationOuvert(true)}>
                            <Gavel size={14} /> Délibérer la sélection
                          </button>
                        )}
                        <button
                          type="button"
                          className={styles.secondaryButton}
                          onClick={() => { setSelectionFiltre(false); setSelectionReleves(new Map()) }}
                        >
                          Effacer la sélection
                        </button>
                      </>
                    )}
                  </div>
                )}
                <div ref={baseCadreRef} style={{ overflow: 'auto', maxHeight: 'min(72vh, 960px)', border: '1px solid #eef0f3', borderRadius: '6px' }}>
                  <table style={baseTableStyle}>
                    {/* Au-dessus des cellules épinglées (colonne Action) quand il flotte. */}
                    <thead ref={baseEnteteRef} style={{ position: 'relative', zIndex: 3 }}>
                      <tr>
                        {selectionPossible && (
                          <th style={{ ...baseThStyle, width: '28px' }}>
                            <input
                              type="checkbox"
                              checked={selectionFiltre || pageEntierementCochee}
                              disabled={selectionFiltre || selectionnablesPage.length === 0}
                              onChange={event => basculerSelection(selectionnablesPage, event.target.checked)}
                              title="Sélectionner les membres de la page"
                              aria-label="Sélectionner les membres de la page"
                            />
                          </th>
                        )}
                        {colonnesBase.map(colonne => (
                          <th
                            key={colonne}
                            style={colonne === 'action' ? { ...baseThStyle, right: 0, zIndex: 2 } : baseThStyle}
                            className={colonne === 'action' ? styles.baseActionCell : undefined}
                            title={colonne === 'nhv' || colonne === 'formation' ? "Nombre d'heures validées" : undefined}>
                            {libelleColonneBase(colonne)}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {base.dossiers.map((dossier, index) => {
                        const cellules = cellulesBase({
                          rang: base.offset + index + 1,
                          numero_ordre: dossier.numero_ordre,
                          nom: dossier.nom,
                          prenom: dossier.prenom,
                          organisation: dossier.organisation_nom || `#${dossier.organisation_id}`,
                          categorie: dossier.categorie || '—',
                          province: dossier.province,
                          sexe: dossier.sexe,
                          actif: dossier.actif ?? null,
                          statut_actif: dossier.statut_actif,
                          telephone: dossier.telephone,
                          email: dossier.email,
                          cabinet: dossier.cabinet,
                          nif: dossier.nif,
                          chiffre_affaires: booleanStatus(dossier.chiffre_affaires),
                          raison_sociale: dossier.raison_sociale,
                          associe_gerant: dossier.associe_gerant,
                          gerant_situation: dossier.gerant_situation,
                          maitre_stage: dossier.maitre_stage,
                          date_debut_stage: dossier.date_debut_stage,
                          anciennete: dossier.anciennete_libelle,
                          annee_inscription: dossier.annee_inscription,
                          nhv: dossier.heures_forco,
                          formation_etat: dossier.formation_etat,
                          formation_minimum: dossier.formation_minimum,
                          annee_retour: dossier.annee_retour,
                          formation_tranche: dossier.formation_tranche,
                          cotisation: cotisationStatus(dossier.cotisation_notes, dossier.cotisation_payee),
                          assurance: dossier.assurance_valide !== undefined ? dossier.assurance_valide : dossier.assurance,
                          conclusion: dossier.sortie
                            ? <BadgeSortie sortie={dossier.sortie} />
                            : dossier.deliberation
                            ? <BadgeDeliberation deliberation={dossier.deliberation} />
                            : libelleConclusion(dossier.conclusion) || 'À analyser',
                          date_situation: dossier.date_situation,
                          source_file_name: dossier.source_file_name,
                          deliberation: dossier.sortie ? null : dossier.deliberation,
                          regle_deliberation: dossier.sortie ? null : dossier.regle_deliberation,
                          action: celluleActions({ ...dossier, nom: nomComplet(dossier.nom, dossier.prenom) }, dossier),
                        })
                        return (
                          <tr
                            key={dossier.id}
                            className={`${styles.baseRow} ${ligneCochee(dossier.numero_ordre) ? styles.baseRowSelected : ''}`}
                            style={dossier.sortie ? STYLE_LIGNE_SORTIE : undefined}
                          >
                            {selectionPossible && caseSelection(dossier.numero_ordre, nomComplet(dossier.nom, dossier.prenom), dossier.sortie, dossier.categorie)}
                            {colonnesBase.map(colonne => <Fragment key={colonne}>{cellules[colonne]}</Fragment>)}
                          </tr>
                        )
                      })}
                      {base.membres_a_completer.map((membre, index) => {
                        const signale = membre.signalements.length > 0
                        const cellules = cellulesBase({
                          rang: base.offset + base.dossiers.length + index + 1,
                          numero_ordre: membre.numero_ordre,
                          nom: membre.nom,
                          prenom: null,
                          signalements: membre.signalements,
                          organisation: membre.organisation_nom || `#${membre.organisation_id}`,
                          categorie: membre.categorie,
                          province: membre.province,
                          sexe: membre.sexe,
                          actif: membre.actif,
                          statut_actif: membre.statut_actif,
                          telephone: membre.telephone,
                          email: membre.email,
                          cabinet: membre.cabinet,
                          nif: membre.nif,
                          chiffre_affaires: booleanStatus(membre.chiffre_affaires ?? null),
                          raison_sociale: membre.raison_sociale,
                          associe_gerant: membre.associe_gerant,
                          gerant_situation: membre.gerant_situation,
                          maitre_stage: membre.maitre_stage,
                          date_debut_stage: membre.date_debut_stage,
                          anciennete: membre.anciennete_libelle,
                          annee_inscription: membre.annee_inscription,
                          nhv: membre.nhv,
                          formation_etat: membre.formation_etat,
                          formation_minimum: membre.formation_minimum,
                          annee_retour: membre.annee_retour,
                          formation_tranche: membre.formation_tranche,
                          cotisation: cotisationStatus(membre.cotisation_notes, null),
                          assurance: membre.assurance_valide !== undefined ? membre.assurance_valide : membre.assurance,
                          conclusion: membre.sortie
                            ? <BadgeSortie sortie={membre.sortie} />
                            : membre.deliberation
                            ? <BadgeDeliberation deliberation={membre.deliberation} />
                            : membre.conclusion
                            ? <span title={membre.conclusion_motif || undefined} style={{ fontWeight: 600, color: membre.conclusion === 'INSCRIT' ? '#166534' : membre.conclusion === 'NON INSCRIT' ? '#991b1b' : '#92400e' }}>
                                {libelleConclusion(membre.conclusion)}
                              </span>
                            : <span style={{ color: '#92400e', fontWeight: 600 }}>À compléter</span>,
                          date_situation: membre.date_situation,
                          source_file_name: membre.source_file_name,
                          corrections: membre.corrections,
                          deliberation: membre.sortie ? null : membre.deliberation,
                          regle_deliberation: membre.sortie ? null : membre.regle_deliberation,
                          formation_detail: membre.formation_detail,
                          action: celluleActions(membre),
                        })
                        return (
                          <tr
                            key={membre.id}
                            className={`${styles.baseRow} ${ligneCochee(membre.numero_ordre) ? styles.baseRowSelected : ''}`}
                            style={membre.sortie ? STYLE_LIGNE_SORTIE : signale ? { background: '#fee2e2' } : undefined}
                            title={signale ? membre.signalements.join(' ; ') : undefined}
                          >
                            {selectionPossible && caseSelection(membre.numero_ordre, membre.nom, membre.sortie, membre.categorie)}
                            {colonnesBase.map(colonne => <Fragment key={colonne}>{cellules[colonne]}</Fragment>)}
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '12px', padding: '0 14px' }}>
                  <label style={{ fontSize: '12px', display: 'flex', alignItems: 'center', gap: '6px' }}>
                    Lignes
                    <select value={basePageSize} onChange={event => setBasePageSize(Number(event.target.value))}>
                      {[15, 25, 50, 100, 200].map(size => <option key={size} value={size}>{size}</option>)}
                    </select>
                  </label>
                  <span style={{ fontSize: '12px', color: '#6b7280' }}>
                    {baseLoading
                      ? <span role="status">Mise à jour…</span>
                      : <>
                          {(base.offset + 1).toLocaleString('fr-FR')}–{Math.min(base.offset + basePageSize, base.total_membres).toLocaleString('fr-FR')} sur {base.total_membres.toLocaleString('fr-FR')} · Page {Math.min(basePage, baseTotalPages)} sur {baseTotalPages}
                        </>}
                  </span>
                  <div style={{ display: 'flex', gap: '6px' }}>
                    <button type="button" className={styles.secondaryButton} disabled={basePage <= 1 || baseLoading} onClick={() => setBasePage(page => Math.max(1, page - 1))} title="Page précédente" aria-label="Page précédente">
                      <ChevronLeft size={15} />
                    </button>
                    <button type="button" className={styles.secondaryButton} disabled={basePage >= baseTotalPages || baseLoading} onClick={() => setBasePage(page => page + 1)} title="Page suivante" aria-label="Page suivante">
                      <ChevronRight size={15} />
                    </button>
                  </div>
                </div>
              </div>
            )}
          </section>
        )}

        {activeTab === 'import' && (
          <ImportsParSource
            imports={importsExercice}
            canImport={canImport}
            canExport={canExport}
            exercice={exerciceImport}
            exerciceVu={exerciceTravail}
            onExerciceChange={setExerciceImport}
            onImported={handleImported}
          />
        )}

        {activeTab === 'analyse' && (
          <section className={styles.managerWorkspace}>
            <div className={styles.mailToolbar}>
              <div>
                <h2 className={styles.sectionTitle}>Analyse réglementaire</h2>
                <p className={styles.sectionSubtitle}>Calcul déterministe des conclusions, anomalies et statistiques de conformité.</p>
              </div>
              {selectedImport && canAnalyze && (
                <button
                  type="button"
                  className={styles.secondaryButton}
                  onClick={() => void (analysisScope === 'base' ? handleBaseAnalyse() : handleAnalyse())}
                  disabled={actionLoading === 'analyse'}
                  style={{ background: 'var(--tenant-primary, #1f6b5c)', color: '#fff', borderColor: 'var(--tenant-primary, #1f6b5c)' }}
                >
                  <Bot size={15} />
                  {actionLoading === 'analyse' ? 'Analyse en cours...' : 'Relancer l\'analyse'}
                </button>
              )}
            </div>

            {analyseObsolete && <AnalyseObsolete scope={analysisScope} onRelancer={relancerAnalyse} />}

            {!selectedImport ? (
              <div className={styles.emptyBox}>
                Aucun import sélectionné. Allez dans l'onglet "Import Excel" pour charger un fichier.
              </div>
            ) : analyse ? (
              <div>
                <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap', marginBottom: '20px' }}>
                  <StatCard value={analyse.total_dossiers} label="Total dossiers" icon={<FileSpreadsheet size={18} />} />
                  <StatCard value={analyse.dossiers_complets} label="Dossiers complets" icon={<CheckCircle2 size={18} />} />
                  <StatCard value={analyse.dossiers_incomplets} label="Incomplets" icon={<AlertTriangle size={18} />} />
                  <StatCard value={analyse.anomalies_count} label="Anomalies" icon={<XCircle size={18} />} />
                  <StatCard value={analyse.doublons_count} label="Doublons" icon={<GitCompare size={18} />} />
                  <StatCard value={analyse.cotisations_non_payees} label="Cotis. non payées" icon={<XCircle size={18} />} />
                  <StatCard value={analyse.heures_forco_insuffisantes} label="FORCO insuff." icon={<AlertTriangle size={18} />} />
                  <StatCard value={analyse.assurances_manquantes} label="Assurances manq." icon={<XCircle size={18} />} />
                </div>

                {!!(analyse.stats_json?.categories) && (
                  <div style={{ background: '#fff', border: '1px solid #e5e7eb', borderRadius: '8px', padding: '16px', marginBottom: '16px' }}>
                    <h3 style={{ fontSize: '13px', fontWeight: '600', marginBottom: '10px', color: '#374151' }}>Répartition par catégorie</h3>
                    <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                      {Object.entries(analyse.stats_json.categories as Record<string, number>).map(([cat, cnt]: [string, number]) => (
                        <div key={cat} style={{ background: 'var(--tableau-brand-soft)', borderRadius: '6px', padding: '8px 14px', fontSize: '13px' }}>
                          <span style={{ fontWeight: '600' }}>{cat}</span>
                          <span style={{ color: 'var(--tenant-primary, #1f6b5c)', fontWeight: '700', marginLeft: '8px' }}>{cnt}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {!!(analyse.stats_json?.conclusions) && (() => {
                  const c = analyse.stats_json.conclusions as Record<string, number>
                  const pills: Array<[string, number, string]> = [
                    ['En règle', c.inscrits || 0, '#16a34a'],
                    ['Non en règle', c.non_inscrits || 0, '#dc2626'],
                    ['À délibérer', c.a_deliberer || 0, '#d97706'],
                    ['N/A', c.non_applicable || 0, '#6b7280'],
                  ]
                  return (
                    <div style={{ background: '#fff', border: '1px solid #e5e7eb', borderRadius: '8px', padding: '16px', marginBottom: '16px' }}>
                      <h3 style={{ fontSize: '13px', fontWeight: '600', marginBottom: '10px', color: '#374151' }}>Conclusions (verdict réglementaire)</h3>
                      <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                        {pills.map(([label, cnt, color]) => (
                          <div key={label} style={{ borderLeft: `4px solid ${color}`, background: '#f9fafb', borderRadius: '6px', padding: '8px 14px', fontSize: '13px' }}>
                            <span style={{ fontWeight: '600' }}>{label}</span>
                            <span style={{ color, fontWeight: '700', marginLeft: '8px' }}>{cnt}</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )
                })()}

                <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap', marginTop: '16px' }}>
                  <div>
                    <label style={{ fontSize: '12px', fontWeight: '600', color: '#374151', display: 'block', marginBottom: '4px' }}>
                      Titre du rapport (optionnel)
                    </label>
                    <input
                      value={reportTitle}
                      onChange={e => setReportTitle(e.target.value)}
                      placeholder={`Rapport Tableau ${selectedImport.exercice}`}
                      style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '13px', width: '280px' }}
                    />
                  </div>
                  <div style={{ flex: 1 }}>
                    <label style={{ fontSize: '12px', fontWeight: '600', color: '#374151', display: 'block', marginBottom: '4px' }}>
                      Instructions complémentaires
                    </label>
                    <input
                      value={reportInstructions}
                      onChange={e => setReportInstructions(e.target.value)}
                      placeholder="Observations ou points particuliers à inclure…"
                      style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '13px', width: '100%' }}
                    />
                  </div>
                </div>
                <div style={{ display: 'flex', gap: '8px', marginTop: '12px', flexWrap: 'wrap' }}>
                  {canReport && <button
                    type="button"
                    className={styles.secondaryButton}
                    onClick={() => void handleGenerateReport()}
                    disabled={actionLoading === 'report' || !analysePrete}
                    style={{ background: 'var(--tenant-primary, #1f6b5c)', color: '#fff', borderColor: 'var(--tenant-primary, #1f6b5c)' }}
                  >
                    <FileText size={15} />
                    {actionLoading === 'report' ? 'Génération...' : 'Générer le rapport'}
                  </button>
                  }
                  {canExport && <button
                    type="button"
                    className={styles.secondaryButton}
                    onClick={() => void handleExportTableau()}
                    disabled={actionLoading === 'export-xlsx' || !analysePrete}
                    style={{ background: '#16a34a', color: '#fff', borderColor: '#16a34a' }}
                  >
                    <Download size={15} />
                    {actionLoading === 'export-xlsx' ? 'Export...' : 'Exporter le tableau (.xlsx)'}
                  </button>
                  }
                  <button
                    type="button"
                    className={styles.secondaryButton}
                    onClick={() => setActiveTab('anomalies')}
                  >
                    <AlertTriangle size={15} />
                    Voir les anomalies ({analyse.anomalies_count})
                  </button>
                </div>
              </div>
            ) : (
              <div className={styles.emptyBox}>
                <Bot size={32} style={{ opacity: 0.3, marginBottom: '8px' }} />
                <p>Aucune analyse disponible pour cet import.</p>
                {selectedImport && canAnalyze && (
                  <button
                    type="button"
                    className={styles.secondaryButton}
                    onClick={() => void handleAnalyse()}
                    disabled={actionLoading === 'analyse'}
                    style={{ background: 'var(--tenant-primary, #1f6b5c)', color: '#fff', borderColor: 'var(--tenant-primary, #1f6b5c)', marginTop: '8px' }}
                  >
                    <Bot size={15} />
                    Lancer l'analyse réglementaire
                  </button>
                )}
              </div>
            )}
          </section>
        )}

        {activeTab === 'anomalies' && (
          <section className={styles.managerWorkspace}>
            <div className={styles.mailToolbar}>
              <div>
                <h2 className={styles.sectionTitle}>Anomalies détectées</h2>
                <p className={styles.sectionSubtitle}>
                  {anomalies.length} anomalie(s) pour {analysisScope === 'base' ? 'la base consolidée' : "l'import sélectionné"}.
                  {anomaliesHigh.length > 0 && ` ${anomaliesHigh.length} critique(s).`}
                </p>
              </div>
            </div>

            {analyseObsolete && <AnalyseObsolete scope={analysisScope} onRelancer={relancerAnalyse} />}

            {anomalies.length === 0 ? (
              <div className={styles.emptyBox}>
                {selectedImport ? 'Aucune anomalie détectée. Lancez d\'abord l\'analyse réglementaire.' : 'Sélectionnez un import.'}
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                {[
                  { list: anomaliesHigh, label: 'Anomalies critiques', color: '#dc2626', bg: '#fee2e2' },
                  { list: anomaliesMedium, label: 'Anomalies importantes', color: '#d97706', bg: '#fef3c7' },
                  { list: anomaliesLow, label: 'Anomalies mineures', color: '#2563eb', bg: '#dbeafe' },
                ].filter(g => g.list.length > 0).map(group => (
                  <div key={group.label}>
                    <h3 style={{ fontSize: '13px', fontWeight: '600', color: group.color, marginBottom: '8px', marginTop: '12px' }}>
                      {group.label} ({group.list.length})
                    </h3>
                    {group.list.map(a => (
                      <div
                        key={a.id}
                        style={{
                          background: group.bg,
                          border: `1px solid ${group.color}30`,
                          borderLeft: `3px solid ${group.color}`,
                          borderRadius: '6px',
                          padding: '10px 14px',
                          marginBottom: '6px',
                          fontSize: '13px',
                        }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', gap: '10px' }}>
                          <div>
                            <span style={{ fontWeight: '600', color: group.color }}>[{a.type_anomalie}]</span>
                            <span style={{ marginLeft: '8px' }}>{a.description}</span>
                          </div>
                          <span style={{ fontSize: '11px', color: '#9ca3af', whiteSpace: 'nowrap' }}>
                            {a.dossier_id != null ? `Dossier #${a.dossier_id}` : [a.numero_ordre, a.membre_nom].filter(Boolean).join(' · ')}
                          </span>
                        </div>
                        {(a.valeur_trouvee !== null || a.valeur_attendue !== null) && (
                          <div style={{ marginTop: '4px', fontSize: '12px', color: '#4b5563' }}>
                            {a.champ_concerne && <span style={{ marginRight: '8px' }}>Champ : <strong>{a.champ_concerne}</strong></span>}
                            {a.valeur_trouvee !== null && <span style={{ marginRight: '8px' }}>Valeur trouvée : <strong>{String(a.valeur_trouvee)}</strong></span>}
                            {a.valeur_attendue !== null && <span>Attendu : <strong>{String(a.valeur_attendue)}</strong></span>}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                ))}
              </div>
            )}
          </section>
        )}

        {activeTab === 'comparaison' && (
          <section className={styles.managerWorkspace}>
            <div className={styles.mailToolbar}>
              <div>
                <h2 className={styles.sectionTitle}>Comparaison d'exercices</h2>
                <p className={styles.sectionSubtitle}>Analysez les évolutions entre deux tableaux annuels.</p>
              </div>
            </div>

            <div style={{ background: '#fff', border: '1px solid #e5e7eb', borderRadius: '8px', padding: '20px', marginBottom: '20px' }}>
              <div style={{ display: 'flex', gap: '10px', alignItems: 'flex-end', flexWrap: 'wrap' }}>
                <div>
                  <label style={{ fontSize: '12px', fontWeight: '600', display: 'block', marginBottom: '4px' }}>Exercice A</label>
                  <input
                    value={compareExerciceA}
                    onChange={e => setCompareExerciceA(e.target.value)}
                    placeholder="ex : 2025"
                    style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '14px', width: '100px' }}
                  />
                </div>
                <span style={{ paddingBottom: '8px', color: '#9ca3af' }}>vs</span>
                <div>
                  <label style={{ fontSize: '12px', fontWeight: '600', display: 'block', marginBottom: '4px' }}>Exercice B</label>
                  <input
                    value={compareExerciceB}
                    onChange={e => setCompareExerciceB(e.target.value)}
                    placeholder="ex : 2026"
                    style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '14px', width: '100px' }}
                  />
                </div>
                <button
                  type="button"
                  className={styles.secondaryButton}
                  onClick={() => void handleCompare()}
                  disabled={actionLoading === 'compare'}
                  style={{ background: 'var(--tenant-primary, #1f6b5c)', color: '#fff', borderColor: 'var(--tenant-primary, #1f6b5c)' }}
                >
                  <GitCompare size={15} />
                  {actionLoading === 'compare' ? 'Comparaison...' : 'Comparer'}
                </button>
              </div>
            </div>

            {comparison && (
              <div>
                <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap', marginBottom: '20px' }}>
                  <StatCard value={comparison.dossiers_en_commun} label="Dossiers communs" icon={<CheckCircle2 size={18} />} />
                  <StatCard value={comparison.nouveaux_dans_b} label={`Nouveaux en ${comparison.exercice_b}`} icon={<FileSpreadsheet size={18} />} />
                  <StatCard value={comparison.absents_de_b} label={`Absents de ${comparison.exercice_b}`} icon={<XCircle size={18} />} />
                  <StatCard value={comparison.changements_categorie} label="Changements de catégorie" icon={<GitCompare size={18} />} />
                </div>

                {comparison.details.length > 0 && (
                  <div style={{ background: '#fff', border: '1px solid #e5e7eb', borderRadius: '8px', overflow: 'auto' }}>
                    <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '13px' }}>
                      <thead>
                        <tr>
                          <th style={baseThStyle}>Type</th>
                          <th style={baseThStyle}>Nom</th>
                          <th style={baseThStyle}>Catégorie</th>
                          <th style={baseThStyle}>Détail</th>
                        </tr>
                      </thead>
                      <tbody>
                        {comparisonDetailsAffiches.map((d, i) => (
                          <tr key={`${String(d.type)}-${String(d.numero_ordre ?? d.nom ?? '')}-${i}`} style={{ borderBottom: '1px solid #f3f4f6' }}>
                            <td style={{ padding: '8px 12px' }}>
                              <span className={styles.pill} style={{
                                background: d.type === 'nouveau' ? '#d1fae5' : d.type === 'absent' ? '#fee2e2' : '#fef3c7',
                                color: d.type === 'nouveau' ? '#065f46' : d.type === 'absent' ? '#991b1b' : '#92400e',
                                fontSize: '11px',
                              }}>
                                {d.type === 'nouveau' ? 'Nouveau' : d.type === 'absent' ? 'Absent' : 'Changement'}
                              </span>
                            </td>
                            <td style={{ padding: '8px 12px', fontWeight: '500' }}>{String(d.nom ?? '')} {String(d.prenom ?? '')}</td>
                            <td style={{ padding: '8px 12px' }}>{String(d.categorie ?? d.categorie_apres ?? '—')}</td>
                            <td style={{ padding: '8px 12px', fontSize: '12px', color: '#6b7280' }}>
                              {d.type === 'changement_categorie'
                                ? `${String(d.categorie_avant)} → ${String(d.categorie_apres)}`
                                : String(d.exercice ?? '')}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    <div style={{ display: 'flex', gap: '8px', alignItems: 'center', justifyContent: 'flex-end', padding: '10px 12px', borderTop: '1px solid #e5e7eb', flexWrap: 'wrap' }}>
                      <select value={comparisonPageSize} onChange={event => { setComparisonPageSize(Number(event.target.value)); setComparisonPage(1) }}>
                        <option value={25}>25 par page</option>
                        <option value={50}>50 par page</option>
                        <option value={100}>100 par page</option>
                      </select>
                      <span style={{ fontSize: '12px', color: '#6b7280' }}>
                        Page {Math.min(comparisonPage, comparisonTotalPages)} sur {comparisonTotalPages}
                      </span>
                      <button type="button" className={styles.secondaryButton} disabled={comparisonPage <= 1} onClick={() => setComparisonPage(page => Math.max(1, page - 1))} title="Page précédente">
                        <ChevronLeft size={15} />
                      </button>
                      <button type="button" className={styles.secondaryButton} disabled={comparisonPage >= comparisonTotalPages} onClick={() => setComparisonPage(page => page + 1)} title="Page suivante">
                        <ChevronRight size={15} />
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}
          </section>
        )}

        {activeTab === 'rapports' && (
          <section className={styles.managerWorkspace}>
            <div className={styles.mailToolbar}>
              <div>
                <h2 className={styles.sectionTitle}>Rapports & Procès-verbaux</h2>
                <p className={styles.sectionSubtitle}>Générer et consulter les rapports d'analyse et les PV de la Commission Tableau.</p>
              </div>
            </div>

            {selectedImport && (canReport || canGeneratePv || canExport) && (
              <label style={{ display: 'grid', gap: '4px', fontSize: '12px', fontWeight: 600, color: '#374151', maxWidth: '420px', marginBottom: '14px' }}>
                Périmètre des rapports et du PV
                <select
                  value={rapportPerimetre}
                  onChange={e => setRapportPerimetre(e.target.value as 'import' | 'base')}
                  disabled={Boolean(actionLoading)}
                  style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '13px', fontWeight: 400 }}
                >
                  <option value="base">Base consolidée {selectedImport.exercice}</option>
                  <option value="import">Fichier : {selectedImport.file_name}</option>
                </select>
              </label>
            )}

            {analyseRapports?.status === 'stale' && <AnalyseObsolete scope={rapportPerimetre} onRelancer={relancerAnalyseRapports} />}

            {selectedImport && !analyseRapports && (canReport || canGeneratePv) && (
              <div role="status" style={{ display: 'flex', alignItems: 'center', gap: '12px', flexWrap: 'wrap', fontSize: '13px', color: '#4b5563', background: '#f9fafb', border: '1px solid #e5e7eb', borderRadius: '8px', padding: '10px 14px', marginBottom: '16px' }}>
                <span style={{ flex: 1, minWidth: '240px' }}>
                  {rapportPerimetre === 'base'
                    ? `La base consolidée ${selectedImport.exercice} n'a pas encore été analysée`
                    : `Le fichier « ${selectedImport.file_name} » n'a pas été analysé seul`}
                  {' '}: le rapport d'analyse et le PV s'appuient sur cette analyse.
                  {rapportPerimetre === 'import' && ' Choisissez « Base consolidée » si c\'est elle qui a été analysée.'}
                </span>
                {relancerAnalyseRapports && (
                  <button type="button" className={styles.secondaryButton} onClick={relancerAnalyseRapports} disabled={Boolean(actionLoading)}>
                    <RefreshCw size={14} /> {actionLoading === 'analyse' ? 'Analyse...' : 'Lancer l\'analyse'}
                  </button>
                )}
              </div>
            )}

            {selectedImport && (canReport || canGeneratePv || canExport) && (
              <div style={{ display: 'flex', gap: '20px', flexWrap: 'wrap', marginBottom: '20px' }}>
                {canExport && <div style={{ background: '#fff', border: '1px solid #e5e7eb', borderRadius: '8px', padding: '16px', flex: 1, minWidth: '280px' }}>
                  <h3 style={{ fontSize: '13px', fontWeight: '600', marginBottom: '6px' }}>Rapport complet (PDF et Excel)</h3>
                  <p style={{ fontSize: '12px', color: '#6b7280', marginBottom: '8px' }}>
                    La synthèse graphique en tête, puis la liste des membres.
                  </p>
                  <div style={{ display: 'flex', gap: '8px', marginBottom: '8px' }}>
                    <label style={{ flex: 1, fontSize: '12px', color: '#4b5563' }}>
                      Personne
                      <select
                        value={rapportPersonne}
                        onChange={e => {
                          const personne = e.target.value as StatsPersonne
                          setRapportPersonne(personne)
                          // Une catégorie sans rapport avec la personne viderait le rapport.
                          if (personne === 'morale' && rapportCategorie && rapportCategorie !== 'Société') setRapportCategorie('')
                          if (personne === 'physique' && rapportCategorie === 'Société') setRapportCategorie('')
                        }}
                        disabled={Boolean(actionLoading?.startsWith('rapport-'))}
                        style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '13px', width: '100%', marginTop: '4px' }}
                      >
                        <option value="toutes">Toutes</option>
                        <option value="physique">Personne physique</option>
                        <option value="morale">Personne morale</option>
                      </select>
                    </label>
                    <label style={{ flex: 1, fontSize: '12px', color: '#4b5563' }}>
                      Statut
                      <select
                        value={rapportActif}
                        onChange={e => setRapportActif(e.target.value as RapportActif)}
                        disabled={Boolean(actionLoading?.startsWith('rapport-'))}
                        style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '13px', width: '100%', marginTop: '4px' }}
                      >
                        {(() => {
                          // Effectifs de la Base (membres inscrits, sorties écartées) : un repère, le rapport compte les siens.
                          const n = (cle: string) => rapportEffectifs?.[cle]
                          const avec = (libelle: string, nombre: number | undefined) => (nombre == null ? libelle : `${libelle} (${nombre})`)
                          const annee = selectedImport.exercice
                          const retours = n('en_exercice:retour')
                          const enExercice = n('en_exercice:true')
                          return (
                            <>
                              <option value="tous">Tous</option>
                              <option value="oui_retour">{avec('En exercice et de retour', enExercice)}</option>
                              <option value="oui">{avec('En exercice', enExercice != null && retours != null ? enExercice - retours : undefined)}</option>
                              <option value="retour">{avec(`De retour en ${annee}`, retours)}</option>
                              <option value="non">{avec('Inactifs', n('en_exercice:false'))}</option>
                              <option value="inconnu">{avec('Non renseigné', n('en_exercice:inconnu'))}</option>
                            </>
                          )
                        })()}
                      </select>
                    </label>
                  </div>
                  <label style={{ display: 'block', fontSize: '12px', color: '#4b5563', marginBottom: '8px' }}>
                    Catégorie
                    <select
                      value={rapportCategorie}
                      onChange={e => setRapportCategorie(e.target.value)}
                      disabled={Boolean(actionLoading?.startsWith('rapport-'))}
                      style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '13px', width: '100%', marginTop: '4px' }}
                    >
                      <option value="">Toutes</option>
                      {/* Les stagiaires n'ont pas de critère automatique : ils restent hors du rapport par catégorie. */}
                      {TABLEAU_CATEGORIES
                        .filter(item => item !== 'Stagiaire')
                        .filter(item => rapportPersonne === 'toutes' || (rapportPersonne === 'morale') === (item === 'Société'))
                        .map(item => <option key={item} value={item}>{item}</option>)}
                    </select>
                  </label>
                  <label style={{ display: 'block', fontSize: '12px', color: '#4b5563', marginBottom: '8px' }}>
                    Colonne Heures (Σ)
                    <select
                      value={rapportFormation}
                      onChange={e => setRapportFormation(e.target.value as 'heures' | 'oui_non')}
                      disabled={Boolean(actionLoading?.startsWith('rapport-'))}
                      style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '13px', width: '100%', marginTop: '4px' }}
                    >
                      <option value="heures">Total des heures (chiffres)</option>
                      <option value="oui_non">OUI / NON</option>
                    </select>
                  </label>
                  <label
                    style={{
                      display: 'flex', gap: '8px', alignItems: 'flex-start', fontSize: '12px', marginBottom: '8px',
                      padding: '8px 10px', borderRadius: '6px', border: '1px solid #d1d5db', color: '#374151',
                      cursor: rapportSansFormation ? 'not-allowed' : 'pointer', opacity: rapportSansFormation ? 0.6 : 1,
                    }}
                  >
                    <input
                      type="checkbox"
                      checked={rapportDetailsForco && !rapportSansFormation}
                      onChange={e => setRapportDetailsForco(e.target.checked)}
                      disabled={rapportSansFormation || Boolean(actionLoading?.startsWith('rapport-'))}
                      style={{ marginTop: '2px' }}
                    />
                    <span>
                      <strong>Détails du bilan Forco (Excel seulement)</strong>
                      <span style={{ display: 'block', color: '#6b7280', marginTop: '2px' }}>
                        {rapportSansFormation
                          ? "Sans objet : les sociétés n'ont pas d'heures de formation."
                          : "Ajoute, par année, les heures déclarées, validées et, en mode 2, retenues, puis les heures manquantes."}
                      </span>
                    </span>
                  </label>
                  <label
                    style={{
                      display: 'flex', gap: '8px', alignItems: 'flex-start', fontSize: '12px', marginBottom: '10px',
                      padding: '8px 10px', borderRadius: '6px',
                      border: `1px solid ${rapportDefinitif ? 'var(--tenant-primary, #1f6b5c)' : '#fca5a5'}`,
                      background: rapportDefinitif ? '#f0fdf4' : '#fef2f2',
                      color: '#374151', cursor: 'pointer',
                    }}
                  >
                    <input
                      type="checkbox"
                      checked={rapportDefinitif}
                      onChange={e => setRapportDefinitif(e.target.checked)}
                      disabled={Boolean(actionLoading?.startsWith('rapport-'))}
                      style={{ marginTop: '2px' }}
                    />
                    <span>
                      <strong>Rapport définitif</strong>
                      <span style={{ display: 'block', color: '#6b7280', marginTop: '2px' }}>
                        {rapportDefinitif
                          ? 'Titre « Rapport Tableau », sans filigrane. Signature et sceau sur le PDF seulement.'
                          : 'Non coché : projet de rapport, filigrane « PROJET », sans signature.'}
                      </span>
                    </span>
                  </label>
                  <div style={{ display: 'flex', gap: '8px' }}>
                    <button
                      type="button"
                      className={styles.secondaryButton}
                      onClick={() => void handleRapportComplet('pdf')}
                      disabled={Boolean(actionLoading?.startsWith('rapport-'))}
                      style={{ background: 'var(--tenant-primary, #1f6b5c)', color: '#fff', borderColor: 'var(--tenant-primary, #1f6b5c)', flex: 1, justifyContent: 'center' }}
                    >
                      <FileText size={15} />
                      {actionLoading === 'rapport-pdf' ? 'Génération...' : 'Télécharger le PDF'}
                    </button>
                    <button
                      type="button"
                      className={styles.secondaryButton}
                      onClick={() => void handleRapportComplet('xlsx')}
                      disabled={Boolean(actionLoading?.startsWith('rapport-'))}
                      style={{ flex: 1, justifyContent: 'center' }}
                    >
                      <FileText size={15} />
                      {actionLoading === 'rapport-xlsx' ? 'Génération...' : "Télécharger l'Excel"}
                    </button>
                  </div>
                </div>}
                {canReport && <div style={{ background: '#fff', border: '1px solid #e5e7eb', borderRadius: '8px', padding: '16px', flex: 1, minWidth: '280px' }}>
                  <h3 style={{ fontSize: '13px', fontWeight: '600', marginBottom: '12px' }}>Générer un rapport d'analyse</h3>
                  <input
                    value={reportTitle}
                    onChange={e => setReportTitle(e.target.value)}
                    placeholder={`Rapport Tableau ${selectedImport.exercice}`}
                    style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '13px', width: '100%', marginBottom: '8px' }}
                  />
                  <textarea
                    value={reportInstructions}
                    onChange={e => setReportInstructions(e.target.value)}
                    placeholder="Instructions complémentaires…"
                    rows={2}
                    style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '13px', width: '100%', resize: 'vertical', marginBottom: '8px' }}
                  />
                  <button
                    type="button"
                    className={styles.secondaryButton}
                    onClick={() => void handleGenerateReport(rapportPerimetre)}
                    disabled={actionLoading === 'report' || !analyseRapportsPrete}
                    title={analyseRapportsPrete ? undefined : 'Aucune analyse à jour pour ce périmètre'}
                    style={{ background: 'var(--tenant-primary, #1f6b5c)', color: '#fff', borderColor: 'var(--tenant-primary, #1f6b5c)', width: '100%', justifyContent: 'center' }}
                  >
                    <FileText size={15} />
                    {actionLoading === 'report' ? 'Génération...' : 'Générer le rapport'}
                  </button>
                </div>}

                {canGeneratePv && <div style={{ background: '#fff', border: '1px solid #e5e7eb', borderRadius: '8px', padding: '16px', flex: 1, minWidth: '280px' }}>
                  <h3 style={{ fontSize: '13px', fontWeight: '600', marginBottom: '12px' }}>Générer un procès-verbal</h3>
                  <textarea
                    value={pvInstructions}
                    onChange={e => setPvInstructions(e.target.value)}
                    placeholder="Observations à intégrer dans le PV…"
                    rows={4}
                    style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '13px', width: '100%', resize: 'vertical', marginBottom: '8px' }}
                  />
                  <button
                    type="button"
                    className={styles.secondaryButton}
                    onClick={() => void handleGeneratePV(rapportPerimetre)}
                    disabled={actionLoading === 'pv' || !analyseRapportsPrete}
                    title={analyseRapportsPrete ? undefined : 'Aucune analyse à jour pour ce périmètre'}
                    style={{ background: 'var(--tenant-primary, #1f6b5c)', color: '#fff', borderColor: 'var(--tenant-primary, #1f6b5c)', width: '100%', justifyContent: 'center' }}
                  >
                    <FileText size={15} />
                    {actionLoading === 'pv' ? 'Génération...' : 'Générer le PV'}
                  </button>
                </div>}
              </div>
            )}

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '16px' }}>
              <div style={{ width: '260px', maxWidth: '100%', flexShrink: 0 }}>
                <h3 style={{ fontSize: '13px', fontWeight: '600', marginBottom: '8px' }}>Rapports générés ({reports.length})</h3>
                {reports.length === 0 ? (
                  <div className={styles.emptyBox} style={{ padding: '16px' }}>Aucun rapport.</div>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                    {reports.map(r => (
                      <button
                        key={r.id}
                        type="button"
                        onClick={() => setSelectedReport(r)}
                        style={{
                          background: selectedReport?.id === r.id ? 'var(--tableau-brand-soft)' : '#fff',
                          border: `1px solid ${selectedReport?.id === r.id ? 'var(--tenant-primary, #1f6b5c)' : '#e5e7eb'}`,
                          borderRadius: '6px',
                          padding: '10px 12px',
                          cursor: 'pointer',
                          textAlign: 'left',
                          width: '100%',
                        }}
                      >
                        <div style={{ fontSize: '12px', fontWeight: '600', color: '#1f2933' }}>{r.titre}</div>
                        <div style={{ fontSize: '11px', color: '#9ca3af', marginTop: '2px' }}>
                          {r.type_rapport} · {r.exercice} · {new Date(r.created_at).toLocaleDateString('fr-FR')}
                        </div>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {selectedReport && (
                <div style={{ flex: '1 1 280px', minWidth: 0, background: '#fff', border: '1px solid #e5e7eb', borderRadius: '8px', padding: '16px' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '12px' }}>
                    <h3 style={{ fontSize: '14px', fontWeight: '600' }}>{selectedReport.titre}</h3>
                    {selectedReport.contenu && (
                      <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                        <button
                          type="button"
                          className={styles.secondaryButton}
                          onClick={() => void handleReportPdf(selectedReport)}
                          disabled={actionLoading === `pdf-${selectedReport.id}`}
                          style={{ background: 'var(--tenant-primary, #1f6b5c)', color: '#fff', borderColor: 'var(--tenant-primary, #1f6b5c)' }}
                        >
                          <FileText size={15} />
                          {actionLoading === `pdf-${selectedReport.id}` ? 'Génération...' : 'Télécharger le PDF'}
                        </button>
                        <button
                          type="button"
                          className={styles.secondaryButton}
                          onClick={handleExport}
                        >
                          Exporter .txt
                        </button>
                      </div>
                    )}
                  </div>
                  <pre style={{
                    fontFamily: 'monospace',
                    fontSize: '12px',
                    whiteSpace: 'pre-wrap',
                    wordBreak: 'break-word',
                    color: '#1f2933',
                    background: '#f9fafb',
                    borderRadius: '6px',
                    padding: '16px',
                    maxHeight: '500px',
                    overflowY: 'auto',
                    lineHeight: '1.6',
                  }}>
                    {selectedReport.contenu ?? 'Contenu non disponible.'}
                  </pre>
                </div>
              )}
            </div>
          </section>
        )}

        {activeTab === 'journal' && (
          <section className={styles.managerWorkspace}>
            <div className={styles.mailToolbar}>
              <div>
                <h2 className={styles.sectionTitle}>Journal des actions</h2>
                <p className={styles.sectionSubtitle}>
                  Ce que le module a enregistré : corrections, décisions et questions posées à
                  l'assistant. Les 100 entrées les plus récentes.
                </p>
              </div>
            </div>

            {journalLoading ? (
              <div className={styles.emptyBox}>Chargement du journal…</div>
            ) : journal.length === 0 ? (
              <div className={styles.emptyBox}>Aucune action enregistrée pour ce conseil.</div>
            ) : (
              <div style={{ overflowX: 'auto' }}>
                <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '12px' }}>
                  <thead>
                    <tr>
                      <th style={baseThStyle}>Date</th>
                      <th style={baseThStyle}>Action</th>
                      <th style={baseThStyle}>Cible</th>
                      <th style={baseThStyle}>Détail</th>
                    </tr>
                  </thead>
                  <tbody>
                    {journal.map(entree => (
                      <tr key={entree.id} style={{ borderBottom: '1px solid #f3f4f6' }}>
                        <td style={{ ...baseTdStyle, whiteSpace: 'nowrap' }}>
                          {new Date(entree.created_at).toLocaleString('fr-FR')}
                        </td>
                        <td style={baseTdStyle}>{LIBELLES_AUDIT[entree.action] || entree.action}</td>
                        <td style={baseTdStyle}>
                          {entree.target_type ? `${entree.target_type}${entree.target_id ? ` #${entree.target_id}` : ''}` : '—'}
                        </td>
                        <td style={{ ...baseTdStyle, color: '#6b7280' }}>{resumerAudit(entree)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        )}

        {activeTab === 'signature' && <TableauSignatureSceau canEdit={canSettings} />}

        {activeTab === 'transferts' && <TableauTransferts canEdit={canCorrect} />}

        {activeTab === 'reglages' && (
          <section className={styles.managerWorkspace}>
            <div className={styles.mailToolbar}>
              <div>
                <h2 className={styles.sectionTitle}>Règles de délibération</h2>
                <p className={styles.sectionSubtitle}>
                  Ces règles décident des conclusions : elles valent pour tout l'exercice choisi,
                  quel que soit le fichier par lequel la situation est arrivée.
                </p>
              </div>
            </div>

            {exercicesConnus.length === 0 ? (
              <div className={styles.emptyBox}>
                Aucun import : les règles s'appliquent à un exercice, il faut donc en charger un d'abord.
              </div>
            ) : (
              <div style={{ background: '#fff', border: '1px solid #e5e7eb', borderRadius: '8px', padding: '16px' }}>
                <label style={{ display: 'grid', gap: '5px', fontSize: '12px', fontWeight: 600, maxWidth: '260px', marginBottom: '16px' }}>
                  Exercice concerné
                  <select
                    value={exerciceTravail}
                    onChange={event => choisirExercice(event.target.value)}
                    style={{ padding: '8px 10px', border: '1px solid #c9ccd2', borderRadius: '5px' }}
                  >
                    {exercicesProposes.map(ex => <option key={ex} value={ex}>{ex}</option>)}
                  </select>
                </label>

                <div style={{ display: 'flex', gap: '16px', flexWrap: 'wrap' }}>
                  <div>
                    <label style={{ fontSize: '12px', fontWeight: '600', color: '#374151', display: 'block', marginBottom: '4px' }}>Heures de formation min. (par défaut)</label>
                    <input type="number" min={0} value={reglages.heures_formation_min ?? 120}
                      disabled={!canSettings}
                      onChange={e => setReglages(r => ({ ...r, heures_formation_min: Number(e.target.value) }))}
                      style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '13px', width: '120px' }} />
                  </div>
                  <div>
                    <label style={{ fontSize: '12px', fontWeight: '600', color: '#374151', display: 'block', marginBottom: '4px' }}>Seuil d'âge (exemption)</label>
                    <input type="number" min={0} value={reglages.age_seuil ?? 60}
                      disabled={!canSettings}
                      onChange={e => setReglages(r => ({ ...r, age_seuil: Number(e.target.value) }))}
                      style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '13px', width: '120px' }} />
                  </div>
                  <div>
                    <label style={{ fontSize: '12px', fontWeight: '600', color: '#374151', display: 'block', marginBottom: '4px' }}>Au-delà du seuil d'âge</label>
                    <select value={reglages.age_action ?? 'a_deliberer'}
                      disabled={!canSettings}
                      onChange={e => setReglages(r => ({ ...r, age_action: e.target.value as TableauReglages['age_action'] }))}
                      style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '13px', width: '220px' }}>
                      <option value="a_deliberer">Marquer « À délibérer »</option>
                      <option value="inscrit">Valider directement (En règle)</option>
                      <option value="aucune">Ne rien changer (soumis au minimum d'heures)</option>
                    </select>
                  </div>
                  <div>
                    <label style={{ fontSize: '12px', fontWeight: '600', color: '#374151', display: 'block', marginBottom: '4px' }}>Ancienneté « nouveau membre » (ans)</label>
                    <input type="number" min={1} value={reglages.nouveau_anciennete_ans ?? 3}
                      disabled={!canSettings}
                      onChange={e => setReglages(r => ({ ...r, nouveau_anciennete_ans: Number(e.target.value) }))}
                      style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '13px', width: '120px' }} />
                  </div>
                  <label style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '13px', color: '#374151', alignSelf: 'flex-end', paddingBottom: '8px' }}>
                    <input type="checkbox" checked={reglages.exempter_nouveaux ?? true}
                      disabled={!canSettings}
                      onChange={e => setReglages(r => ({ ...r, exempter_nouveaux: e.target.checked }))} />
                    Exempter les nouveaux membres de formation
                  </label>
                  <div>
                    <label style={{ fontSize: '12px', fontWeight: '600', color: '#374151', display: 'block', marginBottom: '4px' }}>
                      Unité citée dans le relevé de situation
                    </label>
                    <select value={reglages.unite_releve_service_id ?? 0}
                      disabled={!canSettings}
                      title="Le relevé nomme la qualité du membre dans cette unité : « Trésorière du Conseil Provincial », « Membre du Conseil Provincial »."
                      onChange={e => setReglages(r => ({ ...r, unite_releve_service_id: Number(e.target.value) }))}
                      style={{ border: '1px solid #d1d5db', borderRadius: '5px', padding: '7px 10px', fontSize: '13px', width: '240px' }}>
                      <option value={0}>Par défaut : le Conseil</option>
                      {(reglages.unites_options || []).map(unite => <option key={unite.id} value={unite.id}>{unite.libelle}</option>)}
                    </select>
                  </div>
                </div>

                <PostesCotisation
                  key={selectedImport?.exercice}
                  exercice={selectedImport?.exercice}
                  postes={reglages.postes_cotisation ?? {}}
                  options={reglages.postes_cotisation_options ?? {}}
                  modifiable={canSettings}
                  onChange={postes_cotisation => setReglages(r => ({ ...r, postes_cotisation }))}
                />

                <ReglesParCategorie
                  reglages={reglages}
                  modifiable={canSettings}
                  onChange={modif => setReglages(r => ({ ...r, ...modif }))}
                />

                <PaliersFormation
                  exercice={selectedImport?.exercice}
                  paliers={reglages.formation_paliers ?? PALIERS_PAR_DEFAUT}
                  heuresMin={reglages.heures_formation_min ?? 120}
                  modifiable={canSettings}
                  onChange={formation_paliers => setReglages(r => ({ ...r, formation_paliers }))}
                  retour={reglages.formation_retour ?? RETOUR_PAR_DEFAUT}
                  onChangeRetour={formation_retour => setReglages(r => ({ ...r, formation_retour }))}
                  anneesMin={reglages.retour_annees_min ?? RETOUR_ANNEES_PAR_DEFAUT}
                  onChangeAnneesMin={retour_annees_min => setReglages(r => ({ ...r, retour_annees_min }))}
                />

                <p style={{ fontSize: '12px', color: '#6b7280', marginTop: '14px' }}>
                  Enregistrer relance l'analyse du périmètre en cours : les conclusions déjà
                  calculées seraient sinon celles des anciennes règles.
                </p>

                {canSettings && (
                  <button type="button" className={styles.secondaryButton}
                    onClick={() => void handleSaveReglages()}
                    disabled={actionLoading === 'reglages' || !selectedImport}
                    style={{ marginTop: '8px', background: 'var(--tenant-primary, #1f6b5c)', color: '#fff', borderColor: 'var(--tenant-primary, #1f6b5c)' }}>
                    <Settings size={15} />
                    {actionLoading === 'reglages' ? 'Application...' : 'Enregistrer et recalculer'}
                  </button>
                )}
              </div>
            )}
          </section>
        )}
      </div>

      {lotDeliberationOuvert && (
        <DeliberationLotModal
          selection={{
            exercice: base?.exercice || undefined,
            ...(selectionFiltre ? { filtres: filtresReleves } : { numeros: [...selectionReleves.keys()] }),
          }}
          libelleSelection={libelleSelection}
          categorieMotifs={categorieLot === 'Société' ? 'Société' : undefined}
          criteres={categorieLot ? conditionsActives(categorieLot, reglages) : ['cotisation', 'formation', 'assurance', 'chiffre_affaires']}
          onClose={() => setLotDeliberationOuvert(false)}
          onDone={() => {
            setSelectionFiltre(false)
            setSelectionReleves(new Map())
            setBaseRefresh(valeur => valeur + 1)
          }}
        />
      )}

      {lotOuvert && (
        <RelevesLotModal
          selection={{
            exercice: base?.exercice || undefined,
            ...(selectionFiltre ? { filtres: filtresReleves } : { numeros: [...selectionReleves.keys()] }),
          }}
          libelleSelection={libelleSelection}
          onClose={() => setLotOuvert(false)}
          onProgress={rafraichirReleves}
        />
      )}

      {releveMembre && (
        <ReleveSituationModal
          membre={releveMembre}
          exercice={base?.exercice || undefined}
          onClose={() => setReleveMembre(null)}
          onSent={rafraichirReleves}
        />
      )}

      {correctionMembre && (
        <CorrectionMembreModal
          membre={correctionMembre}
          exercice={base?.exercice || undefined}
          onClose={() => setCorrectionMembre(null)}
          onSaved={() => {
            setCorrectionMembre(null)
            setBaseRefresh(valeur => valeur + 1)
          }}
        />
      )}

      {statutActifMembre && (
        <StatutActifModal
          membre={statutActifMembre}
          exercice={base?.exercice || undefined}
          onClose={() => setStatutActifMembre(null)}
          onSaved={() => {
            setStatutActifMembre(null)
            setBaseRefresh(valeur => valeur + 1)
          }}
        />
      )}

      {explicationMembre && explicationMembre.designation.numero_ordre && (() => {
        const { designation, dossier } = explicationMembre
        const numero = designation.numero_ordre!
        const puis = (action: () => void) => () => { setExplicationMembre(null); action() }
        return (
          <ExplicationMembreModal
            numeroOrdre={numero}
            nom={designation.nom}
            exercice={base?.exercice || undefined}
            onClose={() => setExplicationMembre(null)}
            onEnvoyer={canNotify ? puis(() => setReleveMembre({ numero_ordre: numero, nom: designation.nom })) : undefined}
            onDeliberer={canDecide ? puis(() => setDeliberationMembre(designation)) : undefined}
            onCorriger={canCorrect ? puis(() => (dossier ? openCorrection(dossier) : setCorrectionMembre(designation))) : undefined}
            dernierEnvoi={dernierReleve(numero)?.date}
          />
        )
      })()}
      {deliberationMembre && (
        <DeliberationMembreModal
          membre={deliberationMembre}
          exercice={base?.exercice || undefined}
          criteres={conditionsActives(deliberationMembre.categorie, reglages)}
          onClose={() => setDeliberationMembre(null)}
          onSaved={() => {
            setDeliberationMembre(null)
            setBaseRefresh(valeur => valeur + 1)
          }}
        />
      )}

      {sortieMembre && (
        <SortieMembreModal
          membre={sortieMembre}
          onClose={() => setSortieMembre(null)}
          onSaved={() => {
            setSortieMembre(null)
            setBaseRefresh(valeur => valeur + 1)
          }}
        />
      )}

      {correctionDossier && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="tableau-correction-title"
          style={{ position: 'fixed', inset: 0, zIndex: 80, background: 'rgba(17, 24, 39, 0.45)', display: 'grid', placeItems: 'center', padding: '16px' }}
          onMouseDown={event => { if (event.target === event.currentTarget) setCorrectionDossier(null) }}
        >
          <div style={{ width: 'min(620px, 100%)', maxHeight: '90vh', overflowY: 'auto', background: '#fff', borderRadius: '8px', border: '1px solid #d8dadd', boxShadow: '0 20px 50px rgba(0,0,0,.22)' }}>
            <div className={styles.mailToolbar}>
              <div>
                <h2 id="tableau-correction-title" className={styles.sectionTitle}>Corriger le dossier</h2>
                <p className={styles.sectionSubtitle}>{correctionDossier.nom} · exercice {correctionDossier.exercice}</p>
              </div>
              <button type="button" className={styles.secondaryButton} onClick={() => setCorrectionDossier(null)} title="Fermer" aria-label="Fermer">
                <X size={16} />
              </button>
            </div>
            <div style={{ padding: '16px', display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))', gap: '12px' }}>
              {([
                ['numero_ordre', "N° d'ordre"],
                ['nom', 'Nom'],
                ['email', 'E-mail'],
                ['telephone', 'Téléphone'],
              ] as const).map(([field, label]) => (
                <label key={field} style={{ display: 'grid', gap: '5px', fontSize: '12px', fontWeight: 600 }}>
                  {label}
                  <input
                    value={correctionForm[field]}
                    onChange={event => setCorrectionForm(current => ({ ...current, [field]: event.target.value }))}
                    style={{ padding: '8px 10px', border: '1px solid #c9ccd2', borderRadius: '5px' }}
                  />
                </label>
              ))}
              <label style={{ display: 'grid', gap: '5px', fontSize: '12px', fontWeight: 600 }}>
                Catégorie
                <select value={correctionForm.categorie} onChange={event => setCorrectionForm(current => ({ ...current, categorie: event.target.value }))} style={{ padding: '8px 10px', border: '1px solid #c9ccd2', borderRadius: '5px' }}>
                  {categoriesCorrection.map(item => (
                    <option key={item} value={item}>
                      {(TABLEAU_CATEGORIES as readonly string[]).includes(item) ? item : `${item} (valeur actuelle)`}
                    </option>
                  ))}
                </select>
              </label>
              {([
                ['cotisation', 'Cotisation'],
                ['assurance', 'Assurance'],
              ] as const).map(([field, label]) => (
                <label key={field} style={{ display: 'grid', gap: '5px', fontSize: '12px', fontWeight: 600 }}>
                  {label}
                  <select value={correctionForm[field]} onChange={event => setCorrectionForm(current => ({ ...current, [field]: event.target.value }))} style={{ padding: '8px 10px', border: '1px solid #c9ccd2', borderRadius: '5px' }}>
                    <option value="">Conserver la valeur actuelle</option>
                    <option value="true">Oui</option>
                    <option value="false">Non</option>
                    <option value="clear">Effacer la valeur</option>
                  </select>
                </label>
              ))}
              <label style={{ gridColumn: '1 / -1', display: 'grid', gap: '5px', fontSize: '12px', fontWeight: 600 }}>
                Motif de la correction
                <textarea
                  value={correctionForm.motif}
                  onChange={event => setCorrectionForm(current => ({ ...current, motif: event.target.value }))}
                  rows={3}
                  maxLength={500}
                  required
                  style={{ padding: '8px 10px', border: '1px solid #c9ccd2', borderRadius: '5px', resize: 'vertical' }}
                />
              </label>
            </div>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '8px', padding: '0 16px 16px' }}>
              <button type="button" className={styles.secondaryButton} onClick={() => setCorrectionDossier(null)}>Annuler</button>
              <button
                type="button"
                className={styles.secondaryButton}
                disabled={actionLoading === 'correction' || correctionForm.motif.trim().length < 3}
                onClick={() => void handleCorrection()}
                style={{ background: 'var(--tenant-primary, #1f6b5c)', color: '#fff', borderColor: 'var(--tenant-primary, #1f6b5c)' }}
              >
                <Save size={15} />
                {actionLoading === 'correction' ? 'Enregistrement...' : 'Enregistrer'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

import { useEffect, useRef, useState } from 'react'
import * as XLSX from 'xlsx'
import {
  apercuBilanForco, downloadTableauImportAnnote, uploadTableauExcel,
  type BilanForcoApercu, type BilanMode, type TableauImportResult,
} from '../api/tableau'
import ApercuBilanForco from './ApercuBilanForco'
import styles from './ImportModules.module.css'

interface ImportTableauDossiersProps {
  exercice: string
  onExerciceChange: (value: string) => void
  onImported: (importId: number | null) => void
  /** Source imposée par l'écran appelant : les onglets de source sont alors masqués. */
  source?: SourceType
}

export type SourceType = 'tableau' | 'personnes_physiques' | 'personnes_morales' | 'chiffres_affaires' | 'assurances' | 'bilan_forco' | 'stagiaires'

// Contrat d'import — miroir des adaptateurs serveur (`source_adapters.py`).
const SOURCES: Record<SourceType, {
  shortTitle: string
  title: string
  description: string
  accent: string
  required: string[]
  optional: string[]
}> = {
  tableau: {
    shortTitle: 'Tableau',
    title: 'Tableau des experts-comptables',
    description: 'Classeur complet : il alimente la base et l’analyse.',
    accent: 'expertAccentSec',
    required: ["N° d'ordre", 'Nom, post-noms et prénoms (Dénomination pour une société)'],
    optional: [
      'Sexe', 'N° téléphone', 'E-mail', 'Date naissance', 'Ancienneté', "Cabinet d'attache", 'Employeur',
      'Associé gérant', 'NIF', 'Cotisation', 'Assurance', "Chiffre d'affaires", 'NHV',
    ],
  },
  personnes_physiques: {
    shortTitle: 'Personnes physiques',
    title: 'Source détaillée — personnes physiques',
    description: 'Fiches EC au format Membres PP CP, rapprochées du référentiel national.',
    accent: 'expertAccentIndependant',
    required: ['N°Ordrre', 'Nom'],
    optional: [
      'Sexe', 'Actif', 'Date naissance', 'Téléphone', 'Email', 'Province', 'Statut',
      'N° impôt', 'Assuré', 'AMLCO', '% 120 FOR', '%80 FOR',
    ],
  },
  personnes_morales: {
    shortTitle: 'Personnes morales',
    title: 'Source détaillée — personnes morales',
    description: 'Fiches SEC au format Membres PM CP, rapprochées du référentiel national.',
    accent: 'expertAccentCabinet',
    required: ['N° Ordre', 'Société'],
    optional: [
      'Associé gérant', 'Téléphone', 'Email', 'Province', 'Sigle', 'Raison sociale',
      'Lieu création', 'Numéro impôt', 'Solde', 'Nb empl', 'Nb EC', 'Nb StA',
    ],
  },
  chiffres_affaires: {
    shortTitle: 'Chiffres d’affaires',
    title: 'Source détaillée — chiffres d’affaires',
    description: 'Déclarations au format CA membres CP, par année et devise.',
    accent: 'expertAccentSalarie',
    required: ["N° d'ordre", 'Membre', 'AN.'],
    optional: ['Actif', 'Dev', 'CA facturé', 'CA collecté', 'Date maj'],
  },
  assurances: {
    shortTitle: 'Assurances',
    title: 'Source détaillée — assurances',
    description: 'Déclarations au format Déclarations assurance gestionnaire CP.',
    accent: 'expertAccentNational',
    required: ["Membre (N° d'ordre puis nom)"],
    optional: ['Déclaré', 'Souscrit', 'Fin couverture', 'Année de souscription', 'Assureur', 'Période'],
  },
  bilan_forco: {
    shortTitle: 'BilanForco',
    title: 'Source détaillée — BilanForco',
    description: 'Synthèse des bilans Forco sur 3 ans : formations, heures déclarées et validées.',
    accent: 'expertAccentSec',
    required: ['N° ordre', 'Membre', 'Hv1', 'Hv2', 'Hv3', 'Hr1 à Hr3 et Σ (mode 2)'],
    optional: [
      'Province', 'Année 1 à 3', 'N1 à N3', 'Hd1', 'Hd2', 'Hd3', 'Σ (mode 1)', '%120H',
    ],
  },
  stagiaires: {
    shortTitle: 'Stagiaires',
    title: 'Source détaillée — stagiaires',
    description: 'Liste des stagiaires, au format de l’import de la trésorerie : chaque ligne est un stagiaire.',
    accent: 'expertAccentStagiaire',
    required: ["N° d'ordre", 'Noms'],
    optional: [
      'Sexe', "Province d'attache", 'Maître de stage', 'Cabinet de stage', 'Date de début du stage',
      'N° de téléphone', 'E-mail', 'Situation',
    ],
  },
}

// Colonnes de la liste des stagiaires, celles du modèle de la trésorerie
// (`ImportModules.tsx`) : un même fichier sert aux deux imports.
const COLONNES_STAGIAIRES = [
  "N° d'ordre", 'Noms', 'Sexe', "Province d'attache", 'Maître de stage', 'Cabinet de stage',
  'Date de début du stage', 'N° de téléphone', 'E-mail', 'Situation',
]

// Colonnes du bilan Forco, telles que la synthèse les porte. Par
// année : N = nombre de formations, Hd = heures déclarées, Hv = heures validées.
const COLONNES_BILAN_FORCO = [
  'N° ordre', 'Membre', 'Province', 'N1', 'Hd1', 'Hv1', 'N2', 'Hd2', 'Hv2',
  'N3', 'Hd3', 'Hv3', 'Σ', '%120H',
]

// Mode 2 : les heures retenues (Hr) en plus, dont Σ est le total.
const COLONNES_BILAN_FORCO_RETENUES = [
  'N° ordre', 'Membre', 'Province', 'Année 1', 'Hd1', 'Hv1', 'Hr1', 'Année 2', 'Hd2', 'Hv2', 'Hr2',
  'Année 3', 'Hd3', 'Hv3', 'Hr3', 'Σ',
]

const CATEGORIES = ['Société', 'EC Cabinet', 'EC Indépendant', 'EC Salarié', 'Stagiaire']

// Une feuille par section, aux libellés de l'export du Tableau (`exporter.py`).
// Seul « NHV » (nombre d'heures validées) alimente les heures au parseur : un
// « Heures formation » y est lu comme un OUI/NON. Âge et Conclusion n'y sont pas :
// l'application les calcule.
const IDENTITE_EC = ['N°', "N° d'ordre", 'Nom, post-noms et prénoms', 'Sexe', 'N° téléphone', 'E-mail', 'Date naissance', 'Ancienneté']
const IDENTITE_EC_EXEMPLE = ['M', '(+243)810000000', 'exemple@onec.cd', '15/06/1980', 'Ancien']

const FEUILLES_MODELE_TABLEAU: { nom: string; section: string; colonnes: string[]; exemple: (string | number)[] }[] = [
  {
    nom: 'SOCIETES',
    section: "SECTION C : SOCIETES D'EXPERTISE COMPTABLE",
    colonnes: ['N°', "N° d'ordre", 'Dénomination', 'Associé gérant', 'NIF', 'N° téléphone', 'E-mail', 'Cotisation', 'Assurance', "Chiffre d'affaires"],
    exemple: [1, 'SEC/18.99001', 'EXEMPLE CABINET SARL', 'EXEMPLE Gérant', 'A0000000X', '(+243)810000000', 'contact@exemple.cd', 'OUI', 'OUI', 'OUI'],
  },
  {
    nom: 'EC EN CABINET',
    section: 'SECTION A1 : EXPERTS-COMPTABLES EN CABINET',
    colonnes: [...IDENTITE_EC, "Cabinet d'attache", 'Cotisation', 'NHV'],
    exemple: [1, 'EC/16.99001', 'EXEMPLE EN CABINET Jean', ...IDENTITE_EC_EXEMPLE, 'EXEMPLE CABINET SARL', 'OUI', 120],
  },
  {
    nom: 'EC INDEPENDANTS',
    section: 'SECTION A2 : EXPERTS-COMPTABLES INDEPENDANTS',
    colonnes: [...IDENTITE_EC, 'NIF', 'Cotisation', 'Assurance valide', "Chiffre d'affaires", 'NHV'],
    exemple: [1, 'EC/17.99002', 'EXEMPLE INDEPENDANT Marie', ...IDENTITE_EC_EXEMPLE, 'A0000000X', 'OUI', 'OUI', 'OUI', 120],
  },
  {
    nom: 'EC SALARIES',
    section: 'SECTION B : EXPERTS-COMPTABLES SALARIES',
    colonnes: [...IDENTITE_EC, 'Employeur', 'Cotisation', 'NHV'],
    exemple: [1, 'EC/16.99003', 'EXEMPLE SALARIE Paul', ...IDENTITE_EC_EXEMPLE, 'EXEMPLE EMPLOYEUR SA', 'OUI', 120],
  },
  {
    nom: 'STAGIAIRES',
    section: 'STAGIAIRES',
    colonnes: ['N°', "N° d'ordre", 'Nom', 'Sexe', 'Téléphone', 'E-mail', 'Maître de stage', 'Cabinet de stage', 'Date de début du stage', 'Cotisation'],
    exemple: [1, 'ECS/24.99001', 'EXEMPLE STAGIAIRE Anne', 'F', '(+243)810000000', 'stagiaire@exemple.cd', 'EXEMPLE Maître', 'EXEMPLE CABINET SARL', '02/09/2024', 'OUI'],
  },
]

// Une seule colonne : le parseur ne prend jamais ces lignes pour un en-tête.
const CONSIGNES_MODELE_TABLEAU = [
  'Modèle du Tableau des experts-comptables : une feuille par section.',
  '',
  "1. Remplacez la ligne d'exemple de chaque feuille : laissée en place, elle serait importée comme un membre.",
  "2. Ne renommez ni les feuilles, ni les colonnes : le nom de la feuille donne la catégorie du membre. Une section sans membre peut rester vide.",
  "3. N° d'ordre : il relie le membre à ses situations précédentes. Sans lui, la ligne est importée mais non rattachée.",
  '4. Cotisation, Assurance, Chiffre d\'affaires : OUI ou NON.',
  "5. NHV : nombre d'heures validées, par exemple 120.",
  '6. Date naissance : JJ/MM/AAAA. Elle sert à calculer l\'âge.',
  "7. Ancienneté : déduite de l'année du N° d'ordre et de l'exercice (inscrit l'année de l'exercice : Nouveau ; avant : Ancien). La colonne ne sert que si le N° d'ordre est illisible.",
  "8. Une cellule vide n'efface pas ce qui était déjà connu du membre.",
  "9. La conclusion (En règle / Non en règle / À délibérer) est calculée à l'analyse : ne la saisissez pas.",
]

interface FeuilleApercu {
  nom: string
  lignes: number
}

const aujourdhui = () => {
  const now = new Date()
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60_000)
  return local.toISOString().slice(0, 10)
}

/**
 * La date de situation à proposer pour un exercice : aujourd'hui s'il est en
 * cours ou clos depuis l'an dernier (en janvier 2027, on importe encore 2026),
 * le 31 décembre s'il est plus ancien. Le serveur refuse les autres dates.
 * Rend `date` telle quelle si elle convient déjà.
 */
const datePourExercice = (exercice: string, date: string) => {
  const annees: string[] = [...(exercice.match(/20\d{2}/g) ?? [])].sort()
  if (!annees.length || annees.includes(date.slice(0, 4))) return date
  const jour = aujourdhui()
  const derniere = annees[annees.length - 1]
  if (annees.includes(jour.slice(0, 4)) || jour.slice(0, 4) === String(Number(derniere) + 1)) return jour
  return derniere < jour.slice(0, 4) ? `${derniere}-12-31` : `${annees[0]}-01-01`
}

/** La date la plus tardive admise : aujourd'hui dans l'année qui suit l'exercice, sinon son 31 décembre. */
const dateMaximale = (annees: string[]) => {
  if (!annees.length) return undefined
  const derniere = annees[annees.length - 1]
  const jour = aujourdhui()
  if (jour.slice(0, 4) <= derniere) return `${derniere}-12-31`
  const suivante = String(Number(derniere) + 1)
  return jour.slice(0, 4) === suivante ? jour : `${suivante}-12-31`
}

const tailleLisible = (octets: number) =>
  octets < 1024 * 1024 ? `${Math.max(1, Math.round(octets / 1024))} Ko` : `${(octets / (1024 * 1024)).toFixed(1)} Mo`

export default function ImportTableauDossiers({ exercice, onExerciceChange, onImported, source: sourceImposee }: ImportTableauDossiersProps) {
  const [importing, setImporting] = useState(false)
  const [sourceType, setSourceType] = useState<SourceType>(sourceImposee ?? 'tableau')
  const [dateSituation, setDateSituation] = useState(() => datePourExercice(exercice, aujourdhui()))
  useEffect(() => { setDateSituation(date => datePourExercice(exercice, date)) }, [exercice])
  const anneesExercice: string[] = [...(exercice.match(/20\d{2}/g) ?? [])].sort()
  const [fichier, setFichier] = useState<File | null>(null)
  const [feuilles, setFeuilles] = useState<FeuilleApercu[]>([])
  const [lectureErreur, setLectureErreur] = useState<string | null>(null)
  const [showGuide, setShowGuide] = useState(false)
  const [annoteErreur, setAnnoteErreur] = useState<string | null>(null)
  const [result, setResult] = useState<(Partial<TableauImportResult> & {
    success: boolean
    message: string
    errors: TableauImportResult['errors']
  }) | null>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  // BilanForco : le mode choisi à la main, sinon celui que le serveur propose.
  const [modeChoisi, setModeChoisi] = useState<BilanMode | null>(null)
  const [apercu, setApercu] = useState<BilanForcoApercu | null>(null)
  const [apercuEnCours, setApercuEnCours] = useState(false)
  const [apercuErreur, setApercuErreur] = useState<string | null>(null)
  const estBilan = sourceType === 'bilan_forco'
  const mode = modeChoisi ?? apercu?.mode ?? null

  // Tout changement de fichier, d'exercice, de date ou de mode périme l'aperçu.
  useEffect(() => {
    setApercu(null)
    setApercuErreur(null)
    if (!estBilan || !fichier || !/20\d{2}/.test(exercice) || !dateSituation) {
      setApercuEnCours(false)
      return
    }
    let annule = false
    setApercuEnCours(true)
    const attente = window.setTimeout(() => {
      apercuBilanForco(exercice.trim(), fichier, dateSituation, modeChoisi)
        .then(resultat => { if (!annule) setApercu(resultat) })
        .catch((error: any) => {
          if (!annule) setApercuErreur(String(error?.data?.detail || error?.message || "L'aperçu n'a pas pu être calculé."))
        })
        .finally(() => { if (!annule) setApercuEnCours(false) })
    }, 300)
    return () => { annule = true; window.clearTimeout(attente) }
  }, [estBilan, fichier, exercice, dateSituation, modeChoisi])

  const source = SOURCES[sourceType]
  const totalLignes = feuilles.reduce((sum, f) => sum + f.lignes, 0)
  const canImport = !importing && !!fichier && !!exercice.trim() && !!dateSituation
    && (!estBilan || (!!apercu && apercu.refus.length === 0))

  const downloadTemplate = () => {
    if (sourceType === 'personnes_physiques') {
      const headers = [
        'N°Ordrre', 'Nom', 'Sexe', 'Actif', 'Date naissance', 'Téléphone', 'Email', 'Province',
        'Statut', 'N° impôt', 'Assuré', 'AMLCO', '% 120 FOR', '%80 FOR',
      ]
      const rows = [{
        'N°Ordrre': 'EC/18.99003',
        Nom: 'EXEMPLE Jean',
        Sexe: 'M',
        Actif: 'oui',
        'Date naissance': '01/12/1960',
        Téléphone: '(+243)810000000',
        Email: 'exemple@onec.cd',
        Province: 'KINSHASA',
        Statut: 'en cabinet',
        'N° impôt': '',
        Assuré: 'non',
        AMLCO: 'non',
        '% 120 FOR': '',
        '%80 FOR': '',
      }]
      const ws = XLSX.utils.json_to_sheet(rows, { header: headers })
      const wb = XLSX.utils.book_new()
      XLSX.utils.book_append_sheet(wb, ws, 'Sheet1')
      XLSX.writeFile(wb, 'Membres_PP_CP.xlsx')
      return
    }

    if (sourceType === 'personnes_morales') {
      const headers = [
        'N° Ordre', 'Société', 'Associé gérant', 'Téléphone', 'Email', 'Province', 'Sigle',
        'Raison sociale', 'Lieu création', 'Numéro impôt', 'Solde', 'Nb empl', 'Nb EC', 'Nb StA',
      ]
      const rows = [{
        'N° Ordre': 'SEC/18.99001',
        Société: 'CABINET EXEMPLE SARL',
        'Associé gérant': 'GERANT Exemple',
        Téléphone: '(+243)810000000',
        Email: 'contact@cabinet-exemple.cd',
        Province: 'KINSHASA',
        Sigle: 'CE SARL',
        'Raison sociale': 'CABINET EXEMPLE',
        'Lieu création': 'Kinshasa',
        'Numéro impôt': 'A0000000X',
        Solde: 0,
        'Nb empl': 10,
        'Nb EC': 1,
        'Nb StA': 0,
      }]
      const ws = XLSX.utils.json_to_sheet(rows, { header: headers })
      const wb = XLSX.utils.book_new()
      XLSX.utils.book_append_sheet(wb, ws, 'Sheet1')
      XLSX.writeFile(wb, 'Membres_PM_CP.xlsx')
      return
    }

    if (sourceType === 'chiffres_affaires') {
      const headers = ["N° d'ordre", 'Membre', 'Actif', 'AN.', 'Dev', 'CA facturé', 'CA collecté', 'Date maj']
      const rows = [{
        "N° d'ordre": 'EC/17.99002',
        Membre: 'MEMBRE EXEMPLE',
        Actif: 'oui',
        'AN.': 2024,
        Dev: 'USD',
        'CA facturé': 8360,
        'CA collecté': 7000,
        'Date maj': '18/08/2025',
      }]
      const ws = XLSX.utils.json_to_sheet(rows, { header: headers })
      const wb = XLSX.utils.book_new()
      XLSX.utils.book_append_sheet(wb, ws, 'Sheet1')
      XLSX.writeFile(wb, 'CA_membres_CP.xlsx')
      return
    }

    if (sourceType === 'assurances') {
      const headers = ['Membre', 'Déclaré', 'Souscrit', 'Fin couverture', 'Année de souscription', 'Assureur', 'Période']
      const rows = [{
        Membre: 'SEC/20.99005 CABINET EXEMPLE SARL',
        Déclaré: '09/08/2024',
        Souscrit: '29/05/2024',
        'Fin couverture': '21/05/2025',
        'Année de souscription': 2024,
        Assureur: 'MAYFAIR Insurance Congo SA',
        Période: '2024 - 2025',
      }]
      const ws = XLSX.utils.json_to_sheet(rows, { header: headers })
      const wb = XLSX.utils.book_new()
      XLSX.utils.book_append_sheet(wb, ws, 'Sheet1')
      XLSX.writeFile(wb, 'Declarations_assurance_gestionnaire_CP.xlsx')
      return
    }

    if (sourceType === 'stagiaires') {
      const exemple = [
        'ECS/24.99001', 'EXEMPLE STAGIAIRE Anne', 'F', 'KINSHASA', 'EXEMPLE Maître', 'EXEMPLE CABINET SARL',
        '02/09/2024', '(+243)810000000', 'stagiaire@exemple.cd', 'Actif',
      ]
      const ws = XLSX.utils.aoa_to_sheet([COLONNES_STAGIAIRES, exemple])
      ws['!cols'] = COLONNES_STAGIAIRES.map((colonne, index) => ({
        wch: Math.max(colonne.length + 2, String(exemple[index] ?? '').length + 2, 12),
      }))
      const wb = XLSX.utils.book_new()
      XLSX.utils.book_append_sheet(wb, ws, 'Stagiaires')
      XLSX.writeFile(wb, 'modele_stagiaires.xlsx')
      return
    }

    if (sourceType === 'bilan_forco') {
      const avecRetenues = mode === 2
      const exemple = avecRetenues
        ? ['EC/19.99005', 'EXEMPLE Jean', 'KINSHASA', 2024, 70, 60, 60, 2025, 45, 38.5, 38.5, 2026, 50, 40, 21.5, 120]
        : ['EC/19.99005', 'EXEMPLE Jean', 'KINSHASA', 4, 23, 23, 8, 43, 35, 5, 66, 62.5, 120.5, 100]
      const ws = XLSX.utils.aoa_to_sheet([avecRetenues ? COLONNES_BILAN_FORCO_RETENUES : COLONNES_BILAN_FORCO, exemple])
      const wb = XLSX.utils.book_new()
      XLSX.utils.book_append_sheet(wb, ws, 'Sheet1')
      XLSX.writeFile(wb, avecRetenues ? 'Synthese_bilans_Forco_mode_2.xlsx' : 'Synthese_bilans_Forco.xlsx')
      return
    }

    const wb = XLSX.utils.book_new()
    const consignes = XLSX.utils.aoa_to_sheet(CONSIGNES_MODELE_TABLEAU.map((ligne) => [ligne]))
    consignes['!cols'] = [{ wch: 110 }]
    XLSX.utils.book_append_sheet(wb, consignes, 'Lisez-moi')
    FEUILLES_MODELE_TABLEAU.forEach(({ nom, section, colonnes, exemple }) => {
      const ws = XLSX.utils.aoa_to_sheet([['CONSEIL PROVINCIAL'], [section], [], colonnes, exemple])
      ws['!cols'] = colonnes.map((colonne, index) => ({
        wch: index === 0 ? 5 : Math.max(colonne.length + 2, String(exemple[index] ?? '').length + 2, 12),
      }))
      XLSX.utils.book_append_sheet(wb, ws, nom)
    })
    XLSX.writeFile(wb, 'modele_tableau_membres.xlsx')
  }

  const viderFichier = () => {
    setFichier(null)
    setFeuilles([])
    setLectureErreur(null)
    setModeChoisi(null)
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  // Aperçu seulement : le serveur reste seul juge des en-têtes, qu'il détecte
  // sur n'importe quelle ligne. On compte ici les lignes non vides par feuille.
  const handleFileSelection = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    setResult(null)
    setAnnoteErreur(null)
    setModeChoisi(null)
    setFichier(file)
    setFeuilles([])
    setLectureErreur(null)
    try {
      const wb = XLSX.read(await file.arrayBuffer(), { type: 'array' })
      setFeuilles(wb.SheetNames.map((nom) => ({
        nom,
        lignes: XLSX.utils.sheet_to_json<unknown[]>(wb.Sheets[nom], { header: 1, blankrows: false }).length,
      })))
    } catch {
      setLectureErreur('Le fichier n’a pas pu être lu dans le navigateur. Le serveur le contrôlera à l’import.')
    }
  }

  const handleImport = async () => {
    if (!fichier) return
    if (!exercice.trim()) {
      setResult({ success: false, message: 'Veuillez saisir un exercice avant l\'import.', errors: [] })
      return
    }
    if (!dateSituation) {
      setResult({ success: false, message: 'La date de situation est obligatoire.', errors: [] })
      return
    }

    setImporting(true)
    setResult(null)
    setAnnoteErreur(null)
    try {
      const res = await uploadTableauExcel(exercice.trim(), fichier, dateSituation, sourceType, estBilan ? mode : null)
      setResult({ ...res, errors: res.errors || [] })
      if (res.success) {
        viderFichier()
        onImported(res.import_id)
      }
    } catch (error: any) {
      const msg = error?.data?.detail || error?.message || 'Erreur lors de l\'import.'
      setResult({ success: false, message: String(msg), errors: [] })
    } finally {
      setImporting(false)
    }
  }

  const downloadErrorsCsv = () => {
    if (!result?.errors.length) return
    const echapper = (value: unknown) => `"${String(value ?? '').replace(/"/g, '""')}"`
    const lignes = [
      ['Feuille', 'Ligne', 'Colonne', 'Message'].join(';'),
      ...result.errors.map((err) => [err.feuille, err.ligne, err.champ, err.message].map(echapper).join(';')),
    ]
    const blob = new Blob([`﻿${lignes.join('\n')}`], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = 'avertissements_import_tableau.csv'
    a.click()
    URL.revokeObjectURL(url)
  }

  const downloadAnnote = async () => {
    if (!result?.import_id) return
    setAnnoteErreur(null)
    try {
      await downloadTableauImportAnnote(result.import_id, result.file_name)
    } catch (error: any) {
      setAnnoteErreur(String(error?.message || 'Téléchargement du fichier annoté impossible.'))
    }
  }

  // Une ligne peut porter plusieurs signalements : on compte les lignes, pas les messages.
  const lignesSignalees = new Set(
    (result?.errors ?? []).filter((err) => err.champ !== 'headers').map((err) => `${err.feuille ?? ''}|${err.ligne}`),
  ).size
  const plusieursFeuilles = new Set((result?.errors ?? []).map((err) => err.feuille ?? '')).size > 1

  return (
    <div className={`${styles.expertImportShell} ${styles.tableauImportShell}`}>
      <div className={styles.expertImportIntro}>
        <p>
          Une feuille par section (Société, Cabinet, Indépendant, Salariés, Stagiaires) <em>ou</em> une feuille à plat
          avec une colonne <code>categorie</code>. Les en-têtes peuvent être sur n'importe quelle ligne : le parseur les
          détecte. La conclusion (En règle / Non en règle / À délibérer) est calculée à l'analyse.
        </p>
      </div>

      {!sourceImposee && <div className={styles.expertModuleTabs} role="tablist" aria-label="Type de source">
        {(Object.keys(SOURCES) as SourceType[]).map((type) => (
          <button
            key={type}
            type="button"
            role="tab"
            aria-selected={sourceType === type}
            className={`${styles.expertModuleTab} ${sourceType === type ? styles.expertModuleTabActive : ''}`}
            onClick={() => setSourceType(type)}
            disabled={importing}
          >
            <strong>{SOURCES[type].shortTitle}</strong>
            <span>{SOURCES[type].description}</span>
          </button>
        ))}
      </div>}

      <section className={styles.importCard}>
        <div className={styles.importCardHeader}>
          <div>
            <h3>{source.title}</h3>
            <p className={styles.expertCardHint}>{source.description}</p>
          </div>
          <span className={`${styles.expertCategoryPill} ${styles[source.accent]}`}>{source.shortTitle}</span>
        </div>
        <div className={styles.tableauFieldsRow}>
          <label className={styles.tableauField}>
            Exercice (année)
            <input
              value={exercice}
              onChange={(e) => onExerciceChange(e.target.value)}
              placeholder="ex : 2026"
              disabled={importing}
            />
          </label>
          <label className={styles.tableauField}>
            Date de situation
            <input
              type="date"
              value={dateSituation}
              onChange={(e) => setDateSituation(e.target.value)}
              min={anneesExercice.length ? `${anneesExercice[0]}-01-01` : undefined}
              max={dateMaximale(anneesExercice)}
              title="Une date de l'exercice, ou de l'année qui le suit pour un fichier établi après sa clôture."
              disabled={importing}
              required
            />
          </label>
        </div>
        <div className={styles.filePickerRow}>
          <label htmlFor="tableau-membres-file" className={styles.filePickerButton}>
            Choisir un fichier
          </label>
          <input
            id="tableau-membres-file"
            ref={fileInputRef}
            type="file"
            accept=".xlsx,.xls"
            onChange={handleFileSelection}
            disabled={importing}
            className={styles.budgetFileInput}
          />
          <span className={styles.selectedFileName}>{fichier?.name || 'Aucun fichier sélectionné'}</span>
        </div>
      </section>

      {estBilan && (
        <ApercuBilanForco
          mode={mode}
          onModeChange={setModeChoisi}
          apercu={apercu}
          enCours={apercuEnCours}
          erreur={apercuErreur}
          fichierChoisi={!!fichier}
          disabled={importing}
        />
      )}

      <section className={styles.importGridSection}>
        <div className={styles.importCard}>
          <h3>Résumé avant import</h3>
          <div className={styles.summaryGrid}>
            <span>Source<strong>{source.shortTitle}</strong></span>
            <span>Exercice<strong>{exercice.trim() || '—'}</strong></span>
            <span>
              Situation au
              <strong>{dateSituation ? new Date(`${dateSituation}T00:00:00`).toLocaleDateString('fr-FR') : '—'}</strong>
            </span>
            <span>Taille du fichier<strong>{fichier ? tailleLisible(fichier.size) : '—'}</strong></span>
            <span>Feuilles<strong>{fichier ? feuilles.length : '—'}</strong></span>
            <span>Lignes non vides<strong>{fichier ? totalLignes : '—'}</strong></span>
          </div>
        </div>

        <div className={styles.importCard}>
          <h3>Aperçu avant import</h3>
          {lectureErreur ? (
            <p className={styles.emptyPreview}>{lectureErreur}</p>
          ) : feuilles.length > 0 ? (
            <div className={styles.expertPreviewList}>
              {feuilles.slice(0, 6).map((feuille, index) => (
                <div className={styles.expertPreviewRow} key={`${feuille.nom}-${index}`}>
                  <strong>Feuille {index + 1}</strong>
                  <span>{feuille.nom}</span>
                  <em>{feuille.lignes} ligne(s)</em>
                </div>
              ))}
              {feuilles.length > 6 && <p>{feuilles.length - 6} feuille(s) supplémentaire(s).</p>}
            </div>
          ) : (
            <p className={styles.emptyPreview}>Sélectionnez un fichier Excel (.xlsx ou .xls) pour la source active.</p>
          )}
        </div>
      </section>

      {showGuide && (
        <section className={styles.importGuide}>
          <strong>Guide d'import — {source.shortTitle}</strong>
          <span>Colonnes obligatoires : {source.required.join(', ')}.</span>
          {source.optional.length > 0 ? (
            <span>Colonnes optionnelles : {source.optional.join(', ')}.</span>
          ) : (
            <span>Les autres colonnes sont conservées telles quelles avec la ligne importée.</span>
          )}
          {sourceType === 'tableau' && (
            <>
              <span>Feuille à plat : colonne categorie ∈ {CATEGORIES.join(' / ')}.</span>
              <span>Cotisation / Assurance / Chiffre d'affaires = OUI ou NON · NHV = nombre d'heures validées.</span>
            </>
          )}
          <span>Un fichier déjà importé pour la même date de situation est reconnu et n'est pas rechargé.</span>
        </section>
      )}

      {result && (
        <section className={`${styles.importReport} ${result.success ? styles.reportSuccess : styles.reportError}`}>
          <div className={styles.reportHeader}>
            <h3>{result.success ? (result.duplicate_detected ? 'Fichier déjà importé' : "Rapport d'import") : 'Import échoué'}</h3>
            <div className={styles.reportActions}>
              {result.success && !!result.import_id && (lignesSignalees > 0 || result.duplicate_detected) && (
                <button type="button" className={styles.errorDownloadBtn} onClick={() => void downloadAnnote()}>
                  Télécharger le fichier annoté
                </button>
              )}
              {result.errors.length > 0 && (
                <button type="button" className={styles.errorDownloadBtn} onClick={downloadErrorsCsv}>
                  Télécharger CSV
                </button>
              )}
            </div>
          </div>
          <p>{result.message}</p>
          {result.success && lignesSignalees > 0 && (
            <p className={styles.reportLignesSignalees}>
              {lignesSignalees} ligne(s) à compléter : elles sont bien importées. Le fichier annoté les affiche en
              rouge, avec ce qui manque ; une fois complété, il se réimporte tel quel.
            </p>
          )}
          {annoteErreur && <p className={styles.reportLignesSignalees}>{annoteErreur}</p>}
          {result.success && (
            <div className={styles.importStats}>
              <span>Lignes: {result.total_lignes ?? 0}</span>
              <span>Importés: {result.imported ?? 0}</span>
              <span>Mis à jour: {result.updated ?? 0}</span>
              <span>Ignorés: {result.skipped ?? 0}</span>
              {!!result.rejected_rows && <span>Rejetées: {result.rejected_rows}</span>}
              <span>Avertissements: {result.errors.length}</span>
            </div>
          )}
          {!!result.nouveaux_membres && (
            <p>{result.nouveaux_membres} membre(s) entrent pour la première fois au Tableau de ce conseil.</p>
          )}
          {!!result.reprises && (
            <p>
              {result.reprises} valeur(s) reprise(s) de la situation précédente : une cellule vide n'efface pas ce qui
              était déjà connu.
            </p>
          )}
          {!!result.decisions_reportees && (
            <p>
              {result.decisions_reportees} membre(s) portent déjà une décision de la commission : elle continue de
              primer sur le verdict automatique.
            </p>
          )}
          {result.errors.length > 0 && (
            <div className={`${styles.errorList} ${styles.tableauErrorList}`}>
              {result.errors.map((err, index) => (
                <span key={`${err.ligne ?? index}-${index}`}>
                  {plusieursFeuilles && err.feuille ? `${err.feuille} · ` : ''}
                  Ligne {err.ligne ?? '—'} · {err.champ ?? '—'}: {err.message ?? '—'}
                </span>
              ))}
            </div>
          )}
        </section>
      )}

      <footer className={`${styles.budgetImportActions} ${styles.tableauImportActions}`}>
        <button type="button" className={styles.secondaryImportButton} onClick={downloadTemplate} disabled={importing}>
          Télécharger le modèle
        </button>
        <button type="button" className={styles.secondaryImportButton} onClick={() => setShowGuide((value) => !value)}>
          Guide d'import
        </button>
        <span className={styles.actionSpacer} />
        <button type="button" className={styles.cancelImportButton} onClick={viderFichier} disabled={importing || !fichier}>
          Retirer le fichier
        </button>
        <button type="button" className={styles.primaryImportButton} onClick={handleImport} disabled={!canImport}>
          {importing ? 'Import en cours...' : `Importer ${source.shortTitle}${estBilan && mode ? ` en mode ${mode}` : ''}`}
        </button>
      </footer>
    </div>
  )
}

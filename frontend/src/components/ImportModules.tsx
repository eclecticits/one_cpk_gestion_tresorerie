import { useMemo, useRef, useState } from 'react'
import * as XLSX from 'xlsx'
import { importExperts, type ExpertImportRow, type ImportCategoryType } from '../api/experts'
import ResponsiveModal from './ResponsiveModal'
import styles from './ImportModules.module.css'

type ImportModule = ImportCategoryType
type ConflictMode = 'add_only' | 'update_existing'

interface ValidationError {
  ligne: number
  colonne: string
  erreur: string
  code?: string
}

interface ImportResult {
  success: boolean
  imported: number
  created?: number
  updated?: number
  skipped?: number
  total_lignes?: number
  errors: ValidationError[]
  message: string
}

interface PreviewRow extends ExpertImportRow {
  __rowIndex: number
}

interface ModuleState {
  fileName: string
  rawRows: Record<string, unknown>[]
  rows: PreviewRow[]
  errors: ValidationError[]
  // Signalements non bloquants : l'import reste possible.
  warnings: ValidationError[]
  result: ImportResult | null
  preview: ImportResult | null
}

interface ModuleConfig {
  title: string
  shortTitle: string
  description: string
  required: string[]
  optional: string[]
  templateName: string
  accent: string
  example: Record<string, string>
}

interface ImportModulesProps {
  onClose: () => void
  onSuccess: () => void
  // Ouvert depuis la liste des stagiaires : l'onglet des stagiaires d'emblée.
  initialModule?: ImportModule
}

const modules: Record<ImportModule, ModuleConfig> = {
  sec: {
    title: "Sociétés d'Expertise Comptable",
    shortTitle: 'SEC',
    description: 'Cabinets et sociétés inscrits au tableau national.',
    required: ["N° d'ordre", 'Dénomination', "Province d'attache", 'Raison sociale', 'Associé gérant'],
    optional: ['N° de téléphone', 'E-mail', 'Situation'],
    templateName: 'modele_experts_sec.xlsx',
    accent: 'expertAccentSec',
    example: {
      "N° d'ordre": '001',
      Dénomination: 'Cabinet Expert Conseil',
      "Province d'attache": 'Kinshasa',
      'Raison sociale': 'Expert Conseil SARL',
      'Associé gérant': 'Jean DUPONT',
      'N° de téléphone': '+243 000 000 000',
      'E-mail': 'contact@expertconseil.cd',
    },
  },
  en_cabinet: {
    title: 'Experts-comptables en cabinet',
    shortTitle: 'En cabinet',
    description: 'Experts personnes physiques rattachés à un cabinet.',
    required: ["N° d'ordre", 'Noms', 'Sexe', "Province d'attache", "Cabinet d'attache"],
    optional: ['N° de téléphone', 'E-mail', 'Situation'],
    templateName: 'modele_experts_en_cabinet.xlsx',
    accent: 'expertAccentCabinet',
    example: {
      "N° d'ordre": '101',
      Noms: 'MUKENDI Pierre',
      Sexe: 'M',
      "Province d'attache": 'Kinshasa',
      "Cabinet d'attache": 'Cabinet Expert Conseil',
      'N° de téléphone': '+243 000 000 000',
      'E-mail': 'pmukendi@cabinet.cd',
    },
  },
  independant: {
    title: 'Experts-comptables indépendants',
    shortTitle: 'Indépendants',
    description: 'Experts personnes physiques exerçant à titre indépendant.',
    required: ["N° d'ordre", 'Noms', 'Sexe', "Province d'attache", 'NIF'],
    optional: ['N° de téléphone', 'E-mail', 'Situation'],
    templateName: 'modele_experts_independants.xlsx',
    accent: 'expertAccentIndependant',
    example: {
      "N° d'ordre": '201',
      Noms: 'KALALA Marie',
      Sexe: 'F',
      "Province d'attache": 'Haut-Katanga',
      NIF: 'A1234567X',
      'N° de téléphone': '+243 000 000 000',
      'E-mail': 'mkalala@example.cd',
    },
  },
  salarie: {
    title: 'Experts-comptables salariés',
    shortTitle: 'Salariés',
    description: 'Experts personnes physiques salariés d’une organisation.',
    required: ["N° d'ordre", 'Noms', 'Sexe', "Province d'attache", "Nom de l'employeur"],
    optional: ['N° de téléphone', 'E-mail', 'Situation'],
    templateName: 'modele_experts_salaries.xlsx',
    accent: 'expertAccentSalarie',
    example: {
      "N° d'ordre": '301',
      Noms: 'MBALA Joseph',
      Sexe: 'M',
      "Province d'attache": 'Kasaï',
      "Nom de l'employeur": 'Société ABC',
      'N° de téléphone': '+243 000 000 000',
      'E-mail': 'jmbala@example.cd',
    },
  },
  liste_nationale: {
    title: 'Liste nationale des experts-comptables',
    shortTitle: 'Liste nationale',
    description: 'Toutes catégories : le Statut donne la catégorie, la Situation l’état actif ou inactif.',
    // Liste souvent lacunaire : seuls le numéro et le nom sont exigés.
    required: ["N° d'ordre", "Nom de l'expert-comptable"],
    optional: ['Sexe', 'Ville', 'Statut', 'Situation', 'N° de téléphone', 'E-mail'],
    templateName: 'modele_experts_liste_nationale.xlsx',
    accent: 'expertAccentNational',
    example: {
      "N° d'ordre": 'EC/18.00003',
      "Nom de l'expert-comptable": 'ADRUPIAKO TADRI Emmanuel',
      Sexe: 'M',
      Ville: 'Kinshasa',
      Statut: 'en cabinet',
      Situation: 'Inactif / non publié au Tableau',
      'N° de téléphone': '+243 000 000 000',
      'E-mail': 'eadrupiako@example.cd',
    },
  },
  stagiaires: {
    title: 'Stagiaires experts-comptables',
    shortTitle: 'Stagiaires',
    description: 'Stagiaires en cours de stage professionnel : ils ont leur propre liste, hors des experts inscrits.',
    // Liste tenue au fil des admissions : le numéro et le nom suffisent.
    required: ["N° d'ordre", 'Noms'],
    optional: [
      'Sexe',
      "Province d'attache",
      'Maître de stage',
      'Cabinet de stage',
      'Date de début du stage',
      'N° de téléphone',
      'E-mail',
      'Situation',
    ],
    templateName: 'modele_stagiaires.xlsx',
    accent: 'expertAccentStagiaire',
    example: {
      "N° d'ordre": 'ECS/24.99001',
      Noms: 'MUKENDI Anne',
      Sexe: 'F',
      "Province d'attache": 'Kinshasa',
      'Maître de stage': 'KALALA Marie',
      'Cabinet de stage': 'Cabinet Expert Conseil',
      'Date de début du stage': '02/09/2024',
      'N° de téléphone': '+243 000 000 000',
      'E-mail': 'amukendi@example.cd',
      Situation: 'Actif',
    },
  },
}

// Date de début du stage : une cellule date d'Excel arrive en Date (lecture
// avec cellDates) ou en numéro de série ; un texte JJ/MM/AAAA passe tel quel,
// le serveur le contrôle et signale la ligne s'il est illisible.
const dateStageValue = (raw: unknown): string | undefined => {
  const pad = (n: number) => String(n).padStart(2, '0')
  if (raw instanceof Date && !Number.isNaN(raw.getTime())) {
    return `${raw.getFullYear()}-${pad(raw.getMonth() + 1)}-${pad(raw.getDate())}`
  }
  if (typeof raw === 'number' && raw > 0) {
    const parsed = XLSX.SSF.parse_date_code(raw)
    if (parsed) return `${parsed.y}-${pad(parsed.m)}-${pad(parsed.d)}`
  }
  return normalizeValue(raw) || undefined
}

type StatutCategory = Pick<ExpertImportRow, 'type_ec' | 'categorie_personne' | 'statut_professionnel'>

// Même correspondance que _category_fields_from_statut côté serveur.
const categoryFromStatut = (statut: string): StatutCategory | null => {
  const normalized = normalizeHeader(statut).replace(/[_-]/g, ' ').replace(/\s+/g, ' ')
  if (['sec', 'cabinet', 'societe', "societe d'expertise comptable"].includes(normalized)) {
    return { type_ec: 'SEC', categorie_personne: 'Personne Morale', statut_professionnel: 'Cabinet' }
  }
  const physique: Record<string, string> = {
    'en cabinet': 'En Cabinet',
    independant: 'Indépendant',
    salarie: 'Salarié',
  }
  const statutProfessionnel = physique[normalized]
  return statutProfessionnel
    ? { type_ec: 'EC', categorie_personne: 'Personne Physique', statut_professionnel: statutProfessionnel }
    : null
}

// Même lecture que _situation_to_active côté serveur ; undefined = vide ou illisible.
const activeFromSituation = (situation: string): boolean | undefined => {
  const normalized = normalizeHeader(situation)
  if (normalized.includes('inactif')) return false
  if (normalized.includes('actif')) return true
  return undefined
}

const initialState: ModuleState = {
  fileName: '',
  rawRows: [],
  rows: [],
  errors: [],
  warnings: [],
  result: null,
  preview: null,
}

const normalizeHeader = (raw: unknown): string => {
  if (raw === null || raw === undefined) return ''
  return String(raw)
    .replace(/\u00a0/g, ' ')
    // La liste nationale écrit « N° d’ordre » avec l’apostrophe typographique.
    .replace(/[\u2018\u2019]/g, "'")
    .trim()
    .replace(/\s+/g, ' ')
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
}

const normalizeValue = (value: unknown): string => {
  if (value === null || value === undefined) return ''
  return String(value).replace(/\u00a0/g, ' ').trim()
}

const normalizePhone = (raw: unknown): string | undefined => {
  const rawValue = normalizeValue(raw)
  if (!rawValue) return undefined
  const hasPlus = rawValue.startsWith('+')
  const digits = rawValue.replace(/\D/g, '')
  if (!digits) return undefined
  if (hasPlus) return `+${digits}`
  if (digits.startsWith('0') && digits.length === 10) return `+243${digits.slice(1)}`
  if (digits.length === 9) return `+243${digits}`
  if (digits.startsWith('243')) return `+${digits}`
  return undefined
}

const isValidEmail = (value: string): boolean => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value)

const getCellValue = (row: Record<string, unknown>, key: string): string => normalizeValue(row[key])

const pickHeaderRowIndex = (rows: unknown[][], expectedHeaders: string[]): number => {
  const expected = new Set(expectedHeaders.map(normalizeHeader))
  let bestIndex = 0
  let bestMatch = 0
  rows.slice(0, 5).forEach((row, index) => {
    const matchCount = row.reduce<number>((count, cell) => {
      const normalized = normalizeHeader(cell)
      return normalized && expected.has(normalized) ? count + 1 : count
    }, 0)
    if (matchCount > bestMatch) {
      bestMatch = matchCount
      bestIndex = index
    }
  })
  return bestIndex
}

const buildRowsFromSheet = (worksheet: XLSX.WorkSheet, module: ImportModule) => {
  const config = modules[module]
  const expectedHeaders = [...config.required, ...config.optional]
  const rawRows = XLSX.utils.sheet_to_json(worksheet, { header: 1, defval: '' }) as unknown[][]
  if (!rawRows.length) return { rows: [] as Record<string, unknown>[], missingRequired: config.required }

  const headerRowIndex = pickHeaderRowIndex(rawRows, expectedHeaders)
  const rawHeaders = (rawRows[headerRowIndex] || []).map((header) => normalizeValue(header))
  const normalizedExpected = new Map(expectedHeaders.map((header) => [normalizeHeader(header), header]))
  const mappedHeaders = rawHeaders.map((header) => normalizedExpected.get(normalizeHeader(header)) || header)
  const presentHeaderSet = new Set(mappedHeaders.map(normalizeHeader).filter(Boolean))
  const missingRequired = config.required.filter((header) => !presentHeaderSet.has(normalizeHeader(header)))

  const rows = rawRows
    .slice(headerRowIndex + 1)
    .map((row, rowOffset) => {
      const rowObj: Record<string, unknown> = { __rowIndex: headerRowIndex + 2 + rowOffset }
      mappedHeaders.forEach((header, index) => {
        const key = normalizeValue(header)
        if (key) rowObj[key] = index < row.length ? row[index] : ''
      })
      return rowObj
    })
    .filter((rowObj) => {
      return mappedHeaders.some((header) => {
        const key = normalizeValue(header)
        return key && normalizeValue(rowObj[key]) !== ''
      })
    })

  return { rows, missingRequired }
}

const validateRow = (module: ImportModule, row: Record<string, unknown>, index: number): ValidationError[] => {
  const config = modules[module]
  const ligne = typeof row.__rowIndex === 'number' ? row.__rowIndex : index + 2
  const errors: ValidationError[] = []

  config.required.forEach((field) => {
    if (!getCellValue(row, field)) {
      errors.push({ ligne, colonne: field, erreur: 'Champ obligatoire manquant', code: getCellValue(row, "N° d'ordre") })
    }
  })

  if (module !== 'sec') {
    const sexe = getCellValue(row, 'Sexe').toUpperCase()
    if (sexe && !['M', 'F'].includes(sexe)) {
      errors.push({ ligne, colonne: 'Sexe', erreur: 'Valeur attendue: M ou F', code: getCellValue(row, "N° d'ordre") })
    }
  }

  const email = getCellValue(row, 'E-mail').toLowerCase()
  if (email && !isValidEmail(email)) {
    errors.push({ ligne, colonne: 'E-mail', erreur: 'Format e-mail invalide', code: getCellValue(row, "N° d'ordre") })
  }

  return errors
}

const warnRow = (module: ImportModule, row: Record<string, unknown>, index: number): ValidationError[] => {
  const ligne = typeof row.__rowIndex === 'number' ? row.__rowIndex : index + 2
  const code = getCellValue(row, "N° d'ordre")
  const warnings: ValidationError[] = []
  const situation = getCellValue(row, 'Situation')
  if (situation && activeFromSituation(situation) === undefined) {
    warnings.push({ ligne, colonne: 'Situation', erreur: `« ${situation} » non reconnue : état non repris`, code })
  }
  const statut = module === 'liste_nationale' ? getCellValue(row, 'Statut') : ''
  if (statut && !categoryFromStatut(statut)) {
    warnings.push({ ligne, colonne: 'Statut', erreur: `« ${statut} » non reconnu : importé sans catégorie`, code })
  }
  return warnings
}

const transformToDatabase = (module: ImportModule, row: Record<string, unknown>): PreviewRow => {
  const line = typeof row.__rowIndex === 'number' ? row.__rowIndex : 0
  const active = activeFromSituation(getCellValue(row, 'Situation'))
  if (module === 'stagiaires') {
    return {
      __rowIndex: line,
      active,
      numero_ordre: getCellValue(row, "N° d'ordre"),
      nom_denomination: getCellValue(row, 'Noms'),
      type_ec: 'EC',
      categorie_personne: 'Personne Physique',
      statut_professionnel: 'Stagiaire',
      sexe: getCellValue(row, 'Sexe').toUpperCase() || undefined,
      province_attache: getCellValue(row, "Province d'attache") || undefined,
      email: getCellValue(row, 'E-mail').toLowerCase() || undefined,
      telephone: normalizePhone(getCellValue(row, 'N° de téléphone')),
      maitre_stage: getCellValue(row, 'Maître de stage') || undefined,
      cabinet_stage: getCellValue(row, 'Cabinet de stage') || undefined,
      date_debut_stage: dateStageValue(row['Date de début du stage']),
    }
  }

  if (module === 'liste_nationale') {
    return {
      __rowIndex: line,
      active,
      numero_ordre: getCellValue(row, "N° d'ordre"),
      nom_denomination: getCellValue(row, "Nom de l'expert-comptable"),
      sexe: getCellValue(row, 'Sexe').toUpperCase() || undefined,
      // Le serveur en déduit la province d'attache.
      ville: getCellValue(row, 'Ville') || undefined,
      email: getCellValue(row, 'E-mail').toLowerCase() || undefined,
      telephone: normalizePhone(getCellValue(row, 'N° de téléphone')),
      // Sans statut, type_ec vide : une mise à jour ne touche pas à la catégorie.
      ...(categoryFromStatut(getCellValue(row, 'Statut')) ?? { type_ec: '' }),
    }
  }

  const baseData = {
    __rowIndex: line,
    numero_ordre: getCellValue(row, "N° d'ordre"),
    email: getCellValue(row, 'E-mail').toLowerCase() || undefined,
    telephone: normalizePhone(getCellValue(row, 'N° de téléphone')),
    province_attache: getCellValue(row, "Province d'attache"),
    active,
  }

  if (module === 'sec') {
    return {
      ...baseData,
      nom_denomination: getCellValue(row, 'Dénomination'),
      type_ec: 'SEC',
      categorie_personne: 'Personne Morale',
      statut_professionnel: 'Cabinet',
      raison_sociale: getCellValue(row, 'Raison sociale'),
      associe_gerant: getCellValue(row, 'Associé gérant'),
    }
  }

  if (module === 'en_cabinet') {
    return {
      ...baseData,
      nom_denomination: getCellValue(row, 'Noms'),
      type_ec: 'EC',
      categorie_personne: 'Personne Physique',
      statut_professionnel: 'En Cabinet',
      sexe: getCellValue(row, 'Sexe').toUpperCase(),
      cabinet_attache: getCellValue(row, "Cabinet d'attache"),
    }
  }

  if (module === 'independant') {
    return {
      ...baseData,
      nom_denomination: getCellValue(row, 'Noms'),
      type_ec: 'EC',
      categorie_personne: 'Personne Physique',
      statut_professionnel: 'Indépendant',
      sexe: getCellValue(row, 'Sexe').toUpperCase(),
      nif: getCellValue(row, 'NIF'),
    }
  }

  return {
    ...baseData,
    nom_denomination: getCellValue(row, 'Noms'),
    type_ec: 'EC',
    categorie_personne: 'Personne Physique',
    statut_professionnel: 'Salarié',
    sexe: getCellValue(row, 'Sexe').toUpperCase(),
    nom_employeur: getCellValue(row, "Nom de l'employeur"),
  }
}

const mapApiErrors = (errors: { ligne: number; champ: string; message: string }[] = []): ValidationError[] => {
  return errors.map((error) => ({
    ligne: error.ligne,
    colonne: error.champ,
    erreur: error.message,
  }))
}

export default function ImportModules({ onClose, onSuccess, initialModule = 'sec' }: ImportModulesProps) {
  const [activeModule, setActiveModule] = useState<ImportModule>(initialModule)
  const [conflictMode, setConflictMode] = useState<ConflictMode>('update_existing')
  const [showGuide, setShowGuide] = useState(false)
  const [importing, setImporting] = useState(false)
  const [moduleStates, setModuleStates] = useState<Record<ImportModule, ModuleState>>({
    sec: { ...initialState },
    en_cabinet: { ...initialState },
    independant: { ...initialState },
    salarie: { ...initialState },
    liste_nationale: { ...initialState },
    stagiaires: { ...initialState },
  })
  const fileInputRef = useRef<HTMLInputElement>(null)

  const activeConfig = modules[activeModule]
  const activeState = moduleStates[activeModule]
  const canImport = activeState.rows.length > 0 && activeState.errors.length === 0 && !importing
  const summary = useMemo(() => {
    const uniqueNumeros = new Set(activeState.rows.map((row) => row.numero_ordre).filter(Boolean)).size
    const cabinets = activeState.rows.filter((row) => row.type_ec === 'SEC').length
    const physical = activeState.rows.length - cabinets
    const actifs = activeState.rows.filter((row) => row.active === true).length
    const inactifs = activeState.rows.filter((row) => row.active === false).length
    return { total: activeState.rows.length, uniqueNumeros, cabinets, physical, actifs, inactifs }
  }, [activeState.rows])

  const updateActiveState = (patch: Partial<ModuleState>) => {
    setModuleStates((current) => ({
      ...current,
      [activeModule]: {
        ...current[activeModule],
        ...patch,
      },
    }))
  }

  const downloadTemplate = () => {
    const worksheet = XLSX.utils.json_to_sheet([activeConfig.example])
    const workbook = XLSX.utils.book_new()
    XLSX.utils.book_append_sheet(workbook, worksheet, activeConfig.shortTitle)
    XLSX.writeFile(workbook, activeConfig.templateName)
  }

  const downloadErrorsCsv = () => {
    const errors = displayedErrors
    if (!errors.length) return
    const csv = [
      ['ligne', 'code', 'colonne', 'message'],
      ...errors.map((error) => [String(error.ligne), error.code || '', error.colonne, error.erreur]),
    ]
      .map((row) => row.map((cell) => `"${String(cell).replace(/"/g, '""')}"`).join(','))
      .join('\n')
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `rapport_erreurs_${activeConfig.templateName.replace('.xlsx', '.csv')}`
    link.click()
    URL.revokeObjectURL(url)
  }

  const handleFileSelection = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    if (!file) return

    setImporting(true)
    try {
      const data = await file.arrayBuffer()
      // cellDates : la date de début du stage arrive en Date, pas en numéro de série.
      const workbook = XLSX.read(data, { cellDates: true })
      const worksheet = workbook.Sheets[workbook.SheetNames[0]]
      const { rows: rawRows, missingRequired } = buildRowsFromSheet(worksheet, activeModule)

      if (missingRequired.length) {
        updateActiveState({
          fileName: file.name,
          rawRows,
          rows: [],
          warnings: [],
          preview: null,
          result: null,
          errors: [{ ligne: 1, colonne: 'entête', erreur: `Colonnes manquantes: ${missingRequired.join(', ')}` }],
        })
        return
      }

      const errors: ValidationError[] = []
      const warnings: ValidationError[] = []
      const validRows: PreviewRow[] = []
      const seenNumeros = new Map<string, number>()

      rawRows.forEach((row, index) => {
        const rowErrors = validateRow(activeModule, row, index)
        if (rowErrors.length) {
          errors.push(...rowErrors)
          return
        }

        warnings.push(...warnRow(activeModule, row, index))
        const transformed = transformToDatabase(activeModule, row)
        if (seenNumeros.has(transformed.numero_ordre)) {
          errors.push({
            ligne: transformed.__rowIndex,
            colonne: "N° d'ordre",
            erreur: `Doublon dans le fichier, déjà présent ligne ${seenNumeros.get(transformed.numero_ordre)}`,
            code: transformed.numero_ordre,
          })
          return
        }

        seenNumeros.set(transformed.numero_ordre, transformed.__rowIndex)
        validRows.push(transformed)
      })

      if (validRows.length === 0 && errors.length === 0) {
        errors.push({ ligne: 1, colonne: 'fichier', erreur: 'Aucune ligne exploitable détectée' })
      }

      let preview: ImportResult | null = null
      if (validRows.length > 0 && errors.length === 0) {
        const previewResponse = await importExperts({
          category: activeModule,
          filename: file.name,
          rows: validRows,
          file_data: rawRows,
          dry_run: true,
          conflict_mode: conflictMode,
        })
        preview = {
          success: previewResponse.success,
          imported: previewResponse.imported,
          created: previewResponse.created,
          updated: previewResponse.updated,
          skipped: previewResponse.skipped,
          total_lignes: previewResponse.total_lignes,
          errors: mapApiErrors(previewResponse.errors),
          message: previewResponse.message,
        }
      }

      updateActiveState({
        fileName: file.name,
        rawRows,
        rows: validRows,
        errors,
        warnings,
        preview,
        result: null,
      })
    } catch (error: any) {
      updateActiveState({
        fileName: file.name,
        rawRows: [],
        rows: [],
        warnings: [],
        preview: null,
        result: null,
        errors: [{ ligne: 1, colonne: 'fichier', erreur: error?.message || 'Lecture du fichier impossible' }],
      })
    } finally {
      setImporting(false)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  const handleImport = async () => {
    if (!canImport) return
    setImporting(true)
    try {
      const response = await importExperts({
        category: activeModule,
        filename: activeState.fileName,
        rows: activeState.rows,
        file_data: activeState.rawRows,
        dry_run: false,
        conflict_mode: conflictMode,
      })
      updateActiveState({
        result: {
          success: response.success,
          imported: response.imported,
          created: response.created,
          updated: response.updated,
          skipped: response.skipped,
          total_lignes: response.total_lignes,
          errors: mapApiErrors(response.errors),
          message: response.message,
        },
      })
      if (response.success) {
        onSuccess()
      }
    } catch (error: any) {
      updateActiveState({
        result: {
          success: false,
          imported: 0,
          errors: [],
          message: error?.message || "Erreur lors de l'import",
        },
      })
    } finally {
      setImporting(false)
    }
  }

  // Les signalements (statut, situation ou ville illisibles, état différent de
  // celui de l'application) ne bloquent pas l'import mais doivent se voir avant et après.
  const displayedErrors = activeState.result
    ? [...activeState.warnings, ...activeState.result.errors]
    : activeState.errors.length
      ? activeState.errors
      : [...activeState.warnings, ...(activeState.preview?.errors ?? [])]

  return (
    <ResponsiveModal
      isOpen
      onClose={onClose}
      title="Importer la liste nationale des experts-comptables"
      size="xl"
      contentClassName={styles.expertImportModalContent}
    >
      <div className={styles.expertImportShell}>
        <div className={styles.expertImportIntro}>
          <p>
            Import national réservé au Conseil National. Chaque catégorie possède son modèle, sa validation, son aperçu et
            son rapport.
          </p>
        </div>

        <div className={styles.expertModuleTabs} role="tablist" aria-label="Catégorie d'import experts-comptables">
          {(Object.keys(modules) as ImportModule[]).map((module) => (
            <button
              key={module}
              type="button"
              role="tab"
              aria-selected={activeModule === module}
              className={`${styles.expertModuleTab} ${activeModule === module ? styles.expertModuleTabActive : ''}`}
              onClick={() => setActiveModule(module)}
              disabled={importing}
            >
              <strong>{modules[module].shortTitle}</strong>
              <span>{modules[module].description}</span>
            </button>
          ))}
        </div>

        <section className={styles.importCard}>
          <div className={styles.importCardHeader}>
            <div>
              <h3>{activeConfig.title}</h3>
              <p className={styles.expertCardHint}>{activeConfig.description}</p>
            </div>
            <span className={`${styles.expertCategoryPill} ${styles[activeConfig.accent]}`}>{activeConfig.shortTitle}</span>
          </div>
          <div className={styles.filePickerRow}>
            <label htmlFor="experts-file-upload" className={styles.filePickerButton}>
              Choisir un fichier
            </label>
            <input
              id="experts-file-upload"
              ref={fileInputRef}
              type="file"
              accept=".xlsx,.xls"
              onChange={handleFileSelection}
              disabled={importing}
              className={styles.budgetFileInput}
            />
            <span className={styles.selectedFileName}>{activeState.fileName || 'Aucun fichier sélectionné'}</span>
          </div>
        </section>

        <section className={styles.importCard}>
          <h3>Gestion des conflits</h3>
          <div className={styles.expertConflictGrid}>
            <label className={`${styles.conflictChoice} ${styles.conflictAdd}`}>
              <input
                type="radio"
                name="expertConflictMode"
                checked={conflictMode === 'add_only'}
                onChange={() => setConflictMode('add_only')}
                disabled={importing}
              />
              <span>
                <strong>Ajouter uniquement les nouveaux experts</strong>
                <small>Les numéros d’ordre déjà présents sont ignorés sans modifier les fiches existantes.</small>
              </span>
            </label>
            <label className={`${styles.conflictChoice} ${styles.conflictUpdate}`}>
              <input
                type="radio"
                name="expertConflictMode"
                checked={conflictMode === 'update_existing'}
                onChange={() => setConflictMode('update_existing')}
                disabled={importing}
              />
              <span>
                <strong>Mettre à jour les experts existants (recommandé)</strong>
                <small>Le numéro d’ordre est conservé; les champs importés actualisent la fiche nationale.</small>
              </span>
            </label>
          </div>
        </section>

        <section className={styles.importGridSection}>
          <div className={styles.importCard}>
            <h3>Résumé avant import</h3>
            <div className={styles.summaryGrid}>
              <span>Catégorie<strong>{activeConfig.shortTitle}</strong></span>
              <span>Lignes détectées<strong>{summary.total}</strong></span>
              <span>N° d’ordre uniques<strong>{summary.uniqueNumeros}</strong></span>
              <span>Personnes physiques<strong>{summary.physical}</strong></span>
              <span>Cabinets<strong>{summary.cabinets}</strong></span>
              <span>Actifs / inactifs<strong>{summary.actifs} / {summary.inactifs}</strong></span>
              <span>Mode conflit<strong>{conflictMode === 'add_only' ? 'Ajout seul' : 'Mise à jour'}</strong></span>
            </div>
            {activeState.preview && (
              <div className={styles.expertPreviewStats}>
                <span>Créations prévues: {activeState.preview.created ?? 0}</span>
                <span>Mises à jour prévues: {activeState.preview.updated ?? 0}</span>
                <span>Ignorés: {activeState.preview.skipped ?? 0}</span>
              </div>
            )}
          </div>

          <div className={styles.importCard}>
            <h3>Aperçu avant import</h3>
            {activeState.rows.length > 0 ? (
              <div className={styles.expertPreviewList}>
                {activeState.rows.slice(0, 5).map((row) => (
                  <div className={styles.expertPreviewRow} key={`${row.numero_ordre}-${row.__rowIndex}`}>
                    <strong>{row.numero_ordre}</strong>
                    <span>{row.nom_denomination}</span>
                    <em>{row.statut_professionnel || row.type_ec}</em>
                  </div>
                ))}
                {activeState.rows.length > 5 && <p>{activeState.rows.length - 5} ligne(s) supplémentaires.</p>}
              </div>
            ) : (
              <p className={styles.emptyPreview}>Sélectionnez un fichier Excel compatible avec la catégorie active.</p>
            )}
          </div>
        </section>

        {showGuide && (
          <section className={styles.importGuide}>
            <strong>Guide d'import</strong>
            <span>Colonnes obligatoires: {activeConfig.required.join(', ')}.</span>
            <span>Colonnes optionnelles: {activeConfig.optional.join(', ')}.</span>
            <span>Le fichier sélectionné est validé uniquement pour la catégorie active.</span>
          </section>
        )}

        {(displayedErrors.length > 0 || activeState.result) && (
          <section
            className={`${styles.importReport} ${
              activeState.result?.success ? styles.reportSuccess : displayedErrors.length ? styles.reportError : ''
            }`}
          >
            <div className={styles.reportHeader}>
              <h3>{activeState.result ? "Rapport d'import" : 'Validation du fichier'}</h3>
              {displayedErrors.length > 0 && (
                <button type="button" className={styles.errorDownloadBtn} onClick={downloadErrorsCsv}>
                  Télécharger CSV
                </button>
              )}
            </div>
            {activeState.result && <p>{activeState.result.message}</p>}
            {activeState.result && (
              <div className={styles.importStats}>
                <span>Lignes: {activeState.result.total_lignes ?? summary.total}</span>
                <span>Importés: {activeState.result.imported ?? 0}</span>
                <span>Créés: {activeState.result.created ?? 0}</span>
                <span>Mis à jour: {activeState.result.updated ?? 0}</span>
                <span>Ignorés: {activeState.result.skipped ?? 0}</span>
                <span>Erreurs: {displayedErrors.length}</span>
              </div>
            )}
            {displayedErrors.length > 0 && (
              <div className={styles.errorList}>
                {displayedErrors.slice(0, 5).map((error, index) => (
                  <span key={`${error.ligne}-${index}`}>
                    Ligne {error.ligne} · {error.code ? `${error.code} · ` : ''}
                    {error.colonne}: {error.erreur}
                  </span>
                ))}
                {displayedErrors.length > 5 && <span>{displayedErrors.length - 5} erreur(s) supplémentaire(s).</span>}
              </div>
            )}
          </section>
        )}

        <footer className={styles.budgetImportActions}>
          <button type="button" className={styles.secondaryImportButton} onClick={downloadTemplate} disabled={importing}>
            Télécharger le modèle
          </button>
          <button type="button" className={styles.secondaryImportButton} onClick={() => setShowGuide((value) => !value)}>
            Guide d'import
          </button>
          <span className={styles.actionSpacer} />
          <button type="button" className={styles.cancelImportButton} onClick={onClose} disabled={importing}>
            Annuler
          </button>
          <button type="button" className={styles.primaryImportButton} onClick={handleImport} disabled={!canImport}>
            {importing ? 'Import en cours...' : `Importer ${activeConfig.shortTitle}`}
          </button>
        </footer>
      </div>
    </ResponsiveModal>
  )
}

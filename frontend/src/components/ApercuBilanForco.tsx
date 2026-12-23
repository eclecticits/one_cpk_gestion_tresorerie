import { AlertTriangle, ArrowDownRight, ArrowUpRight, Check, CircleX, FileSearch, Info, LoaderCircle, Minus } from 'lucide-react'
import type { BilanForcoApercu, BilanMode } from '../api/tableau'
import styles from './ApercuBilanForco.module.css'

export const LIBELLES_MODES: Record<BilanMode, string> = {
  1: 'Mode 1 : déclarées et validées',
  2: 'Mode 2 : déclarées, validées et retenues',
}

const TITRES: Record<BilanMode, string> = {
  1: 'Heures déclarées et validées',
  2: 'Heures déclarées, validées et retenues',
}

/** Ce que chaque mode change au calcul. */
const REGLES: Record<BilanMode, string> = {
  1: 'Minimum annuel sur HV, total sur Σ. Sans colonnes HR.',
  2: 'Minimum annuel sur HV, total sur Σ (heures retenues). HR obligatoires.',
}

const MODES: BilanMode[] = [1, 2]
const pluriel = (n: number, mot: string) => `${n} ${mot}${n > 1 ? 's' : ''}`

function Verdicts({ titre, sens, membres }: {
  titre: string
  sens: 'plus' | 'moins'
  membres: BilanForcoApercu['deviennent_en_regle']
}) {
  const Icone = sens === 'plus' ? ArrowUpRight : ArrowDownRight
  const entete = (
    <>
      <Icone size={15} aria-hidden="true" />
      <strong>{membres.length}</strong>
      <span>{titre}</span>
    </>
  )
  if (membres.length === 0) return <div className={`${styles.verdict} ${styles.verdictVide}`}><div>{entete}</div></div>
  return (
    <details className={`${styles.verdict} ${sens === 'plus' ? styles.verdictPlus : styles.verdictMoins}`}>
      <summary>{entete}<em>Voir les noms</em></summary>
      <ul>
        {membres.map(m => (
          <li key={`${m.numero_ordre}-${m.nom}`}><span>{m.numero_ordre}</span> {m.nom}</li>
        ))}
      </ul>
    </details>
  )
}

function Resultat({ apercu }: { apercu: BilanForcoApercu }) {
  if (apercu.refus.length > 0) {
    return (
      <div className={`${styles.message} ${styles.refus}`} role="alert">
        <CircleX size={15} aria-hidden="true" />
        <div>
          <strong>Import impossible en mode {apercu.mode}</strong>
          {apercu.refus.map(texte => <p key={texte}>{texte}</p>)}
        </div>
      </div>
    )
  }
  const annees = apercu.annees.filter(annee => annee !== null)
  const avertissements = [...apercu.avertissements]
  if (apercu.ecarts_sigma > 0) {
    avertissements.unshift(
      `${pluriel(apercu.ecarts_sigma, 'ligne')} où Σ diffère de HR1 + HR2 + HR3. Σ est gardé tel quel, l'import reste possible.`,
    )
  }
  return (
    <>
      <div className={styles.fichier}>
        <span><Check size={14} aria-hidden="true" /><strong>{pluriel(apercu.lignes, 'ligne')}</strong></span>
        {annees.length > 0 && <span>{annees.join(' · ')}</span>}
        <ul aria-label="Colonnes du fichier">
          {Object.entries(apercu.colonnes_presentes)
            // HR n'a de sens qu'en mode 2 : son absence n'est pas un manque en mode 1.
            .filter(([nom, presente]) => presente || nom !== 'Hr')
            .map(([nom, presente]) => (
              <li key={nom} className={presente ? styles.presente : styles.absente}>
                {presente ? <Check size={12} aria-hidden="true" /> : <Minus size={12} aria-hidden="true" />}
                {/^H/.test(nom) ? nom.toUpperCase() : nom}{!presente && ' absente'}
              </li>
            ))}
        </ul>
      </div>

      {avertissements.length > 0 && (
        <div className={`${styles.message} ${styles.avertissement}`}>
          <AlertTriangle size={15} aria-hidden="true" />
          <div>{avertissements.map(texte => <p key={texte}>{texte}</p>)}</div>
        </div>
      )}

      {apercu.deja_importe ? (
        <div className={`${styles.message} ${styles.neutre}`}>
          <Info size={15} aria-hidden="true" />
          <div><p>Ce fichier est déjà importé dans ce mode à cette date : rien ne changera.</p></div>
        </div>
      ) : (
        <div className={styles.effets}>
          <h4>Effet sur les verdicts</h4>
          <div className={styles.verdicts}>
            <Verdicts titre="deviennent en règle" sens="plus" membres={apercu.deviennent_en_regle} />
            <Verdicts titre="ne sont plus en règle" sens="moins" membres={apercu.ne_sont_plus_en_regle} />
          </div>
          {apercu.autres_changements > 0 && (
            <p>{pluriel(apercu.autres_changements, 'autre')} {apercu.autres_changements > 1 ? 'membres changent' : 'membre change'} de verdict.</p>
          )}
          {apercu.membres_autre_mode > 0 && (
            <p>
              {pluriel(apercu.membres_autre_mode, 'membre')} hors de ce fichier
              {apercu.membres_autre_mode > 1 ? ' gardent' : ' garde'} un bilan du mode {apercu.mode === 1 ? 2 : 1}.
            </p>
          )}
        </div>
      )}
    </>
  )
}

/** Choix du mode d'import du BilanForco et aperçu de ses effets, avant tout enregistrement. */
export default function ApercuBilanForco({ mode, onModeChange, apercu, enCours, erreur, fichierChoisi, disabled }: {
  mode: BilanMode | null
  onModeChange: (mode: BilanMode) => void
  apercu: BilanForcoApercu | null
  enCours: boolean
  erreur: string | null
  fichierChoisi: boolean
  disabled: boolean
}) {
  return (
    <section className={styles.carte}>
      <fieldset className={styles.modes} disabled={disabled}>
        <legend>Mode d'import</legend>
        {MODES.map(valeur => (
          <label key={valeur} className={`${styles.mode} ${mode === valeur ? styles.modeActif : ''}`}>
            <input type="radio" name="bilan-mode" checked={mode === valeur} onChange={() => onModeChange(valeur)} />
            <span className={styles.modeTexte}>
              <span className={styles.modeTete}>
                <strong>Mode {valeur}</strong>
                <span>{TITRES[valeur]}</span>
                {apercu?.mode_propose === valeur && <em>Proposé</em>}
              </span>
              <small>{REGLES[valeur]}</small>
            </span>
          </label>
        ))}
      </fieldset>

      <div className={styles.resultat} aria-live="polite" aria-busy={enCours}>
        {!fichierChoisi && (
          <div className={`${styles.message} ${styles.neutre}`}>
            <FileSearch size={15} aria-hidden="true" />
            <div><p>Choisissez un fichier : le mode sera proposé et l'effet sur les verdicts s'affichera ici.</p></div>
          </div>
        )}
        {enCours && (
          <div className={`${styles.message} ${styles.neutre}`}>
            <LoaderCircle size={15} className={styles.tourne} aria-hidden="true" />
            <div><p>Contrôle du fichier et calcul des verdicts...</p></div>
          </div>
        )}
        {erreur && (
          <div className={`${styles.message} ${styles.refus}`} role="alert">
            <CircleX size={15} aria-hidden="true" />
            <div><p>{erreur}</p></div>
          </div>
        )}
        {apercu && <Resultat apercu={apercu} />}
      </div>
    </section>
  )
}

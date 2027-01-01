import { toNumber, type Money } from '../../utils/amount'
import { erreurPart, estAValoir, montantSaisi, NON_A_VALOIR, type SaisiePart, type UnitePart } from '../../utils/partAValoir'
import styles from './PartAValoirChamp.module.css'

type Props = {
  id: string
  saisie: SaisiePart
  /** Montant de la ligne, dans sa devise. */
  total: Money
  devise?: string
  /** Ligne visée, pour les lecteurs d'écran : « dépense 1 du poste 2 ». */
  libelle: string
  onChange: (saisie: Required<SaisiePart>) => void
}

const nombre = (valeur: number) =>
  new Intl.NumberFormat('fr-FR', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(valeur)

/**
 * « À valoir » d'une ligne : la case la met à valoir en entier (100 %), le
 * pourcentage ou le montant la ramène à une partie.
 */
export default function PartAValoirChamp({ id, saisie, total, devise = 'USD', libelle, onChange }: Props) {
  const coche = estAValoir(saisie)
  const unite: UnitePart = saisie.a_valoir_unite || 'pourcentage'
  const valeur = saisie.a_valoir_valeur ?? ''
  const montant = montantSaisi(saisie, total)
  const totalLigne = toNumber(total)
  const erreur = coche ? erreurPart(saisie, total) : null
  const pourcentage = totalLigne > 0 ? (montant / totalLigne) * 100 : 0

  const changerUnite = (suivante: UnitePart) => {
    if (suivante === unite) return
    // La part reste la même : seule sa façon de s'écrire change.
    const convertie = suivante === 'montant' ? montant : Math.round(pourcentage * 100) / 100
    onChange({ a_valoir_unite: suivante, a_valoir_valeur: valeur === '' ? '' : String(convertie) })
  }

  return (
    <div className={styles.part} data-coche={coche}>
      <label className={styles.case}>
        <input
          id={`${id}-case`}
          type="checkbox"
          checked={coche}
          aria-label={`À valoir — ${libelle}`}
          onChange={(event) =>
            onChange(event.target.checked ? { a_valoir_unite: 'pourcentage', a_valoir_valeur: '100' } : NON_A_VALOIR)
          }
        />
        À valoir
      </label>
      {coche && (
        <>
          <span className={styles.saisie}>
            <input
              id={id}
              type="number"
              min="0"
              max={unite === 'pourcentage' ? 100 : totalLigne || undefined}
              step="0.01"
              inputMode="decimal"
              placeholder="0"
              value={valeur}
              aria-label={`Part à valoir — ${libelle}`}
              aria-invalid={Boolean(erreur)}
              aria-describedby={`${id}-detail`}
              onFocus={(event) => event.currentTarget.select()}
              onChange={(event) => onChange({ a_valoir_unite: unite, a_valoir_valeur: event.target.value })}
            />
            <select
              value={unite}
              aria-label={`Pourcentage ou montant — ${libelle}`}
              onChange={(event) => changerUnite(event.target.value as UnitePart)}
            >
              <option value="pourcentage">%</option>
              <option value="montant">{devise}</option>
            </select>
          </span>
          {erreur ? (
            <span className={styles.erreur} id={`${id}-detail`} role="alert">{erreur}</span>
          ) : (
            <span className={styles.detail} id={`${id}-detail`}>
              <strong>{nombre(montant)} {devise}</strong> à valoir
              {unite === 'montant' && totalLigne > 0 && ` (${nombre(pourcentage)} %)`}
              {totalLigne - montant > 0 && ` · ${nombre(totalLigne - montant)} ${devise} non à valoir`}
            </span>
          )}
        </>
      )}
    </div>
  )
}

import { useState } from 'react'
import { ChevronRight } from 'lucide-react'
import styles from './PostesCotisation.module.css'

type Postes = Record<string, string[]>

/**
 * Postes de recette du budget qui portent la cotisation, exercice par exercice.
 * Une ligne de note sans nature de créance, imputée à l'un d'eux, est une cotisation.
 */
export default function PostesCotisation({
  exercice,
  postes,
  options,
  modifiable,
  onChange,
}: {
  exercice?: string
  postes: Postes
  options: Record<string, Array<{ code: string; libelle: string; propose?: boolean }>>
  modifiable: boolean
  onChange: (postes: Postes) => void
}) {
  const anneeTableau = exercice?.match(/20\d{2}/)?.[0]
  const annees = [...new Set([...(anneeTableau ? [anneeTableau] : []), ...Object.keys(options), ...Object.keys(postes)])]
    .sort()
    .reverse()
  const [choisie, setChoisie] = useState<string | null>(null)
  const annee = choisie ?? anneeTableau ?? annees[0]
  if (!annee) return null

  // L'exercice N se traite encore quand son budget est clôturé : ses cotisations
  // s'imputent alors sur les postes du budget N+1. Les deux budgets se règlent ensemble.
  const suivante = String(Number(annee) + 1)
  const definir = (budget: string, codes: string[]) => {
    const suivant = { ...postes }
    if (codes.length) suivant[budget] = [...codes].sort()
    else delete suivant[budget]
    onChange(suivant)
  }
  const resumer = (budget: string) => postes[budget]?.length ? postes[budget].join(', ') : 'non défini'
  // Ce qu'on propose pour un budget : ses postes rangés sous une rubrique de cotisation.
  // Pour N+1, le choix déjà fait pour N d'abord, plus les arriérés : une cotisation N
  // payée en N+1 s'y impute, et met le membre en règle pour N.
  const proposer = (a: string) => {
    const proposes = (options[a] ?? []).filter(poste => poste.propose)
    const deN = a === suivante ? postes[annee] ?? [] : []
    const retenus = deN.length
      ? (options[a] ?? []).filter(poste => deN.includes(poste.code) || (poste.propose && /arri[eé]r/i.test(poste.libelle)))
      : proposes
    return retenus.map(poste => poste.code)
  }

  const budget = (a: string) => {
    const retenus = postes[a] ?? []
    const auBudget = options[a] ?? []
    const lignes = [
      ...auBudget.filter(poste => poste.propose),
      ...auBudget.filter(poste => !poste.propose),
      ...retenus
        .filter(code => !auBudget.some(poste => poste.code === code))
        .map(code => ({ code, libelle: 'Poste absent du budget de cet exercice', propose: false })),
    ]
    const propositions = modifiable && retenus.length === 0 ? proposer(a) : []
    return (
      <fieldset key={a} className={styles.budget}>
        <legend className={styles.legende}>Budget {a}</legend>
        {a === suivante && (
          <p className={styles.aide}>
            Pour une cotisation {annee} payée après la clôture du budget {annee}, arriérés compris.
          </p>
        )}
        {propositions.length > 0 && (
          <button type="button" className={styles.reprendre} onClick={() => definir(a, propositions)}>
            Cocher les postes proposés ({propositions.join(', ')})
          </button>
        )}
        {lignes.length === 0 ? (
          <p className={styles.vide}>
            Aucun poste de recette au budget {a}{a === suivante ? " : préparez-le d'abord dans le module Budget." : '.'}
          </p>
        ) : (
          <div className={styles.liste}>
            {lignes.map(poste => (
              <label key={poste.code} className={styles.poste}>
                <input
                  type="checkbox"
                  checked={retenus.includes(poste.code)}
                  disabled={!modifiable}
                  onChange={() => definir(a, retenus.includes(poste.code)
                    ? retenus.filter(c => c !== poste.code)
                    : [...retenus, poste.code])}
                />
                <span className={styles.code}>{poste.code}</span>
                <span>
                  {poste.libelle}
                  {poste.propose && <small className={styles.propose}>proposé</small>}
                </span>
              </label>
            ))}
          </div>
        )}
        {lignes.length > 0 && retenus.length === 0 && (
          <p className={styles.vide}>
            Aucun poste choisi pour {a} : seuls la nature et le libellé des lignes disent si c'est une cotisation.
          </p>
        )}
      </fieldset>
    )
  }

  return (
    <details className={styles.bloc}>
      <summary className={styles.titre}>
        <ChevronRight size={14} className={styles.chevron} aria-hidden />
        Postes budgétaires de la cotisation
        <span className={styles.resume}>
          {annee} : {resumer(annee)} · {suivante} : {resumer(suivante)}
        </span>
      </summary>
      <p className={styles.aide}>
        Une ligne de note de débit sans nature, imputée à l'un de ces postes, compte comme cotisation même si son
        libellé ne le dit pas. Une ligne dont le libellé parle de pénalité reste une pénalité. Ce choix vaut aussi
        pour la situation des membres des notes de débit.
      </p>
      <label className={styles.exercice}>
        Exercice budgétaire
        <select value={annee} onChange={event => setChoisie(event.target.value)}>
          {annees.map(a => (
            <option key={a} value={a}>
              {a} ({postes[a]?.length ? `${postes[a].length} poste${postes[a].length > 1 ? 's' : ''}` : 'non défini'})
            </option>
          ))}
        </select>
      </label>
      <div className={styles.budgets}>
        {budget(annee)}
        {budget(suivante)}
      </div>
    </details>
  )
}

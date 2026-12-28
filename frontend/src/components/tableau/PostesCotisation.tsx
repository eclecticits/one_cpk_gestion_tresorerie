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
  options: Record<string, Array<{ code: string; libelle: string }>>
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

  const retenus = postes[annee] ?? []
  const auBudget = options[annee] ?? []
  const lignes = [
    ...auBudget,
    ...retenus
      .filter(code => !auBudget.some(poste => poste.code === code))
      .map(code => ({ code, libelle: 'Poste absent du budget de cet exercice' })),
  ]
  const definir = (codes: string[]) => {
    const suivant = { ...postes }
    if (codes.length) suivant[annee] = codes
    else delete suivant[annee]
    onChange(suivant)
  }
  const basculer = (code: string) =>
    definir(retenus.includes(code) ? retenus.filter(c => c !== code) : [...retenus, code].sort())

  return (
    <details className={styles.bloc}>
      <summary className={styles.titre}>
        <ChevronRight size={14} className={styles.chevron} aria-hidden />
        Postes budgétaires de la cotisation
        <span className={styles.resume}>
          {annee} : {retenus.length ? retenus.join(', ') : 'non défini'}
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
      {lignes.length === 0 ? (
        <p className={styles.vide}>Aucun poste de recette au budget {annee}.</p>
      ) : (
        <div className={styles.liste}>
          {lignes.map(poste => (
            <label key={poste.code} className={styles.poste}>
              <input
                type="checkbox"
                checked={retenus.includes(poste.code)}
                disabled={!modifiable}
                onChange={() => basculer(poste.code)}
              />
              <span className={styles.code}>{poste.code}</span>
              <span>{poste.libelle}</span>
            </label>
          ))}
        </div>
      )}
      {lignes.length > 0 && retenus.length === 0 && (
        <p className={styles.vide}>
          Aucun poste choisi pour {annee} : seuls la nature et le libellé des lignes disent si c'est une cotisation.
        </p>
      )}
    </details>
  )
}

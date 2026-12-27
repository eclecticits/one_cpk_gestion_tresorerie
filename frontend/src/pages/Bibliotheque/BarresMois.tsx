import styles from './Bibliotheque.module.css'
import suivi from './Suivi.module.css'

const nomMois = (mois: string, format: 'short' | 'long') =>
  new Date(`${mois}-15T12:00:00Z`).toLocaleDateString('fr-FR', { month: format, ...(format === 'long' ? { year: 'numeric' } : {}), timeZone: 'UTC' })

/** Un seul comptage par diagramme : prêts et visites n'ont pas la même échelle. */
export default function BarresMois({ titre, valeurs }: { titre: string; valeurs: { mois: string; nombre: number }[] }) {
  const maximum = Math.max(1, ...valeurs.map(v => v.nombre))
  const colonnes = { gridTemplateColumns: `repeat(${valeurs.length}, minmax(0, 1fr))` }
  // Avec beaucoup de barres, seuls le plus haut et le dernier mois portent leur valeur ; le survol donne les autres.
  const rangMaximum = valeurs.findIndex(v => v.nombre === maximum)
  return (
    <figure>
      <figcaption className={suivi.titreGraphe}>{titre}</figcaption>
      <div className={`${styles.diagramme} ${suivi.hauteur}`} style={colonnes}>
        {valeurs.map((v, i) => {
          const hauteur = `${(v.nombre / maximum) * 84}%`
          const texte = `${nomMois(v.mois, 'long')} : ${v.nombre}`
          return (
            <button key={v.mois} type="button" className={styles.barre} style={{ '--h': hauteur } as React.CSSProperties} aria-label={texte} title={texte}>
              <i style={{ height: hauteur }} />
              {v.nombre > 0 && <em className={i === rangMaximum || i === valeurs.length - 1 ? undefined : styles.auSurvol}>{v.nombre}</em>}
            </button>
          )
        })}
      </div>
      <div className={`${styles.mois} ${valeurs.length > 14 ? '' : suivi.moisAlternes}`} style={colonnes} aria-hidden="true">
        {valeurs.map((v, i) => <span key={v.mois}>{valeurs.length > 14 && i % 3 ? '' : nomMois(v.mois, 'short')}</span>)}
      </div>
    </figure>
  )
}

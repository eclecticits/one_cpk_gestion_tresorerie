import type { CSSProperties } from 'react'
import type { MotifVisite } from '../../../api/bibliotheque'
import styles from './Etagere.module.css'

/** Largeur relative, hauteur en %, teinte. Le livre mobile est celui qu'on prend, rend ou consulte. */
const LIVRES: [number, number, string][] = [
  [5, 78, 'clair'], [4, 92, 'vert'], [6, 70, 'blanc'], [3, 84, 'or'], [5, 96, 'vert'], [4, 74, 'clair'], [6, 88, 'blanc'], [4, 66, 'vert'],
  [5, 90, 'clair'], [3, 80, 'blanc'], [5, 72, 'vert'], [4, 94, 'clair'], [6, 86, 'or'], [4, 76, 'blanc'], [5, 90, 'vert'], [3, 68, 'clair'], [6, 82, 'blanc'], [4, 94, 'vert'],
]
const MOBILE = 12

/** Décor : le rayon joue le motif choisi. Rien n'y est dit qui ne soit écrit dans le formulaire. */
export default function Etagere({ motif, fini }: { motif: MotifVisite; fini: boolean }) {
  return (
    <div className={styles.etagere} data-geste={fini ? 'FINI' : motif} aria-hidden="true">
      {LIVRES.map(([largeur, hauteur, teinte], i) => (
        <i key={i} className={`${styles.livre} ${styles[teinte]} ${i === MOBILE ? styles.mobile : ''}`}
          style={{ '--rang': i, flexGrow: largeur, height: `${hauteur}%` } as CSSProperties} />
      ))}
    </div>
  )
}

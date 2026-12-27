import { Link } from 'react-router-dom'
import styles from './Public.module.css'

/** En-tête du catalogue public et du livre scanné. Sans `slug` (livre scanné), le conseil n'est pas connu : ni nom ni liens. */
export default function EnTete({ nom, slug, visites }: { nom?: string; slug?: string; visites?: boolean }) {
  const base = `/biblio/${encodeURIComponent(slug ?? '')}`
  return (
    <header className={styles.bandeau}>
      <div className={styles.bandeauLigne}>
        <img className={styles.logo} src="/imge_onec.png" alt="ONEC-RDC" width={134} height={44} />
        <p className={styles.identite}>{nom && <strong>{nom}</strong>}<span>Bibliothèque</span></p>
        {slug && (
          <nav className={styles.liens} aria-label="Bibliothèque">
            <Link to={base} aria-current="page">Catalogue</Link>
            {visites && <Link to={`${base}/visite`}>Signaler ma visite</Link>}
          </nav>
        )}
      </div>
    </header>
  )
}

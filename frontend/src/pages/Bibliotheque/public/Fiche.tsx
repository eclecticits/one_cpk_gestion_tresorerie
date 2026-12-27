import { useEffect, useState } from 'react'
import { adresseCouverture, type OuvragePublic } from '../../../api/bibliotheque'
import styles from './Public.module.css'

export const SITUATIONS: Record<string, string> = {
  DISPONIBLE: 'Disponible', SUR_PLACE: 'À lire sur place', PRETE: 'Déjà emprunté', RESERVE: 'Réservé', EN_REPARATION: 'Indisponible',
  PERDU: 'Indisponible', RETIRE: "N'est plus dans le fonds",
}
export const estLibre = (d: string) => d === 'DISPONIBLE' || d === 'SUR_PLACE'

export default function Fiche({ livre }: { livre: OuvragePublic }) {
  const [image, setImage] = useState(Boolean(livre.couverture))
  useEffect(() => { document.title = livre.titre }, [livre.titre])
  return (
    <article className={styles.feuille}>
      <div className={styles.tete}>
        {image && livre.couverture && <img src={adresseCouverture(livre.couverture)} alt="" onError={() => setImage(false)} />}
        <div>
          <h1>{livre.titre}</h1>
          {livre.auteurs.length > 0 && <p className={styles.auteurs}>{livre.auteurs.join(' ; ')}</p>}
          <span className={`${styles.situation} ${estLibre(livre.disponibilite) ? styles.libre : styles.pris}`}>{SITUATIONS[livre.disponibilite] ?? 'Indisponible'}</span>
        </div>
      </div>
      <dl className={styles.details}>
        {livre.cote && <div><dt>Cote</dt><dd>{livre.cote}</dd></div>}
        {livre.emplacement && <div><dt>Emplacement</dt><dd>{livre.emplacement}</dd></div>}
        <div><dt>Domaine</dt><dd>{livre.domaine}</dd></div>
        {livre.editeur && <div><dt>Éditeur</dt><dd>{livre.editeur}</dd></div>}
        {livre.annee && <div><dt>Année</dt><dd>{livre.annee}</dd></div>}
      </dl>
      {livre.resume && <p className={styles.resume}>{livre.resume}</p>}
    </article>
  )
}

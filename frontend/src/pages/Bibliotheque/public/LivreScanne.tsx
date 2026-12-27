import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { lire, lirePublic, type OuvragePublic } from '../../../api/bibliotheque'
import { useAuth } from '../../../contexts/AuthContext'
import { usePermissions } from '../../../hooks/usePermissions'
import { ApiError } from '../../../lib/apiClient'
import EnTete from './EnTete'
import Fiche from './Fiche'
import styles from './Public.module.css'

/** Fiche ouverte par le QR code collé sur un livre. */
export default function LivreScanne() {
  const { jeton = '' } = useParams()
  const [livre, setLivre] = useState<OuvragePublic | null>(null)
  const [erreur, setErreur] = useState('')
  const [essai, setEssai] = useState(0)
  useEffect(() => {
    let actif = true
    setErreur(''); setLivre(null)
    lirePublic<OuvragePublic>(`/b/${encodeURIComponent(jeton)}`)
      .then(l => { if (actif) setLivre(l) })
      .catch(e => { if (actif) setErreur(e instanceof ApiError && e.status === 404 ? 'Ce livre est introuvable.' : 'La fiche ne se charge pas. Vérifiez votre connexion.') })
    return () => { actif = false }
  }, [jeton, essai])
  return (
    <div className={styles.page}>
      <EnTete />
      <main className={styles.contenu}>
        {livre ? <><Fiche livre={livre} /><Actions jeton={jeton} /></> : (
          <div className={styles.etat} role="status">
            {erreur || 'Chargement…'}
            {erreur && <button type="button" className={styles.secondaire} onClick={() => setEssai(n => n + 1)}>Réessayer</button>}
          </div>
        )}
      </main>
    </div>
  )
}

/** Le gestionnaire connecté agit depuis son téléphone. La lecture protégée confirme que le livre est bien de chez lui. */
function Actions({ jeton }: { jeton: string }) {
  const { user } = useAuth()
  const { hasPermission } = usePermissions()
  const [ouvrageId, setOuvrageId] = useState<number | null>(null)
  const prete = hasPermission('bibliotheque.prets')
  const catalogue = hasPermission('bibliotheque.catalogue')
  const agit = Boolean(user) && hasPermission('bibliotheque.view') && (prete || catalogue)
  useEffect(() => {
    if (!agit) return
    let actif = true
    lire<{ ouvrage: { id: number } }>(`/scan/${encodeURIComponent(jeton)}`)
      .then(s => { if (actif) setOuvrageId(s.ouvrage.id) })
      .catch(() => {}) // Livre d'une autre organisation : la fiche publique suffit.
    return () => { actif = false }
  }, [agit, jeton])
  if (!agit || ouvrageId === null) return null
  const code = encodeURIComponent(jeton)
  return (
    <nav className={styles.actions} aria-label="Actions du gestionnaire">
      {prete && <Link to={`/bibliotheque/comptoir?onglet=preter&code=${code}`}>Prêter</Link>}
      {prete && <Link to={`/bibliotheque/comptoir?onglet=rendre&code=${code}`}>Rendre</Link>}
      {catalogue && <Link to={`/bibliotheque/catalogue/${ouvrageId}`}>Modifier</Link>}
    </nav>
  )
}

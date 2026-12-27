import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'
import { ArrowLeft } from 'lucide-react'
import { lirePublic, type OuvragePublic, type Page, type Salle } from '../../../api/bibliotheque'
import { ApiError } from '../../../lib/apiClient'
import EnTete from './EnTete'
import Fiche, { SITUATIONS, estLibre } from './Fiche'
import styles from './Public.module.css'

const PAR_PAGE = 20

/** Catalogue consultable sans compte. La recherche part à la validation : la salle partage une même limite de requêtes. */
export default function CataloguePublic() {
  const { slug = '' } = useParams()
  const base = `/${encodeURIComponent(slug)}`
  const [parametres, setParametres] = useSearchParams()
  const q = parametres.get('q') ?? ''
  const livreId = parametres.get('livre')
  const [saisie, setSaisie] = useState(q)
  const [salle, setSalle] = useState<Salle | null>(null)
  const [livres, setLivres] = useState<OuvragePublic[]>([])
  const [total, setTotal] = useState<number | null>(null)
  const [fiche, setFiche] = useState<OuvragePublic | null>(null)
  const [erreur, setErreur] = useState('')
  const [occupe, setOccupe] = useState(false)
  const demande = useRef(0)

  const echec = (e: unknown) => setErreur(
    e instanceof ApiError && e.status === 404 ? 'Page introuvable.' : e instanceof ApiError && e.status === 429 ? 'Trop de recherches à la fois. Attendez une minute.' : 'Le catalogue ne se charge pas. Vérifiez votre connexion.',
  )

  const charger = async (offset: number) => {
    const numero = ++demande.current
    setOccupe(true); setErreur('')
    try {
      const page = await lirePublic<Page<OuvragePublic>>(`${base}/ouvrages`, { q, limit: PAR_PAGE, offset })
      if (numero !== demande.current) return
      setLivres(avant => (offset ? [...avant, ...page.items] : page.items)); setTotal(page.total)
    } catch (e) {
      if (numero === demande.current) echec(e)
    } finally {
      if (numero === demande.current) setOccupe(false)
    }
  }

  useEffect(() => { void lirePublic<Salle>(`${base}/salle`).then(s => { setSalle(s); document.title = `Bibliothèque, ${s.nom}` }).catch(() => {}) }, [base])
  useEffect(() => { setSaisie(q); void charger(0) }, [base, q]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!livreId) { setFiche(null); return }
    let actif = true
    lirePublic<OuvragePublic>(`${base}/ouvrages/${encodeURIComponent(livreId)}`).then(l => { if (actif) { setFiche(l); window.scrollTo(0, 0) } }).catch(e => { if (actif) echec(e) })
    return () => { actif = false }
  }, [base, livreId])

  const chercher = (e: FormEvent) => {
    e.preventDefault()
    setParametres(saisie.trim() ? { q: saisie.trim() } : {})
  }

  return (
    <div className={styles.page}>
      <EnTete nom={salle?.nom} slug={slug} visites={salle?.visites_ouvertes} />
      <main className={styles.contenu}>
        {fiche && livreId ? (
          <>
            <button type="button" className={styles.retour} onClick={() => setParametres(q ? { q } : {})}><ArrowLeft size={17} aria-hidden="true" /> Retour à la liste</button>
            <Fiche livre={fiche} />
          </>
        ) : (
          <>
            <div className={styles.titre}>
              <h1>Catalogue de la bibliothèque</h1>
              <form className={styles.recherche} onSubmit={chercher} role="search">
                <input type="search" aria-label="Rechercher un livre" placeholder="Titre, auteur ou sujet" maxLength={200} value={saisie} onChange={e => setSaisie(e.target.value)} />
                <button type="submit" className={styles.bouton}>Chercher</button>
              </form>
            </div>
            {erreur && <div className={styles.etat} role="alert">{erreur}<button type="button" className={styles.secondaire} onClick={() => void charger(livres.length && total !== null ? livres.length : 0)}>Réessayer</button></div>}
            {!erreur && total === null && <div className={styles.etat} role="status">Chargement…</div>}
            {!erreur && total === 0 && <div className={styles.etat}>{q ? `Aucun livre pour « ${q} ».` : 'Le catalogue est vide pour le moment.'}</div>}
            {livres.length > 0 && (
              <ul className={styles.liste}>
                {livres.map(l => (
                  <li key={l.id}>
                    <button type="button" onClick={() => setParametres({ ...(q ? { q } : {}), livre: String(l.id) })}>
                      <span className={styles.ouvrage}>
                        <strong>{l.titre}</strong>
                        <small>{[l.auteurs.join(' ; '), l.annee].filter(Boolean).join(', ')}</small>
                      </span>
                      <span className={`${styles.dispo} ${estLibre(l.disponibilite) ? styles.dispoLibre : styles.dispoPris}`}>{SITUATIONS[l.disponibilite]}</span>
                      <span className={styles.cote}>{l.cote}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {!erreur && total !== null && livres.length < total && <button type="button" className={styles.secondaire} disabled={occupe} onClick={() => void charger(livres.length)}>{occupe ? 'Chargement…' : `Afficher la suite (${total - livres.length})`}</button>}
          </>
        )}
      </main>
    </div>
  )
}

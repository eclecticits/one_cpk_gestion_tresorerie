import { useEffect, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import { BookDown, BookOpen, BookUp, CheckCircle2, Monitor, MoreHorizontal, XCircle, type LucideIcon } from 'lucide-react'
import { lirePublic, signalerVisite, type MotifVisite, type Salle } from '../../../api/bibliotheque'
import { ApiError } from '../../../lib/apiClient'
import Etagere from './Etagere'
import styles from './Public.module.css'

const MOTIFS: [MotifVisite, string, LucideIcon][] = [
  ['LECTURE', 'Lire sur place', BookOpen], ['EMPRUNT', 'Emprunter un livre', BookUp], ['RETOUR', 'Rendre un livre', BookDown],
  ['ORDINATEUR', "Utiliser l'ordinateur", Monitor], ['AUTRE', 'Autre', MoreHorizontal],
]

/** Page ouverte par le QR code affiché dans la salle. */
export default function Visite() {
  const { slug = '' } = useParams()
  const [salle, setSalle] = useState<Salle | null>(null)
  const [introuvable, setIntrouvable] = useState(false)
  const [identifiant, setIdentifiant] = useState('')
  const [motif, setMotif] = useState<MotifVisite>('LECTURE')
  const [envoi, setEnvoi] = useState(false)
  const [merci, setMerci] = useState('')
  const [erreur, setErreur] = useState('')

  useEffect(() => {
    lirePublic<Salle>(`/${encodeURIComponent(slug)}/salle`)
      .then(s => { setSalle(s); document.title = `Visite, ${s.nom}` })
      .catch(e => { if (e instanceof ApiError && e.status === 404) setIntrouvable(true); else setErreur('La page ne se charge pas. Vérifiez votre connexion, puis rechargez-la.') })
  }, [slug])

  const envoyer = async (e: FormEvent) => {
    e.preventDefault()
    if (envoi) return
    setEnvoi(true); setErreur('')
    try {
      setMerci((await signalerVisite(slug, { identifiant: identifiant.trim(), motif })).message)
      setIdentifiant('')
    } catch (echec) {
      setErreur(echec instanceof ApiError && echec.status === 429 ? 'Beaucoup de visites en même temps. Réessayez dans une minute.' : "Votre visite n'est pas enregistrée. Réessayez, ou signalez-vous au bureau.")
    } finally {
      setEnvoi(false)
    }
  }

  const fermee = introuvable || (salle && !salle.visites_ouvertes)
  return (
    <div className={styles.volets}>
      <header className={styles.enseigne}>
        <span className={styles.plaque}><img src="/imge_onec.png" alt="ONEC-RDC" width={220} height={72} /></span>
        <p className={styles.conseil}>{salle && <strong>{salle.nom}</strong>}<span>Bibliothèque</span></p>
        <Etagere motif={motif} fini={merci !== ''} />
      </header>
      <main className={styles.volet}>
        <div className={styles.saisie}>
          {fermee ? <p className={styles.fermee}>Cette page n'est pas ouverte. Signalez-vous au bureau de la bibliothèque.</p>
            : merci ? (
              <div className={styles.merci} role="status">
                <CheckCircle2 size={36} aria-hidden="true" />
                <p>{merci}</p>
                <button type="button" className={styles.secondaire} onClick={() => setMerci('')}>Enregistrer une autre personne</button>
              </div>
            ) : (
              <>
                <h1>Signaler ma visite</h1>
                <form className={styles.formulaire} aria-busy={envoi} onSubmit={e => void envoyer(e)}>
                  <div>
                    <label htmlFor="visite-identifiant">Numéro d'ordre ou e-mail</label>
                    <input id="visite-identifiant" required minLength={3} maxLength={200} autoComplete="email" autoCapitalize="off" value={identifiant} onChange={e => setIdentifiant(e.target.value)} />
                  </div>
                  <fieldset className={styles.motifs}>
                    <legend>Je viens pour</legend>
                    <div>
                      {MOTIFS.map(([cle, texte, Icone]) => (
                        <label key={cle}>
                          <input type="radio" name="visite-motif" value={cle} checked={motif === cle} onChange={() => setMotif(cle)} />
                          <span><Icone size={18} aria-hidden="true" /> {texte}</span>
                        </label>
                      ))}
                    </div>
                  </fieldset>
                  {erreur && <p className={styles.erreur} role="alert"><XCircle size={18} aria-hidden="true" /> {erreur}</p>}
                  <button type="submit" className={styles.bouton} disabled={envoi}>{envoi ? 'Envoi…' : 'Enregistrer ma visite'}</button>
                </form>
              </>
            )}
          {!introuvable && <Link className={styles.versCatalogue} to={`/biblio/${encodeURIComponent(slug)}`}>Catalogue</Link>}
        </div>
      </main>
      {salle && !fermee && (
        <footer className={styles.mention}>
          <p>
            Votre identité sert à compter les visites de la bibliothèque et à suivre les prêts. Elle est effacée après {salle.conservation_mois} mois.
            Pour la faire corriger{salle.contact ? `, écrivez à ${salle.contact}` : ', adressez-vous au bureau de la bibliothèque'}.
          </p>
        </footer>
      )}
    </div>
  )
}

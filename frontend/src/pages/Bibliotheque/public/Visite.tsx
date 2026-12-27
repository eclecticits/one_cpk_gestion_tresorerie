import { useEffect, useState, type FormEvent } from 'react'
import { useParams } from 'react-router-dom'
import { CheckCircle2, XCircle } from 'lucide-react'
import { lirePublic, signalerVisite, type MotifVisite, type Salle } from '../../../api/bibliotheque'
import { ApiError } from '../../../lib/apiClient'
import styles from './Public.module.css'

const MOTIFS: [MotifVisite, string][] = [
  ['LECTURE', 'Lire sur place'], ['EMPRUNT', 'Emprunter un livre'], ['RETOUR', 'Rendre un livre'], ['ORDINATEUR', "Utiliser l'ordinateur"], ['AUTRE', 'Autre'],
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
    <main className={styles.page}>
      <div className={styles.contenu}>
        <p className={styles.nom}>{salle?.nom}</p>
        <section className={styles.feuille}>
          {fermee ? <div className={styles.etat}>Cette page n'est pas ouverte. Signalez-vous au bureau de la bibliothèque.</div>
            : merci ? (
              <div className={styles.merci} role="status">
                <CheckCircle2 size={44} aria-hidden="true" />
                <p>{merci}</p>
                <button type="button" className={styles.secondaire} onClick={() => setMerci('')}>Enregistrer une autre personne</button>
              </div>
            ) : (
              <>
                <h1>Signaler ma visite</h1>
                <form className={styles.formulaire} onSubmit={e => void envoyer(e)}>
                  <div>
                    <label htmlFor="visite-identifiant">Numéro d'ordre ou e-mail</label>
                    <input id="visite-identifiant" required minLength={3} maxLength={200} autoComplete="email" autoCapitalize="off" value={identifiant} onChange={e => setIdentifiant(e.target.value)} />
                  </div>
                  <div>
                    <label htmlFor="visite-motif">Je viens pour</label>
                    <select id="visite-motif" value={motif} onChange={e => setMotif(e.target.value as MotifVisite)}>{MOTIFS.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>
                  </div>
                  {erreur && <p className={styles.erreur} role="alert"><XCircle size={18} aria-hidden="true" /> {erreur}</p>}
                  <button type="submit" className={styles.bouton} disabled={envoi}>{envoi ? 'Envoi…' : 'Enregistrer ma visite'}</button>
                </form>
              </>
            )}
        </section>
        {salle && !fermee && (
          <p className={styles.mention}>
            Votre identité sert à compter les visites de la bibliothèque et à suivre les prêts. Elle est effacée après {salle.conservation_mois} mois.
            Pour la faire corriger{salle.contact ? `, écrivez à ${salle.contact}` : ', adressez-vous au bureau de la bibliothèque'}.
          </p>
        )}
      </div>
    </main>
  )
}

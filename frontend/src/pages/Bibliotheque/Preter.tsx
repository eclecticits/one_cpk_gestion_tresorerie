import { useEffect, useRef, useState, type RefObject } from 'react'
import { Link } from 'react-router-dom'
import { Printer, X } from 'lucide-react'
import {
  creer, lire, obtenirFichier, type Bon, type Evaluation, type Lecteur, type OuvrageResume, type Exemplaire,
} from '../../api/bibliotheque'
import { ChampScan, Champ, LigneLecteur, Message, cleLecteur } from './composants'
import { blocagesDe, codeErreur, jour, messageErreur, pluriel, relire, sonner, useAction, type Ton } from './outils'
import styles from './Bibliotheque.module.css'
import circulation from './Circulation.module.css'

interface Livre { id: number; code: string; titre: string; cote: string }
type Annonce = { ton: Ton; texte: string; bon?: string }

/** Une étiquette porte l'adresse `/b/jeton`, un code d'inventaire se tape : le reste désigne une personne. */
const estUnLivre = (code: string) => /^BIB-?\d+$/i.test(code) || /\/b\/[^/]+\/?$/.test(code)

const MOTIF_MINIMUM = 10

export default function Preter({ champ, initial }: { champ: RefObject<HTMLInputElement>; initial?: string }) {
  const [lecteur, setLecteur] = useState<Lecteur | null>(null)
  const [livres, setLivres] = useState<Livre[]>([])
  const [candidats, setCandidats] = useState<Lecteur[]>([])
  const [evaluation, setEvaluation] = useState<Evaluation | null>(null)
  const [annonce, setAnnonce] = useState<Annonce | null>(null)
  const [motif, setMotif] = useState('')
  const [observations, setObservations] = useState('')
  const [occupe, setOccupe] = useState(false)
  const demande = useRef(0)
  const champMotif = useRef<HTMLTextAreaElement>(null)
  const action = useAction()

  const annoncer = (ton: Ton, texte: string, bon?: string) => {
    setAnnonce({ ton, texte, bon })
    if (ton === 'bon') sonner(true)
    if (ton === 'danger') sonner(false)
  }

  const vider = () => {
    setLecteur(null); setLivres([]); setCandidats([]); setEvaluation(null); setMotif(''); setObservations('')
  }

  // Avis du serveur à chaque changement ; seule la dernière réponse compte.
  useEffect(() => {
    const numero = ++demande.current
    if (!lecteur) { setEvaluation(null); return }
    creer<Evaluation>('/prets/evaluer', { ...cleLecteur(lecteur), exemplaire_ids: livres.map(l => l.id) })
      .then(e => {
        if (numero !== demande.current) return
        setEvaluation(e)
        if (e.situations.some(s => s.effet !== 'AVERTISSEMENT')) sonner(false)
      })
      .catch(e => { if (numero === demande.current) setAnnonce({ ton: 'danger', texte: messageErreur(e) }) })
  }, [lecteur, livres])

  const choisirLecteur = (l: Lecteur) => {
    setLecteur(l); setCandidats([]); setMotif('')
    setAnnonce(null); sonner(true)
    champ.current?.focus()
  }

  const ajouterLivre = async (code: string) => {
    const { exemplaire, ouvrage } = await lire<{ exemplaire: Exemplaire; ouvrage: OuvrageResume }>(`/scan/${encodeURIComponent(code)}`)
    if (livres.some(l => l.id === exemplaire.id)) {
      annoncer('alerte', `« ${ouvrage.titre} » est déjà dans la liste.`)
      return
    }
    setLivres(liste => [...liste, { id: exemplaire.id, code: exemplaire.code_inventaire, titre: ouvrage.titre, cote: exemplaire.cote }])
    setAnnonce(null); setMotif(''); sonner(true)
  }

  const chercherPersonne = async (q: string) => {
    const trouves = await lire<Lecteur[]>('/lecteurs/recherche', { q })
    if (trouves.length === 1) choisirLecteur(trouves[0])
    else if (trouves.length === 0) annoncer('danger', `Aucun livre ni aucune personne pour « ${q} ».`)
    else { setCandidats(trouves); setAnnonce({ ton: 'info', texte: `${trouves.length} personnes trouvées : choisissez la bonne.` }) }
  }

  const traiter = async (code: string) => {
    setOccupe(true); setCandidats([])
    try {
      if (estUnLivre(code)) await ajouterLivre(code)
      else {
        // Un jeton seul ressemble à un nom : on essaie le livre, puis la personne.
        const jeton = /^[A-Za-z0-9_-]{8,16}$/.test(code) && /\d/.test(code)
        if (jeton) {
          try { await ajouterLivre(code); return } catch (e) { if (codeErreur(e) === undefined) throw e }
        }
        await chercherPersonne(code)
      }
    } catch (e) {
      annoncer('danger', messageErreur(e))
    } finally {
      setOccupe(false)
      // Le champ, désactivé nulle part, garde le focus pour le scan suivant.
      champ.current?.focus()
    }
  }

  const blocages = evaluation?.situations.filter(s => s.effet !== 'AVERTISSEMENT') ?? []
  const deroger = Boolean(evaluation && !evaluation.accorde && evaluation.derogation_possible)

  const valider = async () => {
    if (occupe) return
    if (!lecteur || livres.length === 0) {
      annoncer('info', lecteur ? 'Scannez un livre.' : 'Scannez ou tapez le lecteur.')
      return
    }
    if (blocages.length > 0 && !deroger) {
      annoncer('danger', 'Ce prêt est refusé. Retirez les livres concernés.')
      return
    }
    if (deroger && motif.trim().length < MOTIF_MINIMUM) {
      annoncer('alerte', `Écrivez le motif de la dérogation (${MOTIF_MINIMUM} caractères au moins).`)
      champMotif.current?.focus()
      return
    }
    setOccupe(true)
    try {
      const bon = await creer<Bon>('/prets', {
        ...cleLecteur(lecteur), exemplaire_ids: livres.map(l => l.id),
        ...(deroger ? { derogation_motif: motif.trim() } : {}), ...(observations.trim() ? { observations: observations.trim() } : {}),
      })
      const dates = [...new Set(bon.prets.map(p => jour(p.echeance)))].join(' et ')
      vider()
      void relire()
      annoncer('bon', `${pluriel(bon.prets.length, 'livre')} pour ${bon.prets[0].lecteur.nom}. Retour le ${dates}.`, bon.numero_bon)
    } catch (e) {
      const raisons = blocagesDe(e).map(b => b.message).join(' ')
      annoncer('danger', raisons || messageErreur(e))
      // La situation a changé depuis l'avis (livre pris entre-temps) : on la redemande.
      setLivres(l => [...l])
    } finally {
      setOccupe(false)
      champ.current?.focus()
    }
  }

  const imprimer = (numero: string) => action(() => obtenirFichier(`/bons/${encodeURIComponent(numero)}`))

  return (
    <div className={circulation.poste}>
      <div className={circulation.zoneScan}>
        <ChampScan
          initial={initial} champ={champ} occupe={occupe} onCode={code => void traiter(code)} onVide={() => void valider()}
          libelle={!lecteur ? 'Lecteur ou livre' : livres.length ? 'Livre suivant, ou Entrée pour valider' : 'Livre'}
          aide="Scannez l'étiquette, ou tapez un numéro d'ordre, un nom ou un code d'inventaire."
        />
      </div>
      <div aria-live="polite">
        {annonce && (
          <div className={`${styles.annonceZone} ${circulation.retour}`}>
            <Message ton={annonce.ton}>
              <span>{annonce.texte}</span>
              {annonce.bon && (
                <button type="button" className={styles.secondaire} onClick={() => void imprimer(annonce.bon!)}>
                  <Printer size={16} aria-hidden="true" /> Bon {annonce.bon}
                </button>
              )}
            </Message>
          </div>
        )}
      </div>
      {candidats.length > 0 && (
        <div className={circulation.retour}>
          <ul className={styles.resultats}>
            {candidats.map((c, i) => (
              <li key={c.id ?? c.expert_id}>
                <button type="button" autoFocus={i === 0} onClick={() => choisirLecteur(c)}><LigneLecteur lecteur={c} /></button>
              </li>
            ))}
          </ul>
        </div>
      )}

      <section className={circulation.partie} aria-label="Prêt en préparation">
        <div className={circulation.tete}>
          <h2>Prêt en préparation</h2>
          {(lecteur || livres.length > 0) && <button type="button" className={styles.discret} onClick={() => { vider(); setAnnonce(null); champ.current?.focus() }}>Tout effacer</button>}
        </div>
        <div className={circulation.rangee}>
          <span className={circulation.intitule}>Lecteur</span>
          {lecteur ? (
            <div className={circulation.personne}>
              <div>
                <LigneLecteur lecteur={evaluation?.lecteur ?? lecteur} />
                <small>{pluriel(evaluation?.lecteur.prets_ouverts ?? lecteur.prets_ouverts, 'livre déjà sorti', 'livres déjà sortis')}{lecteur.id !== null && <>, <Link className={styles.lien} to={`/bibliotheque/lecteurs/${lecteur.id}`}>voir la fiche</Link></>}</small>
              </div>
              <button type="button" className={styles.discret} onClick={() => { setLecteur(null); champ.current?.focus() }}>Changer</button>
            </div>
          ) : <p className={circulation.attente}>Aucun lecteur choisi.</p>}
        </div>
        <div className={circulation.rangee}>
          <span className={circulation.intitule}>Livres</span>
          {livres.length === 0 ? <p className={circulation.attente}>Aucun livre scanné.</p> : (
            <ul className={styles.livres}>
              {livres.map(l => {
                const siennes = evaluation?.situations.filter(s => s.exemplaire_id === l.id) ?? []
                const echeance = evaluation?.livres.find(e => e.exemplaire_id === l.id)?.echeance
                return (
                  <li key={l.id}>
                    <div>
                      <strong>{l.titre}</strong>
                      <small>{l.code}, {l.cote}{echeance && !siennes.some(x => x.effet !== 'AVERTISSEMENT') ? `, retour le ${jour(echeance)}` : ''}</small>
                      {siennes.map(s => <p key={s.code} className={s.effet === 'AVERTISSEMENT' ? styles.avis : styles.refus}>{s.message}</p>)}
                    </div>
                    <button type="button" className={styles.icone} aria-label={`Retirer ${l.titre}`} onClick={() => { setLivres(liste => liste.filter(x => x.id !== l.id)); champ.current?.focus() }}><X size={16} /></button>
                  </li>
                )
              })}
            </ul>
          )}
        </div>

        <div className={circulation.suite}>
          {evaluation?.situations.filter(s => s.exemplaire_id === null).map(s => (
            <Message key={s.code} ton={s.effet === 'AVERTISSEMENT' ? 'alerte' : 'danger'}>{s.message}</Message>
          ))}
          {deroger && (
            <Champ libelle="Motif de la dérogation" large aide="Conservé avec le prêt. Entrée valide.">
              {id => (
                <textarea
                  id={id} ref={champMotif} rows={2} maxLength={500} value={motif} onChange={e => setMotif(e.target.value)}
                  onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void valider() } }}
                />
              )}
            </Champ>
          )}
          {livres.length > 0 && (
            <details className={styles.repli}>
              <summary>Ajouter une observation</summary>
              <textarea aria-label="Observation" rows={2} maxLength={1000} value={observations} onChange={e => setObservations(e.target.value)} />
            </details>
          )}
          <button type="button" className={styles.principal} disabled={occupe || !lecteur || livres.length === 0 || (blocages.length > 0 && !deroger)} onClick={() => void valider()}>
            {deroger ? 'Prêter par dérogation' : 'Valider le prêt'}
          </button>
        </div>
      </section>
    </div>
  )
}

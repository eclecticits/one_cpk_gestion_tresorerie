import { Suspense, useEffect, useId, useRef, useState, type FormEvent, type ReactNode, type Ref } from 'react'
import { AlertTriangle, BookOpen, Camera, CheckCircle2, ChevronLeft, ChevronRight, Info, Loader2, Search, XCircle } from 'lucide-react'
import { lazyWithRetry } from '../../utils/lazyWithRetry'
import { useDebouncedValue } from '../../hooks/useDebouncedValue'
import { adresseCouverture, type Lecteur } from '../../api/bibliotheque'
import { PROFILS, messageErreur, useBiblio, type Ton } from './outils'
import styles from './Bibliotheque.module.css'

// La caméra charge un décodeur de plusieurs centaines de Ko : seulement si on l'ouvre.
const LecteurCamera = lazyWithRetry(() => import('./LecteurCamera'))

export function Pastille({ libelle, ton = 'neutre' }: { libelle: string; ton?: Ton }) {
  return <span className={`${styles.pastille} ${styles[ton]}`}>{libelle}</span>
}

const ICONES = { bon: CheckCircle2, danger: XCircle, alerte: AlertTriangle, info: Info, neutre: Info }

export function Message({ ton, children }: { ton: Ton; children: ReactNode }) {
  const Icone = ICONES[ton]
  return (
    <div className={`${styles.message} ${styles[ton]}`} role={ton === 'danger' ? 'alert' : 'status'}>
      <Icone size={18} aria-hidden="true" />
      <div>{children}</div>
    </div>
  )
}

/** Les trois états d'une liste avant son contenu : chargement, erreur, vide. */
export function EtatListe({ requete, vide, children }: {
  requete: { isPending: boolean; error: unknown; refetch: () => unknown; data?: unknown }
  vide?: ReactNode
  children: ReactNode
}) {
  if (requete.error && requete.data === undefined) {
    return (
      <div className={styles.etat} role="alert">
        <p>{messageErreur(requete.error)}</p>
        <button type="button" className={styles.secondaire} onClick={() => requete.refetch()}>Réessayer</button>
      </div>
    )
  }
  if (requete.isPending) {
    return <div className={styles.etat} role="status"><Loader2 size={20} className={styles.tourne} aria-hidden="true" /> Chargement…</div>
  }
  if (vide) return <div className={styles.etat}>{vide}</div>
  return <>{children}</>
}

export const PAR_PAGE = 50

export function Pagination({ total, offset, parPage = PAR_PAGE, onChange }: {
  total: number; offset: number; parPage?: number; onChange: (offset: number) => void
}) {
  // La dernière page peut disparaître (retour, suppression) : revenir sur la précédente.
  useEffect(() => {
    if (offset > 0 && offset >= total) onChange(Math.max(0, Math.floor((total - 1) / parPage) * parPage))
  }, [offset, total, parPage, onChange])
  if (total <= parPage) return <p className={styles.total}>{total.toLocaleString('fr-FR')} au total</p>
  return (
    <nav className={styles.pagination} aria-label="Pages">
      <span>{offset + 1} à {Math.min(offset + parPage, total)} sur {total.toLocaleString('fr-FR')}</span>
      <button type="button" className={styles.icone} aria-label="Page précédente" disabled={offset === 0} onClick={() => onChange(offset - parPage)}>
        <ChevronLeft size={18} />
      </button>
      <button type="button" className={styles.icone} aria-label="Page suivante" disabled={offset + parPage >= total} onClick={() => onChange(offset + parPage)}>
        <ChevronRight size={18} />
      </button>
    </nav>
  )
}

export function Recherche({ valeur, onChange, libelle }: { valeur: string; onChange: (v: string) => void; libelle: string }) {
  return (
    <div className={styles.recherche}>
      <Search size={16} aria-hidden="true" />
      <input type="search" value={valeur} onChange={e => onChange(e.target.value)} placeholder={libelle} aria-label={libelle} maxLength={200} />
    </div>
  )
}

/** La largeur dit ce qu'on attend : `court` pour un nombre ou une année, `moyen` pour une date ou un code. */
export function Champ({ libelle, aide, large, taille, children }: {
  libelle: string; aide?: string; large?: boolean; taille?: 'court' | 'moyen'; children: (id: string) => ReactNode
}) {
  const id = useId()
  const largeur = large ? styles.champLarge : taille === 'court' ? styles.champCourt : taille === 'moyen' ? styles.champMoyen : ''
  return (
    <div className={`${styles.champ} ${largeur}`}>
      <label htmlFor={id}>{libelle}</label>
      {children(id)}
      {aide && <p className={styles.aide}>{aide}</p>}
    </div>
  )
}

export function Onglets<T extends string>({ valeur, choix, onChange, libelle }: {
  valeur: T; choix: [T, string][]; onChange: (v: T) => void; libelle: string
}) {
  return (
    <div className={styles.onglets} role="group" aria-label={libelle}>
      {choix.map(([cle, texte]) => (
        <button key={cle} type="button" aria-pressed={cle === valeur} onClick={() => onChange(cle)}>{texte}</button>
      ))}
    </div>
  )
}

export function Couverture({ chemin, titre, grande }: { chemin: string | null; titre: string; grande?: boolean }) {
  const [echec, setEchec] = useState<string | null>(null)
  const classe = grande ? styles.couvertureGrande : styles.couverture
  if (!chemin || echec === chemin) {
    return <span className={classe} aria-hidden="true"><BookOpen size={grande ? 36 : 18} /></span>
  }
  return (
    <img
      className={classe} src={adresseCouverture(chemin)} alt={grande ? `Couverture de ${titre}` : ''} loading="lazy"
      onError={() => setEchec(chemin)}
    />
  )
}

/** Champ de scan : lecteur USB, caméra ou frappe à la main, même chemin. */
export function ChampScan({ libelle, aide, occupe, onCode, champ, onVide, initial = '' }: {
  libelle: string; aide?: string; occupe?: boolean; onCode: (code: string) => void
  champ?: Ref<HTMLInputElement>; onVide?: () => void; initial?: string
}) {
  const id = useId()
  const [valeur, setValeur] = useState(initial)
  // Une douchette va plus vite que le réseau : les codes attendent leur tour, aucun n'est perdu.
  const [file, setFile] = useState<string[]>([])
  const [camera, setCamera] = useState(false)
  const envoyer = (e: FormEvent) => {
    e.preventDefault()
    const code = valeur.trim()
    setValeur('')
    if (code) recevoir(code)
    else if (!occupe && file.length === 0) onVide?.()
  }
  const recevoir = (code: string) => {
    if (occupe || file.length) setFile(f => [...f, code])
    else onCode(code)
  }
  useEffect(() => {
    if (occupe || file.length === 0) return
    setFile(file.slice(1))
    onCode(file[0])
  }, [occupe, file]) // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <form className={styles.scan} onSubmit={envoyer}>
      <label htmlFor={id}>{libelle}</label>
      <div className={styles.scanLigne}>
        <input
          id={id} ref={champ} value={valeur} onChange={e => setValeur(e.target.value)} autoComplete="off" autoCapitalize="off"
          spellCheck={false} enterKeyHint="go" maxLength={300}
        />
        <button type="submit" className={styles.principal}>{occupe ? <Loader2 size={18} className={styles.tourne} aria-label="En cours" /> : 'Valider'}</button>
        <button type="button" className={styles.secondaire} onClick={() => setCamera(true)} aria-label="Lire avec la caméra" title="Lire avec la caméra">
          <Camera size={18} />
        </button>
      </div>
      {file.length > 0 && <p className={styles.aide} role="status">{file.length} en attente</p>}
      {aide && <p className={styles.aide}>{aide}</p>}
      {camera && (
        <Suspense fallback={null}>
          <LecteurCamera onFermer={() => setCamera(false)} onCode={code => { setCamera(false); recevoir(code) }} />
        </Suspense>
      )}
    </form>
  )
}

export function LigneLecteur({ lecteur }: { lecteur: Lecteur }) {
  return (
    <span className={styles.lecteur}>
      <strong>{lecteur.nom}</strong>
      <small>
        {[PROFILS[lecteur.profil], lecteur.numero_ordre, lecteur.numero_ordre ? null : lecteur.email].filter(Boolean).join(', ')}
      </small>
    </span>
  )
}

/** Choisir une personne : lecteurs connus, et membres qui n'ont encore rien emprunté. */
export function ChoixLecteur({ valeur, onChange, membresSeuls, libelle = 'Lecteur' }: {
  valeur: Lecteur | null; onChange: (l: Lecteur | null) => void; membresSeuls?: boolean; libelle?: string
}) {
  const [saisie, setSaisie] = useState('')
  const q = useDebouncedValue(saisie.trim())
  const requete = useBiblio<Lecteur[]>('/lecteurs/recherche', { q }, { actif: q.length > 1 && !valeur })
  const trouves = (requete.data ?? []).filter(l => !membresSeuls || l.expert_id)
  if (valeur) {
    return (
      <div className={styles.choisi}>
        <LigneLecteur lecteur={valeur} />
        <button type="button" className={styles.discret} onClick={() => onChange(null)}>Changer</button>
      </div>
    )
  }
  return (
    <div>
      <Champ libelle={libelle} aide="Nom, numéro d'ordre, e-mail ou téléphone.">
        {id => <input id={id} value={saisie} onChange={e => setSaisie(e.target.value)} autoComplete="off" maxLength={200} />}
      </Champ>
      {q.length > 1 && (
        <EtatListe requete={requete} vide={trouves.length === 0 ? 'Aucune personne trouvée.' : undefined}>
          <ul className={styles.resultats}>
            {trouves.map(l => (
              <li key={l.id ?? l.expert_id}>
                <button type="button" onClick={() => { onChange(l); setSaisie('') }}><LigneLecteur lecteur={l} /></button>
              </li>
            ))}
          </ul>
        </EtatListe>
      )}
    </div>
  )
}

/** Personne désignée dans une requête : sa fiche si elle existe, sinon le membre. */
export const cleLecteur = (l: Lecteur) => (l.id !== null ? { lecteur_id: l.id } : { expert_id: l.expert_id })

/** Formulaire occupé pendant l'envoi : un double clic n'envoie qu'une fois. */
export function useOccupe() {
  const [occupe, setOccupe] = useState(false)
  const verrou = useRef(false)
  const lancer = async (action: () => Promise<unknown>) => {
    if (verrou.current) return
    verrou.current = true
    setOccupe(true)
    try {
      await action()
    } finally {
      verrou.current = false
      setOccupe(false)
    }
  }
  return { occupe, lancer }
}

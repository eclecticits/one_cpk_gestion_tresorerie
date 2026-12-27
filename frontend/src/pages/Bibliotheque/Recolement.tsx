import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ArrowLeft, Printer } from 'lucide-react'
import PageHeader from '../../components/PageHeader'
import { useConfirm } from '../../contexts/ConfirmContext'
import {
  creer, obtenirFichier, type Emplacement, type LigneRecolement, type Page, type Recolement as Campagne, type Resultat,
} from '../../api/bibliotheque'
import { Champ, ChampScan, EtatListe, Message, PAR_PAGE, Pagination, Pastille, useOccupe } from './composants'
import { DECISIONS, RESULTATS, jourHeure, messageErreur, relire, sonner, useAction, useBiblio, type Ton } from './outils'
import styles from './Bibliotheque.module.css'
import suivi from './Suivi.module.css'

const ORDRE = Object.keys(RESULTATS) as Resultat[]

export default function Recolement() {
  const { id } = useParams()
  const base = `/recolements/${id}`
  const [filtre, setFiltre] = useState<Resultat | ''>('')
  const [offset, setOffset] = useState(0)
  const [coches, setCoches] = useState<Set<number>>(new Set())
  const [decision, setDecision] = useState('')
  const requete = useBiblio<Campagne>(base)
  const lignes = useBiblio<Page<LigneRecolement>>(`${base}/lignes`, { resultat: filtre, limit: PAR_PAGE, offset })
  const confirmer = useConfirm()
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  const c = requete.data
  const ouverte = c?.statut === 'OUVERT'
  const vues = lignes.data?.items ?? []
  const choisies = vues.filter(l => coches.has(l.id))
  // Une décision groupée ne propose que ce qui convient à toutes les lignes cochées.
  const possibles = choisies.length ? choisies[0].decisions_possibles.filter(d => choisies.every(l => l.decisions_possibles.includes(d))) : []

  useEffect(() => { setCoches(new Set()); setDecision('') }, [filtre, offset])

  const cocher = (ids: number[], oui: boolean) => setCoches(avant => {
    const apres = new Set(avant)
    ids.forEach(i => (oui ? apres.add(i) : apres.delete(i)))
    return apres
  })

  const decider = () => lancer(async () => {
    if (decision === 'DECLARER_PERDU' && !(await confirmer({ title: 'Déclarer perdus ?', description: `${choisies.length} exemplaire(s) passeront à « Perdu ».`, confirmText: 'Déclarer perdus', variant: 'danger' }))) return
    if (await action(() => creer(`${base}/decisions`, { ligne_ids: choisies.map(l => l.id), decision }), 'Décision enregistrée.')) {
      setCoches(new Set()); setDecision('')
    }
  })

  const clore = async () => {
    const manquants = c?.compte.MANQUANT ?? 0
    if (await confirmer({
      title: 'Clore la campagne ?', confirmText: 'Clore', variant: 'danger',
      description: `Plus aucun scan ni décision ne sera possible.${manquants ? ` Il reste ${manquants} livre(s) manquant(s).` : ''}`,
    })) await action(() => creer(`${base}/cloture`), 'Campagne close. Le procès-verbal est prêt.')
  }

  return (
    <EtatListe requete={requete}>
      {c && (
        <>
          <p><Link className={`${styles.lien} ${suivi.retour}`} to="/bibliotheque/recolement"><ArrowLeft size={16} aria-hidden="true" /> Toutes les campagnes</Link></p>
          <PageHeader
            title={c.libelle} subtitle={ouverte ? `Ouverte le ${jourHeure(c.ouvert_le)}` : `Close le ${jourHeure(c.clos_le)}`}
            actions={ouverte
              ? <button type="button" className={styles.secondaire} onClick={() => void clore()}>Clore la campagne</button>
              : <button type="button" className={styles.principal} onClick={() => void action(() => obtenirFichier(`${base}/pv`))}><Printer size={17} aria-hidden="true" /> Procès-verbal</button>}
          />
          {ouverte && <Scans base={base} />}
          <div className={suivi.resultats} role="group" aria-label="Résultat">
            <button type="button" aria-pressed={filtre === ''} onClick={() => { setFiltre(''); setOffset(0) }}>Tout</button>
            {ORDRE.map(r => (
              <button key={r} type="button" aria-pressed={filtre === r} onClick={() => { setFiltre(r); setOffset(0) }}>{RESULTATS[r][0]} <strong>{c.compte[r] ?? 0}</strong></button>
            ))}
          </div>
          {ouverte && choisies.length > 0 && (
            <div className={`${styles.outils} ${suivi.selection}`}>
              <span>{choisies.length} ligne(s) cochée(s)</span>
              {possibles.length ? (
                <>
                  <select aria-label="Décision" value={decision} onChange={e => setDecision(e.target.value)}>
                    <option value="">Choisir une décision</option>
                    {possibles.map(d => <option key={d} value={d}>{DECISIONS[d]}</option>)}
                  </select>
                  <button type="button" className={styles.principal} disabled={!decision || occupe} onClick={() => void decider()}>Appliquer</button>
                </>
              ) : <span className={styles.aide}>Aucune décision ne convient à toutes ces lignes.</span>}
            </div>
          )}
          <EtatListe requete={lignes} vide={vues.length === 0 ? 'Aucune ligne ici.' : undefined}>
            <div className={`${styles.cadre} ${suivi.dense}`}>
              <table>
                <thead>
                  <tr>
                    {ouverte && <th className={suivi.caseACocher}><input type="checkbox" aria-label="Tout cocher sur la page" checked={vues.length > 0 && choisies.length === vues.length} onChange={e => cocher(vues.map(l => l.id), e.target.checked)} /></th>}
                    <th>Livre</th><th>Attendu</th><th>Trouvé</th><th>Résultat</th><th>Décision</th>
                  </tr>
                </thead>
                <tbody>
                  {vues.map(l => (
                    <tr key={l.id}>
                      {ouverte && <td className={suivi.caseACocher}>{l.decisions_possibles.length > 0 && <label className={suivi.coche}><input type="checkbox" aria-label={`Cocher ${l.titre ?? l.code}`} checked={coches.has(l.id)} onChange={e => cocher([l.id], e.target.checked)} /></label>}</td>}
                      <td>{l.titre ?? 'Livre non reconnu'}<small>{l.code}</small></td>
                      <td data-titre="Attendu">{l.attendu ? (l.emplacement_attendu ?? 'Sans emplacement') : ''}</td>
                      <td data-titre="Trouvé">{l.scanne_le ? (l.emplacement_scanne ?? 'Vu') : ''}</td>
                      <td><Pastille libelle={RESULTATS[l.resultat][0]} ton={RESULTATS[l.resultat][1]} /></td>
                      <td data-titre="Décision">{l.decision ? DECISIONS[l.decision] : ''}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination total={lignes.data?.total ?? 0} offset={offset} onChange={setOffset} />
          </EtatListe>
        </>
      )}
    </EtatListe>
  )
}

function Scans({ base }: { base: string }) {
  const [emplacement, setEmplacement] = useState('')
  const [occupe, setOccupe] = useState(false)
  const [dernier, setDernier] = useState<{ ton: Ton; texte: string } | null>(null)
  const emplacements = useBiblio<Emplacement[]>('/emplacements')
  const champ = useRef<HTMLInputElement>(null)

  const scanner = async (code: string) => {
    setOccupe(true)
    try {
      const { ligne, deja_scanne } = await creer<{ ligne: LigneRecolement; deja_scanne: boolean }>(`${base}/scans`, { code, emplacement_id: emplacement ? Number(emplacement) : null })
      const [libelle, ton] = RESULTATS[ligne.resultat]
      const rangement = ligne.resultat === 'MAL_RANGE' && ligne.emplacement_attendu ? ` Sa place : ${ligne.emplacement_attendu}.` : ''
      setDernier({ ton, texte: `${ligne.titre ?? ligne.code} : ${libelle.toLowerCase()}${deja_scanne ? ' (déjà scanné)' : ''}.${rangement}` })
      sonner(ligne.resultat === 'PRESENT')
      void relire()
    } catch (e) {
      setDernier({ ton: 'danger', texte: messageErreur(e) }); sonner(false)
    } finally {
      setOccupe(false)
      champ.current?.focus()
    }
  }

  return (
    <section className={`${styles.bloc} ${suivi.scans}`}>
      <div className={suivi.poste}>
        <Champ libelle="Étagère où vous scannez" aide="Choisissez-la d'abord : un livre qui n'y a pas sa place sera signalé.">
          {id => <select id={id} value={emplacement} onChange={e => { setEmplacement(e.target.value); champ.current?.focus() }}><option value="">Sans contrôle de l'emplacement</option>{emplacements.data?.map(e => <option key={e.id} value={e.id}>{e.libelle}</option>)}</select>}
        </Champ>
        <ChampScan champ={champ} occupe={occupe} libelle="Livre en rayon" onCode={code => void scanner(code)} />
        <div aria-live="polite">{dernier && <Message ton={dernier.ton}>{dernier.texte}</Message>}</div>
      </div>
    </section>
  )
}

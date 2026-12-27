import { useState, type RefObject } from 'react'
import { creer, type Retour } from '../../api/bibliotheque'
import { ChampScan, Champ, Message } from './composants'
import { ETATS, aujourdhui, messageErreur, pluriel, relire, sonner, type Ton } from './outils'
import styles from './Bibliotheque.module.css'
import circulation from './Circulation.module.css'

const TONS: Record<Retour['situation'], Ton> = { RENDU: 'bon', RETROUVE: 'bon', LITIGE: 'alerte', NON_PRETE: 'info', RETIRE: 'alerte' }
const SUITES: Record<string, string> = { DISPONIBLE: 'Remettre en rayon', REPARATION: 'Envoyer en réparation', LITIGE: 'Ouvrir un litige' }
const NORMAL = { etat: '', suite: '', commentaire: '', rendu_le: '' }

export default function Rendre({ champ, initial }: { champ: RefObject<HTMLInputElement>; initial?: string }) {
  const [faits, setFaits] = useState<(Retour & { cle: number })[]>([])
  const [erreur, setErreur] = useState('')
  const [occupe, setOccupe] = useState(false)
  const [particulier, setParticulier] = useState(false)
  const [options, setOptions] = useState(NORMAL)
  const changer = (valeurs: Partial<typeof NORMAL>) => setOptions(o => ({ ...o, ...valeurs }))

  const rendre = async (code: string) => {
    setOccupe(true); setErreur('')
    try {
      const saisies = Object.fromEntries(Object.entries(options).filter(([, v]) => v.trim()))
      const retour = await creer<Retour>('/retours', { code, ...(particulier ? saisies : {}) })
      setFaits(liste => [{ ...retour, cle: Date.now() }, ...liste].slice(0, 30))
      sonner(retour.situation !== 'RETIRE')
      // Ce qui valait pour ce livre ne doit pas s'appliquer au suivant.
      setOptions(NORMAL); setParticulier(false)
      void relire()
    } catch (e) {
      setErreur(messageErreur(e)); sonner(false)
    } finally {
      setOccupe(false)
      champ.current?.focus()
    }
  }

  const [dernier, ...precedents] = faits
  return (
    <div className={circulation.poste}>
      <div className={circulation.zoneScan}>
        <ChampScan initial={initial} champ={champ} occupe={occupe} libelle="Livre rendu" aide="Le retour s'enregistre dès le scan." onCode={code => void rendre(code)} />
        <label className={`${styles.case} ${circulation.option} ${circulation.tactile}`}>
          <input type="checkbox" checked={particulier} onChange={e => setParticulier(e.target.checked)} />
          Livre abîmé, contesté ou rendu un autre jour
        </label>
        {particulier && (
          <div className={`${styles.grille} ${circulation.precisions}`}>
            <Champ libelle="État au retour" taille="moyen">
              {id => (
                <select id={id} value={options.etat} onChange={e => changer({ etat: e.target.value })}>
                  <option value="">Inchangé</option>
                  {Object.entries(ETATS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
              )}
            </Champ>
            <Champ libelle="Suite">
              {id => (
                <select id={id} value={options.suite} onChange={e => changer({ suite: e.target.value })}>
                  <option value="">À choisir si le livre est dégradé</option>
                  {Object.entries(SUITES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
              )}
            </Champ>
            <Champ libelle="Rendu le" taille="moyen">
              {id => <input id={id} type="date" max={aujourdhui()} value={options.rendu_le} onChange={e => changer({ rendu_le: e.target.value })} />}
            </Champ>
            <Champ libelle="Commentaire" large>
              {id => <textarea id={id} rows={2} maxLength={1000} value={options.commentaire} onChange={e => changer({ commentaire: e.target.value })} />}
            </Champ>
          </div>
        )}
      </div>
      <div aria-live="assertive">
        {erreur && <div className={circulation.retour}><Message ton="danger">{erreur}</Message></div>}
        {!erreur && dernier && (
          <div className={circulation.retour}>
            <Message ton={TONS[dernier.situation]}>
              <strong>{dernier.titre}</strong> ({dernier.code_inventaire})<br />
              {dernier.message}
              {dernier.pret && dernier.pret.jours_de_retard > 0 && ` Rendu avec ${pluriel(dernier.pret.jours_de_retard, 'jour')} de retard.`}
              {!dernier.reserve_pour && ['RENDU', 'RETROUVE', 'NON_PRETE'].includes(dernier.situation) && <><br />À ranger : {dernier.emplacement ?? 'emplacement non défini'}, cote {dernier.cote}.</>}
            </Message>
            {dernier.reserve_pour && <Message ton="alerte"><strong>À mettre de côté pour {dernier.reserve_pour}.</strong> Ne le rangez pas en rayon.</Message>}
          </div>
        )}
      </div>
      <section className={circulation.partie}>
        <div className={circulation.tete}><h2>Retours de cette séance</h2></div>
        {precedents.length === 0 ? <p className={circulation.attente}>Les livres rendus s'affichent ici au fur et à mesure.</p> : (
          <ul className={styles.livres}>
            {precedents.map(r => (
              <li key={r.cle}>
                <div>
                  <strong>{r.titre}</strong>
                  <small>{r.code_inventaire}, {r.emplacement ?? 'emplacement non défini'}</small>
                  {r.reserve_pour && <p className={styles.avis}>Mis de côté pour {r.reserve_pour}</p>}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}

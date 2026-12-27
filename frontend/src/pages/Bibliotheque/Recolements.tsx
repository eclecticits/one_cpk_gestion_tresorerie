import { useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import PageHeader from '../../components/PageHeader'
import { ResponsiveModal } from '../../components/ResponsiveModal'
import { creer, type Domaine, type Emplacement, type Page, type Recolement } from '../../api/bibliotheque'
import { Champ, EtatListe, Pagination, Pastille, useOccupe } from './composants'
import { jour, useAction, useBiblio } from './outils'
import styles from './Bibliotheque.module.css'
import suivi from './Suivi.module.css'

const PAR_PAGE = 20

export default function Recolements() {
  const [offset, setOffset] = useState(0)
  const [ouvre, setOuvre] = useState(false)
  const requete = useBiblio<Page<Recolement>>('/recolements', { limit: PAR_PAGE, offset })
  const page = requete.data
  return (
    <>
      <PageHeader
        title="Récolement" subtitle="Contrôle des livres présents en rayon : on scanne, l'application dit ce qui manque ou n'est pas à sa place."
        actions={<button type="button" className={styles.principal} onClick={() => setOuvre(true)}>Ouvrir une campagne</button>}
      />
      <EtatListe requete={requete} vide={page?.items.length === 0 ? 'Aucune campagne pour le moment.' : undefined}>
        {page && (
          <div className={suivi.borne}>
            <div className={`${styles.cadre} ${suivi.dense}`}>
              <table>
                <thead><tr><th>Campagne</th><th>Ouverte le</th><th className={styles.nombre}>Présents</th><th className={styles.nombre}>Manquants</th><th>Situation</th></tr></thead>
                <tbody>
                  {page.items.map(c => (
                    <tr key={c.id}>
                      <td><Link className={styles.lien} to={`/bibliotheque/recolement/${c.id}`}>{c.libelle}</Link></td>
                      <td data-titre="Ouverte le" className={styles.code}>{jour(c.ouvert_le)}</td>
                      <td data-titre="Présents" className={styles.nombre}>{c.compte.PRESENT ?? 0}</td>
                      <td data-titre="Manquants" className={styles.nombre}>{c.compte.MANQUANT ?? 0}</td>
                      <td>{c.statut === 'OUVERT' ? <Pastille ton="info" libelle="En cours" /> : <><Pastille ton="bon" libelle="Close" /><small>le {jour(c.clos_le)}</small></>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination total={page.total} offset={offset} parPage={PAR_PAGE} onChange={setOffset} />
          </div>
        )}
      </EtatListe>
      {ouvre && <Ouverture onFermer={() => setOuvre(false)} />}
    </>
  )
}

function Ouverture({ onFermer }: { onFermer: () => void }) {
  const [type, setType] = useState('ARMOIRE')
  const [armoire, setArmoire] = useState('')
  const [domaine, setDomaine] = useState('')
  const [libelle, setLibelle] = useState('')
  const domaines = useBiblio<Domaine[]>('/domaines')
  const emplacements = useBiblio<Emplacement[]>('/emplacements')
  const armoires = [...new Set((emplacements.data ?? []).map(e => e.armoire))]
  const naviguer = useNavigate()
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  const envoyer = (e: FormEvent) => {
    e.preventDefault()
    void lancer(async () => {
      const fait = await action(() => creer<Recolement>('/recolements', {
        type, libelle: libelle.trim() || null, ...(type === 'ARMOIRE' ? { armoire } : {}), ...(type === 'DOMAINE' ? { domaine_id: Number(domaine) } : {}),
      }))
      if (fait) naviguer(`/bibliotheque/recolement/${fait.valeur.id}`)
    })
  }
  return (
    <ResponsiveModal isOpen onClose={onFermer} title="Ouvrir une campagne" size="sm">
      <form className={styles.formulaire} onSubmit={envoyer}>
        <Champ libelle="Livres à contrôler">
          {id => <select id={id} value={type} onChange={e => setType(e.target.value)}><option value="ARMOIRE">Une armoire</option><option value="DOMAINE">Un domaine</option><option value="TOUT">Toute la bibliothèque</option></select>}
        </Champ>
        {type === 'ARMOIRE' && (
          <Champ libelle="Armoire" aide={armoires.length === 0 && emplacements.data ? "Aucune armoire définie : ajoutez-les dans les réglages." : undefined}>
            {id => <select id={id} required value={armoire} onChange={e => setArmoire(e.target.value)}><option value="">Choisir</option>{armoires.map(a => <option key={a}>{a}</option>)}</select>}
          </Champ>
        )}
        {type === 'DOMAINE' && (
          <Champ libelle="Domaine">
            {id => <select id={id} required value={domaine} onChange={e => setDomaine(e.target.value)}><option value="">Choisir</option>{domaines.data?.map(d => <option key={d.id} value={d.id}>{d.libelle}</option>)}</select>}
          </Champ>
        )}
        <Champ libelle="Nom de la campagne" aide="Facultatif.">{id => <input id={id} maxLength={200} value={libelle} onChange={e => setLibelle(e.target.value)} />}</Champ>
        <div className={styles.boutons}>
          <button type="submit" className={styles.principal} disabled={occupe}>Ouvrir</button>
          <button type="button" className={styles.secondaire} onClick={onFermer}>Annuler</button>
        </div>
      </form>
    </ResponsiveModal>
  )
}

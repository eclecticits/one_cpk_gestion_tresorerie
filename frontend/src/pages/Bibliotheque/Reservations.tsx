import { useState } from 'react'
import { Link } from 'react-router-dom'
import PageHeader from '../../components/PageHeader'
import { useConfirm } from '../../contexts/ConfirmContext'
import { creer, type Page, type Reservation } from '../../api/bibliotheque'
import { EtatListe, LigneLecteur, Onglets, PAR_PAGE, Pagination, Pastille } from './composants'
import { STATUTS_RESERVATION, jour, useAction, useBiblio } from './outils'
import styles from './Bibliotheque.module.css'

type Vue = 'DISPONIBLE' | 'EN_ATTENTE' | 'tout'

export default function Reservations() {
  const [vue, setVue] = useState<Vue>('DISPONIBLE')
  const [offset, setOffset] = useState(0)
  const requete = useBiblio<Page<Reservation>>('/reservations', { statut: vue === 'tout' ? '' : vue, limit: PAR_PAGE, offset })
  const confirmer = useConfirm()
  const action = useAction()
  const page = requete.data

  const annuler = async (r: Reservation) => {
    if (await confirmer({ title: 'Annuler la réservation ?', description: `${r.lecteur.nom} perd sa place pour « ${r.titre} ».`, confirmText: 'Annuler la réservation', cancelText: 'Garder', variant: 'danger' })) {
      await action(() => creer(`/reservations/${r.id}/annuler`), 'Réservation annulée.')
    }
  }

  return (
    <>
      <PageHeader title="Réservations" subtitle="Une réservation s'enregistre depuis la fiche du livre." />
      <Onglets libelle="Situation" valeur={vue} onChange={v => { setVue(v); setOffset(0) }} choix={[['DISPONIBLE', 'À servir'], ['EN_ATTENTE', 'En attente'], ['tout', 'Toutes']]} />
      <EtatListe requete={requete} vide={page?.items.length === 0 ? (vue === 'DISPONIBLE' ? 'Aucun livre mis de côté.' : 'Aucune réservation.') : undefined}>
        {page && (
          <>
            <div className={styles.cadre}>
              <table>
                <thead><tr><th>Livre</th><th>Lecteur</th><th>Demandé le</th><th>Situation</th><th aria-label="Actions" /></tr></thead>
                <tbody>
                  {page.items.map(r => (
                    <tr key={r.id}>
                      <td><Link className={styles.lien} to={`/bibliotheque/catalogue/${r.ouvrage_id}`}>{r.titre}</Link><small>{r.code_inventaire}{r.emplacement ? `, ${r.emplacement}` : ''}</small></td>
                      <td><LigneLecteur lecteur={r.lecteur} /></td>
                      <td data-titre="Demandé le" className={styles.code}>{jour(r.created_at)}</td>
                      <td><Pastille libelle={STATUTS_RESERVATION[r.statut][0]} ton={STATUTS_RESERVATION[r.statut][1]} /><small>{r.statut === 'DISPONIBLE' ? `jusqu'au ${jour(r.expire_le)}` : r.rang ? `rang ${r.rang}` : ''}</small></td>
                      <td>{(r.statut === 'DISPONIBLE' || r.statut === 'EN_ATTENTE') && <div className={styles.actions}><button type="button" className={styles.secondaire} onClick={() => void annuler(r)}>Annuler</button></div>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination total={page.total} offset={offset} onChange={setOffset} />
          </>
        )}
      </EtatListe>
    </>
  )
}

import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { UserPlus } from 'lucide-react'
import PageHeader from '../../components/PageHeader'
import { useDebouncedValue } from '../../hooks/useDebouncedValue'
import { usePermissions } from '../../hooks/usePermissions'
import type { Lecteur, Page } from '../../api/bibliotheque'
import { EtatListe, LigneLecteur, PAR_PAGE, Pagination, Pastille, Recherche } from './composants'
import FormulaireLecteur from './FormulaireLecteur'
import { PROFILS, jour, useBiblio } from './outils'
import styles from './Bibliotheque.module.css'
import circulation from './Circulation.module.css'

export default function Lecteurs() {
  const { hasPermission } = usePermissions()
  const naviguer = useNavigate()
  const [saisie, setSaisie] = useState('')
  const [profil, setProfil] = useState('')
  const [suspendus, setSuspendus] = useState(false)
  const [offset, setOffset] = useState(0)
  const [ajout, setAjout] = useState(false)
  const q = useDebouncedValue(saisie.trim())
  const requete = useBiblio<Page<Lecteur>>('/lecteurs', { q, profil, suspendus, limit: PAR_PAGE, offset })
  const page = requete.data

  return (
    <>
      <PageHeader
        title="Lecteurs" subtitle="Un membre de l'Ordre obtient sa fiche à son premier prêt. Seuls les impétrants s'enregistrent ici."
        actions={hasPermission('bibliotheque.lecteurs') && <button type="button" className={styles.principal} onClick={() => setAjout(true)}><UserPlus size={17} aria-hidden="true" /> Ajouter un lecteur</button>}
      />
      <div className={styles.outils}>
        <div className={circulation.rechercheBornee}><Recherche valeur={saisie} onChange={v => { setSaisie(v); setOffset(0) }} libelle="Nom, numéro d'ordre, e-mail ou téléphone" /></div>
        <select aria-label="Profil" value={profil} onChange={e => { setProfil(e.target.value); setOffset(0) }}>
          <option value="">Tous les profils</option>
          {Object.entries(PROFILS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <label className={`${styles.case} ${circulation.tactile}`}><input type="checkbox" checked={suspendus} onChange={e => { setSuspendus(e.target.checked); setOffset(0) }} /> Suspendus</label>
      </div>
      <EtatListe requete={requete} vide={page?.items.length === 0 ? (q || profil || suspendus ? 'Aucun lecteur ne correspond.' : 'Aucun lecteur pour le moment.') : undefined}>
        {page && (
          <>
            <div className={styles.cadre}>
              <table>
                <thead><tr><th>Lecteur</th><th>Contact</th><th className={styles.nombre}>Livres sortis</th><th>Situation</th></tr></thead>
                <tbody>
                  {page.items.map(l => (
                    <tr key={l.id}>
                      <td><Link to={`/bibliotheque/lecteurs/${l.id}`}><LigneLecteur lecteur={l} /></Link></td>
                      <td data-titre="Contact">{l.email}{l.telephone && <small>{l.telephone}</small>}</td>
                      <td data-titre="Livres sortis" className={styles.nombre}>{l.prets_ouverts}</td>
                      <td>
                        {l.suspendu ? <Pastille ton="danger" libelle={`Suspendu jusqu'au ${jour(l.suspendu_jusqu_au)}`} />
                          : l.retards > 0 ? <Pastille ton="alerte" libelle={`${l.retards} en retard`} /> : <Pastille ton="bon" libelle="En règle" />}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination total={page.total} offset={offset} onChange={setOffset} />
          </>
        )}
      </EtatListe>
      {ajout && <FormulaireLecteur onFermer={() => setAjout(false)} onFait={l => naviguer(`/bibliotheque/lecteurs/${l.id}`)} />}
    </>
  )
}

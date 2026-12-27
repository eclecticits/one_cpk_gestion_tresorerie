import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { BookPlus } from 'lucide-react'
import PageHeader from '../../components/PageHeader'
import { useDebouncedValue } from '../../hooks/useDebouncedValue'
import { usePermissions } from '../../hooks/usePermissions'
import type { Domaine, OuvrageResume, Page } from '../../api/bibliotheque'
import { Couverture, EtatListe, PAR_PAGE, Pagination, Pastille, Recherche } from './composants'
import FormulaireOuvrage from './FormulaireOuvrage'
import { DISPONIBILITES, TYPES, auteurs, useBiblio } from './outils'
import styles from './Bibliotheque.module.css'
import fonds from './Fonds.module.css'

export default function Catalogue() {
  const { hasPermission } = usePermissions()
  const naviguer = useNavigate()
  const [parametres] = useSearchParams()
  const [saisie, setSaisie] = useState('')
  const [domaine, setDomaine] = useState(parametres.get('domaine') ?? '')
  const [type, setType] = useState('')
  const [disponible, setDisponible] = useState(false)
  const [offset, setOffset] = useState(0)
  const [ajout, setAjout] = useState(false)
  const q = useDebouncedValue(saisie.trim())
  const domaines = useBiblio<Domaine[]>('/domaines')
  const requete = useBiblio<Page<OuvrageResume>>('/ouvrages', {
    q, domaine_id: domaine, type_ouvrage: type, disponible, limit: PAR_PAGE, offset,
  })
  const page = requete.data
  const filtre = Boolean(q || domaine || type || disponible)
  const peutCataloguer = hasPermission('bibliotheque.catalogue')

  return (
    <>
      <PageHeader
        title="Catalogue"
        actions={peutCataloguer && <button type="button" className={styles.principal} onClick={() => setAjout(true)}><BookPlus size={17} aria-hidden="true" /> Ajouter un livre</button>}
      />
      <div className={`${styles.outils} ${fonds.barre}`}>
        <Recherche valeur={saisie} onChange={v => { setSaisie(v); setOffset(0) }} libelle="Titre, auteur, éditeur, mot-clé, ISBN ou cote" />
        <select aria-label="Domaine" value={domaine} onChange={e => { setDomaine(e.target.value); setOffset(0) }}>
          <option value="">Tous les domaines</option>
          {domaines.data?.map(d => <option key={d.id} value={d.id}>{d.libelle}</option>)}
        </select>
        <select aria-label="Type" value={type} onChange={e => { setType(e.target.value); setOffset(0) }}>
          <option value="">Tous les types</option>
          {Object.entries(TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <label className={styles.case}><input type="checkbox" checked={disponible} onChange={e => { setDisponible(e.target.checked); setOffset(0) }} /> Disponibles</label>
      </div>
      <EtatListe
        requete={requete}
        vide={page?.items.length === 0 ? (filtre ? 'Aucun livre ne correspond à la recherche.' : 'Le catalogue est vide. Ajoutez un livre ou importez un fichier Excel.') : undefined}
      >
        {page && (
          <>
            <div className={`${styles.cadre} ${fonds.livres}`}>
              <table>
                <thead><tr><th>Livre</th><th>Domaine</th><th>Cote et emplacement</th><th className={styles.nombre}>Exemplaires</th><th>Situation</th></tr></thead>
                <tbody>
                  {page.items.map(o => (
                    <tr key={o.id}>
                      <td>
                        <div className={styles.avecImage}>
                          <Couverture chemin={o.couverture} titre={o.titre} />
                          <div>
                            <Link className={styles.lien} to={`/bibliotheque/catalogue/${o.id}`}>{o.titre}</Link>
                            <small>{[auteurs(o.auteurs), o.editeur, o.annee].filter(Boolean).join(', ')}</small>
                          </div>
                        </div>
                      </td>
                      <td>{o.domaine}</td>
                      <td>{o.cote}<small>{o.emplacement}</small></td>
                      <td data-titre="Disponibles" className={styles.nombre}>{o.format === 'ELECTRONIQUE' ? '' : `${o.nb_disponibles} / ${o.nb_exemplaires}`}</td>
                      <td>
                        {o.format === 'ELECTRONIQUE' ? <Pastille libelle="Livre électronique" ton="info" />
                          : <Pastille libelle={DISPONIBILITES[o.disponibilite]?.[0] ?? o.disponibilite} ton={DISPONIBILITES[o.disponibilite]?.[1]} />}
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
      {ajout && <FormulaireOuvrage onFermer={() => setAjout(false)} onFait={o => naviguer(`/bibliotheque/catalogue/${o.id}`)} />}
    </>
  )
}

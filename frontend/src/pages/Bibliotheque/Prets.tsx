import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import PageHeader from '../../components/PageHeader'
import { useDebouncedValue } from '../../hooks/useDebouncedValue'
import type { Page, Pret } from '../../api/bibliotheque'
import { EtatListe, Onglets, PAR_PAGE, Pagination, Recherche } from './composants'
import TablePrets from './TablePrets'
import { useBiblio } from './outils'
import styles from './Bibliotheque.module.css'
import circulation from './Circulation.module.css'

type Filtre = 'ouverts' | 'retard' | 'litiges' | 'perdus' | 'tous'
const FILTRES: Record<Filtre, Record<string, unknown>> = {
  ouverts: { ouverts: true }, retard: { en_retard: true }, litiges: { statut: 'LITIGE' }, perdus: { statut: 'PERDU' }, tous: {},
}

export default function Prets() {
  const [parametres, setParametres] = useSearchParams()
  const demande = parametres.get('filtre') as Filtre
  const filtre: Filtre = demande in FILTRES ? demande : 'ouverts'
  const [saisie, setSaisie] = useState('')
  const [du, setDu] = useState('')
  const [au, setAu] = useState('')
  const [offset, setOffset] = useState(0)
  const q = useDebouncedValue(saisie.trim())
  const requete = useBiblio<Page<Pret>>('/prets', { ...FILTRES[filtre], q, du, au, limit: PAR_PAGE, offset })
  const page = requete.data
  const auDebut = <T,>(poser: (v: T) => void) => (v: T) => { poser(v); setOffset(0) }

  return (
    <>
      <PageHeader title="Registre des prêts" />
      <Onglets
        libelle="Situation" valeur={filtre} onChange={auDebut(f => setParametres({ filtre: f }, { replace: true }))}
        choix={[['ouverts', 'En cours'], ['retard', 'En retard'], ['litiges', 'Litiges'], ['perdus', 'Perdus'], ['tous', 'Tous']]}
      />
      <div className={styles.outils}>
        <div className={circulation.rechercheBornee}><Recherche valeur={saisie} onChange={auDebut(setSaisie)} libelle="Titre, lecteur, code ou numéro de bon" /></div>
        <div className={circulation.periode}>
          <span aria-hidden="true">Du</span>
          <input type="date" aria-label="Sorti à partir du" title="Sorti à partir du" value={du} max={au || undefined} onChange={e => auDebut(setDu)(e.target.value)} />
          <span aria-hidden="true">au</span>
          <input type="date" aria-label="Sorti jusqu'au" title="Sorti jusqu'au" value={au} min={du || undefined} onChange={e => auDebut(setAu)(e.target.value)} />
        </div>
      </div>
      <EtatListe requete={requete} vide={page?.items.length === 0 ? (q || du || au ? 'Aucun prêt ne correspond à la recherche.' : 'Aucun prêt ici.') : undefined}>
        {page && <><TablePrets prets={page.items} /><Pagination total={page.total} offset={offset} onChange={setOffset} /></>}
      </EtatListe>
    </>
  )
}

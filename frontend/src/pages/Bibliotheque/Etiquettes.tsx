import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Printer } from 'lucide-react'
import PageHeader from '../../components/PageHeader'
import { useDebouncedValue } from '../../hooks/useDebouncedValue'
import { obtenirFichier, type ExemplaireEtiquette, type Page, type Reglages } from '../../api/bibliotheque'
import { Champ, EtatListe, Message, Pagination, Recherche, useOccupe } from './composants'
import { jour, pluriel, useAction, useBiblio } from './outils'
import styles from './Bibliotheque.module.css'
import fonds from './Fonds.module.css'

const PAR_PAGE = 100
const PLANCHE = { colonnes: '3', lignes: '8', marge_haut: '10', marge_gauche: '8', ecart_horizontal: '2', ecart_vertical: '0', premiere_case: '1' }
const CHAMPS: [keyof typeof PLANCHE, string, number, number][] = [
  ['colonnes', 'Colonnes', 1, 6], ['lignes', 'Lignes', 1, 20], ['marge_haut', 'Marge haute (mm)', 0, 50],
  ['marge_gauche', 'Marge gauche (mm)', 0, 50], ['ecart_horizontal', 'Écart horizontal (mm)', 0, 20], ['ecart_vertical', 'Écart vertical (mm)', 0, 20], ['premiere_case', 'Première case libre', 1, 120],
]
const CLE = 'onec_biblio_planche'

function plancheMemorisee(): typeof PLANCHE {
  try { return { ...PLANCHE, ...JSON.parse(localStorage.getItem(CLE) ?? '{}'), premiere_case: '1' } } catch { return PLANCHE }
}

export default function Etiquettes() {
  const [parametres] = useSearchParams()
  const [saisie, setSaisie] = useState('')
  const [offset, setOffset] = useState(0)
  const [choisis, setChoisis] = useState<Map<number, string>>(new Map())
  const [planche, setPlanche] = useState(plancheMemorisee)
  const q = useDebouncedValue(saisie.trim())
  const reglages = useBiblio<Reglages>('/reglages')
  const requete = useBiblio<Page<ExemplaireEtiquette>>('/exemplaires', {
    q, import_id: parametres.get('import'), ouvrage_id: parametres.get('ouvrage'), limit: PAR_PAGE, offset,
  })
  const page = requete.data
  const action = useAction()
  const { occupe, lancer } = useOccupe()

  const cocher = (lignes: ExemplaireEtiquette[], oui: boolean) => setChoisis(avant => {
    const apres = new Map(avant)
    lignes.forEach(e => (oui ? apres.set(e.id, e.code_inventaire) : apres.delete(e.id)))
    return apres
  })

  const imprimer = () => lancer(async () => {
    // La planche dépend des étiquettes achetées : on la garde sur ce poste.
    localStorage.setItem(CLE, JSON.stringify(planche))
    const nombres = Object.fromEntries(Object.entries(planche).map(([k, v]) => [k, Number(v)]))
    await action(() => obtenirFichier('/etiquettes', { corps: { exemplaire_ids: [...choisis.keys()].sort((a, b) => a - b), ...nombres } }))
  })

  return (
    <>
      <PageHeader title="Étiquettes" subtitle="Imprimez à 100 %, sans « ajuster à la page » : le QR code doit garder ses 2 cm." />
      {reglages.data && !reglages.data.url_publique && <Message ton="alerte">L'adresse publique n'est pas réglée. Un responsable doit la saisir dans les réglages avant toute impression : elle est inscrite dans chaque QR code.</Message>}
      <div className={fonds.planche}>
        <div className={styles.pile}>
          <div className={`${styles.outils} ${fonds.barre}`}><Recherche valeur={saisie} onChange={v => { setSaisie(v); setOffset(0) }} libelle="Titre, auteur ou code d'inventaire" /></div>
          <EtatListe requete={requete} vide={page?.items.length === 0 ? 'Aucun exemplaire à étiqueter.' : undefined}>
            {page && (
              <>
                <label className={styles.case}>
                  <input type="checkbox" checked={page.items.every(e => choisis.has(e.id))} onChange={e => cocher(page.items, e.target.checked)} /> Cocher les {page.items.length} de la page
                </label>
                <div className={`${styles.cadre} ${fonds.aCocher}`}>
                  <table>
                    <thead><tr><th aria-label="Choix" /><th>Exemplaire</th><th>Cote</th><th>Enregistré le</th></tr></thead>
                    <tbody>
                      {page.items.map(e => (
                        <tr key={e.id}>
                          <td><input type="checkbox" aria-label={`Cocher ${e.code_inventaire}`} checked={choisis.has(e.id)} onChange={x => cocher([e], x.target.checked)} /></td>
                          <td>{e.titre}<small>{e.code_inventaire}{e.emplacement ? `, ${e.emplacement}` : ''}</small></td>
                          <td data-titre="Cote">{e.cote}</td>
                          <td data-titre="Enregistré le" className={styles.code}>{jour(e.created_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <Pagination total={page.total} offset={offset} parPage={PAR_PAGE} onChange={setOffset} />
              </>
            )}
          </EtatListe>
        </div>
        <form className={`${styles.bloc} ${styles.formulaire}`} onSubmit={e => { e.preventDefault(); void imprimer() }}>
          <h2 className={`${styles.titreBloc} ${fonds.titre}`}>Planche A4</h2>
          <div className={fonds.deux}>
            {CHAMPS.map(([cle, libelle, min, max]) => (
              <Champ key={cle} libelle={libelle}>{id => <input id={id} type="number" required min={min} max={max} step={max > 20 && cle !== 'premiere_case' ? 0.5 : 1} value={planche[cle]} onChange={e => setPlanche(p => ({ ...p, [cle]: e.target.value }))} />}</Champ>
            ))}
          </div>
          <p className={styles.aide}>« Première case libre » permet de finir une planche entamée.</p>
          <div className={styles.boutons}>
            <button type="submit" className={styles.principal} disabled={occupe || choisis.size === 0 || choisis.size > 1000}><Printer size={17} aria-hidden="true" /> {choisis.size ? `Préparer ${pluriel(choisis.size, 'étiquette')}` : 'Cochez des exemplaires'}</button>
            {choisis.size > 0 && <button type="button" className={styles.discret} onClick={() => setChoisis(new Map())}>Tout décocher</button>}
          </div>
          {choisis.size > 1000 && <p className={styles.refus}>1 000 étiquettes au plus à la fois.</p>}
        </form>
      </div>
    </>
  )
}

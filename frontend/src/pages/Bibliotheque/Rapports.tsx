import { useState } from 'react'
import { Link } from 'react-router-dom'
import PageHeader from '../../components/PageHeader'
import { usePermissions } from '../../hooks/usePermissions'
import { obtenirFichier, type ARetirer, type Indicateurs } from '../../api/bibliotheque'
import BarresMois from './BarresMois'
import { EtatListe, Onglets, Pastille } from './composants'
import { jour, useAction, useBiblio } from './outils'
import styles from './Bibliotheque.module.css'
import suivi from './Suivi.module.css'

const RAPPORTS: [string, string, boolean][] = [
  ['activite', "Rapport d'activité", true], ['prets', 'Registre des prêts', true], ['visites', 'Registre des visites', true],
  ['retards', 'Livres en retard, à ce jour', false], ['inventaire', 'Inventaire du fonds, à ce jour', false],
]
const MOTIFS: Record<string, string> = { SANS_PRET: 'Plus utilisé', ABIME: 'Abîmé', EDITION_DEPASSEE: 'Édition plus récente au catalogue' }
const nombre = (v: number | null, suffixe = '') => (v === null ? 'Sans objet' : `${v.toLocaleString('fr-FR')}${suffixe}`)

export default function Rapports() {
  const { hasPermission } = usePermissions()
  const peutRetirer = hasPermission('bibliotheque.retirer')
  const [vue, setVue] = useState<'activite' | 'retrait'>('activite')
  return (
    <>
      <PageHeader title="Rapports" actions={peutRetirer && <Onglets libelle="Rapport" valeur={vue} onChange={setVue} choix={[['activite', 'Activité'], ['retrait', 'Livres à retirer']]} />} />
      {vue === 'activite' ? <Activite peutExporter={hasPermission('bibliotheque.export')} /> : <Retraits />}
    </>
  )
}

function Activite({ peutExporter }: { peutExporter: boolean }) {
  const [du, setDu] = useState('')
  const [au, setAu] = useState('')
  const requete = useBiblio<Indicateurs>('/indicateurs', { du, au })
  const i = requete.data
  const action = useAction()
  const exporter = (type: string, format: 'pdf' | 'xlsx', periode: boolean) =>
    action(() => obtenirFichier(`/rapports/${type}`, { nom: `bibliotheque_${type}.${format}`, params: { format, ...(periode ? { du: i?.du, au: i?.au } : {}) } }))
  return (
    <>
      <div className={suivi.periode}>
        <label>Du <input type="date" value={du || i?.du || ''} max={au || i?.au} onChange={e => setDu(e.target.value)} /></label>
        <label>Au <input type="date" value={au || i?.au || ''} min={du || i?.du} onChange={e => setAu(e.target.value)} /></label>
        {(du || au) && <button type="button" className={styles.discret} onClick={() => { setDu(''); setAu('') }}>Douze derniers mois</button>}
      </div>
      <EtatListe requete={requete}>
        {i && (
          <>
            <section className={styles.bloc}>
              <div className={suivi.moities}>
                <BarresMois titre="Prêts par mois" valeurs={i.par_mois.map(m => ({ mois: m.mois, nombre: m.prets }))} />
                <BarresMois titre="Visites par mois" valeurs={i.par_mois.map(m => ({ mois: m.mois, nombre: m.visites }))} />
              </div>
              <details className={`${styles.repli} ${suivi.chiffresMois}`}>
                <summary>Voir les chiffres</summary>
                <table><thead><tr><th>Mois</th><th className={styles.nombre}>Prêts</th><th className={styles.nombre}>Visites</th></tr></thead>
                  <tbody>{i.par_mois.map(m => <tr key={m.mois}><td>{m.mois.split('-').reverse().join('/')}</td><td className={styles.nombre}>{m.prets}</td><td className={styles.nombre}>{m.visites}</td></tr>)}</tbody>
                </table>
              </details>
            </section>
            <div className={suivi.moities}>
              <section className={styles.bloc}>
                <h2>Du {jour(i.du)} au {jour(i.au)}</h2>
                <dl className={suivi.faits}>
                  <div><dt>Prêts</dt><dd>{nombre(i.prets)}</dd></div>
                  <div><dt>Visites</dt><dd>{nombre(i.visites)}</dd></div>
                  <div><dt>Consultations sur place</dt><dd>{nombre(i.consultations)}</dd></div>
                  <div><dt>Lecteurs actifs</dt><dd>{i.lecteurs_actifs_partiel ? 'au moins ' : ''}{nombre(i.lecteurs_actifs)}</dd></div>
                  <div><dt>Prêts par exemplaire</dt><dd>{nombre(i.rotation)}</dd></div>
                  <div><dt>Part du fonds sortie</dt><dd>{nombre(i.part_fonds_sorti, ' %')}</dd></div>
                  <div><dt>Retours en retard</dt><dd>{nombre(i.part_retours_en_retard, ' %')}</dd></div>
                </dl>
                {i.lecteurs_actifs_partiel && <p className={styles.aide}>Une partie des prêts de cette période est anonyme : leurs lecteurs ne se comptent plus un par un.</p>}
              </section>
              {peutExporter && (
                <section className={styles.bloc}>
                  <h2>Documents</h2>
                  <ul className={`${styles.livres} ${suivi.lignes} ${suivi.documents}`}>
                    {RAPPORTS.map(([type, libelle, periode]) => (
                      <li key={type}><span>{libelle}</span><span className={styles.boutons}><button type="button" className={styles.secondaire} onClick={() => void exporter(type, 'pdf', periode)}>PDF</button><button type="button" className={styles.secondaire} onClick={() => void exporter(type, 'xlsx', periode)}>Excel</button></span></li>
                    ))}
                  </ul>
                </section>
              )}
            </div>
            <div className={suivi.moities}>
              <section className={styles.bloc}>
                <h2>Ouvrages les plus demandés</h2>
                {i.plus_demandes.length === 0 ? <p className={styles.aide}>Aucun prêt sur la période.</p> : (
                  <ol className={`${styles.livres} ${suivi.lignes}`}>{i.plus_demandes.map(o => <li key={o.id}><Link className={styles.lien} to={`/bibliotheque/catalogue/${o.id}`}>{o.titre}</Link><span className={styles.code}>{o.demandes}</span></li>)}</ol>
                )}
              </section>
              <section className={styles.bloc}>
                <h2>Ouvrages jamais utilisés ({i.nb_jamais_utilises})</h2>
                {i.jamais_utilises.length === 0 ? <p className={styles.aide}>Tous les ouvrages ont servi au moins une fois.</p> : (
                  <ul className={`${styles.livres} ${suivi.lignes}`}>{i.jamais_utilises.map(o => <li key={o.id}><Link className={styles.lien} to={`/bibliotheque/catalogue/${o.id}`}>{o.titre}</Link><span className={styles.code}>{o.annee}</span></li>)}</ul>
                )}
              </section>
            </div>
          </>
        )}
      </EtatListe>
    </>
  )
}

function Retraits() {
  const requete = useBiblio<ARetirer[]>('/retraits/propositions')
  return (
    <>
      <p className={styles.aide}>Ces livres sont proposés à l'examen. Rien n'est retiré sans décision : ouvrez la fiche pour le faire.</p>
      <EtatListe requete={requete} vide={requete.data?.length === 0 ? 'Aucun livre à examiner.' : undefined}>
        <div className={styles.cadre}>
          <table>
            <thead><tr><th>Livre</th><th>Emplacement</th><th>Dernière utilisation</th><th>Raisons</th></tr></thead>
            <tbody>
              {requete.data?.map(p => (
                <tr key={p.exemplaire.id}>
                  <td><Link className={styles.lien} to={`/bibliotheque/catalogue/${p.exemplaire.ouvrage_id}`}>{p.titre}{p.annee ? ` (${p.annee})` : ''}</Link><small>{p.exemplaire.code_inventaire}, {p.exemplaire.cote}</small></td>
                  <td>{p.exemplaire.emplacement ?? 'Non défini'}</td>
                  <td data-titre="Dernière utilisation" className={styles.code}>{p.dernier_usage ? jour(p.dernier_usage) : 'Aucune connue'}</td>
                  <td><span className={styles.boutons}>{p.motifs.map(m => <Pastille key={m} libelle={MOTIFS[m] ?? m} ton="alerte" />)}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </EtatListe>
    </>
  )
}

import { Link } from 'react-router-dom'
import { ArrowLeftRight } from 'lucide-react'
import PageHeader from '../../components/PageHeader'
import { usePermissions } from '../../hooks/usePermissions'
import type { Page, Pret, Reservation, Stats } from '../../api/bibliotheque'
import { EtatListe, LigneLecteur } from './composants'
import { jour, pluriel, useBiblio } from './outils'
import styles from './Bibliotheque.module.css'
import suivi from './Suivi.module.css'

export default function Accueil() {
  const { hasPermission } = usePermissions()
  const peutPreter = hasPermission('bibliotheque.prets')
  const peutVisites = hasPermission('bibliotheque.lecteurs')
  const stats = useBiblio<Stats>('/stats')
  const retards = useBiblio<Page<Pret>>('/prets', { en_retard: true, limit: 8 })
  const aServir = useBiblio<Page<Reservation>>('/reservations', { statut: 'DISPONIBLE', limit: 8 }, { actif: peutPreter })
  const s = stats.data
  // Ce que la bibliothèque possède : prêtés et en réparation compris, perdus et retirés exclus.
  const livres = s ? s.en_service + s.en_reparation : 0

  return (
    <>
      <PageHeader
        title="Bibliothèque"
        actions={peutPreter && (
          <Link to="/bibliotheque/comptoir" className={styles.lienBouton}><ArrowLeftRight size={18} aria-hidden="true" /> Prêter / Rendre</Link>
        )}
      />
      <EtatListe requete={stats}>
        {s && (
          <>
            <div className={`${styles.chiffres} ${suivi.bande}`}>
              <Link to="/bibliotheque/catalogue"><strong>{livres.toLocaleString('fr-FR')}</strong><span>{livres > 1 ? 'livres' : 'livre'}, {pluriel(s.ouvrages, 'titre')}</span></Link>
              <Link to="/bibliotheque/prets?filtre=ouverts"><strong>{s.livres_sortis}</strong><span>{s.livres_sortis > 1 ? 'livres sortis' : 'livre sorti'}</span></Link>
              <Link to="/bibliotheque/prets?filtre=retard" className={s.en_retard ? styles.enAlerte : undefined}><strong>{s.en_retard}</strong><span>en retard</span></Link>
              {peutPreter
                ? <Link to="/bibliotheque/reservations"><strong>{s.reservations_a_servir}</strong><span>{s.reservations_a_servir > 1 ? 'réservations' : 'réservation'} à servir</span></Link>
                : <div><strong>{s.reservations_a_servir}</strong><span>{s.reservations_a_servir > 1 ? 'réservations' : 'réservation'} à servir</span></div>}
              {peutVisites
                ? <Link to="/bibliotheque/visites"><strong>{s.visites_du_jour}</strong><span>{s.visites_du_jour > 1 ? 'visites' : 'visite'} aujourd'hui{s.visites_a_verifier ? `, dont ${s.visites_a_verifier} à vérifier` : ''}</span></Link>
                : <div><strong>{s.visites_du_jour}</strong><span>{s.visites_du_jour > 1 ? 'visites' : 'visite'} aujourd'hui</span></div>}
            </div>

            <div className={styles.colonnes}>
              <div className={styles.pile}>
                <section className={styles.bloc}>
                  <div className={styles.blocTete}>
                    <h2>Livres en retard</h2>
                    {s.en_retard > 8 && <Link className={styles.lien} to="/bibliotheque/prets?filtre=retard">Tout voir</Link>}
                  </div>
                  <EtatListe requete={retards} vide={retards.data?.items.length === 0 ? 'Aucun livre en retard.' : undefined}>
                    <ul className={`${styles.livres} ${suivi.lignes}`}>
                      {retards.data?.items.map(p => (
                        <li key={p.id}>
                          <div><Link className={styles.lien} to={`/bibliotheque/catalogue/${p.ouvrage_id}`}>{p.titre}</Link><LigneLecteur lecteur={p.lecteur} /></div>
                          <span className={styles.refus}>{pluriel(p.jours_de_retard, 'jour')}</span>
                        </li>
                      ))}
                    </ul>
                  </EtatListe>
                </section>
                {peutPreter && (
                  <section className={styles.bloc}>
                    <h2>Livres mis de côté</h2>
                    <EtatListe requete={aServir} vide={aServir.data?.items.length === 0 ? 'Aucun livre à remettre à un lecteur.' : undefined}>
                      <ul className={`${styles.livres} ${suivi.lignes}`}>
                        {aServir.data?.items.map(r => (
                          <li key={r.id}>
                            <div><strong>{r.titre}</strong><small>{r.code_inventaire}, pour {r.lecteur.nom}</small></div>
                            <span>jusqu'au {jour(r.expire_le)}</span>
                          </li>
                        ))}
                      </ul>
                    </EtatListe>
                  </section>
                )}
              </div>
              <section className={styles.bloc}>
                <h2>Le fonds</h2>
                {s.ouvrages === 0 ? (
                  <p className={styles.aide}>
                    Le catalogue est vide. Commencez par un <Link className={styles.lien} to="/bibliotheque/imports">import Excel</Link>,
                    ou enregistrez un livre depuis le <Link className={styles.lien} to="/bibliotheque/catalogue">catalogue</Link>.
                  </p>
                ) : (
                  <>
                    <dl className={suivi.faits}>
                      <div><dt>Ouvrages</dt><dd>{s.ouvrages.toLocaleString('fr-FR')}</dd></div>
                      <div><dt>Exemplaires en service</dt><dd>{s.en_service.toLocaleString('fr-FR')}</dd></div>
                      <div><dt>En réparation</dt><dd>{s.en_reparation}</dd></div>
                      <div><dt>Perdus</dt><dd>{s.perdus}</dd></div>
                      <div><dt>Sans emplacement</dt><dd>{s.sans_emplacement}</dd></div>
                    </dl>
                    <h3 className={suivi.sousTitre}>Par domaine</h3>
                    <ul className={`${styles.livres} ${suivi.lignes}`}>
                      {s.domaines.filter(d => d.ouvrages > 0).map(d => (
                        <li key={d.id}><Link className={styles.lien} to={`/bibliotheque/catalogue?domaine=${d.id}`}>{d.libelle}</Link><span>{d.ouvrages}</span></li>
                      ))}
                    </ul>
                  </>
                )}
              </section>
            </div>
          </>
        )}
      </EtatListe>
    </>
  )
}

import { useRef, useState, type ChangeEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import { Archive, Pencil, Printer } from 'lucide-react'
import PageHeader from '../../components/PageHeader'
import RowActionsMenu, { type ActionLigne } from '../../components/RowActionsMenu'
import { ResponsiveModal } from '../../components/ResponsiveModal'
import { usePermissions } from '../../hooks/usePermissions'
import {
  creer, envoyerFichier, modifier, type Emplacement, type Exemplaire, type Lecteur, type Ouvrage, type Page, type Pret, type Reservation,
} from '../../api/bibliotheque'
import { ChampsExemplaire, EXEMPLAIRE_NEUF, corpsExemplaire, valeursDe } from './ChampsExemplaire'
import { Champ, ChoixLecteur, Couverture, EtatListe, PAR_PAGE, Pagination, Pastille, cleLecteur, useOccupe } from './composants'
import FormulaireOuvrage from './FormulaireOuvrage'
import TablePrets from './TablePrets'
import { DISPONIBILITES, ETATS, MOTIFS_RETRAIT, TYPES, auteurs, jour, useAction, useBiblio } from './outils'
import styles from './Bibliotheque.module.css'
import fonds from './Fonds.module.css'

type Fenetre = { genre: 'modifier' | 'ajouter' | 'reserver' } | { genre: 'exemplaire' | 'retirer'; exemplaire: Exemplaire } | null

export default function FicheOuvrage() {
  const { id } = useParams()
  const { hasPermission } = usePermissions()
  const catalogue = hasPermission('bibliotheque.catalogue')
  const retire = hasPermission('bibliotheque.retirer')
  const prete = hasPermission('bibliotheque.prets')
  const [offset, setOffset] = useState(0)
  const [fenetre, setFenetre] = useState<Fenetre>(null)
  const requete = useBiblio<Ouvrage>(`/ouvrages/${id}`)
  const prets = useBiblio<Page<Pret>>('/prets', { ouvrage_id: id, limit: PAR_PAGE, offset })
  const file = useBiblio<Page<Reservation>>('/reservations', { ouvrage_id: id, actives: true }, { actif: prete })
  const o = requete.data
  const fermer = () => setFenetre(null)

  const actions = (e: Exemplaire): ActionLigne[] => [
    ...(catalogue && e.statut !== 'RETIRE' ? [{ cle: 'modifier', libelle: 'Modifier', icone: <Pencil size={16} />, onSelect: () => setFenetre({ genre: 'exemplaire', exemplaire: e }) }] : []),
    ...(retire && e.statut !== 'RETIRE' ? [{ cle: 'retirer', libelle: 'Retirer du fonds', icone: <Archive size={16} />, destructive: true, onSelect: () => setFenetre({ genre: 'retirer', exemplaire: e }) }] : []),
  ]

  return (
    <EtatListe requete={requete}>
      {o && (
        <>
          <PageHeader
            title={o.titre} subtitle={[o.sous_titre, auteurs(o.auteurs)].filter(Boolean).join('. ') || undefined}
            actions={(
              <>
                {prete && o.format === 'PAPIER' && o.nb_exemplaires > 0 && <button type="button" className={styles.secondaire} onClick={() => setFenetre({ genre: 'reserver' })}>Réserver</button>}
                {catalogue && <button type="button" className={styles.secondaire} onClick={() => setFenetre({ genre: 'modifier' })}>Modifier la fiche</button>}
              </>
            )}
          />
          <p><Link className={styles.lien} to="/bibliotheque/catalogue">Tout le catalogue</Link></p>
          <section className={`${styles.bloc} ${fonds.notice}`}>
            <Couverture grande chemin={o.couverture} titre={o.titre} />
            <div className={fonds.corps}>
              <dl>
                <div><dt>Situation</dt><dd><Pastille libelle={DISPONIBILITES[o.disponibilite]?.[0] ?? o.disponibilite} ton={DISPONIBILITES[o.disponibilite]?.[1]} /></dd></div>
                <div><dt>Domaine</dt><dd>{o.domaine}</dd></div>
                <div><dt>Type</dt><dd>{TYPES[o.type_ouvrage]}{o.format === 'ELECTRONIQUE' ? ', électronique' : ''}</dd></div>
                {o.editeur && <div><dt>Éditeur</dt><dd>{o.editeur}</dd></div>}
                {o.annee && <div><dt>Année</dt><dd>{o.annee}</dd></div>}
                {o.edition && <div><dt>Édition</dt><dd>{o.edition}</dd></div>}
                {o.isbn13 && <div><dt>ISBN</dt><dd className={styles.code}>{o.isbn13}</dd></div>}
                <div><dt>Langue</dt><dd>{o.langue}</dd></div>
                {o.poste_lecture && <div><dt>Poste de lecture</dt><dd>{o.poste_lecture}</dd></div>}
                {o.logiciel && <div><dt>Logiciel</dt><dd>{o.logiciel}</dd></div>}
                {o.nb_licences !== null && <div><dt>Licences</dt><dd>{o.nb_licences}</dd></div>}
                {o.lien && <div><dt>Lien</dt><dd><a className={styles.lien} href={o.lien} target="_blank" rel="noopener noreferrer">Ouvrir</a></dd></div>}
                {o.mots_cles.length > 0 && <div><dt>Mots-clés</dt><dd>{o.mots_cles.join(', ')}</dd></div>}
              </dl>
              {o.resume && <p className={styles.resume}>{o.resume}</p>}
              {catalogue && <ChangerCouverture ouvrage={o} />}
            </div>
          </section>

          {o.format === 'PAPIER' && (
            <section>
              <div className={styles.blocTete}>
                <h2>Exemplaires</h2>
                {catalogue && (
                  <div className={styles.boutons}>
                    {o.nb_exemplaires > 0 && <Link className={`${styles.lien} ${fonds.avecIcone}`} to={`/bibliotheque/etiquettes?ouvrage=${o.id}`}><Printer size={15} aria-hidden="true" /> Étiquettes</Link>}
                    <button type="button" className={styles.secondaire} onClick={() => setFenetre({ genre: 'ajouter' })}>Ajouter des exemplaires</button>
                  </div>
                )}
              </div>
              {o.exemplaires.length === 0 ? <div className={styles.etat}>Aucun exemplaire enregistré.</div> : (
                <div className={styles.cadre}>
                  <table>
                    <thead><tr><th>Code</th><th>Cote</th><th>Emplacement</th><th>État</th><th>Situation</th>{(catalogue || retire) && <th aria-label="Actions" />}</tr></thead>
                    <tbody>
                      {o.exemplaires.map(e => (
                        <tr key={e.id}>
                          <td className={styles.code}>{e.code_inventaire}</td>
                          <td data-titre="Cote">{e.cote}</td>
                          <td data-titre="Emplacement">{e.emplacement ?? 'Non défini'}</td>
                          <td data-titre="État">{ETATS[e.etat]}</td>
                          <td>
                            <Pastille libelle={DISPONIBILITES[e.disponibilite]?.[0] ?? e.disponibilite} ton={DISPONIBILITES[e.disponibilite]?.[1]} />
                            {e.motif_retrait && <small>{MOTIFS_RETRAIT[e.motif_retrait]}, le {jour(e.retire_le)}</small>}
                          </td>
                          {(catalogue || retire) && <td>{e.statut !== 'RETIRE' && <div className={styles.actions}><RowActionsMenu items={actions(e)} libelle={`Actions pour ${e.code_inventaire}`} /></div>}</td>}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}

          {Boolean(file.data?.items.length) && (
            <section className={`${styles.bloc} ${fonds.attente}`}>
              <h2>File d'attente</h2>
              <ol className={styles.livres}>
                {file.data?.items.map(r => (
                  <li key={r.id}><div><strong>{r.lecteur.nom}</strong><small>demandé le {jour(r.created_at)}</small></div><span>{r.rang ? `Rang ${r.rang}` : `${r.code_inventaire} mis de côté jusqu'au ${jour(r.expire_le)}`}</span></li>
                ))}
              </ol>
            </section>
          )}

          <section>
            <h2 className={styles.titreBloc}>Historique des prêts</h2>
            <EtatListe requete={prets} vide={prets.data?.items.length === 0 ? "Ce livre n'a jamais été prêté." : undefined}>
              {prets.data && <><TablePrets prets={prets.data.items} sans="livre" /><Pagination total={prets.data.total} offset={offset} onChange={setOffset} /></>}
            </EtatListe>
          </section>

          {fenetre?.genre === 'modifier' && <FormulaireOuvrage ouvrage={o} onFermer={fermer} />}
          {fenetre?.genre === 'ajouter' && <Exemplaires ouvrage={o} onFermer={fermer} />}
          {fenetre?.genre === 'exemplaire' && <Exemplaires ouvrage={o} exemplaire={fenetre.exemplaire} onFermer={fermer} />}
          {fenetre?.genre === 'retirer' && <Retrait exemplaire={fenetre.exemplaire} onFermer={fermer} />}
          {fenetre?.genre === 'reserver' && <Reserver ouvrage={o} onFermer={fermer} />}
        </>
      )}
    </EtatListe>
  )
}

function ChangerCouverture({ ouvrage }: { ouvrage: Ouvrage }) {
  const champ = useRef<HTMLInputElement>(null)
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  const choisir = (e: ChangeEvent<HTMLInputElement>) => {
    const fichier = e.target.files?.[0]
    e.target.value = ''
    if (fichier) void lancer(() => action(() => envoyerFichier(`/ouvrages/${ouvrage.id}/couverture`, fichier), 'Couverture enregistrée.'))
  }
  return (
    <div className={fonds.image}>
      <input ref={champ} type="file" accept="image/jpeg,image/png,image/webp" hidden onChange={choisir} />
      <button type="button" className={styles.discret} disabled={occupe} onClick={() => champ.current?.click()}>{ouvrage.couverture ? "Changer l'image" : 'Ajouter une image'}</button>
      {ouvrage.isbn13 && !ouvrage.couverture && (
        <button type="button" className={styles.discret} disabled={occupe} onClick={() => void lancer(() => action(() => creer(`/ouvrages/${ouvrage.id}/couverture-en-ligne`), 'Couverture enregistrée.'))}>Chercher en ligne</button>
      )}
    </div>
  )
}

function Exemplaires({ ouvrage, exemplaire, onFermer }: { ouvrage: Ouvrage; exemplaire?: Exemplaire; onFermer: () => void }) {
  const [valeurs, setValeurs] = useState(exemplaire ? valeursDe(exemplaire) : EXEMPLAIRE_NEUF)
  const [nombre, setNombre] = useState('1')
  const [statut, setStatut] = useState(exemplaire?.statut ?? 'EN_SERVICE')
  const emplacements = useBiblio<Emplacement[]>('/emplacements')
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  return (
    <ResponsiveModal isOpen onClose={onFermer} title={exemplaire ? `Modifier ${exemplaire.code_inventaire}` : 'Ajouter des exemplaires'} size="lg" className={fonds.fenetre}>
      <form
        className={styles.formulaire}
        onSubmit={e => {
          e.preventDefault()
          void lancer(async () => {
            const fait = await action(
              () => exemplaire
                ? modifier(`/exemplaires/${exemplaire.id}`, { ...corpsExemplaire(valeurs), ...(statut !== exemplaire.statut ? { statut } : {}) })
                : creer(`/ouvrages/${ouvrage.id}/exemplaires`, { ...corpsExemplaire(valeurs), nombre: Number(nombre) }),
              exemplaire ? 'Exemplaire modifié.' : 'Exemplaires ajoutés.',
            )
            if (fait) onFermer()
          })
        }}
      >
        <div className={`${styles.grille} ${fonds.exemplaire}`}>
          {!exemplaire && <Champ libelle="Nombre" taille="court">{id => <input id={id} type="number" required min={1} max={100} value={nombre} onChange={e => setNombre(e.target.value)} />}</Champ>}
          {exemplaire && (
            <Champ libelle="Situation" taille="moyen" aide={exemplaire.statut === 'PERDU' ? 'Un livre perdu puis retrouvé se rend au comptoir.' : undefined}>
              {id => (
                <select id={id} value={statut} disabled={exemplaire.statut === 'PERDU'} onChange={e => setStatut(e.target.value)}>
                  <option value="EN_SERVICE">En service</option><option value="EN_REPARATION">En réparation</option><option value="PERDU">Perdu</option>
                </select>
              )}
            </Champ>
          )}
          <ChampsExemplaire valeurs={valeurs} onChange={setValeurs} emplacements={emplacements.data ?? []} coteAide={exemplaire ? undefined : `Vide : ${ouvrage.cote_proposee}`} />
        </div>
        <div className={styles.boutons}>
          <button type="submit" className={styles.principal} disabled={occupe}>Enregistrer</button>
          <button type="button" className={styles.secondaire} onClick={onFermer}>Annuler</button>
        </div>
      </form>
    </ResponsiveModal>
  )
}

function Retrait({ exemplaire, onFermer }: { exemplaire: Exemplaire; onFermer: () => void }) {
  const [motif, setMotif] = useState('')
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  return (
    <ResponsiveModal isOpen onClose={onFermer} title={`Retirer ${exemplaire.code_inventaire} du fonds`} size="sm">
      <form className={styles.formulaire} onSubmit={e => { e.preventDefault(); void lancer(async () => { if (await action(() => creer(`/exemplaires/${exemplaire.id}/retrait`, { motif }), 'Exemplaire retiré du fonds.')) onFermer() }) }}>
        <p>Le retrait est définitif. L'historique de l'exemplaire reste consultable.</p>
        <Champ libelle="Motif" taille="moyen">
          {id => <select id={id} required value={motif} onChange={e => setMotif(e.target.value)}><option value="">Choisir</option>{Object.entries(MOTIFS_RETRAIT).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>}
        </Champ>
        <div className={styles.boutons}>
          <button type="submit" className={styles.risque} disabled={occupe}>Retirer du fonds</button>
          <button type="button" className={styles.secondaire} onClick={onFermer}>Annuler</button>
        </div>
      </form>
    </ResponsiveModal>
  )
}

function Reserver({ ouvrage, onFermer }: { ouvrage: Ouvrage; onFermer: () => void }) {
  const [lecteur, setLecteur] = useState<Lecteur | null>(null)
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  return (
    <ResponsiveModal isOpen onClose={onFermer} title={`Réserver « ${ouvrage.titre} »`} size="md">
      <div className={styles.formulaire}>
        <ChoixLecteur valeur={lecteur} onChange={setLecteur} />
        <p className={styles.aide}>Si un exemplaire est libre, il est mis de côté aussitôt et le lecteur est prévenu par e-mail.</p>
        <div className={styles.boutons}>
          <button
            type="button" className={styles.principal} disabled={!lecteur || occupe}
            onClick={() => void lancer(async () => { if (lecteur && await action(() => creer('/reservations', { ...cleLecteur(lecteur), ouvrage_id: ouvrage.id }), 'Réservation enregistrée.')) onFermer() })}
          >Réserver</button>
          <button type="button" className={styles.secondaire} onClick={onFermer}>Annuler</button>
        </div>
      </div>
    </ResponsiveModal>
  )
}

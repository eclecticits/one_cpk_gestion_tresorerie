import { useEffect, useState, type FormEvent } from 'react'
import QRCode from 'qrcode'
import PageHeader from '../../components/PageHeader'
import { useConfirm } from '../../contexts/ConfirmContext'
import {
  creer, modifier, remplacer, supprimer, type Domaine, type Emplacement, type Fermeture, type Profil, type Regle, type Reglages as Valeurs, type TypeOuvrage,
} from '../../api/bibliotheque'
import { Champ, EtatListe, Onglets, useOccupe } from './composants'
import { PROFILS, TYPES, jour, useAction, useBiblio } from './outils'
import styles from './Bibliotheque.module.css'
import fonds from './Fonds.module.css'

type Vue = 'general' | 'regles' | 'domaines' | 'emplacements' | 'fermetures'
const JOURS = ['Lundi', 'Mardi', 'Mercredi', 'Jeudi', 'Vendredi', 'Samedi', 'Dimanche']

export default function Reglages() {
  const [vue, setVue] = useState<Vue>('general')
  const reglages = useBiblio<Valeurs>('/reglages')
  const regles = useBiblio<Regle[]>('/regles')
  return (
    <>
      <PageHeader title="Réglages de la bibliothèque" />
      <div className={fonds.defile}>
        <Onglets
          libelle="Réglage" valeur={vue} onChange={setVue}
          choix={[['general', 'Général'], ['regles', 'Règles de prêt'], ['domaines', 'Domaines'], ['emplacements', 'Emplacements'], ['fermetures', 'Fermetures']]}
        />
      </div>
      {vue === 'general' && <EtatListe requete={reglages}>{reglages.data && <General valeurs={reglages.data} />}</EtatListe>}
      {vue === 'regles' && <EtatListe requete={regles}>{regles.data && <Regles initiales={regles.data} />}</EtatListe>}
      {vue === 'domaines' && <Domaines />}
      {vue === 'emplacements' && <Emplacements />}
      {vue === 'fermetures' && <Fermetures />}
    </>
  )
}

const entiers = (texte: string) => [...new Set(texte.split(/[^\d]+/).filter(Boolean).map(Number))].sort((a, b) => a - b)

function General({ valeurs }: { valeurs: Valeurs }) {
  const [v, setV] = useState({
    url_publique: valeurs.url_publique ?? '', jours: valeurs.jours_ouverture, delai: String(valeurs.delai_reservation_jours),
    avant: valeurs.rappels.avant.join(', '), apres: valeurs.rappels.apres.join(', '), conservation: String(valeurs.conservation_mois),
    visites: valeurs.visites_publiques, annees: String(valeurs.annees_sans_pret),
  })
  const poser = (n: Partial<typeof v>) => setV(a => ({ ...a, ...n }))
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  const envoyer = (e: FormEvent) => {
    e.preventDefault()
    void lancer(() => action(() => remplacer('/reglages', {
      url_publique: v.url_publique.trim() || null, jours_ouverture: v.jours, delai_reservation_jours: Number(v.delai),
      rappels: { avant: entiers(v.avant), apres: entiers(v.apres) }, conservation_mois: Number(v.conservation), visites_publiques: v.visites, annees_sans_pret: Number(v.annees),
    }), 'Réglages enregistrés.'))
  }
  return (
    <div className={fonds.general}>
      <form className={`${styles.bloc} ${styles.formulaire}`} onSubmit={envoyer}>
        <Champ libelle="Adresse publique" aide="Inscrite dans chaque QR code. Fixez-la avant d'imprimer : la changer ensuite oblige à refaire les étiquettes.">
          {id => <input id={id} type="url" maxLength={255} placeholder="https://" value={v.url_publique} onChange={e => poser({ url_publique: e.target.value })} />}
        </Champ>
        <div role="group" aria-label="Jours d'ouverture">
          <p className={fonds.legende}>Jours d'ouverture. Une échéance tombant un jour fermé est repoussée.</p>
          <div className={`${styles.jours} ${fonds.jours}`}>
            {JOURS.map((nom, i) => (
              <label key={nom} className={styles.case}><input type="checkbox" checked={v.jours.includes(i + 1)} onChange={e => poser({ jours: e.target.checked ? [...v.jours, i + 1].sort() : v.jours.filter(j => j !== i + 1) })} /> {nom}</label>
            ))}
          </div>
        </div>
        <div className={fonds.lignes}>
          <Champ libelle="Livre mis de côté pendant (jours ouverts)">{id => <input id={id} type="number" required min={1} max={30} value={v.delai} onChange={e => poser({ delai: e.target.value })} />}</Champ>
          <Champ libelle="Conservation des noms (mois)" aide="Après le retour ou la visite.">{id => <input id={id} type="number" required min={1} max={120} value={v.conservation} onChange={e => poser({ conservation: e.target.value })} />}</Champ>
          <Champ libelle="Rappels avant l'échéance (jours)">{id => <input id={id} inputMode="numeric" value={v.avant} onChange={e => poser({ avant: e.target.value })} />}</Champ>
          <Champ libelle="Rappels après l'échéance (jours)" aide="Séparés par une virgule.">{id => <input id={id} inputMode="numeric" value={v.apres} onChange={e => poser({ apres: e.target.value })} />}</Champ>
          <Champ libelle="Proposer au retrait après (années sans usage)">{id => <input id={id} type="number" required min={1} max={50} value={v.annees} onChange={e => poser({ annees: e.target.value })} />}</Champ>
        </div>
        <label className={styles.case}><input type="checkbox" checked={v.visites} onChange={e => poser({ visites: e.target.checked })} /> Les visiteurs peuvent signaler leur visite avec le QR code de la salle</label>
        <div className={styles.boutons}><button type="submit" className={styles.principal} disabled={occupe || v.jours.length === 0}>Enregistrer</button></div>
      </form>
      <PagesPubliques valeurs={valeurs} />
    </div>
  )
}

function PagesPubliques({ valeurs }: { valeurs: Valeurs }) {
  const origine = valeurs.url_publique ?? window.location.origin
  const catalogue = `${origine}/biblio/${valeurs.slug}`
  const visite = `${catalogue}/visite`
  const [image, setImage] = useState('')
  useEffect(() => { void QRCode.toDataURL(visite, { margin: 4, width: 760, errorCorrectionLevel: 'M' }).then(setImage) }, [visite])
  return (
    <section className={`${styles.bloc} ${fonds.publique}`}>
      <h2>Pages publiques</h2>
      <div>
        <p><a className={styles.lien} href={catalogue} target="_blank" rel="noopener noreferrer">Catalogue public</a></p>
        <p className={styles.adresse}>{catalogue}</p>
      </div>
      <div>
        <p><a className={styles.lien} href={visite} target="_blank" rel="noopener noreferrer">Page de visite</a></p>
        <p className={styles.adresse}>{visite}</p>
      </div>
      {!valeurs.visites_publiques ? <p className={styles.aide}>Fermée : la case ci-contre n'est pas cochée.</p> : image && (
        <>
          <img className={styles.qr} src={image} alt="QR code de la page de visite" />
          <p><a className={styles.lien} href={image} download="qr_visite_bibliotheque.png">Télécharger le QR code à afficher dans la salle</a></p>
        </>
      )}
    </section>
  )
}

function Regles({ initiales }: { initiales: Regle[] }) {
  const [regles, setRegles] = useState(initiales)
  const poser = (i: number, n: Partial<Regle>) => setRegles(l => l.map((r, j) => (j === i ? { ...r, ...n } : r)))
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  const colonnes: [keyof Regle & `${'max' | 'duree'}${string}`, string, number, number][] = [
    ['max_prets', 'Livres à la fois', 0, 100], ['duree_jours', 'Durée (jours)', 1, 365], ['max_prolongations', 'Prolongations', 0, 20], ['max_reservations', 'Réservations', 0, 50],
  ]
  return (
    <form className={styles.pile} onSubmit={e => { e.preventDefault(); void lancer(() => action(() => remplacer('/regles', { regles }), 'Règles enregistrées.')) }}>
      <p className={styles.aide}>La règle la plus précise l'emporte. Une règle vaut pour les prêts à venir : les échéances en cours ne bougent pas.</p>
      <div className={`${styles.cadre} ${fonds.regles}`}>
        <table>
          <thead><tr><th>Lecteurs</th><th>Livres</th>{colonnes.map(c => <th key={c[0]}>{c[1]}</th>)}<th aria-label="Actions" /></tr></thead>
          <tbody>
            {regles.map((r, i) => (
              <tr key={i}>
                <td data-titre="Lecteurs"><select aria-label="Lecteurs" value={r.profil ?? ''} onChange={e => poser(i, { profil: (e.target.value || null) as Profil | null })}><option value="">Tous</option>{Object.entries(PROFILS).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></td>
                <td data-titre="Livres"><select aria-label="Livres" value={r.type_ouvrage ?? ''} onChange={e => poser(i, { type_ouvrage: (e.target.value || null) as TypeOuvrage | null })}><option value="">Tous</option>{Object.entries(TYPES).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></td>
                {colonnes.map(([cle, libelle, min, max]) => <td key={cle} data-titre={libelle}><input type="number" aria-label={libelle} required min={min} max={max} value={Number.isNaN(r[cle]) ? '' : r[cle]} onChange={e => poser(i, { [cle]: e.target.valueAsNumber })} /></td>)}
                <td><button type="button" className={styles.discret} disabled={regles.length === 1} onClick={() => setRegles(l => l.filter((_, j) => j !== i))}>Supprimer</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className={styles.boutons}>
        <button type="submit" className={styles.principal} disabled={occupe}>Enregistrer les règles</button>
        <button type="button" className={styles.secondaire} disabled={regles.length >= 20} onClick={() => setRegles(l => [...l, { profil: null, type_ouvrage: null, max_prets: 1, duree_jours: 7, max_prolongations: 0, max_reservations: 0 }])}>Ajouter une règle</button>
      </div>
    </form>
  )
}

function Domaines() {
  const requete = useBiblio<Domaine[]>('/domaines')
  const vide = { code: '', libelle: '', dewey: '' }
  const [v, setV] = useState(vide)
  const [corrige, setCorrige] = useState<number | null>(null)
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  const envoyer = (e: FormEvent) => {
    e.preventDefault()
    void lancer(async () => {
      const corps = { ...v, dewey: v.dewey.trim() || null }
      if (await action(() => (corrige ? modifier(`/domaines/${corrige}`, corps) : creer('/domaines', corps)), corrige ? 'Domaine modifié.' : 'Domaine ajouté.')) { setV(vide); setCorrige(null) }
    })
  }
  return (
    <div className={fonds.listeEtAjout}>
      <EtatListe requete={requete}>
        <div className={styles.cadre}>
          <table>
            <thead><tr><th>Code</th><th>Domaine</th><th>Dewey</th><th aria-label="Actions" /></tr></thead>
            <tbody>
              {requete.data?.map(d => (
                <tr key={d.id}>
                  <td className={styles.code}>{d.code}</td><td>{d.libelle}{!d.actif && <small>Fermé : absent des nouvelles fiches</small>}</td><td data-titre="Dewey">{d.dewey}</td>
                  <td><div className={styles.actions}>
                    <button type="button" className={styles.discret} onClick={() => { setCorrige(d.id); setV({ code: d.code, libelle: d.libelle, dewey: d.dewey ?? '' }) }}>Modifier</button>
                    <button type="button" className={styles.discret} onClick={() => void action(() => modifier(`/domaines/${d.id}`, { actif: !d.actif }), d.actif ? 'Domaine fermé.' : 'Domaine rouvert.')}>{d.actif ? 'Fermer' : 'Rouvrir'}</button>
                  </div></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </EtatListe>
      <form className={`${styles.bloc} ${styles.formulaire}`} onSubmit={envoyer}>
        <h2 className={`${styles.titreBloc} ${fonds.titre}`}>{corrige ? 'Modifier le domaine' : 'Ajouter un domaine'}</h2>
        <div className={fonds.code}><Champ libelle="Code" aide="2 à 10 lettres ou chiffres. Il commence les cotes proposées ; les cotes existantes ne changent pas.">{id => <input id={id} required pattern="[A-Za-z0-9]{2,10}" maxLength={10} value={v.code} onChange={e => setV({ ...v, code: e.target.value.toUpperCase() })} />}</Champ></div>
        <Champ libelle="Libellé">{id => <input id={id} required maxLength={150} value={v.libelle} onChange={e => setV({ ...v, libelle: e.target.value })} />}</Champ>
        <Champ libelle="Indice Dewey" taille="moyen">{id => <input id={id} maxLength={60} value={v.dewey} onChange={e => setV({ ...v, dewey: e.target.value })} />}</Champ>
        <div className={styles.boutons}><button type="submit" className={styles.principal} disabled={occupe}>Enregistrer</button>{corrige && <button type="button" className={styles.secondaire} onClick={() => { setCorrige(null); setV(vide) }}>Annuler</button>}</div>
      </form>
    </div>
  )
}

function Emplacements() {
  const requete = useBiblio<Emplacement[]>('/emplacements')
  const vide = { armoire: '', etagere: '', position: '', description: '' }
  const [v, setV] = useState(vide)
  const [corrige, setCorrige] = useState<number | null>(null)
  const action = useAction()
  const confirmer = useConfirm()
  const { occupe, lancer } = useOccupe()
  const envoyer = (e: FormEvent) => {
    e.preventDefault()
    void lancer(async () => {
      const corps = { ...v, description: v.description.trim() || null }
      // L'armoire reste en place : on saisit ses étagères à la suite.
      if (await action(() => (corrige ? modifier(`/emplacements/${corrige}`, corps) : creer('/emplacements', corps)), corrige ? 'Emplacement modifié.' : 'Emplacement ajouté.')) { setV({ ...vide, armoire: corrige ? '' : v.armoire }); setCorrige(null) }
    })
  }
  const effacer = async (e: Emplacement) => {
    if (await confirmer({ title: "Supprimer l'emplacement ?", description: e.libelle, confirmText: 'Supprimer', variant: 'danger' })) await action(() => supprimer(`/emplacements/${e.id}`), 'Emplacement supprimé.')
  }
  return (
    <div className={fonds.listeEtAjout}>
      <EtatListe requete={requete} vide={requete.data?.length === 0 ? 'Aucun emplacement. Ajoutez vos armoires et leurs étagères.' : undefined}>
        <div className={styles.cadre}>
          <table>
            <thead><tr><th>Emplacement</th><th className={styles.nombre}>Exemplaires</th><th aria-label="Actions" /></tr></thead>
            <tbody>
              {requete.data?.map(e => (
                <tr key={e.id}>
                  <td>{e.libelle}{e.description && <small>{e.description}</small>}</td><td data-titre="Exemplaires" className={styles.nombre}>{e.exemplaires}</td>
                  <td><div className={styles.actions}>
                    <button type="button" className={styles.discret} onClick={() => { setCorrige(e.id); setV({ armoire: e.armoire, etagere: e.etagere, position: e.position, description: e.description ?? '' }) }}>Modifier</button>
                    <button type="button" className={styles.discret} disabled={e.exemplaires > 0} title={e.exemplaires > 0 ? 'Des livres y sont rangés' : undefined} onClick={() => void effacer(e)}>Supprimer</button>
                  </div></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </EtatListe>
      <form className={`${styles.bloc} ${styles.formulaire}`} onSubmit={envoyer}>
        <h2 className={`${styles.titreBloc} ${fonds.titre}`}>{corrige ? "Modifier l'emplacement" : 'Ajouter un emplacement'}</h2>
        <Champ libelle="Armoire">{id => <input id={id} required maxLength={50} value={v.armoire} onChange={e => setV({ ...v, armoire: e.target.value })} />}</Champ>
        <div className={fonds.deux}>
          <Champ libelle="Étagère">{id => <input id={id} maxLength={50} value={v.etagere} onChange={e => setV({ ...v, etagere: e.target.value })} />}</Champ>
          <Champ libelle="Position">{id => <input id={id} maxLength={50} value={v.position} onChange={e => setV({ ...v, position: e.target.value })} />}</Champ>
        </div>
        <Champ libelle="Description">{id => <input id={id} maxLength={255} value={v.description} onChange={e => setV({ ...v, description: e.target.value })} />}</Champ>
        <div className={styles.boutons}><button type="submit" className={styles.principal} disabled={occupe}>Enregistrer</button>{corrige && <button type="button" className={styles.secondaire} onClick={() => { setCorrige(null); setV(vide) }}>Annuler</button>}</div>
      </form>
    </div>
  )
}

function Fermetures() {
  const requete = useBiblio<Fermeture[]>('/fermetures')
  const vide = { du: '', au: '', motif: '' }
  const [v, setV] = useState(vide)
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  const envoyer = (e: FormEvent) => {
    e.preventDefault()
    void lancer(async () => { if (await action(() => creer('/fermetures', { ...v, motif: v.motif.trim() || null }), 'Fermeture ajoutée.')) setV(vide) })
  }
  return (
    <div className={fonds.listeEtAjout}>
      <EtatListe requete={requete} vide={requete.data?.length === 0 ? 'Aucune fermeture prévue.' : undefined}>
        <div className={styles.cadre}>
          <table>
            <thead><tr><th>Période</th><th>Motif</th><th aria-label="Actions" /></tr></thead>
            <tbody>
              {requete.data?.map(f => (
                <tr key={f.id}><td>{f.du === f.au ? jour(f.du) : `${jour(f.du)} au ${jour(f.au)}`}</td><td>{f.motif}</td><td><div className={styles.actions}><button type="button" className={styles.discret} onClick={() => void action(() => supprimer(`/fermetures/${f.id}`), 'Fermeture supprimée.')}>Supprimer</button></div></td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </EtatListe>
      <form className={`${styles.bloc} ${styles.formulaire}`} onSubmit={envoyer}>
        <h2 className={`${styles.titreBloc} ${fonds.titre}`}>Ajouter une fermeture</h2>
        <p className={fonds.legende}>Jours fériés, inventaire, congés. Vaut pour les échéances calculées ensuite.</p>
        <div className={fonds.deux}>
          <Champ libelle="Du" taille="moyen">{id => <input id={id} type="date" required value={v.du} onChange={e => setV({ ...v, du: e.target.value, au: v.au && v.au >= e.target.value ? v.au : e.target.value })} />}</Champ>
          <Champ libelle="Au (inclus)" taille="moyen">{id => <input id={id} type="date" required min={v.du} value={v.au} onChange={e => setV({ ...v, au: e.target.value })} />}</Champ>
        </div>
        <Champ libelle="Motif">{id => <input id={id} maxLength={200} value={v.motif} onChange={e => setV({ ...v, motif: e.target.value })} />}</Champ>
        <div className={styles.boutons}><button type="submit" className={styles.principal} disabled={occupe}>Ajouter</button></div>
      </form>
    </div>
  )
}

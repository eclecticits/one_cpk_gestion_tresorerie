import { useId, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { Search } from 'lucide-react'
import { ResponsiveModal } from '../../components/ResponsiveModal'
import { useDebouncedValue } from '../../hooks/useDebouncedValue'
import { creer, lire, modifier, type Domaine, type Emplacement, type Ouvrage, type ReponseNotice, type Verification } from '../../api/bibliotheque'
import { Champ, Message, useOccupe } from './composants'
import { ChampsExemplaire, EXEMPLAIRE_NEUF, corpsExemplaire } from './ChampsExemplaire'
import { TYPES, auteurs as joindre, messageErreur, useAction, useBiblio, type Ton } from './outils'
import styles from './Bibliotheque.module.css'
import fonds from './Fonds.module.css'

const SOURCES = { BNF: 'Bibliothèque nationale de France', OPEN_LIBRARY: 'Open Library' }
const decouper = (texte: string) => texte.split(';').map(t => t.trim()).filter(Boolean)

/** Création ou correction d'un ouvrage. La recherche par ISBN aide à remplir ; elle n'est jamais nécessaire. */
export default function FormulaireOuvrage({ ouvrage, onFermer, onFait }: {
  ouvrage?: Ouvrage; onFermer: () => void; onFait?: (o: Ouvrage) => void
}) {
  const [v, setV] = useState({
    titre: ouvrage?.titre ?? '', sous_titre: ouvrage?.sous_titre ?? '', auteurs: joindre(ouvrage?.auteurs ?? []),
    editeur: ouvrage?.editeur ?? '', annee: ouvrage?.annee ? String(ouvrage.annee) : '', edition: ouvrage?.edition ?? '',
    isbn13: ouvrage?.isbn13 ?? '', langue: ouvrage?.langue ?? 'fr', domaine_id: ouvrage ? String(ouvrage.domaine_id) : '',
    type_ouvrage: ouvrage?.type_ouvrage ?? 'STANDARD', format: ouvrage?.format ?? 'PAPIER', mots_cles: joindre(ouvrage?.mots_cles ?? []),
    resume: ouvrage?.resume ?? '', poste_lecture: ouvrage?.poste_lecture ?? '', logiciel: ouvrage?.logiciel ?? '',
    nb_licences: ouvrage?.nb_licences != null ? String(ouvrage.nb_licences) : '', lien: ouvrage?.lien ?? '',
  })
  const [source, setSource] = useState<'MANUELLE' | 'BNF' | 'OPEN_LIBRARY'>('MANUELLE')
  const [exemplaire, setExemplaire] = useState(EXEMPLAIRE_NEUF)
  const [nombre, setNombre] = useState('1')
  const [avis, setAvis] = useState<{ ton: Ton; texte: string } | null>(null)
  const [cherche, setCherche] = useState(false)
  const domaines = useBiblio<Domaine[]>('/domaines')
  const emplacements = useBiblio<Emplacement[]>('/emplacements')
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  const idFormulaire = useId()
  const poser = (valeurs: Partial<typeof v>) => setV(avant => ({ ...avant, ...valeurs }))

  // Doublons : seulement à la création, une fois la frappe posée.
  const titre = useDebouncedValue(v.titre.trim(), 500)
  const isbn = useDebouncedValue(v.isbn13.trim(), 500)
  const verification = useBiblio<Verification>('/ouvrages/verification', { titre, isbn }, { actif: !ouvrage && (titre.length > 3 || isbn.length > 9) })
  const connus = ouvrage ? [] : [...(verification.data?.existant ? [verification.data.existant] : []), ...(verification.data?.proches ?? [])]
    .filter((o, i, liste) => liste.findIndex(x => x.id === o.id) === i)

  const chercherNotice = async () => {
    setCherche(true); setAvis(null)
    try {
      const r = await lire<ReponseNotice>(`/notices/${encodeURIComponent(v.isbn13.trim())}`)
      if (r.notice) {
        const n = r.notice
        poser({
          isbn13: r.isbn13, titre: n.titre, sous_titre: n.sous_titre ?? '', auteurs: joindre(n.auteurs), editeur: n.editeur ?? '',
          annee: n.annee ? String(n.annee) : '', edition: n.edition ?? '', langue: n.langue, mots_cles: joindre(n.mots_cles),
          resume: n.resume ?? v.resume,
        })
        setSource(n.source)
        setAvis({ ton: 'bon', texte: `Notice trouvée : ${SOURCES[n.source]}. Relisez-la avant d'enregistrer.` })
      } else if (r.indisponible) {
        setAvis({ ton: 'alerte', texte: 'Les catalogues en ligne ne répondent pas. Saisissez la fiche à la main.' })
      } else {
        setAvis({ ton: 'info', texte: 'Aucune notice pour cet ISBN. Saisissez la fiche à la main.' })
      }
    } catch (e) {
      setAvis({ ton: 'danger', texte: messageErreur(e) })
    } finally {
      setCherche(false)
    }
  }

  const envoyer = (e: FormEvent) => {
    e.preventDefault()
    void lancer(async () => {
      const electronique = v.format === 'ELECTRONIQUE'
      const texte = (s: string) => s.trim() || null
      const corps = {
        titre: v.titre, sous_titre: texte(v.sous_titre), auteurs: decouper(v.auteurs), editeur: texte(v.editeur),
        annee: v.annee ? Number(v.annee) : null, edition: texte(v.edition), isbn13: texte(v.isbn13), langue: v.langue.trim() || 'fr',
        domaine_id: Number(v.domaine_id), type_ouvrage: v.type_ouvrage, format: v.format, mots_cles: decouper(v.mots_cles),
        resume: texte(v.resume), poste_lecture: electronique ? texte(v.poste_lecture) : null, logiciel: electronique ? texte(v.logiciel) : null,
        nb_licences: electronique && v.nb_licences ? Number(v.nb_licences) : null, lien: texte(v.lien),
      }
      const fait = await action(
        () => ouvrage
          ? modifier<Ouvrage>(`/ouvrages/${ouvrage.id}`, corps)
          : creer<Ouvrage>('/ouvrages', {
            ...corps, source_notice: source,
            ...(electronique || Number(nombre) < 1 ? {} : { exemplaires: { ...corpsExemplaire(exemplaire), nombre: Number(nombre) } }),
          }),
        ouvrage ? 'Fiche modifiée.' : 'Livre enregistré.',
      )
      if (fait) { onFermer(); onFait?.(fait.valeur) }
    })
  }

  return (
    <ResponsiveModal
      isOpen onClose={onFermer} title={ouvrage ? "Modifier l'ouvrage" : 'Ajouter un livre'} size="lg" className={fonds.fenetre}
      // Hors du défilement : « Enregistrer » reste visible quelle que soit la longueur de la fiche.
      footer={(
        <div className={styles.boutons}>
          <button type="submit" form={idFormulaire} className={styles.principal} disabled={occupe}>{occupe ? 'Enregistrement…' : 'Enregistrer'}</button>
          <button type="button" className={styles.secondaire} onClick={onFermer}>Annuler</button>
        </div>
      )}
    >
      <form id={idFormulaire} className={styles.formulaire} onSubmit={envoyer}>
        <div className={`${styles.champ} ${styles.champLarge}`}>
          <label htmlFor="biblio-isbn">ISBN</label>
          <div className={fonds.isbn}>
            <input
              id="biblio-isbn" value={v.isbn13} maxLength={40} autoComplete="off" onChange={e => poser({ isbn13: e.target.value })}
              // Une douchette envoie Entrée après le code-barres : elle cherche, elle n'enregistre pas.
              onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); if (v.isbn13.trim()) void chercherNotice() } }}
            />
            <button type="button" className={styles.secondaire} disabled={cherche || !v.isbn13.trim()} onClick={() => void chercherNotice()}>
              <Search size={16} aria-hidden="true" /> {cherche ? 'Recherche…' : 'Chercher'}
            </button>
          </div>
          <p className={styles.aide}>Scannez le code-barres du livre pour remplir la fiche, ou saisissez-la directement.</p>
        </div>
        {avis && <Message ton={avis.ton}>{avis.texte}</Message>}
        {connus.length > 0 && (
          <Message ton="alerte">
            {verification.data?.existant ? 'Ce livre est déjà au catalogue. Ajoutez plutôt un exemplaire :' : 'Titres proches déjà au catalogue :'}
            <ul style={{ paddingLeft: 18 }}>
              {connus.slice(0, 5).map(o => <li key={o.id}><Link className={styles.lien} to={`/bibliotheque/catalogue/${o.id}`} onClick={onFermer}>{o.titre}</Link>{o.auteurs.length > 0 && `, ${joindre(o.auteurs)}`}{o.annee && ` (${o.annee})`}</li>)}
            </ul>
          </Message>
        )}
        <div className={fonds.saisie}>
          <Champ libelle="Titre" large>{id => <input id={id} required maxLength={500} value={v.titre} onChange={e => poser({ titre: e.target.value })} />}</Champ>
          <Champ libelle="Sous-titre" large>{id => <input id={id} maxLength={500} value={v.sous_titre} onChange={e => poser({ sous_titre: e.target.value })} />}</Champ>
          <Champ libelle="Auteurs" large aide="NOM Prénom, séparés par un point-virgule. La cote reprend le premier nom.">{id => <input id={id} value={v.auteurs} onChange={e => poser({ auteurs: e.target.value })} />}</Champ>
          <div className={fonds.edition}>
            <Champ libelle="Éditeur">{id => <input id={id} maxLength={200} value={v.editeur} onChange={e => poser({ editeur: e.target.value })} />}</Champ>
            <Champ libelle="Édition" taille="moyen">{id => <input id={id} maxLength={100} value={v.edition} onChange={e => poser({ edition: e.target.value })} />}</Champ>
            <Champ libelle="Année" taille="court">{id => <input id={id} type="number" min={1400} max={2100} value={v.annee} onChange={e => poser({ annee: e.target.value })} />}</Champ>
            <Champ libelle="Langue" taille="court">{id => <input id={id} minLength={2} maxLength={30} value={v.langue} onChange={e => poser({ langue: e.target.value })} />}</Champ>
          </div>
          <div className={fonds.classement}>
            <Champ libelle="Domaine">
              {id => (
                <select id={id} required value={v.domaine_id} onChange={e => poser({ domaine_id: e.target.value })}>
                  <option value="">Choisir</option>
                  {domaines.data?.filter(d => d.actif || d.id === ouvrage?.domaine_id).map(d => <option key={d.id} value={d.id}>{d.code}, {d.libelle}</option>)}
                </select>
              )}
            </Champ>
            <Champ libelle="Type" taille="moyen">
              {id => <select id={id} value={v.type_ouvrage} onChange={e => poser({ type_ouvrage: e.target.value as typeof v.type_ouvrage })}>{Object.entries(TYPES).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>}
            </Champ>
            <Champ libelle="Format" taille="moyen">
              {id => (
                <select id={id} value={v.format} onChange={e => poser({ format: e.target.value as typeof v.format })}>
                  <option value="PAPIER">Papier</option><option value="ELECTRONIQUE">Électronique</option>
                </select>
              )}
            </Champ>
          </div>
          {v.format === 'ELECTRONIQUE' && (
            <>
              <div className={fonds.numerique}>
                <Champ libelle="Poste de lecture">{id => <input id={id} maxLength={150} value={v.poste_lecture} onChange={e => poser({ poste_lecture: e.target.value })} />}</Champ>
                <Champ libelle="Logiciel">{id => <input id={id} maxLength={150} value={v.logiciel} onChange={e => poser({ logiciel: e.target.value })} />}</Champ>
                <Champ libelle="Licences" taille="court">{id => <input id={id} type="number" min={0} max={10000} value={v.nb_licences} onChange={e => poser({ nb_licences: e.target.value })} />}</Champ>
              </div>
              <Champ libelle="Lien">{id => <input id={id} type="url" maxLength={500} value={v.lien} onChange={e => poser({ lien: e.target.value })} />}</Champ>
            </>
          )}
          <Champ libelle="Mots-clés" large aide="Séparés par un point-virgule.">{id => <input id={id} value={v.mots_cles} onChange={e => poser({ mots_cles: e.target.value })} />}</Champ>
          <Champ libelle="Résumé" large>{id => <textarea id={id} rows={2} maxLength={5000} value={v.resume} onChange={e => poser({ resume: e.target.value })} />}</Champ>
        </div>
        {!ouvrage && v.format === 'PAPIER' && (
          <fieldset className={styles.groupe}>
            <legend>Exemplaires</legend>
            <div className={`${styles.grille} ${fonds.exemplaire}`}>
              <Champ libelle="Nombre" taille="court">{id => <input id={id} type="number" min={0} max={100} required value={nombre} onChange={e => setNombre(e.target.value)} />}</Champ>
              <ChampsExemplaire valeurs={exemplaire} onChange={setExemplaire} emplacements={emplacements.data ?? []} coteAide="Vide : proposée d'après le domaine, l'auteur et l'année." />
            </div>
          </fieldset>
        )}
      </form>
    </ResponsiveModal>
  )
}

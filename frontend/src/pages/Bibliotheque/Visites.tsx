import { useState } from 'react'
import PageHeader from '../../components/PageHeader'
import { ResponsiveModal } from '../../components/ResponsiveModal'
import { creer, modifier, type Lecteur, type Page, type Visite } from '../../api/bibliotheque'
import { Champ, ChampScan, ChoixLecteur, EtatListe, LigneLecteur, PAR_PAGE, Pagination, Pastille, cleLecteur, useOccupe } from './composants'
import { MOTIFS_VISITE, aujourdhui, jourHeure, sonner, useAction, useBiblio } from './outils'
import styles from './Bibliotheque.module.css'
import circulation from './Circulation.module.css'

export default function Visites() {
  const [du, setDu] = useState(aujourdhui())
  const [au, setAu] = useState(aujourdhui())
  const [aVerifier, setAVerifier] = useState(false)
  const [offset, setOffset] = useState(0)
  const [aIdentifier, setAIdentifier] = useState<Visite | null>(null)
  // Une visite signalée par QR code n'est pas annoncée par le canal temps réel : on relit chaque minute.
  const requete = useBiblio<Page<Visite>>('/visites', { du, au, a_verifier: aVerifier, limit: PAR_PAGE, offset }, { intervalle: 60_000 })
  const page = requete.data
  const action = useAction()

  return (
    <>
      <PageHeader title="Visites" />
      <div className={circulation.saisies}>
        <Saisie />
        <section>
          <h2>Consultation sur place</h2>
          <ChampScan
            libelle="Livre lu dans la salle" aide="Scannez les livres laissés sur les tables avant de les ranger."
            onCode={code => void action(() => creer<{ titre: string }>('/consultations', { code }), 'Consultation notée.').then(r => sonner(Boolean(r)))}
          />
        </section>
      </div>
      <div className={styles.outils}>
        <div className={circulation.periode}>
          <span aria-hidden="true">Du</span>
          <input type="date" aria-label="Du" required value={du} max={au} onChange={e => { if (e.target.value) { setDu(e.target.value); setOffset(0) } }} />
          <span aria-hidden="true">au</span>
          <input type="date" aria-label="Au" required value={au} min={du} onChange={e => { if (e.target.value) { setAu(e.target.value); setOffset(0) } }} />
        </div>
        <label className={`${styles.case} ${circulation.tactile}`}><input type="checkbox" checked={aVerifier} onChange={e => { setAVerifier(e.target.checked); setOffset(0) }} /> À vérifier</label>
      </div>
      <EtatListe requete={requete} vide={page?.items.length === 0 ? 'Aucune visite sur cette période.' : undefined}>
        {page && (
          <>
            <div className={styles.cadre}>
              <table>
                <thead><tr><th>Heure</th><th>Visiteur</th><th>Motif</th><th>Origine</th><th aria-label="Actions" /></tr></thead>
                <tbody>
                  {page.items.map(v => (
                    <tr key={v.id}>
                      <td className={styles.code}>{jourHeure(v.visite_le)}</td>
                      <td>{v.lecteur ? <LigneLecteur lecteur={v.lecteur} /> : (v.identifiant_saisi ?? 'Anonyme')}</td>
                      <td data-titre="Motif">{MOTIFS_VISITE[v.motif]}</td>
                      <td data-titre="Origine">{v.source === 'QR' ? 'QR code de la salle' : 'Saisie au bureau'}</td>
                      <td>
                        {v.a_verifier && (
                          <div className={styles.actions}>
                            <Pastille ton="alerte" libelle="À vérifier" />
                            <button type="button" className={styles.secondaire} onClick={() => setAIdentifier(v)}>Identifier</button>
                          </div>
                        )}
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
      {aIdentifier && <Identifier visite={aIdentifier} onFermer={() => setAIdentifier(null)} />}
    </>
  )
}

function Saisie() {
  const [lecteur, setLecteur] = useState<Lecteur | null>(null)
  const [motif, setMotif] = useState('LECTURE')
  const [quand, setQuand] = useState('')
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  const enregistrer = () => lancer(async () => {
    if (!lecteur) return
    const fait = await action(() => creer<{ nouvelle: boolean }>('/visites', { ...cleLecteur(lecteur), motif, ...(quand ? { visite_le: `${quand}:00+01:00` } : {}) }))
    if (fait) {
      sonner(true)
      // Une visite par personne et par tranche de deux heures : le dire évite de resaisir.
      await action(async () => undefined, fait.valeur.nouvelle ? 'Visite enregistrée.' : 'Cette personne est déjà notée depuis moins de deux heures.')
      setLecteur(null); setQuand('')
    }
  })
  return (
    <section>
      <h2>Noter une visite</h2>
      <div className={circulation.visite}>
        <div className={styles.grille}>
          <div className={circulation.visiteur}>
            {lecteur && <span className={circulation.intitule}>Visiteur</span>}
            <ChoixLecteur valeur={lecteur} onChange={setLecteur} libelle="Visiteur" />
          </div>
          <Champ libelle="Motif" taille="moyen">{id => <select id={id} value={motif} onChange={e => setMotif(e.target.value)}>{Object.entries(MOTIFS_VISITE).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>}</Champ>
          <div className={circulation.quand}>
            <Champ libelle="Date et heure" aide="Vide : maintenant. À remplir après une coupure.">{id => <input id={id} type="datetime-local" max={`${aujourdhui()}T23:59`} value={quand} onChange={e => setQuand(e.target.value)} />}</Champ>
          </div>
        </div>
        <div className={styles.boutons}><button type="button" className={styles.principal} disabled={!lecteur || occupe} onClick={() => void enregistrer()}>Enregistrer la visite</button></div>
      </div>
    </section>
  )
}

function Identifier({ visite, onFermer }: { visite: Visite; onFermer: () => void }) {
  const [lecteur, setLecteur] = useState<Lecteur | null>(null)
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  const corriger = (corps: unknown) => lancer(async () => { if (await action(() => modifier(`/visites/${visite.id}`, corps), 'Visite corrigée.')) onFermer() })
  return (
    <ResponsiveModal isOpen onClose={onFermer} title="Identifier le visiteur" size="md">
      <div className={styles.formulaire}>
        <p>Saisi dans la salle : <strong>{visite.identifiant_saisi ?? 'rien'}</strong></p>
        <ChoixLecteur valeur={lecteur} onChange={setLecteur} libelle="Visiteur" />
        <div className={styles.boutons}>
          <button type="button" className={styles.principal} disabled={!lecteur || occupe} onClick={() => lecteur && void corriger(cleLecteur(lecteur))}>Enregistrer</button>
          <button type="button" className={styles.secondaire} disabled={occupe} onClick={() => void corriger({ a_verifier: false })}>Laisser sans nom</button>
        </div>
      </div>
    </ResponsiveModal>
  )
}

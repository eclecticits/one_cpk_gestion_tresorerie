import { useRef, useState, type ChangeEvent } from 'react'
import { Link } from 'react-router-dom'
import { Download, FileSpreadsheet } from 'lucide-react'
import PageHeader from '../../components/PageHeader'
import { useConfirm } from '../../contexts/ConfirmContext'
import { creer, envoyerFichier, obtenirFichier, type Import, type ImportResume, type LigneImport, type Page } from '../../api/bibliotheque'
import { EtatListe, Message, Onglets, Pagination, Pastille, useOccupe } from './composants'
import { jourHeure, pluriel, useAction, useBiblio, type Ton } from './outils'
import styles from './Bibliotheque.module.css'
import fonds from './Fonds.module.css'

const STATUTS: Record<LigneImport['statut'], [string, Ton]> = {
  NOUVEAU: ['Nouveau', 'bon'], EXEMPLAIRE_AJOUTE: ['Exemplaire ajouté', 'info'], DOUBLON: ['Déjà importé', 'neutre'], ERREUR: ['Erreur', 'danger'],
}
const PAR_PAGE = 100

export default function Imports() {
  const champ = useRef<HTMLInputElement>(null)
  const [apercu, setApercu] = useState<Import | null>(null)
  const [vue, setVue] = useState<LigneImport['statut'] | 'tout'>('tout')
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState(0)
  const historique = useBiblio<Page<ImportResume>>('/imports', { limit: 20, offset: page })
  const confirmer = useConfirm()
  const action = useAction()
  const { occupe, lancer } = useOccupe()

  const choisir = (e: ChangeEvent<HTMLInputElement>) => {
    const fichier = e.target.files?.[0]
    e.target.value = ''
    if (!fichier) return
    void lancer(async () => {
      const fait = await action(() => envoyerFichier<Import>('/imports/apercu', fichier))
      if (fait) { setApercu(fait.valeur); setVue(fait.valeur.erreurs ? 'ERREUR' : 'tout'); setOffset(0) }
    })
  }

  const valider = () => lancer(async () => {
    if (!apercu) return
    const fait = await action(() => creer<Import>(`/imports/${apercu.id}/confirmer`, { exclure_erreurs: apercu.erreurs > 0 }), `${pluriel(apercu.exemplaires, 'exemplaire importé', 'exemplaires importés')}.`)
    if (fait) setApercu(null)
  })

  const annuler = async (i: ImportResume) => {
    if (await confirmer({ title: "Annuler l'import ?", description: `Les livres créés par « ${i.nom_fichier} » sont supprimés. Impossible si l'un d'eux a déjà servi.`, confirmText: "Annuler l'import", cancelText: 'Garder', variant: 'danger' })) {
      await action(() => creer(`/imports/${i.id}/annuler`), 'Import annulé.')
    }
  }

  const lignes = apercu?.lignes.filter(l => vue === 'tout' || l.statut === vue) ?? []

  return (
    <>
      <PageHeader
        title="Import Excel" subtitle="Rien n'est enregistré avant votre confirmation."
        actions={(
          <>
            <button type="button" className={styles.secondaire} onClick={() => void action(() => obtenirFichier('/imports/modele', { nom: 'modele_bibliotheque.xlsx' }))}><Download size={17} aria-hidden="true" /> Modèle Excel</button>
            <button type="button" className={styles.principal} disabled={occupe} onClick={() => champ.current?.click()}><FileSpreadsheet size={17} aria-hidden="true" /> {occupe ? 'Lecture…' : 'Choisir un fichier'}</button>
            <input ref={champ} type="file" accept=".xlsx" hidden onChange={choisir} />
          </>
        )}
      />
      {apercu && (
        <section className={styles.pile}>
          <Message ton={apercu.erreurs ? 'alerte' : 'info'}>
            <strong>{apercu.nom_fichier}</strong> : {pluriel(apercu.nouveaux, 'nouveau livre', 'nouveaux livres')}, {pluriel(apercu.ajoutes, 'ligne ajoute', 'lignes ajoutent')} des exemplaires à un livre connu, {pluriel(apercu.doublons, 'doublon ignoré', 'doublons ignorés')}, {pluriel(apercu.erreurs, 'erreur')}.
            {apercu.erreurs > 0 && ' Corrigez le fichier et rechargez-le, ou importez sans ces lignes.'}
          </Message>
          <div className={styles.outils}>
            <button type="button" className={styles.principal} disabled={occupe || apercu.exemplaires + apercu.nouveaux === 0} onClick={() => void valider()}>
              {apercu.erreurs ? 'Importer sans les lignes en erreur' : 'Confirmer l\'import'}
            </button>
            <button type="button" className={styles.secondaire} onClick={() => setApercu(null)}>Abandonner</button>
            <div className={fonds.defile}><Onglets libelle="Lignes" valeur={vue} onChange={v => { setVue(v); setOffset(0) }} choix={[['tout', 'Toutes'], ['NOUVEAU', 'Nouveaux'], ['EXEMPLAIRE_AJOUTE', 'Exemplaires'], ['DOUBLON', 'Doublons'], ['ERREUR', 'Erreurs']]} /></div>
          </div>
          {lignes.length === 0 ? <div className={styles.etat}>Aucune ligne de ce type.</div> : (
            <>
              <div className={styles.cadre}>
                <table>
                  <thead><tr><th>Ligne</th><th>Titre</th><th className={styles.nombre}>Exemplaires</th><th>Résultat</th><th>Explication</th></tr></thead>
                  <tbody>
                    {lignes.slice(offset, offset + PAR_PAGE).map(l => (
                      <tr key={l.ligne}>
                        <td data-titre="Ligne">{l.ligne}</td><td>{l.titre || 'Sans titre'}</td><td data-titre="Exemplaires" className={styles.nombre}>{l.nb_exemplaires}</td>
                        <td><Pastille libelle={STATUTS[l.statut][0]} ton={STATUTS[l.statut][1]} /></td><td>{l.motif}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pagination total={lignes.length} offset={offset} parPage={PAR_PAGE} onChange={setOffset} />
            </>
          )}
        </section>
      )}
      <section>
        <h2 className={styles.titreBloc}>Imports précédents</h2>
        <EtatListe requete={historique} vide={historique.data?.items.length === 0 ? 'Aucun import. Téléchargez le modèle, remplissez une ligne par livre, puis choisissez votre fichier.' : undefined}>
          {historique.data && (
            <>
              <div className={styles.cadre}>
                <table>
                  <thead><tr><th>Fichier</th><th>Date</th><th className={styles.nombre}>Exemplaires</th><th>Situation</th><th aria-label="Actions" /></tr></thead>
                  <tbody>
                    {historique.data.items.map(i => (
                      <tr key={i.id}>
                        <td>{i.nom_fichier}</td><td className={styles.code}>{jourHeure(i.confirme_le ?? i.created_at)}</td><td data-titre="Exemplaires" className={styles.nombre}>{i.exemplaires}</td>
                        <td>{i.statut === 'CONFIRME' ? <Pastille ton="bon" libelle="Importé" /> : <Pastille libelle="Annulé" />}</td>
                        <td>{i.statut === 'CONFIRME' && <div className={styles.actions}><Link className={styles.lien} to={`/bibliotheque/etiquettes?import=${i.id}`}>Étiquettes</Link><button type="button" className={styles.secondaire} onClick={() => void annuler(i)}>Annuler</button></div>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pagination total={historique.data.total} offset={page} parPage={20} onChange={setPage} />
            </>
          )}
        </EtatListe>
      </section>
    </>
  )
}

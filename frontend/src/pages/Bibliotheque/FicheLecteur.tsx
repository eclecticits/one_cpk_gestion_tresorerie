import { useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ChevronLeft } from 'lucide-react'
import PageHeader from '../../components/PageHeader'
import { ResponsiveModal } from '../../components/ResponsiveModal'
import { useConfirm } from '../../contexts/ConfirmContext'
import { usePermissions } from '../../hooks/usePermissions'
import { creer, type Lecteur, type Page, type Pret, type Reservation } from '../../api/bibliotheque'
import { Champ, ChoixLecteur, EtatListe, Message, PAR_PAGE, Pagination, Pastille, useOccupe } from './composants'
import FormulaireLecteur from './FormulaireLecteur'
import TablePrets from './TablePrets'
import { PROFILS, STATUTS_RESERVATION, aujourdhui, jour, useAction, useBiblio } from './outils'
import styles from './Bibliotheque.module.css'
import circulation from './Circulation.module.css'

export default function FicheLecteur() {
  const { id } = useParams()
  const naviguer = useNavigate()
  const { hasPermission } = usePermissions()
  const gere = hasPermission('bibliotheque.lecteurs')
  const [offset, setOffset] = useState(0)
  const [fenetre, setFenetre] = useState<'modifier' | 'suspendre' | 'rattacher' | null>(null)
  const requete = useBiblio<Lecteur>(`/lecteurs/${id}`)
  const prets = useBiblio<Page<Pret>>('/prets', { lecteur_id: id, limit: PAR_PAGE, offset })
  const reservations = useBiblio<Page<Reservation>>('/reservations', { lecteur_id: id, actives: true }, { actif: hasPermission('bibliotheque.prets') })
  const confirmer = useConfirm()
  const action = useAction()
  const l = requete.data

  const lever = async () => {
    if (await confirmer({ title: 'Lever la suspension ?', description: `${l?.nom} pourra de nouveau emprunter.`, confirmText: 'Lever la suspension' })) {
      await action(() => creer(`/lecteurs/${id}/suspension`, {}), 'Suspension levée.')
    }
  }

  return (
    <EtatListe requete={requete}>
      {l && (
        <>
          <Link className={`${styles.lien} ${circulation.retourListe} ${circulation.tactile}`} to="/bibliotheque/lecteurs"><ChevronLeft size={16} aria-hidden="true" /> Tous les lecteurs</Link>
          <PageHeader
            title={l.nom} subtitle={[PROFILS[l.profil], l.numero_ordre].filter(Boolean).join(', ')}
            actions={gere && !l.anonyme && (
              <>
                {(!l.expert_id || !l.email || !l.telephone) && <button type="button" className={styles.secondaire} onClick={() => setFenetre('modifier')}>{l.expert_id ? 'Compléter le contact' : 'Modifier'}</button>}
                {!l.expert_id && <button type="button" className={styles.secondaire} onClick={() => setFenetre('rattacher')}>Rattacher à un membre</button>}
                {l.suspendu ? <button type="button" className={styles.secondaire} onClick={() => void lever()}>Lever la suspension</button>
                  : <button type="button" className={styles.risque} onClick={() => setFenetre('suspendre')}>Suspendre</button>}
              </>
            )}
          />
          {l.suspendu && <Message ton="danger">Suspendu jusqu'au {jour(l.suspendu_jusqu_au)}{l.motif_suspension ? ` : ${l.motif_suspension}` : ''}.</Message>}
          {!l.email && !l.telephone && !l.anonyme && <Message ton="alerte">Aucun contact : ce lecteur ne recevra pas de rappel.</Message>}
          <dl className={circulation.identite}>
            <div className={circulation.entier}><dt>E-mail</dt><dd>{l.email ?? 'Non renseigné'}</dd></div>
            <div className={circulation.entier}><dt>Téléphone</dt><dd>{l.telephone ?? 'Non renseigné'}</dd></div>
            <div><dt>Livres sortis</dt><dd>{l.prets_ouverts}</dd></div>
            <div><dt>En retard</dt><dd>{l.retards}</dd></div>
          </dl>
          {Boolean(reservations.data?.items.length) && (
            <section className={circulation.section}>
              <h2 className={circulation.titre}>Réservations</h2>
              <div className={circulation.reservations}>
                <ul className={styles.livres}>
                  {reservations.data?.items.map(r => (
                    <li key={r.id}>
                      <div><Link className={styles.lien} to={`/bibliotheque/catalogue/${r.ouvrage_id}`}>{r.titre}</Link><small>{r.rang ? `Rang ${r.rang}` : `À retirer avant le ${jour(r.expire_le)}`}</small></div>
                      <Pastille libelle={STATUTS_RESERVATION[r.statut][0]} ton={STATUTS_RESERVATION[r.statut][1]} />
                    </li>
                  ))}
                </ul>
              </div>
            </section>
          )}
          <section className={circulation.section}>
            <h2 className={circulation.titre}>Prêts</h2>
            <EtatListe requete={prets} vide={prets.data?.items.length === 0 ? 'Aucun prêt.' : undefined}>
              {prets.data && <><TablePrets prets={prets.data.items} sans="lecteur" /><Pagination total={prets.data.total} offset={offset} onChange={setOffset} /></>}
            </EtatListe>
          </section>
          {fenetre === 'modifier' && <FormulaireLecteur lecteur={l} onFermer={() => setFenetre(null)} />}
          {fenetre === 'suspendre' && <Suspension lecteur={l} onFermer={() => setFenetre(null)} />}
          {fenetre === 'rattacher' && <Rattachement lecteur={l} onFermer={() => setFenetre(null)} onFait={m => naviguer(`/bibliotheque/lecteurs/${m.id}`, { replace: true })} />}
        </>
      )}
    </EtatListe>
  )
}

function Suspension({ lecteur, onFermer }: { lecteur: Lecteur; onFermer: () => void }) {
  const [fin, setFin] = useState('')
  const [motif, setMotif] = useState('')
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  const envoyer = (e: FormEvent) => {
    e.preventDefault()
    void lancer(async () => {
      if (await action(() => creer(`/lecteurs/${lecteur.id}/suspension`, { jusqu_au: fin, motif }), 'Lecteur suspendu.')) onFermer()
    })
  }
  return (
    <ResponsiveModal isOpen onClose={onFermer} title={`Suspendre ${lecteur.nom}`} size="sm">
      <form className={styles.formulaire} onSubmit={envoyer}>
        <Champ libelle="Jusqu'au (inclus)" taille="moyen">{id => <input id={id} type="date" required min={aujourdhui()} value={fin} onChange={e => setFin(e.target.value)} />}</Champ>
        <Champ libelle="Motif">{id => <textarea id={id} required minLength={3} maxLength={300} rows={2} value={motif} onChange={e => setMotif(e.target.value)} />}</Champ>
        <div className={styles.boutons}>
          <button type="submit" className={styles.principal} disabled={occupe}>Suspendre</button>
          <button type="button" className={styles.secondaire} onClick={onFermer}>Annuler</button>
        </div>
      </form>
    </ResponsiveModal>
  )
}

function Rattachement({ lecteur, onFermer, onFait }: { lecteur: Lecteur; onFermer: () => void; onFait: (l: Lecteur) => void }) {
  const [membre, setMembre] = useState<Lecteur | null>(null)
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  return (
    <ResponsiveModal isOpen onClose={onFermer} title="Rattacher à un membre" size="md">
      <div className={styles.formulaire}>
        <p>{lecteur.nom} est devenu membre de l'Ordre. Ses prêts, visites et réservations suivent.</p>
        <ChoixLecteur membresSeuls valeur={membre} onChange={setMembre} libelle="Membre" />
        <div className={styles.boutons}>
          <button
            type="button" className={styles.principal} disabled={!membre || occupe}
            onClick={() => void lancer(async () => {
              const fait = await action(() => creer<Lecteur>(`/lecteurs/${lecteur.id}/rattacher`, { expert_id: membre?.expert_id }), 'Lecteur rattaché.')
              if (fait) { onFermer(); onFait(fait.valeur) }
            })}
          >Rattacher</button>
          <button type="button" className={styles.secondaire} onClick={onFermer}>Annuler</button>
        </div>
      </div>
    </ResponsiveModal>
  )
}

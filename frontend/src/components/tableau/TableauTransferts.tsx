import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ArrowLeftRight, Check, FileText, Plus, Search, Undo2, X } from 'lucide-react'
import {
  annulerTableauTransfert,
  creerTableauTransfert,
  deciderTableauTransfert,
  listConseilsTransfert,
  listTableauTransferts,
  ouvrirPieceTransfert,
  rechercherMembreTransfert,
  type TableauTransfert,
  type TransfertMembreTrouve,
} from '../../api/tableau'
import pageStyles from '../../pages/TableauModulePage.module.css'
import styles from './TableauTransferts.module.css'

const CATEGORIES = ['EC Cabinet', 'EC Indépendant', 'EC Salarié', 'Société', 'Stagiaire']
const EXTERNE = 'externe'

type Filtre = 'a_traiter' | 'en_cours' | 'termines' | 'tous'

const aujourdHui = () => new Date().toISOString().slice(0, 10)
const dateFr = (valeur: string | null) => (valeur ? new Date(valeur).toLocaleDateString('fr-FR') : '')

const message = (err: unknown, defaut: string) => (err instanceof Error && err.message ? err.message : defaut)

/** Transferts de membres entre conseils : chaque conseil ne voit que ceux qui le concernent.
 *  Quand l'autre conseil n'utilise pas ONEC Smart, ce conseil valide seul. */
export default function TableauTransferts({ canEdit }: { canEdit: boolean }) {
  const [transferts, setTransferts] = useState<TableauTransfert[] | null>(null)
  const [filtre, setFiltre] = useState<Filtre>('a_traiter')
  const [formulaire, setFormulaire] = useState(false)
  const [erreur, setErreur] = useState<string | null>(null)
  const [succes, setSucces] = useState<string | null>(null)
  const [occupe, setOccupe] = useState<string | null>(null)
  const [motifPour, setMotifPour] = useState<{ transfert: TableauTransfert; action: 'refus' | 'annulation' } | null>(null)
  // Venu du menu d'un membre de la Base : le formulaire s'ouvre, membre rempli.
  const [parametres, setParametres] = useSearchParams()
  const [prerempli, setPrerempli] = useState<MembrePrerempli | null>(null)
  useEffect(() => {
    const numero = parametres.get('numero')
    if (!numero) return
    if (canEdit) {
      setPrerempli({ numero, nom: parametres.get('nom') || '', categorie: parametres.get('categorie') || '' })
      setFormulaire(true)
    }
    setParametres({}, { replace: true })
  }, [parametres])

  const charger = async () => {
    try {
      setTransferts(await listTableauTransferts())
    } catch (err) {
      setErreur(message(err, 'Lecture des transferts impossible.'))
    }
  }
  useEffect(() => { void charger() }, [])

  const comptes = useMemo(() => {
    const liste = transferts ?? []
    return {
      a_traiter: liste.filter(t => t.peut_decider).length,
      en_cours: liste.filter(t => t.statut === 'EN_COURS').length,
      termines: liste.filter(t => t.statut !== 'EN_COURS').length,
      tous: liste.length,
    }
  }, [transferts])

  // Rien à traiter : on montre ce qui est en cours plutôt qu'une liste vide.
  useEffect(() => {
    if (transferts && filtre === 'a_traiter' && comptes.a_traiter === 0) setFiltre(comptes.en_cours ? 'en_cours' : 'tous')
  }, [transferts])

  const affiches = (transferts ?? []).filter(t =>
    filtre === 'a_traiter' ? t.peut_decider
      : filtre === 'en_cours' ? t.statut === 'EN_COURS'
        : filtre === 'termines' ? t.statut !== 'EN_COURS'
          : true)

  const remplacer = (maj: TableauTransfert) =>
    setTransferts(liste => (liste ?? []).some(t => t.id === maj.id) ? (liste ?? []).map(t => (t.id === maj.id ? maj : t)) : [maj, ...(liste ?? [])])

  const accepter = async (transfert: TableauTransfert) => {
    const quitus = transfert.mon_role === 'origine'
    const texte = quitus
      ? `Accorder le quitus et laisser partir ${transfert.nom} vers ${transfert.destination_libelle} ?`
      : `Accueillir ${transfert.nom}, venant de ${transfert.origine_libelle} ?`
    if (!window.confirm(texte)) return
    setOccupe(`decision-${transfert.id}`)
    setErreur(null)
    try {
      const maj = await deciderTableauTransfert(transfert.id, true)
      remplacer(maj)
      setSucces(maj.statut === 'VALIDE' ? 'Transfert validé.' : 'Accord enregistré.')
    } catch (err) {
      setErreur(message(err, 'Décision impossible.'))
    } finally {
      setOccupe(null)
    }
  }

  const confirmerMotif = async (motif: string) => {
    if (!motifPour) return
    const { transfert, action } = motifPour
    setOccupe(`${action}-${transfert.id}`)
    setErreur(null)
    try {
      const maj = action === 'refus'
        ? await deciderTableauTransfert(transfert.id, false, motif)
        : await annulerTableauTransfert(transfert.id, motif)
      remplacer(maj)
      setSucces(action === 'refus' ? 'Transfert refusé.' : 'Transfert annulé.')
      setMotifPour(null)
    } catch (err) {
      setErreur(message(err, 'Opération impossible.'))
    } finally {
      setOccupe(null)
    }
  }

  return (
    <section className={pageStyles.managerWorkspace}>
      <div className={pageStyles.mailToolbar}>
        <div>
          <h2 className={pageStyles.sectionTitle}>Transferts</h2>
          <p className={pageStyles.sectionSubtitle}>
            Un membre qui change de conseil. Chaque conseil ne voit que les transferts qui le concernent ;
            si l'autre conseil n'utilise pas ONEC Smart, le vôtre valide seul.
          </p>
        </div>
        {canEdit && !formulaire && (
          <button type="button" className={`${pageStyles.secondaryButton} ${styles.principal}`} onClick={() => { setFormulaire(true); setSucces(null) }}>
            <Plus size={15} /> Nouveau transfert
          </button>
        )}
      </div>

      {erreur && <div className={styles.erreur} role="alert">{erreur}</div>}
      {succes && <div className={styles.succes} role="status">{succes}</div>}

      {formulaire && (
        <FormulaireTransfert
          key={prerempli?.numero ?? 'vide'}
          prerempli={prerempli}
          onAnnuler={() => { setFormulaire(false); setPrerempli(null) }}
          onCree={transfert => {
            remplacer(transfert)
            setFormulaire(false)
            setPrerempli(null)
            setFiltre('tous')
            setSucces(transfert.statut === 'VALIDE'
              ? `Transfert validé : ${transfert.nom}, ${transfert.origine_libelle} vers ${transfert.destination_libelle}.`
              : `Demande envoyée : elle attend l'accord de ${transfert.accord_attendu_de === 'origine' ? transfert.origine_libelle : transfert.destination_libelle}.`)
          }}
        />
      )}

      <div className={pageStyles.segment} role="group" aria-label="Filtrer les transferts">
        {([
          ['a_traiter', 'À traiter'], ['en_cours', 'En cours'], ['termines', 'Terminés'], ['tous', 'Tous'],
        ] as const).map(([valeur, libelle]) => (
          <button
            key={valeur}
            type="button"
            aria-pressed={filtre === valeur}
            className={filtre === valeur ? pageStyles.segmentActif : undefined}
            onClick={() => setFiltre(valeur)}
          >
            {libelle} ({comptes[valeur]})
          </button>
        ))}
      </div>

      {transferts === null ? (
        !erreur && <p className={styles.aide}>Chargement…</p>
      ) : affiches.length === 0 ? (
        <div className={pageStyles.emptyBox}>
          {filtre === 'a_traiter' ? 'Aucun transfert n\'attend votre accord.' : 'Aucun transfert.'}
        </div>
      ) : (
        <div className={styles.tableau}>
          <table>
            <thead>
              <tr>
                <th scope="col">Membre</th>
                <th scope="col">De → Vers</th>
                <th scope="col">Date d'effet</th>
                <th scope="col">Accords</th>
                <th scope="col">Statut</th>
                <th scope="col"><span className={styles.masque}>Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {affiches.map(t => (
                <tr key={t.id}>
                  <td>
                    <strong>{t.nom}</strong>
                    <span className={styles.secondaire}>{t.numero_ordre}{t.categorie ? ` · ${t.categorie}` : ''}{t.fiche.sexe ? ` · ${t.fiche.sexe}` : ''}</span>
                    {t.fiche.source && (
                      <span className={styles.secondaire} title={[t.fiche.email, t.fiche.telephone, t.fiche.cabinet, t.fiche.province && `Province d'origine : ${t.fiche.province}`].filter(Boolean).join(' · ')}>
                        Fiche reprise {t.fiche.source === 'conseil' ? 'du conseil d\'origine' : 'du registre national'}
                      </span>
                    )}
                  </td>
                  <td>
                    <span className={styles.trajet}>
                      <Conseil libelle={t.origine_libelle} externe={t.origine_externe} nous={t.mon_role === 'origine'} />
                      <ArrowLeftRight size={13} aria-hidden="true" />
                      <Conseil libelle={t.destination_libelle} externe={t.destination_externe} nous={t.mon_role === 'destination'} />
                    </span>
                    {t.reference && <span className={styles.secondaire}>Réf. {t.reference}</span>}
                  </td>
                  <td>{dateFr(t.date_effet)}</td>
                  <td className={styles.accords}>
                    <Accord libelle="Quitus (origine)" le={t.accord_origine_le} externe={t.origine_externe} />
                    <Accord libelle="Accueil (destination)" le={t.accord_destination_le} externe={t.destination_externe} />
                  </td>
                  <td>
                    <span className={`${styles.statut} ${styles[`statut_${t.statut}`]}`}>{t.statut_libelle}</span>
                    {t.valide_seul && <span className={styles.secondaire}>validé seul</span>}
                    {t.motif_cloture && <span className={styles.secondaire} title={t.motif_cloture}>Motif : {t.motif_cloture}</span>}
                  </td>
                  <td className={styles.actions}>
                    {t.a_piece && (
                      <button type="button" className={pageStyles.secondaryButton} onClick={() => void ouvrirPieceTransfert(t.id).catch(err => setErreur(message(err, 'Pièce introuvable.')))} title={t.piece_nom ?? 'Pièce jointe'}>
                        <FileText size={14} /> Pièce
                      </button>
                    )}
                    {canEdit && t.peut_decider && (
                      <>
                        <button type="button" className={`${pageStyles.secondaryButton} ${styles.principal}`} onClick={() => void accepter(t)} disabled={occupe !== null}>
                          <Check size={14} /> {t.mon_role === 'origine' ? 'Accorder le quitus' : 'Accepter'}
                        </button>
                        <button type="button" className={pageStyles.secondaryButton} onClick={() => setMotifPour({ transfert: t, action: 'refus' })} disabled={occupe !== null}>
                          <X size={14} /> Refuser
                        </button>
                      </>
                    )}
                    {canEdit && t.peut_annuler && (
                      <button type="button" className={pageStyles.secondaryButton} onClick={() => setMotifPour({ transfert: t, action: 'annulation' })} disabled={occupe !== null}>
                        <Undo2 size={14} /> {t.statut === 'EN_COURS' ? 'Retirer' : 'Annuler'}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {motifPour && (
        <DialogueMotif
          titre={motifPour.action === 'refus' ? 'Refuser le transfert' : motifPour.transfert.statut === 'VALIDE' ? 'Annuler le transfert validé' : 'Retirer la demande'}
          explication={motifPour.action === 'refus'
            ? 'Le motif sera lu par l\'autre conseil.'
            : motifPour.transfert.statut === 'VALIDE'
              ? `${motifPour.transfert.nom} revient au Tableau de ${motifPour.transfert.origine_libelle} : la sortie « Transféré » y est retirée.`
              : 'La demande est retirée ; l\'autre conseil la verra close avec ce motif.'}
          enCours={occupe !== null}
          onAnnuler={() => setMotifPour(null)}
          onConfirmer={motif => void confirmerMotif(motif)}
        />
      )}
    </section>
  )
}

function Conseil({ libelle, externe, nous }: { libelle: string; externe: boolean; nous: boolean }) {
  return (
    <span className={nous ? styles.nous : undefined} title={externe ? 'Conseil sans ONEC Smart' : undefined}>
      {libelle}{externe ? ' (hors ONEC Smart)' : ''}
    </span>
  )
}

function Accord({ libelle, le, externe }: { libelle: string; le: string | null; externe: boolean }) {
  return (
    <span className={styles.secondaire}>
      {libelle} : {le ? (externe ? 'par la référence' : dateFr(le)) : <em>en attente</em>}
    </span>
  )
}

function DialogueMotif(props: {
  titre: string
  explication: string
  enCours: boolean
  onAnnuler: () => void
  onConfirmer: (motif: string) => void
}) {
  const [motif, setMotif] = useState('')
  return (
    <div role="dialog" aria-modal="true" aria-labelledby="transfert-motif-titre" className={styles.voile}>
      <div className={styles.dialogue}>
        <h3 id="transfert-motif-titre" className={styles.titreCarte}>{props.titre}</h3>
        <p className={styles.aide}>{props.explication}</p>
        <label className={styles.champ}>
          <span className={styles.etiquette}>Motif</span>
          <textarea value={motif} onChange={e => setMotif(e.target.value)} rows={3} maxLength={2000} autoFocus />
        </label>
        <div className={styles.boutons}>
          <button type="button" className={pageStyles.secondaryButton} onClick={props.onAnnuler} disabled={props.enCours}>Fermer</button>
          <button
            type="button"
            className={`${pageStyles.secondaryButton} ${styles.principal}`}
            onClick={() => props.onConfirmer(motif.trim())}
            disabled={props.enCours || !motif.trim()}
          >
            Confirmer
          </button>
        </div>
      </div>
    </div>
  )
}

interface MembrePrerempli {
  numero: string
  nom: string
  categorie: string
}

function FormulaireTransfert({ prerempli, onAnnuler, onCree }: {
  prerempli: MembrePrerempli | null
  onAnnuler: () => void
  onCree: (transfert: TableauTransfert) => void
}) {
  const [conseils, setConseils] = useState<{ id: number; nom: string }[]>([])
  const [numero, setNumero] = useState(prerempli?.numero ?? '')
  // Venu de la Base : le membre est de ce conseil, inutile de le rechercher.
  const [trouve, setTrouve] = useState<TransfertMembreTrouve | null | undefined>(
    prerempli ? { numero_ordre: prerempli.numero, nom: prerempli.nom, categorie: prerempli.categorie || null, source: 'tableau', dans_ce_conseil: true } : undefined,
  )
  const [nom, setNom] = useState(prerempli?.nom ?? '')
  const [categorie, setCategorie] = useState(prerempli?.categorie ?? '')
  const [sens, setSens] = useState<'depart' | 'arrivee'>('depart')
  const [autre, setAutre] = useState('')
  const [autreLibelle, setAutreLibelle] = useState('')
  const [dateEffet, setDateEffet] = useState(aujourdHui())
  const [reference, setReference] = useState('')
  const [observation, setObservation] = useState('')
  const [validerSeul, setValiderSeul] = useState(false)
  const [piece, setPiece] = useState<File | null>(null)
  const [enCours, setEnCours] = useState(false)
  const [erreur, setErreur] = useState<string | null>(null)

  useEffect(() => { listConseilsTransfert().then(setConseils).catch(() => setConseils([])) }, [])

  const externe = autre === EXTERNE
  const nomAutre = externe ? autreLibelle.trim() : conseils.find(c => String(c.id) === autre)?.nom ?? ''

  const rechercher = async () => {
    if (!numero.trim()) return
    setErreur(null)
    try {
      const resultat = await rechercherMembreTransfert(numero.trim())
      setTrouve(resultat)
      if (resultat) {
        setNom(resultat.nom)
        if (resultat.categorie) setCategorie(resultat.categorie)
        // Connu de ce conseil : il part sans doute ; sinon il arrive.
        setSens(resultat.dans_ce_conseil ? 'depart' : 'arrivee')
      }
    } catch (err) {
      setErreur(message(err, 'Recherche impossible.'))
    }
  }

  const incoherence = trouve && sens === 'depart' && !trouve.dans_ce_conseil
    ? 'Ce membre n\'est pas dans votre Tableau : vérifiez qu\'il quitte bien votre conseil.'
    : null

  const manque = !numero.trim() ? 'Indiquez le N° d\'ordre.'
    : !nom.trim() ? 'Indiquez le nom du membre.'
      : !autre ? 'Choisissez l\'autre conseil.'
        : externe && !autreLibelle.trim() ? 'Saisissez le nom de l\'autre conseil.'
          : externe && !reference.trim() ? 'La référence de la lettre ou de la décision est obligatoire.'
            : externe && !validerSeul ? 'Confirmez que vous validez seul ce transfert.'
              : !dateEffet ? 'Indiquez la date d\'effet.'
                : null

  const envoyer = async () => {
    if (manque) return
    setEnCours(true)
    setErreur(null)
    try {
      onCree(await creerTableauTransfert({
        numero_ordre: numero.trim(),
        nom: nom.trim(),
        categorie: categorie || undefined,
        sens,
        autre_conseil_id: externe ? undefined : Number(autre),
        autre_conseil_libelle: externe ? autreLibelle.trim() : undefined,
        date_effet: dateEffet,
        reference: reference.trim() || undefined,
        observation: observation.trim() || undefined,
        valider_seul: externe && validerSeul,
        piece,
      }))
    } catch (err) {
      setErreur(message(err, 'Création du transfert impossible.'))
    } finally {
      setEnCours(false)
    }
  }

  return (
    <div className={styles.carte}>
      <h3 className={styles.titreCarte}>Nouveau transfert</h3>
      {erreur && <div className={styles.erreur} role="alert">{erreur}</div>}

      <div className={styles.grille}>
        <label className={styles.champ}>
          <span className={styles.etiquette}>N° d'ordre</span>
          <span className={styles.ligne}>
            <input
              value={numero}
              onChange={e => { setNumero(e.target.value); setTrouve(undefined) }}
              onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); void rechercher() } }}
              onBlur={() => { if (numero.trim() && trouve === undefined) void rechercher() }}
              placeholder="EC/19.00092"
            />
            <button type="button" className={pageStyles.secondaryButton} onClick={() => void rechercher()} disabled={!numero.trim()}>
              <Search size={14} /> Rechercher
            </button>
          </span>
          {trouve === null && <span className={styles.aide}>Introuvable dans votre Tableau et au registre national : saisissez le nom.</span>}
          {trouve && (
            <span className={styles.aide}>
              {trouve.dans_ce_conseil ? 'Membre de votre Tableau.' : `Registre national${trouve.province ? ` (province : ${trouve.province})` : ''}.`}
            </span>
          )}
        </label>
        <label className={styles.champ}>
          <span className={styles.etiquette}>Nom</span>
          <input value={nom} onChange={e => setNom(e.target.value)} maxLength={300} />
        </label>
        <label className={styles.champ}>
          <span className={styles.etiquette}>Catégorie</span>
          <select value={categorie} onChange={e => setCategorie(e.target.value)}>
            <option value="">Non précisée</option>
            {CATEGORIES.map(c => <option key={c} value={c}>{c}</option>)}
          </select>
        </label>
      </div>

      <fieldset className={styles.sens}>
        <legend className={styles.etiquette}>Le membre</legend>
        <label><input type="radio" name="sens-transfert" checked={sens === 'depart'} onChange={() => setSens('depart')} /> quitte notre conseil</label>
        <label><input type="radio" name="sens-transfert" checked={sens === 'arrivee'} onChange={() => setSens('arrivee')} /> rejoint notre conseil</label>
      </fieldset>
      {incoherence && <p className={styles.avertissement}>{incoherence}</p>}

      <div className={styles.grille}>
        <label className={styles.champ}>
          <span className={styles.etiquette}>{sens === 'depart' ? 'Conseil de destination' : 'Conseil d\'origine'}</span>
          <select value={autre} onChange={e => { setAutre(e.target.value); setValiderSeul(false) }}>
            <option value="">Choisir…</option>
            {conseils.map(c => <option key={c.id} value={c.id}>{c.nom}</option>)}
            <option value={EXTERNE}>Un conseil qui n'utilise pas ONEC Smart…</option>
          </select>
        </label>
        {externe && (
          <label className={styles.champ}>
            <span className={styles.etiquette}>Nom de ce conseil</span>
            <input value={autreLibelle} onChange={e => setAutreLibelle(e.target.value)} maxLength={200} placeholder="Conseil Provincial du Kasaï" />
          </label>
        )}
        <label className={styles.champ}>
          <span className={styles.etiquette}>Date d'effet</span>
          <input type="date" value={dateEffet} onChange={e => setDateEffet(e.target.value)} />
        </label>
        <label className={styles.champ}>
          <span className={styles.etiquette}>Référence {externe ? '(obligatoire)' : '(facultative)'}</span>
          <input value={reference} onChange={e => setReference(e.target.value)} maxLength={200} placeholder="Lettre du 12/05/2026, décision n°…" />
        </label>
      </div>

      <label className={styles.champ}>
        <span className={styles.etiquette}>Observation</span>
        <textarea value={observation} onChange={e => setObservation(e.target.value)} rows={2} maxLength={2000} />
      </label>
      <label className={styles.champ}>
        <span className={styles.etiquette}>Pièce jointe (lettre, quitus) · PDF, JPG ou PNG, 5 Mo au plus</span>
        <input type="file" accept="application/pdf,image/jpeg,image/png" onChange={e => setPiece(e.target.files?.[0] ?? null)} />
      </label>

      {externe ? (
        <label className={styles.seul}>
          <input type="checkbox" checked={validerSeul} onChange={e => setValiderSeul(e.target.checked)} />
          <span>
            <strong>Je valide seul ce transfert.</strong>{' '}
            {nomAutre || 'L\'autre conseil'} n'utilise pas ONEC Smart : la référence et la pièce tiennent lieu de son accord.
            Le transfert est validé dès l'enregistrement{sens === 'depart' ? ' et le membre quitte votre Tableau à la date d\'effet' : ''}.
          </span>
        </label>
      ) : autre && (
        <p className={styles.aide}>
          {nomAutre} recevra la demande et devra {sens === 'depart' ? 'accepter le membre' : 'accorder le quitus'} ;
          le transfert sera validé à ce moment-là.
        </p>
      )}

      <div className={styles.boutons}>
        <button type="button" className={pageStyles.secondaryButton} onClick={onAnnuler} disabled={enCours}>Annuler</button>
        <button
          type="button"
          className={`${pageStyles.secondaryButton} ${styles.principal}`}
          onClick={() => void envoyer()}
          disabled={enCours || manque !== null}
          title={manque ?? undefined}
        >
          {enCours ? 'Enregistrement…' : externe ? 'Valider le transfert' : 'Envoyer la demande'}
        </button>
      </div>
    </div>
  )
}

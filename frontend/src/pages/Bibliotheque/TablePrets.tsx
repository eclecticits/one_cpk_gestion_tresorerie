import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, CalendarPlus, CheckCircle2, FileText, FileX2, Printer } from 'lucide-react'
import RowActionsMenu, { type ActionLigne } from '../../components/RowActionsMenu'
import { useConfirm, useConfirmWithInput } from '../../contexts/ConfirmContext'
import { useNotification } from '../../contexts/NotificationContext'
import { usePermissions } from '../../hooks/usePermissions'
import { creer, obtenirFichier, type Pret } from '../../api/bibliotheque'
import { LigneLecteur, Pastille } from './composants'
import ReglementPerte from './ReglementPerte'
import { STATUTS_PRET, blocagesDe, jour, messageErreur, pluriel, relire, useAction } from './outils'
import styles from './Bibliotheque.module.css'
import circulation from './Circulation.module.css'

/** Registre : utilisé par la page des prêts, la fiche d'un lecteur et celle d'un livre. */
export default function TablePrets({ prets, sans }: { prets: Pret[]; sans?: 'lecteur' | 'livre' }) {
  const { hasPermission } = usePermissions()
  const peutPreter = hasPermission('bibliotheque.prets')
  const confirmer = useConfirm()
  const demander = useConfirmWithInput()
  const { showError, showSuccess } = useNotification()
  const action = useAction()
  const [aRegler, setARegler] = useState<Pret | null>(null)

  const prolonger = async (p: Pret, derogation_motif?: string): Promise<void> => {
    try {
      const apres = await creer<Pret>(`/prets/${p.id}/prolonger`, derogation_motif ? { derogation_motif } : {})
      void relire()
      showSuccess('Bibliothèque', `« ${p.titre} » : retour le ${jour(apres.echeance)}.`)
    } catch (e) {
      const blocages = blocagesDe(e)
      if (derogation_motif || !blocages.length || !hasPermission('bibliotheque.deroger') || blocages.some(b => b.effet !== 'DEROGEABLE')) {
        showError('Prolongation refusée', blocages.map(b => b.message).join(' ') || messageErreur(e))
        return
      }
      const reponse = await demander({
        title: 'Prolonger par dérogation', description: blocages.map(b => b.message).join(' '), confirmText: 'Prolonger',
        inputLabel: 'Motif (10 caractères au moins)', inputRequired: true, inputMultiline: true,
      })
      if (reponse.confirmed) await prolonger(p, reponse.value)
    }
  }

  const ouvrirLitige = async (p: Pret) => {
    const reponse = await demander({
      title: 'Ouvrir un litige', description: `Les rappels s'arrêtent pour « ${p.titre} » jusqu'à la décision.`,
      confirmText: 'Ouvrir le litige', inputLabel: 'Ce que dit le lecteur', inputMultiline: true,
    })
    if (reponse.confirmed) await action(() => creer(`/prets/${p.id}/litige`, { action: 'OUVRIR', commentaire: reponse.value || null }), 'Litige ouvert.')
  }

  const declarerPerdu = async (p: Pret) => {
    if (await confirmer({ title: 'Déclarer ce livre perdu ?', description: `« ${p.titre} » quitte le fonds et un dossier de perte s'ouvre au nom de ${p.lecteur.nom}.`, confirmText: 'Déclarer perdu', variant: 'danger' })) {
      await action(() => (p.statut === 'LITIGE' ? creer(`/prets/${p.id}/litige`, { action: 'PERDU' }) : creer(`/prets/${p.id}/perte`)), 'Dossier de perte ouvert.')
    }
  }

  const actions = (p: Pret): ActionLigne[] => {
    const liste: ActionLigne[] = [{ cle: 'bon', libelle: `Bon ${p.numero_bon}`, icone: <Printer size={16} />, onSelect: () => void action(() => obtenirFichier(`/bons/${encodeURIComponent(p.numero_bon)}`)) }]
    if (p.statut === 'EN_COURS') {
      liste.unshift({ cle: 'prolonger', libelle: 'Prolonger', icone: <CalendarPlus size={16} />, onSelect: () => void prolonger(p) })
      liste.push({ cle: 'litige', libelle: 'Ouvrir un litige', icone: <AlertTriangle size={16} />, onSelect: () => void ouvrirLitige(p), separateurAvant: true })
    }
    if (p.statut === 'LITIGE') {
      liste.push({ cle: 'retrouve', libelle: 'Livre retrouvé', icone: <CheckCircle2 size={16} />, onSelect: () => void action(() => creer(`/prets/${p.id}/litige`, { action: 'RETROUVE' }), 'Litige clos : livre rendu.'), separateurAvant: true })
    }
    if (p.statut === 'EN_COURS' || p.statut === 'LITIGE') {
      liste.push({ cle: 'perdu', libelle: 'Déclarer perdu', icone: <FileX2 size={16} />, onSelect: () => void declarerPerdu(p), destructive: true })
    }
    if (p.statut === 'PERDU' && !p.dossier_perte?.clos_le) {
      liste.push({ cle: 'regler', libelle: 'Régler le dossier de perte', icone: <FileText size={16} />, onSelect: () => setARegler(p) })
    }
    return liste
  }

  return (
    <div className={styles.cadre}>
      <table>
        <thead>
          <tr>
            {sans !== 'livre' && <th>Livre</th>}
            {sans !== 'lecteur' && <th>Lecteur</th>}
            <th>Sorti le</th><th>Retour</th><th>Situation</th>{peutPreter && <th aria-label="Actions" />}
          </tr>
        </thead>
        <tbody>
          {prets.map(p => (
            <tr key={p.id} className={circulation.ligne}>
              {sans !== 'livre' && <td><Link className={styles.lien} to={`/bibliotheque/catalogue/${p.ouvrage_id}`}>{p.titre}</Link><small>{p.code_inventaire}, bon {p.numero_bon}</small></td>}
              {sans !== 'lecteur' && (
                <td className={circulation.emprunteur}>
                  {p.lecteur.id !== null && !p.lecteur.anonyme ? <Link to={`/bibliotheque/lecteurs/${p.lecteur.id}`}><LigneLecteur lecteur={p.lecteur} /></Link> : <LigneLecteur lecteur={p.lecteur} />}
                  {sans === 'livre' && <small>{p.code_inventaire}</small>}
                </td>
              )}
              <td data-titre="Sorti le" className={styles.code}>{jour(p.sorti_le)}</td>
              <td data-titre={p.rendu_le ? 'Rendu le' : 'Attendu le'} className={styles.code}>
                {p.rendu_le ? jour(p.rendu_le) : jour(p.echeance)}
                {p.rendu_le === null && p.nb_prolongations > 0 && <small>prolongé {p.nb_prolongations} fois</small>}
              </td>
              <td className={circulation.situation}>
                {p.en_retard ? <Pastille ton="danger" libelle={`Retard de ${pluriel(p.jours_de_retard, 'jour')}`} /> : <Pastille libelle={STATUTS_PRET[p.statut][0]} ton={STATUTS_PRET[p.statut][1]} />}
                {p.statut === 'PERDU' && <small>{p.dossier_perte?.clos_le ? 'Dossier réglé' : 'Dossier à régler'}</small>}
                {p.statut === 'RENDU' && p.jours_de_retard > 0 && <small>avec {pluriel(p.jours_de_retard, 'jour')} de retard</small>}
                {p.derogation_motif && <small>Dérogation : {p.derogation_motif}</small>}
                {p.observations && <small>{p.observations}</small>}
              </td>
              {peutPreter && <td className={circulation.menu}><div className={styles.actions}><RowActionsMenu items={actions(p)} libelle={`Actions pour ${p.titre}`} /></div></td>}
            </tr>
          ))}
        </tbody>
      </table>
      {aRegler && <ReglementPerte pret={aRegler} onFermer={() => setARegler(null)} />}
    </div>
  )
}

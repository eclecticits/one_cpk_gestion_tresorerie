import { useState } from 'react'
import PageHeader from '../../components/PageHeader'
import type { LigneJournal, Page } from '../../api/bibliotheque'
import { EtatListe, PAR_PAGE, Pagination } from './composants'
import { jour, jourHeure, useBiblio } from './outils'
import styles from './Bibliotheque.module.css'
import suivi from './Suivi.module.css'

const ACTIONS: Record<string, string> = {
  'pret.creer': 'Prêt', 'pret.rendre': 'Retour', 'pret.prolonger': 'Prolongation', 'pret.litige': 'Litige', 'pret.perte': 'Perte déclarée',
  'pret.regler_perte': 'Perte réglée', 'reservation.creer': 'Réservation', 'reservation.annuler': 'Réservation annulée',
  'reservation.servir': 'Livre mis de côté', 'reservation.expirer': 'Réservation expirée', 'lecteur.creer': 'Lecteur créé', 'lecteur.modifier': 'Lecteur modifié',
  'lecteur.suspendre': 'Suspension', 'lecteur.lever_suspension': 'Suspension levée', 'lecteur.rattacher': 'Lecteur rattaché', 'visite.creer': 'Visite', 'visite.modifier': 'Visite corrigée',
  'ouvrage.creer': 'Ouvrage créé', 'ouvrage.modifier': 'Ouvrage modifié', 'ouvrage.couverture': 'Couverture changée',
  'exemplaire.creer': 'Exemplaires créés', 'exemplaire.modifier': 'Exemplaire modifié', 'exemplaire.retirer': 'Exemplaire retiré',
  'exemplaire.retrouver': 'Exemplaire retrouvé', 'exemplaire.vu': 'Exemplaire vu', 'exemplaire.consulter': 'Consultation sur place',
  'import.apercu': 'Aperçu import', 'import.confirmer': 'Import confirmé', 'import.annuler': 'Import annulé',
  'etiquettes.imprimer': 'Étiquettes imprimées', 'rapport.exporter': 'Rapport exporté', 'recolement.ouvrir': 'Récolement ouvert',
  'recolement.scanner': 'Récolement : scan', 'recolement.decider': 'Récolement : décision', 'recolement.clore': 'Récolement clos',
  'reglages.modifier': 'Réglages modifiés', 'regles.modifier': 'Règles de prêt modifiées', 'fermeture.creer': 'Fermeture ajoutée',
  'domaine.creer': 'Domaine ajouté', 'domaine.modifier': 'Domaine modifié', 'emplacement.creer': 'Emplacement ajouté',
  'emplacement.modifier': 'Emplacement modifié', 'emplacement.supprimer': 'Emplacement supprimé', 'fermeture.supprimer': 'Fermeture supprimée', 'conservation.anonymiser': 'Anonymisation',
}

const enTexte = (valeur: unknown): string => {
  if (valeur === null || valeur === undefined || valeur === '') return 'vide'
  if (typeof valeur === 'boolean') return valeur ? 'oui' : 'non'
  if (Array.isArray(valeur)) return valeur.map(enTexte).join(', ')
  if (typeof valeur === 'object') return Object.entries(valeur).map(([k, v]) => `${k.replace(/_/g, ' ')} ${enTexte(v)}`).join(', ')
  const texte = String(valeur)
  if (/^\d{4}-\d\d-\d\d/.test(texte)) return texte.length > 10 ? jourHeure(texte) : jour(texte)
  // Les codes internes se lisent comme des mots : « MAL_RANGE » devient « mal range ».
  return /^[A-Z]+(_[A-Z]+)+$|^[A-Z]{4,}$/.test(texte) ? texte.toLowerCase().replace(/_/g, ' ') : texte
}

/** Ce qui est vide ou nul n'apprend rien : on ne garde que ce qui dit quelque chose. */
const enDetail = (details: Record<string, unknown> | null | undefined) => Object.entries(details ?? {})
  .filter(([, v]) => v !== null && v !== undefined && v !== '' && v !== 0)
  .map(([k, v]) => `${(/^[A-Z_]+$/.test(k) ? k.toLowerCase() : k).replace(/_/g, ' ')} : ${enTexte(v)}`).join(' ; ')

export default function Journal() {
  const [action, setAction] = useState('')
  const [offset, setOffset] = useState(0)
  const requete = useBiblio<Page<LigneJournal>>('/journal', { action, limit: PAR_PAGE, offset })
  const page = requete.data
  return (
    <>
      <PageHeader title="Journal des actions" subtitle="Ni e-mail, ni téléphone, ni texte libre n'y sont recopiés." />
      <div className={styles.outils}>
        <select aria-label="Action" value={action} onChange={e => { setAction(e.target.value); setOffset(0) }}>
          <option value="">Toutes les actions</option>
          {Object.entries(ACTIONS).sort((a, b) => a[1].localeCompare(b[1], 'fr')).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </div>
      <EtatListe requete={requete} vide={page?.items.length === 0 ? 'Aucune action.' : undefined}>
        {page && (
          <>
            <div className={`${styles.cadre} ${suivi.dense} ${suivi.journal}`}>
              <table>
                <thead><tr><th>Date</th><th>Action</th><th>Par</th><th>Détail</th></tr></thead>
                <tbody>
                  {page.items.map(l => (
                    <tr key={l.id}>
                      <td className={styles.code}>{jourHeure(l.created_at)}</td><td>{ACTIONS[l.action] ?? l.action}</td><td data-titre="Par">{l.utilisateur ?? 'Automatique ou public'}</td>
                      <td data-titre="Détail" className={styles.detail}>{enDetail(l.details)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination total={page.total} offset={offset} onChange={setOffset} />
          </>
        )}
      </EtatListe>
    </>
  )
}

import { useState, type FormEvent } from 'react'
import { ResponsiveModal } from '../../components/ResponsiveModal'
import { creer, type Pret } from '../../api/bibliotheque'
import { Champ, useOccupe } from './composants'
import { useAction } from './outils'
import styles from './Bibliotheque.module.css'

/** Clôt un dossier de perte. L'argent passe par la caisse : ici, seulement la référence du reçu. */
export default function ReglementPerte({ pret, onFermer }: { pret: Pret; onFermer: () => void }) {
  const [mode, setMode] = useState('REMBOURSEMENT')
  const [montant, setMontant] = useState(pret.dossier_perte?.montant ?? '')
  const [devise, setDevise] = useState(pret.dossier_perte?.devise ?? 'USD')
  const [recu, setRecu] = useState('')
  const action = useAction()
  const { occupe, lancer } = useOccupe()
  const envoyer = (e: FormEvent) => {
    e.preventDefault()
    void lancer(async () => {
      const corps = mode === 'REMPLACEMENT' ? { mode_reglement: mode } : { mode_reglement: mode, montant, devise, reference_recu: recu }
      if (await action(() => creer(`/prets/${pret.id}/perte`, corps), 'Dossier de perte réglé.')) onFermer()
    })
  }
  return (
    <ResponsiveModal isOpen onClose={onFermer} title="Régler le dossier de perte" size="sm">
      <form className={styles.formulaire} onSubmit={envoyer}>
        <p>{`«\u00a0${pret.titre}\u00a0»`}, perdu par {pret.lecteur.nom}.</p>
        <div className={styles.grille}>
          <Champ libelle="Règlement">
            {id => (
              <select id={id} value={mode} onChange={e => setMode(e.target.value)}>
                <option value="REMBOURSEMENT">Remboursé à la caisse</option>
                <option value="REMPLACEMENT">Livre remplacé</option>
              </select>
            )}
          </Champ>
        </div>
        {mode === 'REMBOURSEMENT' ? (
          <>
            <div className={styles.grille}>
              <Champ libelle="Montant" taille="moyen">{id => <input id={id} type="number" min={0} step="0.01" required value={montant} onChange={e => setMontant(e.target.value)} />}</Champ>
              <Champ libelle="Devise" taille="court">{id => <select id={id} value={devise} onChange={e => setDevise(e.target.value)}><option>USD</option><option>CDF</option></select>}</Champ>
            </div>
            <Champ libelle="Référence du reçu" aide="Le paiement s'enregistre à la caisse ; reportez ici le numéro de son reçu.">
              {id => <input id={id} required maxLength={100} value={recu} onChange={e => setRecu(e.target.value)} />}
            </Champ>
          </>
        ) : <p className={styles.aide}>Enregistrez le nouveau livre comme un exemplaire de cet ouvrage.</p>}
        <div className={styles.boutons}>
          <button type="submit" className={styles.principal} disabled={occupe}>Clore le dossier</button>
          <button type="button" className={styles.secondaire} onClick={onFermer}>Annuler</button>
        </div>
      </form>
    </ResponsiveModal>
  )
}

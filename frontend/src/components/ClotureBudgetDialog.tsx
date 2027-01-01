import { useCallback, useEffect, useState } from 'react'
import { ArrowLeft } from 'lucide-react'
import { getApercuCloture, type ApercuCloture } from '../api/budget'
import { formatAmount } from '../utils/amount'
import budget from '../pages/Budget.module.css'
import styles from './ClotureBudgetDialog.module.css'

interface Props {
  annee: number
  /** Désigner un poste d'arriérés demande le droit de modifier le budget. */
  peutDesigner: boolean
  enCours: boolean
  /** Rejette avec un message si le serveur refuse la clôture. */
  onConfirm: (postesArrieres: Record<number, string>) => Promise<void>
  onClose: () => void
}

const estArrieres = (libelle: string) =>
  libelle.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().includes('arriere')

/**
 * Clôture d'un exercice, en deux temps : désigner où passent les notes
 * impayées, poste par poste, puis relire avant de confirmer. Rien n'est
 * enregistré avant la confirmation : on peut revenir sur ses choix.
 */
export default function ClotureBudgetDialog({ annee, peutDesigner, enCours, onConfirm, onClose }: Props) {
  const [apercu, setApercu] = useState<ApercuCloture | null>(null)
  const [choix, setChoix] = useState<Record<number, string>>({})
  const [etape, setEtape] = useState<'choix' | 'confirmation'>('choix')
  const [erreur, setErreur] = useState<string | null>(null)

  const charger = useCallback(async () => {
    const resultat = await getApercuCloture(annee)
    const codes = new Set(resultat.cibles.map((cible) => cible.code))
    setApercu(resultat)
    // Un choix déjà fait ici prime ; un poste absent du budget suivant est à refaire.
    setChoix((actuel) =>
      Object.fromEntries(
        resultat.postes.map((poste) => {
          const code = actuel[poste.poste_id] ?? poste.code_poste_arrieres ?? ''
          return [poste.poste_id, codes.has(code) ? code : '']
        }),
      ),
    )
  }, [annee])

  useEffect(() => {
    charger().catch((err: any) => setErreur(err?.message || 'La liste des notes impayées n’a pas pu être chargée.'))
  }, [charger])

  useEffect(() => {
    const surTouche = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !enCours) onClose()
    }
    window.addEventListener('keydown', surTouche)
    return () => window.removeEventListener('keydown', surTouche)
  }, [enCours, onClose])

  const confirmer = async () => {
    setErreur(null)
    try {
      await onConfirm(choix)
    } catch (err: any) {
      setErreur(err?.message || 'Impossible de clôturer l’exercice.')
      setEtape('choix')
      // Une note a pu être encaissée ou créée entre-temps.
      await charger().catch(() => undefined)
    }
  }

  const postes = apercu?.postes ?? []
  const suivant = annee + 1
  const bloque = postes.length > 0 && apercu?.etat_cible !== 'ouvert'
  const restants = postes.filter((poste) => !choix[poste.poste_id]).length
  const aConfirmer = etape === 'confirmation' || postes.length === 0
  const libelleCible = (code: string) => apercu?.cibles.find((cible) => cible.code === code)?.libelle ?? ''
  const groupes = [
    { titre: 'Postes d’arriérés', cibles: (apercu?.cibles ?? []).filter((c) => estArrieres(c.libelle)) },
    { titre: 'Autres recettes', cibles: (apercu?.cibles ?? []).filter((c) => !estArrieres(c.libelle)) },
  ].filter((groupe) => groupe.cibles.length > 0)

  return (
    <div className={budget.modal} onClick={() => !enCours && onClose()}>
      <div
        className={`${budget.modalCard} ${styles.carte}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby="cloture-budget-titre"
        onClick={(e) => e.stopPropagation()}
      >
        <h3 id="cloture-budget-titre">Clôturer l’exercice {annee} ?</h3>
        <p className={styles.texte}>
          Cette action bloque toutes les modifications pour cette année. Les notes restées impayées passent en arriérés
          sur {suivant}.
        </p>

        {erreur && <p className={styles.erreur} role="alert">{erreur}</p>}
        {!apercu && !erreur && <p className={styles.texte}>Recherche des notes impayées…</p>}
        {apercu && postes.length === 0 && <p className={styles.texte}>Aucune note impayée à reporter.</p>}
        {bloque && (
          <p className={styles.erreur}>
            {apercu?.etat_cible === 'absent'
              ? `Le budget ${suivant} n’existe pas encore : préparez-le avant de clôturer ${annee}.`
              : `Le budget ${suivant} est déjà clôturé : il ne peut plus recevoir d’arriérés.`}
          </p>
        )}

        {apercu && postes.length > 0 && (
          <div className={styles.cadre}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th scope="col">Poste {annee}</th>
                  <th scope="col" className={styles.montant}>Reste dû</th>
                  <th scope="col">Poste d’arriérés {suivant}</th>
                </tr>
              </thead>
              <tbody>
                {postes.map((poste) => {
                  const code = choix[poste.poste_id] ?? ''
                  return (
                    <tr key={poste.poste_id}>
                      <td>
                        <strong>{poste.code}</strong> {poste.libelle}
                      </td>
                      <td className={styles.montant}>
                        {formatAmount(poste.reste_du)}
                        <small>{poste.notes} note(s)</small>
                      </td>
                      <td>
                        {aConfirmer ? (
                          <>
                            <strong>{code}</strong> {libelleCible(code)}
                          </>
                        ) : (
                          <select
                            aria-label={`Poste d’arriérés pour ${poste.code} ${poste.libelle}`}
                            value={code}
                            onChange={(e) => setChoix((actuel) => ({ ...actuel, [poste.poste_id]: e.target.value }))}
                            disabled={bloque || !peutDesigner}
                          >
                            <option value="">Choisir un poste</option>
                            {groupes.map((groupe) => (
                              <optgroup key={groupe.titre} label={groupe.titre}>
                                {groupe.cibles.map((cible) => (
                                  <option key={cible.code} value={cible.code}>
                                    {cible.code} {cible.libelle}
                                  </option>
                                ))}
                              </optgroup>
                            ))}
                          </select>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
              <tfoot>
                <tr>
                  <td>Total</td>
                  <td className={styles.montant}>
                    {formatAmount(apercu.montant)}
                    <small>{apercu.notes} note(s)</small>
                  </td>
                  <td />
                </tr>
              </tfoot>
            </table>
          </div>
        )}

        {apercu && !aConfirmer && !bloque && (
          <p className={styles.texte}>
            {!peutDesigner && restants > 0
              ? 'Désigner un poste d’arriérés demande le droit de modifier le budget.'
              : `Il manque un poste ? Créez-le dans le budget ${suivant}, puis rouvrez cette fenêtre.`}
          </p>
        )}

        <div className={budget.modalActions}>
          {etape === 'confirmation' && (
            <button
              type="button"
              className={`${budget.secondaryAction} ${styles.retour}`}
              onClick={() => setEtape('choix')}
              disabled={enCours}
            >
              <ArrowLeft size={16} aria-hidden="true" />
              Revenir sur le choix
            </button>
          )}
          <button type="button" className={budget.secondaryAction} onClick={onClose} disabled={enCours}>
            Annuler
          </button>
          {aConfirmer ? (
            <button
              type="button"
              className={`${budget.primaryAction} ${styles.danger}`}
              onClick={confirmer}
              disabled={!apercu || enCours}
            >
              {enCours ? 'Clôture…' : 'Clôturer'}
            </button>
          ) : (
            <button
              type="button"
              className={budget.primaryAction}
              onClick={() => {
                setErreur(null)
                setEtape('confirmation')
              }}
              disabled={bloque || restants > 0}
            >
              {restants > 0 && !bloque ? `Continuer (${restants} à choisir)` : 'Continuer'}
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

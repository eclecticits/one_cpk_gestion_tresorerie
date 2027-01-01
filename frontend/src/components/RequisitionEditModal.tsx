import { useEffect, useMemo, useState } from 'react'
import { Plus, Trash2, X } from 'lucide-react'
import BudgetPosteSelect from './BudgetPosteSelect'
import BeneficiaireIdentification, { payloadBeneficiaire, saisieDepuis, type BeneficiaireSaisie } from './BeneficiaireIdentification'
import { apiRequest } from '../lib/apiClient'
import {
  createLignesRequisition,
  deleteLigneRequisition,
  updateLigneRequisition,
  updateRequisition,
  type LigneRequisitionApi,
} from '../api/lignesRequisition'
import type { BudgetPosteSummary } from '../types/budget'
import { toNumber } from '../utils/amount'
import { erreurPart, estAValoir, montantSaisi, NON_A_VALOIR, partPayload, saisieDepuisLigne, type SaisiePart } from '../utils/partAValoir'
import { motifVerrouRequisition } from '../utils/requisitionLock'
import OrganisationAutocomplete from './OrganisationAutocomplete'
import PartAValoirChamp from './requisitions/PartAValoirChamp'
import styles from './RequisitionEditModal.module.css'

interface RequisitionAModifier {
  id: string
  numero_requisition?: string | null
  objet?: string | null
  beneficiaire?: string | null
  beneficiaire_type?: string | null
  beneficiaire_ref_id?: string | null
  beneficiaire_email?: string | null
  beneficiaire_telephone?: string | null
  notes_a_valoir?: string | null
  a_valoir?: boolean | null
  instance_beneficiaire?: string | null
  service_id?: number | null
  status?: string | null
  statut?: string | null
  examen_status?: string | null
  examen_par?: string | null
  montant_total?: number | string | null
}

interface Props {
  requisition: RequisitionAModifier
  /** Identifiant de l'utilisateur courant : décide du droit de modifier. */
  utilisateurId?: string | null
  onClose: () => void
  /** Appelé après enregistrement, pour que l'écran appelant se recharge. */
  onSaved: () => void
}

type LigneEditable = Required<SaisiePart> & {
  /** Absent = ligne nouvelle, pas encore écrite. */
  id?: string
  budget_poste_id: number | null
  rubrique: string
  description: string
  quantite: string
  montant_unitaire: string
  devise: string
  /** Ligne existante inchangée : rien à envoyer. */
  origine?: LigneRequisitionApi
}

const montantLigne = (ligne: LigneEditable) =>
  toNumber(ligne.quantite || 0) * toNumber(ligne.montant_unitaire || 0)

const formatUsd = (valeur: number) =>
  new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'USD' }).format(valeur || 0)

const partOrigine = (ligne: LigneRequisitionApi, aValoir: boolean) =>
  aValoir ? saisieDepuisLigne(ligne) : NON_A_VALOIR

function versEditable(ligne: LigneRequisitionApi, aValoir: boolean): LigneEditable {
  return {
    id: ligne.id,
    budget_poste_id: ligne.budget_poste_id,
    rubrique: ligne.rubrique || '',
    description: ligne.description || '',
    quantite: String(ligne.quantite ?? 1),
    montant_unitaire: String(toNumber(ligne.montant_unitaire) || 0),
    devise: ligne.devise || 'USD',
    ...partOrigine(ligne, aValoir),
    origine: ligne,
  }
}

function aChange(ligne: LigneEditable, aValoir: boolean): boolean {
  const origine = ligne.origine
  if (!origine) return true
  const part = partOrigine(origine, aValoir)
  return (
    part.a_valoir_unite !== ligne.a_valoir_unite ||
    toNumber(part.a_valoir_valeur) !== toNumber(ligne.a_valoir_valeur) ||
    origine.budget_poste_id !== ligne.budget_poste_id ||
    (origine.description || '') !== ligne.description ||
    Number(origine.quantite ?? 1) !== toNumber(ligne.quantite) ||
    toNumber(origine.montant_unitaire) !== toNumber(ligne.montant_unitaire)
  )
}

/**
 * Correction d'une réquisition déjà en circuit.
 *
 * Ouverte depuis la fiche de détail, elle sert d'abord à l'examinateur : après
 * son visa, il est le seul à pouvoir reprendre le texte qu'il a validé. Le
 * droit lui-même est tranché par le serveur ; ce composant ne fait que refuser
 * d'ouvrir ce que le serveur refuserait.
 */
export default function RequisitionEditModal({ requisition, utilisateurId, onClose, onSaved }: Props) {
  const [objet, setObjet] = useState(requisition.objet || '')
  const [beneficiaire, setBeneficiaire] = useState(requisition.beneficiaire || '')
  // Qui il est et comment le joindre : il sera prévenu au paiement.
  const [beneficiaireSaisie, setBeneficiaireSaisieBrute] = useState<BeneficiaireSaisie>(() =>
    saisieDepuis(requisition, requisition.beneficiaire),
  )
  const [saisieModifiee, setSaisieModifiee] = useState(false)
  const setBeneficiaireSaisie = (value: BeneficiaireSaisie) => {
    setBeneficiaireSaisieBrute(value)
    setSaisieModifiee(true)
  }
  const beneficiaireModifie = beneficiaire.trim() !== (requisition.beneficiaire || '') || saisieModifiee
  const [notes, setNotes] = useState(requisition.notes_a_valoir || '')
  const aValoirInitial = Boolean(requisition.a_valoir)
  const [instance, setInstance] = useState(requisition.instance_beneficiaire || '')
  const [instanceId, setInstanceId] = useState<number | null>(null)
  const [lignes, setLignes] = useState<LigneEditable[]>([])
  const [supprimees, setSupprimees] = useState<string[]>([])
  const [postes, setPostes] = useState<BudgetPosteSummary[]>([])
  const [chargement, setChargement] = useState(true)
  const [enregistrement, setEnregistrement] = useState(false)
  const [erreur, setErreur] = useState<string | null>(null)

  const motifVerrou = motifVerrouRequisition(requisition, utilisateurId)

  useEffect(() => {
    let annule = false
    const charger = async () => {
      setChargement(true)
      setErreur(null)
      try {
        const [lignesRes, postesRes] = await Promise.all([
          apiRequest('GET', '/lignes-requisition', { params: { requisition_id: requisition.id } }),
          apiRequest('GET', '/budget/lines/autorisees', {
            params: {
              active: true,
              type: 'DEPENSE',
              service_id: requisition.service_id ?? undefined,
            },
          }),
        ])
        if (annule) return
        const brutes = Array.isArray(lignesRes)
          ? lignesRes
          : (lignesRes as any)?.items ?? (lignesRes as any)?.data ?? []
        setLignes((brutes as LigneRequisitionApi[]).map((l) => versEditable(l, aValoirInitial)))
        const dispo = (postesRes as any)?.lignes ?? []
        setPostes(Array.isArray(dispo) ? dispo : [])
      } catch (e: any) {
        if (!annule) setErreur(e?.message || 'Chargement impossible.')
      } finally {
        if (!annule) setChargement(false)
      }
    }
    charger()
    return () => {
      annule = true
    }
  }, [requisition.id, requisition.service_id])

  const total = useMemo(
    () => lignes.reduce((somme, ligne) => somme + montantLigne(ligne), 0),
    [lignes]
  )

  const aValoir = lignes.some(estAValoir)
  const totalAValoir = lignes.reduce((somme, l) => somme + montantSaisi(l, montantLigne(l)), 0)

  const majLigne = (index: number, champs: Partial<LigneEditable>) => {
    setLignes((precedentes) =>
      precedentes.map((ligne, i) => (i === index ? { ...ligne, ...champs } : ligne))
    )
  }

  const retirerLigne = (index: number) => {
    setLignes((precedentes) => {
      const ligne = precedentes[index]
      if (ligne?.id) setSupprimees((ids) => [...ids, ligne.id as string])
      return precedentes.filter((_, i) => i !== index)
    })
  }

  const ajouterLigne = () => {
    setLignes((precedentes) => [
      ...precedentes,
      {
        budget_poste_id: null,
        rubrique: '',
        description: '',
        quantite: '1',
        montant_unitaire: '',
        devise: 'USD',
        ...NON_A_VALOIR,
      },
    ])
  }

  const libellePoste = (posteId: number | null) => {
    const poste = postes.find((p) => p.id === posteId)
    if (!poste) return ''
    return poste.code && poste.libelle ? `${poste.code} - ${poste.libelle}` : poste.code || poste.libelle || ''
  }

  const valider = (): string | null => {
    if (objet.trim().length < 3) return "L'objet doit faire au moins 3 caractères."
    if (lignes.length === 0) return 'Une réquisition budgétaire garde au moins une ligne.'
    for (const [index, ligne] of lignes.entries()) {
      if (!ligne.budget_poste_id) return `Ligne ${index + 1} : poste budgétaire manquant.`
      if (ligne.description.trim().length < 3) return `Ligne ${index + 1} : description trop courte.`
      if (toNumber(ligne.quantite) <= 0) return `Ligne ${index + 1} : quantité invalide.`
      if (toNumber(ligne.montant_unitaire) <= 0) return `Ligne ${index + 1} : prix unitaire invalide.`
      const part = erreurPart(ligne, montantLigne(ligne))
      if (part) return `Ligne ${index + 1} : ${part}`
    }
    if (aValoir && !instance.trim()) return "Une ligne est à valoir : désignez l'instance qui remboursera."
    return null
  }

  /** Le bénéficiaire seul, sur une pièce que le verrou ferme par ailleurs. */
  const enregistrerBeneficiaire = async () => {
    // Le serveur n'applique un bénéficiaire que s'il en reçoit un : envoyer
    // `null` ne l'efface pas, la mise à jour repartirait sans rien changer.
    // Mieux vaut le dire que laisser croire à un enregistrement.
    if (!beneficiaire.trim() && (requisition.beneficiaire || '').trim()) {
      setErreur("Le bénéficiaire ne s'efface pas ici : remplacez-le par un autre nom.")
      return
    }
    setEnregistrement(true)
    setErreur(null)
    try {
      await updateRequisition(requisition.id, {
        beneficiaire: beneficiaire.trim() || null,
        ...payloadBeneficiaire(beneficiaireSaisie),
      })
      onSaved()
      onClose()
    } catch (e: any) {
      setErreur(e?.message || "L'enregistrement a échoué.")
    } finally {
      setEnregistrement(false)
    }
  }

  const enregistrer = async () => {
    const probleme = valider()
    if (probleme) {
      setErreur(probleme)
      return
    }
    setEnregistrement(true)
    setErreur(null)
    try {
      // Les suppressions d'abord : elles libèrent du disponible que les
      // corrections suivantes peuvent réclamer.
      for (const id of supprimees) {
        await deleteLigneRequisition(id)
      }

      // Première ligne mise à valoir : la pièce doit le savoir avant ses lignes,
      // qui partent toutes de « non à valoir ».
      if (aValoir && !aValoirInitial) {
        await updateRequisition(requisition.id, {
          a_valoir: true,
          a_valoir_par_ligne: true,
          instance_beneficiaire: instance.trim(),
        })
      }

      for (const ligne of lignes) {
        if (!aChange(ligne, aValoirInitial)) continue
        const charge = {
          budget_poste_id: ligne.budget_poste_id,
          rubrique: ligne.rubrique || libellePoste(ligne.budget_poste_id) || 'Ligne',
          description: ligne.description.trim(),
          quantite: Math.trunc(toNumber(ligne.quantite)),
          montant_unitaire: toNumber(ligne.montant_unitaire),
          montant_total: montantLigne(ligne),
          devise: ligne.devise || 'USD',
          ...(aValoir ? partPayload(ligne) : {}),
        }
        if (ligne.id) await updateLigneRequisition(ligne.id, charge)
        else await createLignesRequisition([{ ...charge, requisition_id: requisition.id }])
      }

      // L'en-tête en dernier : le montant total est recalculé côté serveur
      // depuis les lignes, inutile de le lui envoyer.
      const enTete: Record<string, unknown> = {}
      if (objet.trim() !== (requisition.objet || '')) enTete.objet = objet.trim()
      if (beneficiaireModifie && beneficiaire.trim()) {
        enTete.beneficiaire = beneficiaire.trim()
        Object.assign(enTete, payloadBeneficiaire(beneficiaireSaisie))
      }
      if (!aValoir && aValoirInitial) enTete.a_valoir = false
      if (aValoir && aValoirInitial && instance.trim() !== (requisition.instance_beneficiaire || '')) {
        enTete.instance_beneficiaire = instance.trim()
      }
      if (notes !== (requisition.notes_a_valoir || '')) enTete.notes_a_valoir = notes || null
      if (Object.keys(enTete).length > 0) {
        await updateRequisition(requisition.id, enTete)
      }

      onSaved()
      onClose()
    } catch (e: any) {
      setErreur(e?.message || "L'enregistrement a échoué.")
    } finally {
      setEnregistrement(false)
    }
  }

  return (
    <div className={styles.overlay} role="dialog" aria-modal="true" aria-labelledby="edit-req-titre">
      <div className={styles.panneau}>
        <div className={styles.entete}>
          <div>
            <h2 id="edit-req-titre">
              {motifVerrou ? 'Bénéficiaire de la réquisition' : 'Modifier la réquisition'}{' '}
              {requisition.numero_requisition || ''}
            </h2>
            <p className={styles.sousTitre}>
              {motifVerrou
                ? "La pièce est close : seul le bénéficiaire peut encore être renseigné ou corrigé."
                : 'La correction repasse par les contrôles budgétaires : poste actif, rubrique autorisée, disponible suffisant.'}
            </p>
          </div>
          <button type="button" className={styles.fermer} onClick={onClose} aria-label="Fermer">
            <X size={16} aria-hidden="true" />
          </button>
        </div>

        {motifVerrou ? (
          // La pièce est fermée, mais le bénéficiaire n'est pas toujours connu
          // quand elle part au circuit : il reste saisissable, seul, et sa
          // correction laisse une trace nominative côté serveur. Tout le reste
          // — objet, lignes, montants — est ce que les validateurs ont signé.
          <div className={styles.corps}>
            <p className={styles.blocage}>{motifVerrou}</p>
            {erreur && <p className={styles.erreur}>{erreur}</p>}
            <section className={styles.section}>
              <h3>Bénéficiaire</h3>
              <div className={styles.grilleChamps}>
                <div className={`${styles.champ} ${styles.champLarge}`}>
                  <BeneficiaireIdentification
                    id="edit-req-beneficiaire"
                    nom={beneficiaire}
                    onNomChange={setBeneficiaire}
                    value={beneficiaireSaisie}
                    onChange={setBeneficiaireSaisie}
                  />
                </div>
              </div>
              <p className={styles.sousTitre}>
                Seul ce champ reste modifiable : il se renseigne souvent une fois le
                fournisseur arrêté, après la validation.
              </p>
            </section>
          </div>
        ) : (
          <div className={styles.corps}>
            {erreur && <p className={styles.erreur}>{erreur}</p>}

            <section className={styles.section}>
              <h3>En-tête</h3>
              <div className={styles.grilleChamps}>
                <label className={styles.champ}>
                  <span>Objet</span>
                  <input value={objet} onChange={(e) => setObjet(e.target.value)} />
                </label>
                <div className={styles.champ}>
                  <BeneficiaireIdentification
                    id="edit-req-beneficiaire"
                    nom={beneficiaire}
                    onNomChange={setBeneficiaire}
                    value={beneficiaireSaisie}
                    onChange={setBeneficiaireSaisie}
                  />
                </div>
                <label className={`${styles.champ} ${styles.champLarge}`}>
                  <span>Notes</span>
                  <textarea rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} />
                </label>
              </div>
            </section>

            <section className={styles.section}>
              <div className={styles.enteteSection}>
                <h3>Lignes de dépense</h3>
                <button type="button" className={styles.ajouter} onClick={ajouterLigne}>
                  <Plus size={14} aria-hidden="true" /> Ajouter une ligne
                </button>
              </div>

              {chargement ? (
                <p className={styles.attente}>Chargement des lignes…</p>
              ) : (
                <div className={styles.lignes}>
                  {lignes.map((ligne, index) => (
                    <div className={styles.ligne} key={ligne.id || `nouvelle-${index}`}>
                      <div className={styles.champPoste}>
                        <span className={styles.etiquette}>Poste budgétaire</span>
                        <BudgetPosteSelect
                          postes={postes}
                          value={ligne.budget_poste_id}
                          onChange={(posteId) =>
                            majLigne(index, {
                              budget_poste_id: posteId,
                              rubrique: libellePoste(posteId) || ligne.rubrique,
                            })
                          }
                          placeholder="Rechercher par code ou libellé"
                          emptyHint="Aucun poste autorisé pour ce service."
                          ariaLabel={`Poste budgétaire de la ligne ${index + 1}`}
                        />
                      </div>
                      <label className={styles.champLigne}>
                        <span className={styles.etiquette}>Description</span>
                        <input
                          value={ligne.description}
                          onChange={(e) => majLigne(index, { description: e.target.value })}
                        />
                      </label>
                      <label className={styles.champPetit}>
                        <span className={styles.etiquette}>Qté</span>
                        <input
                          type="number"
                          min="1"
                          value={ligne.quantite}
                          onChange={(e) => majLigne(index, { quantite: e.target.value })}
                        />
                      </label>
                      <label className={styles.champPetit}>
                        <span className={styles.etiquette}>Prix unitaire</span>
                        <input
                          type="number"
                          min="0"
                          step="0.01"
                          value={ligne.montant_unitaire}
                          onChange={(e) => majLigne(index, { montant_unitaire: e.target.value })}
                        />
                      </label>
                      <div className={styles.champPetit}>
                        <span className={styles.etiquette}>Total</span>
                        <output className={styles.totalLigne}>{formatUsd(montantLigne(ligne))}</output>
                      </div>
                      <button
                        type="button"
                        className={styles.supprimer}
                        onClick={() => retirerLigne(index)}
                        title="Retirer cette ligne"
                        aria-label={`Retirer la ligne ${index + 1}`}
                      >
                        <Trash2 size={15} aria-hidden="true" />
                      </button>
                      <div className={styles.partAValoir}>
                        <PartAValoirChamp
                          id={`edit-req-part-${index}`}
                          saisie={ligne}
                          total={montantLigne(ligne)}
                          devise={ligne.devise}
                          libelle={`ligne ${index + 1}`}
                          onChange={(saisie) => majLigne(index, saisie)}
                        />
                      </div>
                    </div>
                  ))}
                  {lignes.length === 0 && (
                    <p className={styles.attente}>Aucune ligne : ajoutez-en une avant d'enregistrer.</p>
                  )}
                </div>
              )}

              <div className={styles.totalGeneral}>
                <span>Total de la réquisition</span>
                <strong>{formatUsd(total)}</strong>
              </div>
              {aValoir && (
                <>
                  <p className={styles.sousTitre}>
                    À valoir : {formatUsd(totalAValoir)} · non à valoir : {formatUsd(total - totalAValoir)}
                  </p>
                  <div>
                    <label htmlFor="edit-req-instance">Instance bénéficiaire (qui doit rembourser) *</label>
                    <OrganisationAutocomplete
                      inputId="edit-req-instance"
                      value={instanceId}
                      onChange={(value, organisation) => {
                        setInstanceId(typeof value === 'number' ? value : null)
                        setInstance(organisation?.nom || '')
                      }}
                      placeholder={instance || "Sélectionnez l'instance"}
                    />
                  </div>
                </>
              )}
            </section>
          </div>
        )}

        <div className={styles.pied}>
          <button type="button" className={styles.secondaire} onClick={onClose}>
            {motifVerrou ? 'Fermer' : 'Annuler'}
          </button>
          {motifVerrou && (
            <button
              type="button"
              className={styles.principal}
              onClick={enregistrerBeneficiaire}
              disabled={enregistrement || !beneficiaireModifie}
            >
              {enregistrement ? 'Enregistrement…' : 'Enregistrer le bénéficiaire'}
            </button>
          )}
          {!motifVerrou && (
            <button
              type="button"
              className={styles.principal}
              onClick={enregistrer}
              disabled={enregistrement || chargement}
            >
              {enregistrement ? 'Enregistrement…' : 'Enregistrer les corrections'}
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

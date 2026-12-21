import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { format } from 'date-fns'
import { MoreVertical, Wallet, Printer, Ban, Eye, Target, ArrowRightLeft } from 'lucide-react'
import { Encaissement } from '../types'
import { toNumber } from '../utils/amount'
import { actionImprimerDocument, getTypeClientLabel } from '../utils/encaissementHelpers'
import { estAffectable } from '../api/mouvementsHorsBudget'
import NatureMouvementBadge from './NatureMouvementBadge'
import styles from '../pages/Encaissements.module.css'

/**
 * Recette à identifier dont tout l'argent est parti vers ses destinations : elle
 * reste à 0,00 pour la traçabilité. Ce n'est ni une note impayée, ni une saisie
 * vide — l'afficher « Non payé » le laissait croire.
 */
function estRecetteSoldee(enc: Encaissement): boolean {
  return enc.nature_mouvement === 'A_IDENTIFIER' && toNumber(enc.montant_total || enc.montant || 0) <= 0
}

function StatutPaiementBadge({ enc }: { enc: Encaissement }) {
  if (estRecetteSoldee(enc)) {
    const vers = enc.identifiee_vers ?? []
    const libelle = enc.hors_budget_status === 'REMBOURSEE' ? 'Remboursée' : 'Identifiée'
    return (
      <span
        className={styles.statutBadge}
        data-statut="complet"
        title={vers.length ? `Argent transféré vers ${vers.join(', ')}` : 'Argent transféré vers ses destinations'}
      >
        {libelle}
      </span>
    )
  }
  return (
    <span className={styles.statutBadge} data-statut={enc.statut_paiement || 'complet'}>
      {enc.statut_paiement === 'non_paye'
        ? 'Non payé'
        : enc.statut_paiement === 'partiel'
        ? 'Partiel'
        : enc.statut_paiement === 'avance'
        ? 'Avance'
        : 'Payé'}
    </span>
  )
}

/** Note réglée à plusieurs endroits : « Banque 100,00 · Caisse 100,00 ». */
type FormatMontant = (amount: string | number | null | undefined) => string

function repartitionMixte(enc: Encaissement, formatCurrency: FormatMontant): string | null {
  const parts = enc.versements_par_destination || []
  if (parts.length < 2) return null
  return parts
    .map((d) => `${d.canal === 'BANQUE' ? 'Banque' : 'Caisse'} ${formatCurrency(d.montant)}`)
    .join(' · ')
}

/** Le payé affiché : dans un espace, la part de la note mixte reçue ici. */
function PayeCellule({ enc, formatCurrency }: { enc: Encaissement; formatCurrency: FormatMontant }) {
  const ici = enc.paye_ici !== undefined && enc.paye_ici !== null
  const repartition = repartitionMixte(enc, formatCurrency)
  return (
    <>
      <div style={{ fontWeight: 600, color: '#16a34a' }}>{formatCurrency(ici ? enc.paye_ici : enc.montant_paye || 0)}</div>
      {ici && (
        <div style={{ fontSize: '11px', color: '#475569', marginTop: '2px' }}>
          reçu ici, sur {formatCurrency(enc.montant_paye || 0)} payés
        </div>
      )}
      {repartition && (
        <div style={{ fontSize: '11px', color: '#64748b', marginTop: '2px' }} title="Réglée à plusieurs endroits">
          {repartition}
        </div>
      )}
    </>
  )
}

/** « Transférée vers ND-2026-00012, ND-2026-00015 » sous le montant d'une recette soldée. */
function NoteTransfert({ enc, className }: { enc: Encaissement; className: string }) {
  if (!estRecetteSoldee(enc)) return null
  const vers = enc.identifiee_vers ?? []
  return <div className={className}>{vers.length ? `Transférée vers ${vers.join(', ')}` : 'Transférée vers ses destinations'}</div>
}

interface EncaissementTableProps {
  encaissements: Encaissement[]
  hasActiveFilters: boolean
  formatCurrency: (amount: string | number | null | undefined) => string
  onManagePayment: (enc: Encaissement) => void
  onPrintReceipt: (enc: Encaissement) => void
  onCancelOperation: (enc: Encaissement) => void
  canCancelOperation: boolean
  /** Ouvre la décision d'imputation d'un encaissement reçu hors budget. */
  onAffecterBudget?: (enc: Encaissement) => void
  canAffecterBudget?: boolean
  /** Ouvre la correction du poste de recette d'un encaissement budgétaire. */
  onReimputer?: (enc: Encaissement) => void
  canReimputer?: boolean
}

export default function EncaissementTable({
  encaissements,
  hasActiveFilters,
  formatCurrency,
  onManagePayment,
  onPrintReceipt,
  onCancelOperation,
  canCancelOperation,
  onAffecterBudget,
  canAffecterBudget = false,
  onReimputer,
  canReimputer = false,
}: EncaissementTableProps) {
  const peutAffecter = (enc: Encaissement) =>
    canAffecterBudget && !!onAffecterBudget && !enc.is_deleted && estAffectable(enc)
  // Seul un encaissement budgétaire actif a un poste de recette à corriger ; le
  // hors budget passe par « Affecter au budget ».
  const peutReimputer = (enc: Encaissement) =>
    canReimputer && !!onReimputer && !enc.is_deleted
    && (enc.statut_operation || 'ACTIVE') !== 'ANNULEE'
    && (enc.nature_mouvement || 'BUDGETAIRE') === 'BUDGETAIRE'
    && enc.impact_budgetaire !== false

  const [openMenuId, setOpenMenuId] = useState<string | null>(null)
  const [menuPos, setMenuPos] = useState<{ top: number; left: number; openUp: boolean } | null>(null)
  const menuRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (openMenuId === null) return
    const handleClickOutside = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setOpenMenuId(null)
      }
    }
    const handleEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpenMenuId(null)
    }
    document.addEventListener('mousedown', handleClickOutside)
    document.addEventListener('keydown', handleEscape)
    return () => {
      document.removeEventListener('mousedown', handleClickOutside)
      document.removeEventListener('keydown', handleEscape)
    }
  }, [openMenuId])

  const toggleMenu = (encId: string, e: React.MouseEvent<HTMLButtonElement>) => {
    if (openMenuId === encId) {
      setOpenMenuId(null)
      return
    }
    const rect = e.currentTarget.getBoundingClientRect()
    const menuHeight = 150
    const openUp = window.innerHeight - rect.bottom < menuHeight
    setMenuPos({
      top: openUp ? rect.top - 4 : rect.bottom + 4,
      left: Math.max(8, rect.right - 210),
      openUp,
    })
    setOpenMenuId(encId)
  }

  return (
    <>
      <div className={styles.tableContainer}>
        <table className={styles.table}>
          <thead>
            <tr>
              <th>N° Note de débit</th>
              <th>Date</th>
              <th>Type client</th>
              <th>Client</th>
              <th>Poste budgétaire</th>
              <th>Libellé</th>
              <th>Description</th>
              <th>Montant total</th>
              <th>Payé</th>
              <th>Statut</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {encaissements.length === 0 ? (
              <tr>
                <td colSpan={11} style={{ textAlign: 'center', padding: '30px', color: '#9ca3af' }}>
                  {hasActiveFilters ? 'Aucun encaissement trouvé avec ces filtres' : 'Aucun encaissement enregistré'}
                </td>
              </tr>
            ) : (
              encaissements.map((enc) => (
                <tr key={enc.id} className={enc.is_deleted ? styles.deletedRow : undefined}>
                  <td>
                    <strong>{enc.numero_recu || '—'}</strong>
                  </td>
                  <td>{format(new Date(enc.date_encaissement), 'dd/MM/yyyy')}</td>
                  <td>
                    <span
                      className={styles.badge}
                      style={{
                        background:
                          enc.type_client === 'expert_comptable'
                            ? '#dbeafe'
                            : enc.type_client === 'sec'
                            ? '#e0e7ff'
                            : enc.type_client === 'personne_morale'
                            ? '#d1fae5'
                            : enc.type_client === 'partenaire'
                            ? '#fef3c7'
                            : '#f3f4f6',
                        color:
                          enc.type_client === 'expert_comptable'
                            ? '#1e40af'
                            : enc.type_client === 'sec'
                            ? '#3730a3'
                            : enc.type_client === 'personne_morale'
                            ? '#065f46'
                            : enc.type_client === 'partenaire'
                            ? '#92400e'
                            : '#374151',
                      }}
                    >
                      {getTypeClientLabel(enc.type_client)}
                    </span>
                  </td>
                  <td>
                    {/* Un fonds de tiers n'a pas de client : la colonne nomme
                        alors le tiers pour qui l'argent est détenu, plutôt que
                        de rester vide. */}
                    {enc.fonds_tiers_display_name ? (
                      <div className={styles.ecInfo}>
                        <div className={styles.ecNom}>{enc.fonds_tiers_display_name}</div>
                        <div className={styles.ecNumero}>Détenu pour ce tiers</div>
                      </div>
                    ) : enc.expert_comptable ? (
                      <div className={styles.ecInfo}>
                        <div className={styles.ecNumero}>{enc.expert_comptable.numero_ordre}</div>
                        <div className={styles.ecNom}>{enc.expert_comptable.nom_denomination}</div>
                      </div>
                    ) : (
                      <div className={styles.ecNom}>{enc.client_nom || '—'}</div>
                    )}
                  </td>
                  <td>
                    {/* Sans poste, c'est la nature qui explique pourquoi : hors
                        budget, fonds de tiers — jamais un tiret muet. */}
                    {enc.budget_poste_code ? (
                      <span className={styles.badge}>
                        {`${enc.budget_poste_code} ${enc.budget_poste_libelle ? `- ${enc.budget_poste_libelle}` : ''}`.trim()}
                      </span>
                    ) : (enc.nature_mouvement || 'BUDGETAIRE') !== 'BUDGETAIRE' ? (
                      <>
                        <NatureMouvementBadge
                          nature={enc.nature_mouvement}
                          horsBudgetStatus={enc.hors_budget_status}
                        />
                        {enc.fonds_tiers_display_name && (
                          <div className={styles.inlineNote}>{enc.fonds_tiers_display_name}</div>
                        )}
                      </>
                    ) : (
                      <span className={styles.badge}>—</span>
                    )}
                  </td>
                  <td>{enc.libelle || '—'}</td>
                  <td>{enc.description}</td>
                  <td>
                    <strong>{formatCurrency(enc.montant_total || enc.montant || 0)}</strong>
                    <NoteTransfert enc={enc} className={styles.inlineNote} />
                    {enc.devise_perception === 'CDF' && (
                      <div className={styles.inlineNote}>
                        Perçu: {formatCurrency(enc.montant_percu)} CDF
                      </div>
                    )}
                  </td>
                  <td>
                    <div>
                      <PayeCellule enc={enc} formatCurrency={formatCurrency} />
                      {enc.statut_paiement === 'partiel' && (
                        <div style={{ fontSize: '11px', color: '#f59e0b', marginTop: '2px' }}>
                          Reste:{' '}
                          {formatCurrency(
                            toNumber(enc.montant_total || enc.montant || 0) - toNumber(enc.montant_paye || 0)
                          )}
                        </div>
                      )}
                    </div>
                  </td>
                  <td>
                    {enc.is_deleted ? (
                      <span className={styles.deletedBadge} title="Encaissement supprimé logiquement">Supprimé</span>
                    ) : (enc.statut_operation || 'ACTIVE') === 'ANNULEE' ? (
                      <span className={styles.cancelledBadge} title={enc.motif_annulation || undefined}>Annulé</span>
                    ) : (
                      <StatutPaiementBadge enc={enc} />
                    )}
                  </td>
                  <td className={styles.actionsCell}>
                    {!enc.is_deleted &&
                      (enc.statut_operation || 'ACTIVE') !== 'ANNULEE' &&
                      !estRecetteSoldee(enc) &&
                      (enc.statut_paiement === 'partiel' || enc.statut_paiement === 'non_paye') && (
                        <button
                          type="button"
                          className={styles.completeBtn}
                          onClick={() => onManagePayment(enc)}
                          title="Compléter le paiement (encaisser le solde restant)"
                        >
                          <Wallet size={14} />
                          <span>Compléter</span>
                        </button>
                      )}
                    <button
                      type="button"
                      className={styles.actionsTrigger}
                      onClick={(e) => toggleMenu(enc.id, e)}
                      title="Actions"
                      aria-label="Actions"
                      aria-haspopup="menu"
                      aria-expanded={openMenuId === enc.id}
                    >
                      <MoreVertical size={16} />
                    </button>
                    {openMenuId === enc.id && menuPos && createPortal(
                      <div
                        ref={menuRef}
                        className={`${styles.actionsMenu} ${menuPos.openUp ? styles.actionsMenuUp : ''}`}
                        role="menu"
                        style={{ top: menuPos.top, left: menuPos.left }}
                      >
                        {!enc.is_deleted && (enc.statut_operation || 'ACTIVE') !== 'ANNULEE' && (
                          <button
                            type="button"
                            role="menuitem"
                            className={styles.actionsMenuItem}
                            onClick={() => { setOpenMenuId(null); onManagePayment(enc) }}
                          >
                            <Wallet size={15} />
                            <span>
                              {!estRecetteSoldee(enc) && (enc.statut_paiement === 'non_paye' || enc.statut_paiement === 'partiel')
                                ? 'Compléter le paiement'
                                : 'Gérer les paiements'}
                            </span>
                          </button>
                        )}
                        {peutAffecter(enc) && (
                          <button
                            type="button"
                            role="menuitem"
                            className={styles.actionsMenuItem}
                            onClick={() => { setOpenMenuId(null); onAffecterBudget?.(enc) }}
                          >
                            <Target size={15} />
                            <span>Affecter au budget</span>
                          </button>
                        )}
                        {peutReimputer(enc) && (
                          <button
                            type="button"
                            role="menuitem"
                            className={styles.actionsMenuItem}
                            onClick={() => { setOpenMenuId(null); onReimputer?.(enc) }}
                          >
                            <ArrowRightLeft size={15} />
                            <span>Corriger le poste budgétaire</span>
                          </button>
                        )}
                        <button
                          type="button"
                          role="menuitem"
                          className={styles.actionsMenuItem}
                          onClick={() => { setOpenMenuId(null); onPrintReceipt(enc) }}
                        >
                          <Printer size={15} />
                          <span>{actionImprimerDocument(enc)}</span>
                        </button>
                        {canCancelOperation && !enc.is_deleted && (enc.statut_operation || 'ACTIVE') !== 'ANNULEE' && (
                          <button
                            type="button"
                            role="menuitem"
                            className={`${styles.actionsMenuItem} ${styles.actionsMenuItemDanger}`}
                            onClick={() => { setOpenMenuId(null); onCancelOperation(enc) }}
                          >
                            <Ban size={15} />
                            <span>Annuler l'opération</span>
                          </button>
                        )}
                      </div>,
                      document.body
                    )}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      <div className={styles.mobileCards}>
        {encaissements.length === 0 ? (
          <div className={styles.emptyCards}>
            {hasActiveFilters ? 'Aucun encaissement trouvé avec ces filtres' : 'Aucun encaissement enregistré'}
          </div>
        ) : (
          encaissements.map((enc) => (
            <div
              key={`card-${enc.id}`}
              className={`${styles.card} ${enc.is_deleted ? styles.deletedCard : ''}`}
              data-statut={enc.is_deleted ? 'supprime' : (enc.statut_operation || 'ACTIVE') === 'ANNULEE' ? 'annulee' : (enc.statut_paiement || 'complet')}
              role="button"
              tabIndex={0}
              onClick={() => {
                if (!enc.is_deleted && (enc.statut_operation || 'ACTIVE') !== 'ANNULEE') {
                  onManagePayment(enc)
                }
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault()
                  if (!enc.is_deleted && (enc.statut_operation || 'ACTIVE') !== 'ANNULEE') {
                    onManagePayment(enc)
                  }
                }
              }}
            >
              <div className={styles.cardHeader}>
                <div>
                  <div className={styles.cardTitle}>{enc.numero_recu || '—'}</div>
                  <div className={styles.cardSub}>{format(new Date(enc.date_encaissement), 'dd/MM/yyyy')}</div>
                </div>
                <div className={styles.cardHeaderActions}>
                  {enc.is_deleted ? (
                    <span className={styles.deletedBadge}>Supprimé</span>
                  ) : (enc.statut_operation || 'ACTIVE') === 'ANNULEE' ? (
                    <span className={styles.cancelledBadge}>Annulé</span>
                  ) : (
                    <>
                      <StatutPaiementBadge enc={enc} />
                      <button
                        onClick={(e) => {
                          e.stopPropagation()
                          onManagePayment(enc)
                        }}
                        className={styles.cardIconBtn}
                        title="Voir détails"
                        aria-label="Voir détails"
                      >
                        <Eye size={16} />
                      </button>
                    </>
                  )}
                </div>
              </div>

              <div className={styles.cardBody}>
                <div className={styles.cardAmountMain}>
                  {formatCurrency(enc.montant_total || enc.montant || 0)}
                </div>
                <div className={styles.cardGrid}>
                  <div>
                    <div className={styles.cardLabel}>
                      {enc.fonds_tiers_display_name ? 'Tiers' : 'Client'}
                    </div>
                    <div className={styles.cardValue}>
                      {enc.fonds_tiers_display_name
                        ? enc.fonds_tiers_display_name
                        : enc.expert_comptable
                        ? `${enc.expert_comptable.nom_denomination} (${enc.expert_comptable.numero_ordre})`
                        : enc.client_nom || 'N/A'}
                    </div>
                  </div>
                  <div>
                    <div className={styles.cardLabel}>Type</div>
                    <div className={styles.cardValue}>{getTypeClientLabel(enc.type_client)}</div>
                  </div>
                  <div>
                    <div className={styles.cardLabel}>Poste budgétaire</div>
                    <div className={styles.cardValue}>
                      {enc.budget_poste_code
                        ? `${enc.budget_poste_code} ${enc.budget_poste_libelle ? `- ${enc.budget_poste_libelle}` : ''}`.trim()
                        : (enc.nature_mouvement || 'BUDGETAIRE') !== 'BUDGETAIRE'
                        ? (
                          <>
                            <NatureMouvementBadge nature={enc.nature_mouvement} horsBudgetStatus={enc.hors_budget_status} />
                            {enc.fonds_tiers_display_name && (
                              <div className={styles.inlineNote}>{enc.fonds_tiers_display_name}</div>
                            )}
                          </>
                        )
                        : '—'}
                    </div>
                  </div>
                  <div>
                    <div className={styles.cardLabel}>Libellé</div>
                    <div className={styles.cardValue}>{enc.libelle || '—'}</div>
                  </div>
                  <div>
                    <div className={styles.cardLabel}>Payé</div>
                    <div className={styles.cardValueStrong}>
                      <PayeCellule enc={enc} formatCurrency={formatCurrency} />
                    </div>
                  </div>
                </div>
                {enc.devise_perception === 'CDF' && (
                  <div className={styles.cardNote}>
                    Perçu: {formatCurrency(enc.montant_percu)} CDF
                  </div>
                )}
                <NoteTransfert enc={enc} className={styles.cardNote} />
                {enc.statut_paiement === 'partiel' && (
                  <div className={styles.cardNoteWarn}>
                    Reste: {formatCurrency(toNumber(enc.montant_total || enc.montant || 0) - toNumber(enc.montant_paye || 0))}
                  </div>
                )}
                {(enc.statut_operation || 'ACTIVE') === 'ANNULEE' && enc.motif_annulation && (
                  <div className={styles.cardNote}>
                    Motif d'annulation: {enc.motif_annulation}
                  </div>
                )}
                {enc.description && (
                  <div className={styles.cardNote}>
                    {enc.description}
                  </div>
                )}
              </div>

              <div className={styles.cardActions}>
                {peutAffecter(enc) && (
                  <button
                    onClick={(e) => {
                      e.stopPropagation()
                      onAffecterBudget?.(enc)
                    }}
                    className={styles.paymentBtn}
                    title="Affecter cet encaissement à un poste budgétaire"
                  >
                    <Target size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />Affecter
                  </button>
                )}
                {peutReimputer(enc) && (
                  <button
                    onClick={(e) => {
                      e.stopPropagation()
                      onReimputer?.(enc)
                    }}
                    className={styles.paymentBtn}
                    title="Corriger le poste budgétaire de cet encaissement"
                  >
                    <ArrowRightLeft size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />Corriger le poste
                  </button>
                )}
                {!enc.is_deleted && (enc.statut_operation || 'ACTIVE') !== 'ANNULEE' && (
                  <button
                    onClick={(e) => {
                      e.stopPropagation()
                      onManagePayment(enc)
                    }}
                    className={styles.paymentBtn}
                    title="Gérer les paiements"
                  >
                    <Wallet size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />Paiements
                  </button>
                )}
                <button
                  onClick={(e) => {
                    e.stopPropagation()
                    onPrintReceipt(enc)
                  }}
                  className={styles.printBtn}
                  title={actionImprimerDocument(enc, { annule: (enc.statut_operation || 'ACTIVE') === 'ANNULEE' })}
                >
                  <Printer size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />Imprimer
                </button>
                {canCancelOperation && !enc.is_deleted && (enc.statut_operation || 'ACTIVE') !== 'ANNULEE' && (
                  <button
                    onClick={(e) => {
                      e.stopPropagation()
                      onCancelOperation(enc)
                    }}
                    className={styles.deleteBtn}
                    title="Annuler l'opération"
                  >
                    <Ban size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />Annuler
                  </button>
                )}
              </div>
            </div>
          ))
        )}
      </div>
    </>
  )
}

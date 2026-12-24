/** Une personne telle que l'API la renvoie avec une réquisition. */
type Personne = { prenom?: string | null; nom?: string | null; email?: string | null } | null

export interface PieceRejetable {
  status?: string | null
  statut?: string | null
  motif_rejet?: string | null
  validee_le?: string | null
  validateur?: Personne
  examen_status?: string | null
  examen_commentaire?: string | null
  examen_le?: string | null
  examinateur?: Personne
}

export interface Rejet {
  /** Qui a refusé : l'examen, ou le Bureau à la validation. */
  origine: 'examen' | 'bureau'
  libelle: string
  par: string | null
  le: string | null
  motif: string | null
}

const nom = (personne?: Personne) =>
  (personne ? `${personne.prenom ?? ''} ${personne.nom ?? ''}`.trim() || personne.email : null) || null

/**
 * Le rejet d'une réquisition, null si elle n'est pas rejetée.
 *
 * Rejetée à l'examen, elle garde son statut (brouillon) : seul `examen_status` le
 * dit. Rejetée par le Bureau, son examen reste « Examiné » : c'est `status` qui le
 * dit, et `validateur` nomme alors celui qui a rejeté, pas un valideur.
 */
export function rejetRequisition(piece: PieceRejetable): Rejet | null {
  if (String(piece.examen_status || '').toUpperCase() === 'REJETE') {
    return {
      origine: 'examen', libelle: "Rejetée à l'examen", par: nom(piece.examinateur),
      le: piece.examen_le || null, motif: piece.examen_commentaire?.trim() || null,
    }
  }
  if (['REJETEE', 'REJETTE'].includes(String(piece.status ?? piece.statut ?? '').toUpperCase())) {
    return {
      origine: 'bureau', libelle: 'Rejetée par le Bureau', par: nom(piece.validateur),
      le: piece.validee_le || null, motif: piece.motif_rejet?.trim() || null,
    }
  }
  return null
}

/** « par Rose TSHIBANDA le 24/12/2026 » ; vide si ni l'un ni l'autre n'est connu. */
export function auteurDuRejet(rejet: Rejet): string {
  return [
    rejet.par ? `par ${rejet.par}` : '',
    rejet.le ? `le ${new Date(rejet.le).toLocaleDateString('fr-FR')}` : '',
  ].filter(Boolean).join(' ')
}

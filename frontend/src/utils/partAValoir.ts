import { toNumber, type Money } from './amount'

/**
 * Lignes à valoir : sur une même réquisition, une ligne peut être remboursée
 * par une autre instance, en entier ou pour une part (pourcentage ou montant),
 * et les autres non. Une ligne enregistrée sans part, sur une réquisition à
 * valoir, l'est en entier (même règle que le serveur, `part_a_valoir.py`).
 */
export type UnitePart = 'pourcentage' | 'montant'

export type SaisiePart = {
  /** Vide : la ligne n'est pas à valoir. */
  a_valoir_unite?: UnitePart | ''
  a_valoir_valeur?: string
}

export const NON_A_VALOIR: Required<SaisiePart> = { a_valoir_unite: '', a_valoir_valeur: '' }

export const estAValoir = (saisie: SaisiePart) => Boolean(saisie.a_valoir_unite)

type LigneEnregistree = {
  montant_total?: Money
  montant_a_valoir?: Money
  a_valoir_pourcentage?: Money
}

const auCentime = (valeur: number) => Math.round((valeur + Number.EPSILON) * 100) / 100

/** Montant à valoir d'une ligne en cours de saisie, dans la devise de la ligne. */
export function montantSaisi(saisie: SaisiePart, total: Money): number {
  if (!estAValoir(saisie)) return 0
  const valeur = toNumber(saisie.a_valoir_valeur)
  return auCentime(saisie.a_valoir_unite === 'montant' ? valeur : (toNumber(total) * valeur) / 100)
}

/** Ce qui empêche d'enregistrer la part, ou `null`. */
export function erreurPart(saisie: SaisiePart, total: Money): string | null {
  const valeur = toNumber(saisie.a_valoir_valeur)
  if (!estAValoir(saisie)) return null
  if (valeur <= 0) return 'Indiquez la part à valoir, ou décochez « À valoir ».'
  if (saisie.a_valoir_unite === 'montant') {
    return valeur > auCentime(toNumber(total)) ? 'La part à valoir dépasse le montant de la ligne.' : null
  }
  return valeur > 100 ? 'La part à valoir dépasse 100 %.' : null
}

/** Champs envoyés au serveur. `convertir` ramène un montant à la devise enregistrée. */
export function partPayload(saisie: SaisiePart, convertir: (montant: number) => number = (m) => m) {
  const valeur = toNumber(saisie.a_valoir_valeur)
  if (!estAValoir(saisie)) return { montant_a_valoir: 0, a_valoir_pourcentage: null }
  if (saisie.a_valoir_unite === 'montant') {
    return { montant_a_valoir: auCentime(convertir(valeur)), a_valoir_pourcentage: null }
  }
  // 100 % : la ligne entière, comme une ligne sans part.
  return { montant_a_valoir: null, a_valoir_pourcentage: valeur === 100 ? null : auCentime(valeur) }
}

/** Saisie correspondant à une ligne déjà enregistrée. */
export function saisieDepuisLigne(ligne: LigneEnregistree): Required<SaisiePart> {
  if (partLigne(ligne) <= 0) return NON_A_VALOIR
  if (ligne.a_valoir_pourcentage != null) {
    return { a_valoir_unite: 'pourcentage', a_valoir_valeur: String(toNumber(ligne.a_valoir_pourcentage)) }
  }
  if (ligne.montant_a_valoir != null) {
    return { a_valoir_unite: 'montant', a_valoir_valeur: String(toNumber(ligne.montant_a_valoir)) }
  }
  return { a_valoir_unite: 'pourcentage', a_valoir_valeur: '100' }
}

/** Montant à valoir d'une ligne enregistrée. */
export function partLigne(ligne: LigneEnregistree): number {
  if (ligne.montant_a_valoir != null) return toNumber(ligne.montant_a_valoir)
  if (ligne.a_valoir_pourcentage != null) {
    return auCentime((toNumber(ligne.montant_total) * toNumber(ligne.a_valoir_pourcentage)) / 100)
  }
  return toNumber(ligne.montant_total)
}

export const aUnePart = (lignes: LigneEnregistree[]) =>
  lignes.some((l) => l.montant_a_valoir != null || l.a_valoir_pourcentage != null)

/** Montant à valoir d'une réquisition quand il n'est qu'une partie du total, sinon `null`. */
export function partieAValoir(requisition: {
  a_valoir?: boolean | null
  montant_a_valoir?: Money
  montant_total?: Money
}): number | null {
  if (!requisition.a_valoir || requisition.montant_a_valoir == null) return null
  const part = toNumber(requisition.montant_a_valoir)
  return part < toNumber(requisition.montant_total) ? part : null
}

/** « 40 % » quand la part a été donnée ainsi, rien sinon. */
export const pourcentageLigne = (ligne: LigneEnregistree) =>
  ligne.a_valoir_pourcentage != null ? `${toNumber(ligne.a_valoir_pourcentage)} %` : ''

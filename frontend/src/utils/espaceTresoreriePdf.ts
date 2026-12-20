import { libelleCompteBancaire, type CompteLibelle } from './compteBancaire'

type Filtre = { label: string; value: string }

/**
 * Ligne d'en-tête d'un export PDF saisi depuis un espace de trésorerie : il dit
 * de quelle poche viennent les lignes (une caisse, un compte, ou toutes).
 * Hors espace, rien : les filtres de la page parlent d'eux-mêmes.
 */
export function filtreEspacePdf(options: {
  canal: string
  caisseId?: string
  compteId?: string
  tous?: boolean
  caisses?: { id: number | string; nom?: string | null }[]
  comptes?: (CompteLibelle & { id: number | string })[]
}): Filtre | null {
  const { canal, caisseId, compteId, tous, caisses = [], comptes = [] } = options
  if (canal === 'BANQUE') {
    if (compteId) {
      const compte = comptes.find((c) => String(c.id) === String(compteId))
      return { label: 'Compte', value: libelleCompteBancaire(compte) || `#${compteId}` }
    }
    return tous ? { label: 'Compte', value: 'Tous les comptes' } : { label: 'Espace', value: 'Banque' }
  }
  if (canal === 'CAISSE') {
    if (caisseId) {
      const caisse = caisses.find((c) => String(c.id) === String(caisseId))
      return { label: 'Caisse', value: caisse?.nom || `#${caisseId}` }
    }
    return tous ? { label: 'Caisse', value: 'Toutes les caisses' } : { label: 'Espace', value: 'Caisse' }
  }
  return null
}

// Libellé d'un compte bancaire : l'intitulé seul est souvent le nom du
// titulaire (« ORDRE NATIONAL DES EXPERTS COMPTABLES »), identique d'une
// banque à l'autre. La banque vient d'abord, la fin du numéro départage deux
// comptes de la même banque.

export type CompteLibelle = {
  intitule?: string | null
  numero_compte?: string | null
  devise?: string | null
  banque?: { nom?: string | null } | null
}

/** « …2352 » : les quatre derniers caractères du numéro, sans espaces. */
export function finNumeroCompte(numero?: string | null): string {
  const brut = String(numero || '').replace(/\s+/g, '')
  if (!brut) return ''
  return brut.length > 4 ? `…${brut.slice(-4)}` : brut
}

/** « Equity BCDC — Conseil national (USD) · …1111 » */
export function libelleCompteBancaire(compte: CompteLibelle | null | undefined, options: { numero?: boolean } = {}): string {
  if (!compte) return ''
  const { numero = true } = options
  const banque = (compte.banque?.nom || '').trim() || 'Banque'
  const intitule = (compte.intitule || '').trim()
  const devise = String(compte.devise || '').toUpperCase()
  const fin = numero ? finNumeroCompte(compte.numero_compte) : ''
  return `${banque}${intitule ? ` — ${intitule}` : ''}${devise ? ` (${devise})` : ''}${fin ? ` · ${fin}` : ''}`
}

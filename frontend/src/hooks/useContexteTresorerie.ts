import { useParams, useSearchParams } from 'react-router-dom'

export type CanalTresorerie = '' | 'CAISSE' | 'BANQUE'

/**
 * Caisse ou compte bancaire dont relève la page.
 *
 * Dans l'espace Trésorerie, il est dans le chemin : /tresorerie/caisse/1/encaissements,
 * /tresorerie/banque/3/sorties/nouvelle. Ailleurs (/sorties-fonds/nouvelle ouverte par un
 * transfert, un lien des paramètres), il vient des paramètres canal, caisse_id et
 * compte_bancaire_id.
 */
/** « /tresorerie/caisse/tous » : toutes les caisses (ou tous les comptes) de l'espace. */
export const CONTEXTE_TOUS = 'tous'

export function useContexteTresorerie(): { canal: CanalTresorerie; caisseId: string; compteId: string; tous: boolean } {
  const { espace, contexteId } = useParams<{ espace?: string; contexteId?: string }>()
  const [searchParams] = useSearchParams()
  if ((espace === 'caisse' || espace === 'banque') && contexteId) {
    // Vue d'ensemble : le canal de l'espace, sans caisse ni compte. On y
    // consulte et exporte ; on ne crée que depuis une poche précise.
    if (contexteId === CONTEXTE_TOUS) {
      return { canal: espace === 'caisse' ? 'CAISSE' : 'BANQUE', caisseId: '', compteId: '', tous: true }
    }
    return espace === 'caisse'
      ? { canal: 'CAISSE', caisseId: contexteId, compteId: '', tous: false }
      : { canal: 'BANQUE', caisseId: '', compteId: contexteId, tous: false }
  }
  return {
    canal: (searchParams.get('canal') || '').toUpperCase() as CanalTresorerie,
    caisseId: searchParams.get('caisse_id') || '',
    compteId: searchParams.get('compte_bancaire_id') || '',
    tous: false,
  }
}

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
export function useContexteTresorerie(): { canal: CanalTresorerie; caisseId: string; compteId: string } {
  const { espace, contexteId } = useParams<{ espace?: string; contexteId?: string }>()
  const [searchParams] = useSearchParams()
  if ((espace === 'caisse' || espace === 'banque') && contexteId) {
    return espace === 'caisse'
      ? { canal: 'CAISSE', caisseId: contexteId, compteId: '' }
      : { canal: 'BANQUE', caisseId: '', compteId: contexteId }
  }
  return {
    canal: (searchParams.get('canal') || '').toUpperCase() as CanalTresorerie,
    caisseId: searchParams.get('caisse_id') || '',
    compteId: searchParams.get('compte_bancaire_id') || '',
  }
}

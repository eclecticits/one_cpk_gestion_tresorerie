import { useEffect, useState } from 'react'
import { Navigate, useSearchParams } from 'react-router-dom'
import { getTreasuryBalances } from '../api/treasury'
import { usePermissions } from '../hooks/usePermissions'
import { CONTEXTE_TOUS } from '../hooks/useContexteTresorerie'

/**
 * Les pages /encaissements et /sorties-fonds sont retirées : encaissements et
 * sorties vivent dans les espaces Caisse et Banque. Leurs adresses restent
 * servies (favoris, liens de l'application, liens déjà envoyés) et mènent à
 * l'onglet correspondant de l'espace, paramètres conservés.
 *
 * L'espace vient du paramètre canal (BANQUE, sinon la caisse) ; la caisse ou le
 * compte, de caisse_id ou compte_bancaire_id. Une liste sans précision s'ouvre
 * sur la vue d'ensemble de l'espace (toutes les caisses, tous les comptes),
 * comme l'ancienne page ; une création a besoin d'une poche précise : la
 * caisse par défaut, ou le premier compte actif.
 */
type Props = {
  onglet: 'encaissements' | 'sorties'
  creation?: boolean
}

export default function AncienneAdresseTresorerie({ onglet, creation = false }: Props) {
  const [searchParams] = useSearchParams()
  const { hasPermission } = usePermissions()
  const [cible, setCible] = useState<string | null>(null)

  useEffect(() => {
    let annule = false
    ;(async () => {
      const canal = (searchParams.get('canal') || '').toUpperCase()
      const banque = canal === 'BANQUE' || (canal !== 'CAISSE' && !hasPermission('espace_caisse'))
      let id = (banque ? searchParams.get('compte_bancaire_id') : searchParams.get('caisse_id')) || ''
      if (!id && creation) {
        try {
          const soldes = await getTreasuryBalances()
          id = banque
            ? String((soldes.comptes || []).find((c) => c.is_active !== false && c.account_type !== 'CASH')?.id ?? '')
            : String((soldes.caisses || []).find((c) => c.is_default)?.id ?? soldes.caisses?.[0]?.id ?? '')
        } catch {
          id = ''
        }
      }
      const reste = new URLSearchParams(searchParams)
      for (const cle of ['canal', 'caisse_id', 'compte_bancaire_id', 'onglet']) reste.delete(cle)
      const segments = [
        '/tresorerie',
        banque ? 'banque' : 'caisse',
        id || CONTEXTE_TOUS,
        onglet,
        // Sans poche connue, la liste d'ensemble plutôt qu'un formulaire.
        creation && id ? (onglet === 'encaissements' ? 'nouveau' : 'nouvelle') : undefined,
      ]
      const chaine = reste.toString()
      if (!annule) setCible(`${segments.filter(Boolean).join('/')}${chaine ? `?${chaine}` : ''}`)
    })()
    return () => {
      annule = true
    }
  }, [creation, hasPermission, onglet, searchParams])

  return cible ? <Navigate to={cible} replace /> : null
}

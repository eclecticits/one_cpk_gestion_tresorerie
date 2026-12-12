import { useCallback, useEffect, useState } from 'react'
import { apiRequest } from '../lib/apiClient'

type CaisseStatus = {
  est_ouverte: boolean
}

// « Caisse verrouillée » = caisse non ouverte (Modèle B, sessions ouverture/
// clôture). Remplace l'ancien verrou par journée. Sans `caisseId` : la caisse
// par défaut.
export const useTreasuryLock = (caisseId?: number | null) => {
  const [isCaisseClosed, setIsCaisseClosed] = useState(false)
  const [isLoading, setIsLoading] = useState(true)

  const checkStatus = useCallback(async () => {
    try {
      const data = await apiRequest<CaisseStatus>('GET', '/clotures/caisse-status', {
        params: caisseId ? { caisse_id: caisseId } : undefined,
      })
      setIsCaisseClosed(!data?.est_ouverte)
    } catch (error) {
      setIsCaisseClosed(false)
    } finally {
      setIsLoading(false)
    }
  }, [caisseId])

  useEffect(() => {
    checkStatus()
    const handleUpdate = () => checkStatus()
    window.addEventListener('cash-closure-updated', handleUpdate)
    return () => window.removeEventListener('cash-closure-updated', handleUpdate)
  }, [checkStatus])

  return { isCaisseClosed, isLoading, checkStatus }
}

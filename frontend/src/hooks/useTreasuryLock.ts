import { useCallback, useEffect, useState } from 'react'
import { getCaisseStatus } from '../api/caisse'

// « Caisse verrouillée » = caisse non ouverte (Modèle B, sessions ouverture/
// clôture). Remplace l'ancien verrou par journée. Sans `caisseId` : la caisse
// par défaut.
export const useTreasuryLock = (caisseId?: number | null) => {
  const [isCaisseClosed, setIsCaisseClosed] = useState(false)
  const [isLoading, setIsLoading] = useState(true)

  const checkStatus = useCallback(async () => {
    try {
      // Même appel que le bandeau de session : partagé, pas doublé.
      const data = await getCaisseStatus(caisseId)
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

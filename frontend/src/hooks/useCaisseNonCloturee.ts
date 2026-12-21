import { useEffect, useState } from 'react'
import { getCaisseStatus } from '../api/caisse'

/** Au-delà de ce délai sans clôture, la caisse ouverte est signalée en rouge (clignotant). */
export const SEUIL_ALERTE_HEURES = 72

/** Heures écoulées depuis l'ouverture ; 0 sans date. */
export function heuresDepuis(ouverteLe: string | null | undefined, maintenant: number): number {
  return ouverteLe ? (maintenant - new Date(ouverteLe).getTime()) / 3_600_000 : 0
}

/** L'heure courante, relue chaque minute : le seuil se franchit sans recharger la page. */
export function useMaintenant(): number {
  const [maintenant, setMaintenant] = useState(() => Date.now())
  useEffect(() => {
    const minuterie = window.setInterval(() => setMaintenant(Date.now()), 60_000)
    return () => window.clearInterval(minuterie)
  }, [])
  return maintenant
}

/**
 * Vrai quand la caisse est ouverte depuis plus de 72 h sans clôture. Relu à chaque
 * ouverture ou clôture (« cash-closure-updated »). Sans caisse précise : faux.
 */
export function useCaisseNonCloturee(caisseId: number | null | undefined): boolean {
  const [ouverteLe, setOuverteLe] = useState<string | null>(null)
  const maintenant = useMaintenant()

  useEffect(() => {
    if (!caisseId) {
      setOuverteLe(null)
      return
    }
    let actif = true
    const charger = () => {
      getCaisseStatus(caisseId)
        .then((s) => { if (actif) setOuverteLe(s.est_ouverte ? s.ouverte_le : null) })
        .catch(() => { if (actif) setOuverteLe(null) })
    }
    charger()
    window.addEventListener('cash-closure-updated', charger)
    return () => {
      actif = false
      window.removeEventListener('cash-closure-updated', charger)
    }
  }, [caisseId])

  return heuresDepuis(ouverteLe, maintenant) >= SEUIL_ALERTE_HEURES
}

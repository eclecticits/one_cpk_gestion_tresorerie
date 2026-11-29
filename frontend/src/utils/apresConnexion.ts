/**
 * Marque la page ouverte juste après la connexion. Si elle se révèle
 * interdite (lien ancien, onglet rouvert, droit retiré entre-temps), on
 * conduit l'utilisateur à son module d'accueil plutôt qu'à un refus. La
 * marque ne vit que sur cette entrée d'historique : la page suivante est
 * jugée normalement.
 */
export const APRES_CONNEXION = { apresConnexion: true } as const

export function estApresConnexion(state: unknown): boolean {
  return Boolean((state as { apresConnexion?: unknown } | null)?.apresConnexion)
}

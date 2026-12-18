// Stage professionnel des stagiaires experts-comptables : partagé par la liste
// des stagiaires (trésorerie) et la vue Stagiaire du Tableau.

// Même calcul que le serveur (_annee_stage_conditions) : années révolues
// depuis le début du stage, au terme à partir de DUREE_STAGE_ANNEES.
export const DUREE_STAGE_ANNEES = 3

export const anneeDeStage = (debut?: string | null): { label: string; terme: boolean } | null => {
  if (!debut) return null
  const [annee, mois, jour] = debut.split('-').map(Number)
  if (!annee || !mois || !jour) return null
  const today = new Date()
  let revolues = today.getFullYear() - annee
  if (today.getMonth() + 1 < mois || (today.getMonth() + 1 === mois && today.getDate() < jour)) revolues -= 1
  if (revolues < 0) return { label: 'À venir', terme: false }
  if (revolues >= DUREE_STAGE_ANNEES) return { label: 'Au terme', terme: true }
  return { label: revolues === 0 ? '1re année' : `${revolues + 1}e année`, terme: false }
}

export const formatDateCourte = (iso?: string | null): string => {
  if (!iso) return '-'
  const [annee, mois, jour] = iso.split('-')
  return annee && mois && jour ? `${jour}/${mois}/${annee}` : iso
}

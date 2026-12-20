import { QueryClient } from '@tanstack/react-query'

/** Le client React Query de l'application : un seul, partagé par les écrans et les caches. */
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
})

/**
 * Données relues par chaque écran de la trésorerie (caisses, comptes, services, projets,
 * paramètres d'impression, état de la caisse). Deux composants qui les demandent au
 * même instant n'envoient qu'un appel.
 *
 * Elles ne sont gardées que tant que le canal temps réel est ouvert (`lib/tempsReel`) :
 * toute écriture, de cet utilisateur ou d'un autre, en est annoncée et les oublie
 * aussitôt. Canal fermé, rien n'est gardé : chaque écran relit le serveur. Une
 * modification faite par un autre utilisateur apparaît donc d'office.
 *
 * Les postes budgétaires n'y sont pas : leur disponible change à chaque opération.
 */
const REFERENTIELS = {
  caisses: { chemins: ['/caisses', '/transferts-internes'], duree: 10 * 60_000 },
  comptes: { chemins: ['/comptes-bancaires', '/banques'], duree: 10 * 60_000 },
  services: { chemins: ['/services'], duree: 10 * 60_000 },
  projets: { chemins: ['/projets-activites'], duree: 10 * 60_000 },
  impression: { chemins: ['/admin/print-settings', '/print-settings'], duree: 10 * 60_000 },
  etatCaisse: { chemins: ['/clotures', '/caisses'], duree: 10 * 60_000 },
  // Changent aussi hors de l'application (console d'abonnement) ou par simple lecture :
  // gardés quelques secondes seulement, le temps de partager l'appel.
  abonnement: { chemins: ['/billing'], duree: 15_000 },
  alertesAValider: { chemins: [], duree: 10_000 },
} as const

export type Referentiel = keyof typeof REFERENTIELS

let tempsReelOuvert = false

/** Le canal temps réel s'ouvre ou se ferme. Fermé, des avis ont pu se perdre : tout est oublié. */
export function signalerTempsReel(ouvert: boolean): void {
  if (tempsReelOuvert && !ouvert) oublierTout()
  tempsReelOuvert = ouvert
}

export function tempsReelEstOuvert(): boolean {
  return tempsReelOuvert
}

export function enCacheReferentiel<T>(referentiel: Referentiel, params: unknown, charger: () => Promise<T>): Promise<T> {
  const { duree } = REFERENTIELS[referentiel]
  // Les durées courtes valent toujours ; les longues, seulement canal ouvert.
  const garde = duree <= 15_000 || tempsReelOuvert ? duree : 0
  return queryClient.fetchQuery({
    queryKey: ['referentiel', referentiel, params ?? null],
    queryFn: charger,
    staleTime: garde,
  })
}

/** Une écriture (d'ici ou annoncée par le canal) : les données qu'elle touche sont oubliées. */
export function invaliderReferentielsTouches(method: string, chemin: string): void {
  if (method === 'GET') return
  for (const [referentiel, { chemins }] of Object.entries(REFERENTIELS)) {
    if ((chemins as readonly string[]).some(prefixe => chemin === prefixe || chemin.startsWith(`${prefixe}/`) || chemin.startsWith(`${prefixe}?`))) {
      void queryClient.invalidateQueries({ queryKey: ['referentiel', referentiel] })
    }
  }
}

export function oublierTout(): void {
  void queryClient.invalidateQueries({ queryKey: ['referentiel'] })
}

import { useQuery, type UseQueryResult } from '@tanstack/react-query'
import { useCallback } from 'react'
import { ApiError } from '../../lib/apiClient'
import { queryClient } from '../../lib/queryClient'
import { jouer } from '../../lib/sons'
import { useNotification } from '../../contexts/NotificationContext'
import { lire, type Lecteur, type Situation } from '../../api/bibliotheque'

/**
 * Lecture d'une ressource du module. La clé commence par « bibliotheque » : le canal temps
 * réel la relit donc dès qu'un collègue écrit. Rien n'est tenu pour frais à l'ouverture d'un écran.
 */
export function useBiblio<T>(
  chemin: string, params: Record<string, unknown> = {}, options: { actif?: boolean; intervalle?: number } = {},
): UseQueryResult<T> {
  return useQuery<T>({
    queryKey: ['bibliotheque', chemin, params],
    queryFn: () => lire<T>(chemin, params),
    staleTime: 0,
    refetchOnWindowFocus: true,
    // Pendant une frappe ou un changement de page, la liste précédente reste affichée.
    placeholderData: (precedente, requete) => (requete?.queryKey[1] === chemin ? precedente : undefined),
    enabled: options.actif ?? true,
    refetchInterval: options.intervalle,
  })
}

/** Après une écriture : tout ce que le module affiche se relit. */
export const relire = () => queryClient.invalidateQueries({ queryKey: ['bibliotheque'] })

const CHAMPS: Record<string, string> = {
  titre: 'Titre', auteurs: 'Auteurs', annee: 'Année', isbn13: 'ISBN', email: 'E-mail', telephone: 'Téléphone', nom: 'Nom',
  prix: 'Prix', cote: 'Cote', url_publique: 'Adresse publique', lien: 'Lien', code: 'Code', libelle: 'Libellé',
  derogation_motif: 'Motif', langue: 'Langue', domaine_id: 'Domaine', devise: 'Devise',
}

/** Message lisible : règle du serveur, ou champ refusé par son nom. */
export function messageErreur(erreur: unknown): string {
  if (erreur instanceof ApiError && Array.isArray(erreur.payload?.detail)) {
    return erreur.payload.detail
      .map((e: { loc?: unknown[]; msg?: string }) => {
        const metier = e.msg?.match(/^Value error, (.*)$/s)?.[1]
        const champ = String(e.loc?.[1] ?? '')
        return metier ?? `${CHAMPS[champ] ?? 'Un champ'} : valeur invalide.`
      })
      .join(' ')
  }
  return erreur instanceof Error ? erreur.message : 'Une erreur est survenue. Réessayez.'
}

export const blocagesDe = (erreur: unknown): Situation[] =>
  erreur instanceof ApiError ? erreur.payload?.detail?.blocages ?? [] : []

export const codeErreur = (erreur: unknown): string | undefined =>
  erreur instanceof ApiError ? erreur.payload?.detail?.code : undefined

/** Lance une écriture, annonce le résultat, relit les listes. Rend `undefined` en cas d'échec. */
export function useAction() {
  const { showSuccess, showError } = useNotification()
  return useCallback(
    async <T,>(action: () => Promise<T>, succes?: string): Promise<{ valeur: T } | undefined> => {
      try {
        const valeur = await action()
        void relire()
        if (succes) showSuccess('Bibliothèque', succes)
        return { valeur }
      } catch (erreur) {
        showError('Bibliothèque', messageErreur(erreur))
        return undefined
      }
    },
    [showSuccess, showError],
  )
}

/** Le même signal, clair pour une réussite, grave pour un refus : on les distingue sans regarder l'écran. */
export const sonner = (reussite: boolean) => jouer('aValider', reussite ? 1.25 : 0.55)

// ── Dates : toujours à l'heure de Kinshasa, celle des échéances ───────────────

const FUSEAU = 'Africa/Kinshasa'
export const jour = (iso: string | null | undefined) =>
  iso
    ? new Date(iso.length === 10 ? `${iso}T12:00:00Z` : iso).toLocaleDateString('fr-FR', { timeZone: FUSEAU })
    : ''
export const jourHeure = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString('fr-FR', { timeZone: FUSEAU, dateStyle: 'short', timeStyle: 'short' }) : ''
/** Date du jour, au format des champs `date`. */
export const aujourdhui = () => new Date().toLocaleDateString('en-CA', { timeZone: FUSEAU })

// ── Libellés ─────────────────────────────────────────────────────────────────

export type Ton = 'bon' | 'alerte' | 'danger' | 'info' | 'neutre'

export const DISPONIBILITES: Record<string, [string, Ton]> = {
  DISPONIBLE: ['Disponible', 'bon'], PRETE: ['Prêté', 'info'], RESERVE: ['Mis de côté', 'alerte'],
  SUR_PLACE: ['Sur place uniquement', 'neutre'], EN_REPARATION: ['En réparation', 'alerte'], PERDU: ['Perdu', 'danger'],
  RETIRE: ['Retiré du fonds', 'neutre'], ELECTRONIQUE: ['Livre électronique', 'info'], INDISPONIBLE: ['Indisponible', 'neutre'],
}
export const STATUTS_PRET: Record<string, [string, Ton]> = {
  EN_COURS: ['En cours', 'info'], RENDU: ['Rendu', 'bon'], LITIGE: ['En litige', 'alerte'], PERDU: ['Perdu', 'danger'],
}
export const STATUTS_RESERVATION: Record<string, [string, Ton]> = {
  EN_ATTENTE: ['En attente', 'neutre'], DISPONIBLE: ['À retirer', 'alerte'], HONOREE: ['Honorée', 'bon'],
  EXPIREE: ['Expirée', 'neutre'], ANNULEE: ['Annulée', 'neutre'],
}
export const PROFILS: Record<string, string> = { EXPERT: 'Expert-comptable', STAGIAIRE: 'Stagiaire', IMPETRANT: 'Impétrant' }
export const TYPES: Record<string, string> = {
  STANDARD: 'Livre', REFERENCE: 'Référence (sur place)', REVUE: 'Revue',
}
export const ETATS: Record<string, string> = { NEUF: 'Neuf', BON: 'Bon', USAGE: 'Usagé', ABIME: 'Abîmé' }
export const ORIGINES: Record<string, string> = { ACHAT: 'Achat', DON: 'Don', AUTRE: 'Autre' }
export const MOTIFS_RETRAIT: Record<string, string> = {
  ABIME: 'Trop abîmé', OBSOLETE: 'Contenu dépassé', DOUBLE: 'En double', DON: 'Donné', PERTE_CONFIRMEE: 'Perte confirmée',
}
export const MOTIFS_VISITE: Record<string, string> = {
  LECTURE: 'Lecture sur place', EMPRUNT: 'Emprunt', RETOUR: 'Retour', ORDINATEUR: 'Ordinateur', AUTRE: 'Autre',
}
export const RESULTATS: Record<string, [string, Ton]> = {
  PRESENT: ['Présent', 'bon'], MAL_RANGE: ['Mal rangé', 'alerte'], PRETE_PRESENT: ['Prêté mais en rayon', 'alerte'],
  RETROUVE: ['Retrouvé', 'info'], HORS_PERIMETRE: ['Hors périmètre', 'neutre'], EN_PRET: ['En prêt', 'info'],
  MANQUANT: ['Manquant', 'danger'], CODE_INCONNU: ['Code inconnu', 'danger'],
}
export const DECISIONS: Record<string, string> = {
  DEPLACER: 'Remis à sa place', CORRIGER_EMPLACEMENT: "Corriger l'emplacement", ENREGISTRER_RETOUR: 'Enregistrer le retour',
  REMETTRE_EN_SERVICE: 'Remettre en service', VERIFIER: 'Vérifié', RECHERCHER: 'À rechercher',
  DECLARER_PERDU: 'Déclarer perdu', REETIQUETER: 'À réétiqueter', CATALOGUER: 'À cataloguer',
}

export const designation = (l: Lecteur) => (l.numero_ordre ? `${l.nom} (${l.numero_ordre})` : l.nom)
export const auteurs = (liste: string[]) => liste.join(' ; ')
export const pluriel = (n: number, mot: string, plusieurs = `${mot}s`) => `${n.toLocaleString('fr-FR')} ${n > 1 ? plusieurs : mot}`

import { API_BASE_URL, ApiError, apiRequest, getAuthHeaders } from '../lib/apiClient'

const BASE = '/bibliotheque'

// ── Types ────────────────────────────────────────────────────────────────────

export interface Page<T> { items: T[]; total: number }

export type Profil = 'EXPERT' | 'STAGIAIRE' | 'IMPETRANT'
export type TypeOuvrage = 'STANDARD' | 'REFERENCE' | 'REVUE'
export type Etat = 'NEUF' | 'BON' | 'USAGE' | 'ABIME'
export type StatutPret = 'EN_COURS' | 'RENDU' | 'LITIGE' | 'PERDU'
export type StatutReservation = 'EN_ATTENTE' | 'DISPONIBLE' | 'HONOREE' | 'EXPIREE' | 'ANNULEE'
export type MotifVisite = 'LECTURE' | 'EMPRUNT' | 'RETOUR' | 'ORDINATEUR' | 'AUTRE'

export interface Stats {
  livres_sortis: number; en_retard: number; reservations_a_servir: number; visites_du_jour: number; visites_a_verifier: number
  ouvrages: number; exemplaires: number; en_service: number; en_reparation: number; perdus: number; retires: number
  sans_emplacement: number; domaines: { id: number; code: string; libelle: string; ouvrages: number }[]
}

export interface Exemplaire {
  id: number; ouvrage_id: number; code_inventaire: string; jeton: string; cote: string; emplacement_id: number | null
  emplacement: string | null; statut: string; disponibilite: string; etat: Etat; pret_autorise: boolean; origine: string
  date_acquisition: string | null; prix: string | null; devise: string; vu_le: string | null; motif_retrait: string | null
  retire_le: string | null
}

export interface OuvrageResume {
  id: number; titre: string; sous_titre: string | null; auteurs: string[]; editeur: string | null; annee: number | null
  isbn13: string | null; domaine_id: number; domaine: string; type_ouvrage: TypeOuvrage; format: 'PAPIER' | 'ELECTRONIQUE'
  couverture: string | null; cote: string | null; emplacement: string | null; disponibilite: string; nb_exemplaires: number
  nb_disponibles: number
}

export interface Ouvrage extends OuvrageResume {
  edition: string | null; langue: string; mots_cles: string[]; resume: string | null; poste_lecture: string | null
  logiciel: string | null; nb_licences: number | null; lien: string | null; source_notice: string; cote_proposee: string
  exemplaires: Exemplaire[]
}

export interface OuvrageProche { id: number; titre: string; auteurs: string[]; annee: number | null }
export interface Verification { isbn13: string | null; existant: OuvrageProche | null; proches: OuvrageProche[] }

export interface Notice {
  source: 'BNF' | 'OPEN_LIBRARY'; titre: string; sous_titre: string | null; auteurs: string[]; editeur: string | null
  annee: number | null; edition: string | null; langue: string; mots_cles: string[]; resume: string | null
}
export interface ReponseNotice { isbn13: string; trouve: boolean; indisponible: boolean; notice: Notice | null }

export interface Domaine { id: number; code: string; libelle: string; dewey: string | null; ordre: number; actif: boolean }
export interface Emplacement {
  id: number; armoire: string; etagere: string; position: string; description: string | null; libelle: string; exemplaires: number
}

export interface Lecteur {
  id: number | null; expert_id: string | null; profil: Profil; nom: string; numero_ordre: string | null; email: string | null
  telephone: string | null; suspendu_jusqu_au: string | null; motif_suspension: string | null; suspendu: boolean
  anonyme: boolean; prets_ouverts: number; retards: number
}

export interface Situation {
  code: string; effet: 'DEFINITIF' | 'A_RETROUVER' | 'DEROGEABLE' | 'AVERTISSEMENT'; message: string
  exemplaire_id: number | null; pret_id: number | null
}
export interface Evaluation {
  lecteur: Lecteur
  livres: { exemplaire_id: number; code_inventaire: string; titre: string; cote: string; etat: Etat; echeance: string }[]
  situations: Situation[]; accorde: boolean; derogation_possible: boolean
}

export interface DossierPerte {
  mode_reglement: string | null; montant: string | null; devise: string; reference_recu: string | null; clos_le: string | null
}
export interface Pret {
  id: number; numero_bon: string; statut: StatutPret; exemplaire_id: number; ouvrage_id: number; code_inventaire: string
  titre: string; cote: string; emplacement: string | null; lecteur: Lecteur; sorti_le: string; echeance: string
  rendu_le: string | null; en_retard: boolean; jours_de_retard: number; etat_sortie: Etat; etat_retour: Etat | null
  observations: string | null; nb_prolongations: number; derogation_motif: string | null; dossier_perte: DossierPerte | null
}
export interface Bon { numero_bon: string; prets: Pret[] }

export interface Retour {
  situation: 'RENDU' | 'LITIGE' | 'RETROUVE' | 'NON_PRETE' | 'RETIRE'; message: string; exemplaire_id: number
  code_inventaire: string; titre: string; cote: string; emplacement: string | null; pret: Pret | null; reserve_pour: string | null
}

export interface Reservation {
  id: number; ouvrage_id: number; titre: string; lecteur: Lecteur; statut: StatutReservation; rang: number | null
  code_inventaire: string | null; emplacement: string | null; disponible_le: string | null; expire_le: string | null
  created_at: string
}

export interface Visite {
  id: number; lecteur: Lecteur | null; identifiant_saisi: string | null; motif: MotifVisite; source: string
  visite_le: string; a_verifier: boolean
}

export interface Regle {
  profil: Profil | null; type_ouvrage: TypeOuvrage | null; max_prets: number; duree_jours: number
  max_prolongations: number; max_reservations: number
}
export interface Fermeture { id: number; du: string; au: string; motif: string | null }
export interface Reglages {
  slug: string; url_publique: string | null; prochain_numero: number; jours_ouverture: number[]
  delai_reservation_jours: number; rappels: { avant: number[]; apres: number[] }; conservation_mois: number
  visites_publiques: boolean; annees_sans_pret: number
}

export interface ImportResume {
  id: number; nom_fichier: string; statut: 'APERCU' | 'CONFIRME' | 'ANNULE'; created_at: string; confirme_le: string | null
  annule_le: string | null; nouveaux: number; ajoutes: number; doublons: number; erreurs: number; exemplaires: number
}
export interface LigneImport {
  ligne: number; titre: string; statut: 'NOUVEAU' | 'EXEMPLAIRE_AJOUTE' | 'DOUBLON' | 'ERREUR'; motif: string
  nb_exemplaires: number | null; ouvrage_id: number | null
}
export interface Import extends ImportResume { lignes: LigneImport[] }

export interface ExemplaireEtiquette {
  id: number; code_inventaire: string; cote: string; titre: string; emplacement: string | null; created_at: string
}

export interface Indicateurs {
  du: string; au: string; par_mois: { mois: string; prets: number; visites: number }[]; prets: number; visites: number
  consultations: number; lecteurs_actifs: number; lecteurs_actifs_partiel: boolean; exemplaires_empruntables: number
  rotation: number | null; part_fonds_sorti: number | null; retours: number; part_retours_en_retard: number | null
  plus_demandes: { id: number; titre: string; demandes: number }[]
  jamais_utilises: { id: number; titre: string; annee: number | null }[]; nb_jamais_utilises: number
}
export interface ARetirer {
  exemplaire: Exemplaire; titre: string; annee: number | null; motifs: string[]; dernier_usage: string | null
}

export type Resultat =
  | 'PRESENT' | 'MAL_RANGE' | 'PRETE_PRESENT' | 'RETROUVE' | 'HORS_PERIMETRE' | 'EN_PRET' | 'MANQUANT' | 'CODE_INCONNU'
export interface Recolement {
  id: number; libelle: string; perimetre: Record<string, unknown>; statut: 'OUVERT' | 'CLOS'; ouvert_le: string
  clos_le: string | null; compte: Partial<Record<Resultat, number>>
}
export interface LigneRecolement {
  id: number; exemplaire_id: number | null; code: string; titre: string | null; attendu: boolean
  emplacement_attendu: string | null; emplacement_scanne: string | null; resultat: Resultat; decision: string | null
  decisions_possibles: string[]; scanne_le: string | null
}

export interface LigneJournal {
  id: number; action: string; target_type: string | null; target_id: string | null; utilisateur: string | null
  details: Record<string, unknown> | null; created_at: string
}

export interface OuvragePublic {
  id?: number; titre: string; auteurs: string[]; editeur: string | null; annee: number | null; domaine: string
  resume: string | null; couverture: string | null; cote: string | null; emplacement: string | null; disponibilite: string
}
export interface Salle { nom: string; visites_ouvertes: boolean; conservation_mois: number; contact: string | null }

// ── Appels ───────────────────────────────────────────────────────────────────

type Params = Record<string, unknown>

/** Un filtre vide ne part pas : `?domaine_id=` serait refusé. */
function propres(params: Params): Params {
  return Object.fromEntries(Object.entries(params).filter(([, v]) => v !== '' && v !== null && v !== undefined && v !== false))
}

export const lire = <T>(chemin: string, params: Params = {}) =>
  apiRequest<T>('GET', `${BASE}${chemin}`, { params: propres(params) })
export const creer = <T>(chemin: string, corps: unknown = {}) => apiRequest<T>('POST', `${BASE}${chemin}`, { body: corps })
export const modifier = <T>(chemin: string, corps: unknown) => apiRequest<T>('PATCH', `${BASE}${chemin}`, { body: corps })
export const remplacer = <T>(chemin: string, corps: unknown) => apiRequest<T>('PUT', `${BASE}${chemin}`, { body: corps })
export const supprimer = (chemin: string) => apiRequest<void>('DELETE', `${BASE}${chemin}`)
export const envoyerFichier = <T>(chemin: string, fichier: File) => {
  const corps = new FormData()
  corps.append('fichier', fichier)
  return apiRequest<T>('POST', `${BASE}${chemin}`, { body: corps })
}

export const lirePublic = <T>(chemin: string, params: Params = {}) =>
  apiRequest<T>('GET', `/public${BASE}${chemin}`, { params: propres(params) })
export const signalerVisite = (slug: string, corps: { identifiant: string; motif: MotifVisite }) =>
  apiRequest<{ message: string }>('POST', `/public${BASE}/${encodeURIComponent(slug)}/visites`, { body: corps })

/** Adresse d'une couverture : route publique, donc utilisable dans une balise `img`. */
export const adresseCouverture = (chemin: string) => `${API_BASE_URL.replace(/\/+$/, '')}${chemin}`

/** PDF ou classeur : ouvert dans un onglet, ou enregistré sous `nom`. */
export async function obtenirFichier(chemin: string, options: { corps?: unknown; params?: Params; nom?: string } = {}): Promise<void> {
  // L'onglet s'ouvre pendant le clic : après l'attente du serveur, le navigateur le bloquerait.
  const onglet = options.nom ? null : window.open('', '_blank')
  try {
    // Renouvelle au besoin un jeton expiré : `fetch` seul échouerait en 401.
    await apiRequest('GET', '/auth/me')
    const requete = new URLSearchParams(Object.entries(propres(options.params ?? {})).map(([k, v]) => [k, String(v)]))
    const suffixe = requete.toString()
    const reponse = await fetch(`${API_BASE_URL.replace(/\/+$/, '')}${BASE}${chemin}${suffixe ? `?${suffixe}` : ''}`, {
      method: options.corps ? 'POST' : 'GET',
      headers: { ...getAuthHeaders(), ...(options.corps ? { 'Content-Type': 'application/json' } : {}) },
      body: options.corps ? JSON.stringify(options.corps) : undefined,
      credentials: 'include',
      cache: 'no-store',
    })
    if (!reponse.ok) {
      const payload = await reponse.json().catch(() => null)
      throw new ApiError(payload?.detail?.message ?? "Le document n'a pas pu être préparé.", reponse.status, payload)
    }
    const adresse = URL.createObjectURL(await reponse.blob())
    if (onglet) {
      onglet.location.href = adresse
    } else {
      const lien = document.createElement('a')
      lien.href = adresse
      lien.download = options.nom ?? 'bibliotheque.pdf'
      document.body.appendChild(lien)
      lien.click()
      lien.remove()
    }
    window.setTimeout(() => URL.revokeObjectURL(adresse), 60_000)
  } catch (erreur) {
    onglet?.close()
    throw erreur
  }
}

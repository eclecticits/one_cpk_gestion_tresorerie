/** Saisie d'une fiche du référentiel des experts : partagée par la page des experts et les notes de débit. */

export type ExpertCategoryFilter = '' | 'SEC' | 'En Cabinet' | 'Indépendant' | 'Salarié' | 'Stagiaire'

// Les 26 provinces : une liste fermée évite qu'une faute de frappe crée une
// province de plus dans le filtre.
export const PROVINCES = [
  'Bas-Uele', 'Équateur', 'Haut-Katanga', 'Haut-Lomami', 'Haut-Uele', 'Ituri', 'Kasaï', 'Kasaï-Central',
  'Kasaï-Oriental', 'Kinshasa', 'Kongo-Central', 'Kwango', 'Kwilu', 'Lomami', 'Lualaba', 'Mai-Ndombe',
  'Maniema', 'Mongala', 'Nord-Kivu', 'Nord-Ubangi', 'Sankuru', 'Sud-Kivu', 'Sud-Ubangi', 'Tanganyika',
  'Tshopo', 'Tshuapa',
]

export type ExpertFormValues = {
  numero_ordre: string
  nom_denomination: string
  categorie: ExpertCategoryFilter
  sexe: string
  province_attache: string
  email: string
  telephone: string
  nif: string
  cabinet_attache: string
  nom_employeur: string
  raison_sociale: string
  associe_gerant: string
  maitre_stage: string
  cabinet_stage: string
  // AAAA-MM-JJ, valeur d'un <input type="date">
  date_debut_stage: string
}

export const emptyFormValues: ExpertFormValues = {
  numero_ordre: '',
  nom_denomination: '',
  categorie: '',
  sexe: '',
  province_attache: '',
  email: '',
  telephone: '',
  nif: '',
  cabinet_attache: '',
  nom_employeur: '',
  raison_sociale: '',
  associe_gerant: '',
  maitre_stage: '',
  cabinet_stage: '',
  date_debut_stage: '',
}

// Le classement que l'import Excel attribue à chaque catégorie.
export const classementDeCategorie = (categorie: ExpertCategoryFilter) => {
  if (categorie === 'SEC') {
    return { type_ec: 'SEC', categorie_personne: 'Personne Morale', statut_professionnel: 'Cabinet' }
  }
  return { type_ec: 'EC', categorie_personne: 'Personne Physique', statut_professionnel: categorie }
}

// Seuls les champs de la catégorie partent : les autres ne s'affichent pas.
export const champsDeCategorie = (values: ExpertFormValues): Record<string, string | null> => {
  const texte = (value: string) => value.trim() || null
  if (values.categorie === 'Stagiaire') {
    return {
      maitre_stage: texte(values.maitre_stage),
      cabinet_stage: texte(values.cabinet_stage),
      date_debut_stage: values.date_debut_stage || null,
    }
  }
  if (values.categorie === 'SEC') {
    return { raison_sociale: texte(values.raison_sociale), associe_gerant: texte(values.associe_gerant) }
  }
  if (values.categorie === 'En Cabinet') return { cabinet_attache: texte(values.cabinet_attache) }
  if (values.categorie === 'Indépendant') return { nif: texte(values.nif) }
  if (values.categorie === 'Salarié') return { nom_employeur: texte(values.nom_employeur) }
  return {}
}

// Mêmes champs obligatoires que l'import et que le changement de catégorie.
export const champManquantAjout = (values: ExpertFormValues): string | null => {
  if (!values.categorie) return 'la catégorie'
  if (!values.numero_ordre.trim()) return "le numéro d'ordre"
  if (!values.nom_denomination.trim()) return 'le nom / dénomination'
  if (values.categorie === 'SEC' && !values.raison_sociale.trim()) return 'la raison sociale'
  if (values.categorie === 'SEC' && !values.associe_gerant.trim()) return "l'associé gérant"
  if (values.categorie === 'En Cabinet' && !values.cabinet_attache.trim()) return "le cabinet d'attache"
  if (values.categorie === 'Indépendant' && !values.nif.trim()) return 'le NIF'
  if (values.categorie === 'Salarié' && !values.nom_employeur.trim()) return "le nom de l'employeur"
  return null
}

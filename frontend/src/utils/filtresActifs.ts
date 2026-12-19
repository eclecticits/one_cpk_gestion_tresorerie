// Un filtre qui n'est plus à sa valeur par défaut se colore, pour rappeler à
// l'utilisateur que la liste affichée est restreinte.
//
// Les écrans construisent chacun leurs filtres : plutôt que de toucher à chaque
// page, ce module repère les champs placés dans une zone de filtres (une classe
// qui contient « filt » ou « toolbar » : `filterGroup`, `filtres`, `toolbar`…)
// et pose `data-filtre-actif` sur ceux qui ont quitté leur valeur par défaut.
// Le style est dans `index.css`.
//
// La valeur par défaut est celle que la page a mise d'elle-même. Tant que
// l'utilisateur n'a pas touché au champ, chaque nouvelle valeur venue de la page
// (exercice chargé après coup, par exemple) devient la valeur par défaut. Dès
// qu'il y touche, elle est figée : un bouton « Réinitialiser » qui y revient
// efface donc la couleur.
//
// Un champ peut déclarer sa valeur « tous » avec `data-filtre-tous` : il se
// colore alors dès qu'il restreint la liste, y compris à sa valeur par défaut,
// et seulement « Tous » / « Toutes » le laisse sans couleur.

const ZONE_FILTRES = /filt|toolbar/i
const PROFONDEUR_MAX = 6
const TYPES_IGNORES = new Set(['button', 'submit', 'reset', 'hidden', 'file', 'image', 'password'])

type Champ = HTMLInputElement | HTMLSelectElement

interface Etat {
  defaut: string
  touche: boolean
}

const etats = new WeakMap<Champ, Etat>()

function valeur(champ: Champ): string {
  if (champ instanceof HTMLInputElement && (champ.type === 'checkbox' || champ.type === 'radio')) {
    return champ.checked ? '1' : '0'
  }
  if (champ instanceof HTMLSelectElement && champ.multiple) {
    return Array.from(champ.selectedOptions, (option) => option.value).join('\u0000')
  }
  return champ.value
}

// Le champ lui-même compte (`filterSelect`), ainsi qu'une zone qui se déclare
// avec `data-zone-filtres` quand sa classe ne le dit pas (`searchBox`…).
function dansZoneFiltres(champ: Element): boolean {
  let noeud: Element | null = champ
  for (let niveau = 0; noeud && niveau <= PROFONDEUR_MAX; niveau += 1, noeud = noeud.parentElement) {
    if (noeud.getAttribute('role') === 'dialog') return false
    if (noeud.hasAttribute('data-zone-filtres')) return true
    const classe = noeud.getAttribute('class')
    if (classe && ZONE_FILTRES.test(classe)) return true
  }
  return false
}

function estChampFiltre(element: Element): element is Champ {
  if (element instanceof HTMLSelectElement) return dansZoneFiltres(element)
  if (element instanceof HTMLInputElement) return !TYPES_IGNORES.has(element.type) && dansZoneFiltres(element)
  return false
}

function evaluer(champ: Champ): void {
  const actuelle = valeur(champ)
  let etat = etats.get(champ)
  if (!etat) {
    etat = { defaut: actuelle, touche: false }
    etats.set(champ, etat)
  } else if (!etat.touche) {
    etat.defaut = actuelle
  }
  const valeurTous = champ.getAttribute('data-filtre-tous')
  const actif = valeurTous !== null ? actuelle !== valeurTous : etat.touche && actuelle !== etat.defaut
  // Pour une case à cocher, c'est son libellé qu'on colore.
  const cible = champ instanceof HTMLInputElement && (champ.type === 'checkbox' || champ.type === 'radio')
    ? champ.closest('label') ?? champ
    : champ
  if (actif) cible.setAttribute('data-filtre-actif', 'true')
  else cible.removeAttribute('data-filtre-actif')
}

function evaluerTout(): void {
  document.querySelectorAll('select, input').forEach((element) => {
    if (estChampFiltre(element)) evaluer(element)
  })
}

let prevu = false
function planifier(): void {
  if (prevu) return
  prevu = true
  // Après le rendu de React : un « Réinitialiser » a eu le temps de remettre les valeurs.
  window.setTimeout(() => {
    prevu = false
    evaluerTout()
  }, 0)
}

function surSaisie(event: Event): void {
  const cible = event.target
  if (cible instanceof Element && estChampFiltre(cible)) {
    const etat = etats.get(cible)
    if (etat) etat.touche = true
    else etats.set(cible, { defaut: valeur(cible), touche: true })
  }
  planifier()
}

let installe = false
export function installerFiltresActifs(): void {
  if (installe || typeof document === 'undefined') return
  installe = true
  // Capture : la valeur par défaut est relevée avant que la saisie ne la change.
  document.addEventListener('focusin', (event) => {
    const cible = event.target
    if (cible instanceof Element && estChampFiltre(cible) && !etats.has(cible)) {
      etats.set(cible, { defaut: valeur(cible), touche: false })
    }
  }, true)
  document.addEventListener('input', surSaisie, true)
  document.addEventListener('change', surSaisie, true)
  document.addEventListener('click', planifier, true)
  new MutationObserver(planifier).observe(document.body, { childList: true, subtree: true })
  planifier()
}

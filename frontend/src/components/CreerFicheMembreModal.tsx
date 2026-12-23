import { useEffect, useState } from 'react'
import { AlertTriangle, ExternalLink, SearchCheck } from 'lucide-react'
import { ficheProposee, type FicheRessemblante } from '../api/notesDebit'
import { apiRequest, ApiError } from '../lib/apiClient'
import {
  champManquantAjout, champsDeCategorie, classementDeCategorie, emptyFormValues, PROVINCES,
  type ExpertCategoryFilter, type ExpertFormValues,
} from '../utils/ficheExpert'
import { ResponsiveModal } from './ResponsiveModal'
import styles from './CreerFicheMembreModal.module.css'

const TABLEAU_PUBLIC = 'https://www.onecrdc.com/lordre/tableau/'
const CATEGORIES: ExpertCategoryFilter[] = ['SEC', 'En Cabinet', 'Indépendant', 'Salarié']

/** Le champ propre à chaque catégorie, comme dans l'ajout depuis la page des experts. */
const CHAMPS_CATEGORIE: Partial<Record<ExpertCategoryFilter, Array<[keyof ExpertFormValues, string]>>> = {
  SEC: [['raison_sociale', 'Raison sociale'], ['associe_gerant', 'Associé gérant']],
  'En Cabinet': [['cabinet_attache', "Cabinet d'attache"]],
  Indépendant: [['nif', 'NIF']],
  Salarié: [['nom_employeur', "Nom de l'employeur"]],
}

/** « KINSHASA » dans un fichier, « Kinshasa » dans la liste. */
const provinceDeListe = (valeur: string) =>
  PROVINCES.find(p => p.localeCompare(valeur, 'fr', { sensitivity: 'base' }) === 0) ?? ''

/**
 * Crée la fiche d'un membre du Tableau qui n'en a pas au référentiel, pré-remplie
 * depuis le Tableau. Les fiches qui lui ressemblent sont montrées d'abord : la
 * création attend que l'auteur ait confirmé sa vérification.
 */
export default function CreerFicheMembreModal({
  numeroOrdre,
  annee,
  onClose,
  onCreee,
}: {
  numeroOrdre: string
  annee?: number
  onClose: () => void
  onCreee: (nom: string) => void
}) {
  const [valeurs, setValeurs] = useState<ExpertFormValues | null>(null)
  const [ressemblances, setRessemblances] = useState<FicheRessemblante[]>([])
  const [verifie, setVerifie] = useState(false)
  const [enCours, setEnCours] = useState(false)
  const [erreur, setErreur] = useState<string | null>(null)

  useEffect(() => {
    let actif = true
    ficheProposee(numeroOrdre, annee)
      .then(reponse => {
        if (!actif) return
        setValeurs({
          ...emptyFormValues,
          ...reponse.fiche,
          province_attache: provinceDeListe(reponse.fiche.province_attache ?? ''),
        })
        setRessemblances(reponse.ressemblances)
      })
      .catch(err => {
        if (actif) setErreur(err instanceof ApiError ? err.message : 'Impossible de préparer la fiche.')
      })
    return () => {
      actif = false
    }
  }, [numeroOrdre, annee])

  const changer = (cle: keyof ExpertFormValues, valeur: string) =>
    setValeurs(avant => (avant ? { ...avant, [cle]: valeur } : avant))

  const creer = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!valeurs || !verifie || enCours) return
    const manquant = champManquantAjout(valeurs)
    if (manquant) {
      setErreur(`Renseignez ${manquant}.`)
      return
    }
    setEnCours(true)
    setErreur(null)
    try {
      await apiRequest('POST', '/experts-comptables', {
        numero_ordre: valeurs.numero_ordre.trim(),
        nom_denomination: valeurs.nom_denomination.trim(),
        ...classementDeCategorie(valeurs.categorie),
        ...champsDeCategorie(valeurs),
        email: valeurs.email.trim() || null,
        telephone: valeurs.telephone.trim() || null,
        province_attache: valeurs.province_attache || null,
        sexe: valeurs.categorie === 'SEC' ? null : valeurs.sexe || null,
      })
      onCreee(valeurs.nom_denomination.trim())
    } catch (err) {
      setErreur(
        err instanceof ApiError
          ? err.status === 409 ? "Ce N° d'ordre a déjà une fiche au référentiel." : err.message
          : 'Impossible de créer la fiche.',
      )
      setEnCours(false)
    }
  }

  const texte = (cle: keyof ExpertFormValues, libelle: string, type = 'text') => (
    <label key={cle} className={styles.champ}>
      {libelle}
      <input type={type} value={valeurs?.[cle] ?? ''} onChange={e => changer(cle, e.target.value)} />
    </label>
  )

  return (
    <ResponsiveModal isOpen onClose={() => { if (!enCours) onClose() }} title={`Créer la fiche ${numeroOrdre}`} size="lg">
      {!valeurs ? (
        <p className={erreur ? styles.erreur : styles.attente} role={erreur ? 'alert' : 'status'}>
          {erreur ?? 'Recherche des fiches ressemblantes…'}
        </p>
      ) : (
        <form onSubmit={creer} className={styles.formulaire}>
          <section className={`${styles.verification} ${ressemblances.length ? styles.alerte : ''}`}>
            <h3>
              {ressemblances.length ? <AlertTriangle size={16} aria-hidden /> : <SearchCheck size={16} aria-hidden />}
              {ressemblances.length
                ? `À vérifier : ${ressemblances.length} fiche${ressemblances.length > 1 ? 's' : ''} ressemblante${ressemblances.length > 1 ? 's' : ''}`
                : 'Aucune fiche ressemblante trouvée'}
            </h3>
            {ressemblances.length > 0 && (
              <ul>
                {ressemblances.map(fiche => (
                  <li key={fiche.id}>
                    <strong>{fiche.numero_ordre}</strong> {fiche.nom}
                    <small>
                      {[fiche.statut_professionnel, fiche.active ? null : 'fiche inactive', ...fiche.raisons].filter(Boolean).join(' · ')}
                    </small>
                  </li>
                ))}
              </ul>
            )}
            <p>
              {ressemblances.length
                ? "Si c'est le même membre, ne créez pas de seconde fiche : c'est son N° d'ordre qu'il faut corriger, au Tableau ou au référentiel."
                : "La recherche porte sur le nom, l'e-mail, le téléphone et le NIF. Vérifiez tout de même que ce membre n'a pas changé de numéro."}{' '}
              <a href={TABLEAU_PUBLIC} target="_blank" rel="noreferrer">
                Tableau public de l'ONEC <ExternalLink size={12} aria-hidden />
              </a>
            </p>
            <label className={styles.confirmation}>
              <input type="checkbox" checked={verifie} onChange={e => setVerifie(e.target.checked)} />
              J'ai vérifié : ce membre n'a pas déjà une fiche sous un autre numéro.
            </label>
          </section>

          <div className={styles.grille}>
            <label className={styles.champ}>
              N° d'ordre
              <input value={valeurs.numero_ordre} readOnly />
            </label>
            {texte('nom_denomination', 'Nom / dénomination')}
            <label className={styles.champ}>
              Catégorie
              <select value={valeurs.categorie} onChange={e => changer('categorie', e.target.value)}>
                <option value="">Choisir</option>
                {CATEGORIES.map(c => <option key={c} value={c}>{c}</option>)}
              </select>
            </label>
            {(CHAMPS_CATEGORIE[valeurs.categorie] ?? []).map(([cle, libelle]) => texte(cle, libelle))}
            {valeurs.categorie !== 'SEC' && (
              <label className={styles.champ}>
                Sexe
                <select value={valeurs.sexe} onChange={e => changer('sexe', e.target.value)}>
                  <option value="">Non renseigné</option>
                  <option value="M">M</option>
                  <option value="F">F</option>
                </select>
              </label>
            )}
            <label className={styles.champ}>
              Province
              <select value={valeurs.province_attache} onChange={e => changer('province_attache', e.target.value)}>
                <option value="">Non renseignée</option>
                {PROVINCES.map(p => <option key={p} value={p}>{p}</option>)}
              </select>
            </label>
            {texte('email', 'E-mail')}
            {texte('telephone', 'Téléphone')}
          </div>

          {erreur && <p className={styles.erreur} role="alert">{erreur}</p>}
          <div className={styles.actions}>
            <button type="button" className={styles.secondaire} onClick={onClose} disabled={enCours}>Annuler</button>
            <button type="submit" className={styles.principal} disabled={!verifie || enCours}>
              {enCours ? 'Création…' : 'Créer la fiche'}
            </button>
          </div>
        </form>
      )}
    </ResponsiveModal>
  )
}

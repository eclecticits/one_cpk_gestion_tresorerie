import { useEffect, useRef, useState } from 'react'
import { ImageUp, RotateCcw, Save, Stamp, Signature as SignatureIcon, Trash2 } from 'lucide-react'
import {
  envoyerTableauImageSignature,
  getTableauSignature,
  lireTableauImageSignature,
  retirerTableauImageSignature,
  updateTableauSignature,
  updateTableauSignatureDisposition,
  type TableauDispositionSignature,
  type TableauImageSignature,
  type TableauSignatureEtat,
} from '../../api/tableau'
import pageStyles from '../../pages/TableauModulePage.module.css'
import styles from './TableauSignatureSceau.module.css'

const FORMATS = 'image/png,image/jpeg,image/webp'

/** Signature du président de la Commission Tableau et sceau de l'institution,
 *  apposés sur le rapport définitif ; un projet n'est jamais signé. */
export default function TableauSignatureSceau({ canEdit }: { canEdit: boolean }) {
  const [etat, setEtat] = useState<TableauSignatureEtat | null>(null)
  const [nom, setNom] = useState('')
  const [qualite, setQualite] = useState('')
  const [images, setImages] = useState<Record<TableauImageSignature, string | null>>({ signature: null, sceau: null })
  const [occupe, setOccupe] = useState<string | null>(null)
  const [erreur, setErreur] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const imagesRef = useRef(images)
  imagesRef.current = images

  const rechargerImages = async () => {
    const [signature, sceau] = await Promise.all([
      lireTableauImageSignature('signature').catch(() => null),
      lireTableauImageSignature('sceau').catch(() => null),
    ])
    for (const url of Object.values(imagesRef.current)) if (url) URL.revokeObjectURL(url)
    setImages({ signature, sceau })
  }

  const appliquer = (valeur: TableauSignatureEtat) => {
    setEtat(completerEtat(valeur))
    setNom(valeur.signataire_nom ?? '')
    setQualite(valeur.signataire_qualite ?? '')
  }

  useEffect(() => {
    getTableauSignature()
      .then(appliquer)
      .catch(err => setErreur(err instanceof Error ? err.message : 'Lecture de la signature impossible.'))
    void rechargerImages()
    return () => { for (const url of Object.values(imagesRef.current)) if (url) URL.revokeObjectURL(url) }
  }, [])

  const executer = async (cle: string, action: () => Promise<TableauSignatureEtat>, succes: string, images_ = false) => {
    setOccupe(cle)
    setErreur(null)
    setMessage(null)
    try {
      appliquer(await action())
      if (images_) await rechargerImages()
      setMessage(succes)
    } catch (err) {
      setErreur(err instanceof Error ? err.message : 'Opération impossible.')
    } finally {
      setOccupe(null)
    }
  }

  const enregistrerSignataire = () => executer(
    'signataire',
    () => updateTableauSignature({ signataire_nom: nom.trim() || null, signataire_qualite: qualite.trim() || null }),
    'Signataire enregistré.',
  )

  const envoyer = (genre: TableauImageSignature, fichier: File | undefined) => {
    if (!fichier) return
    void executer(`envoi-${genre}`, () => envoyerTableauImageSignature(genre, fichier),
      genre === 'signature' ? 'Signature enregistrée, fond retiré.' : 'Sceau enregistré.', true)
  }

  const retirer = (genre: TableauImageSignature) => {
    const texte = genre === 'signature'
      ? 'Retirer la signature ? Le rapport définitif laissera la place de signer à la main.'
      : 'Retirer le sceau propre au Tableau ? Le cachet des Paramètres d\'impression reprendra sa place, s\'il existe.'
    if (!window.confirm(texte)) return
    void executer(`retrait-${genre}`, () => retirerTableauImageSignature(genre), genre === 'signature' ? 'Signature retirée.' : 'Sceau retiré.', true)
  }

  const nomAffiche = nom.trim() || etat?.nom_calcule || ''
  const qualiteAffichee = qualite.trim() || etat?.qualite_calculee || 'Président(e)'
  const libelleSourceSceau = etat?.sceau_source === 'tableau'
    ? 'Sceau propre au Tableau.'
    : etat?.sceau_source === 'institution'
      ? 'Repris du cachet des Paramètres d\'impression.'
      : 'Aucun sceau : ni ici, ni dans les Paramètres d\'impression.'

  return (
    <section className={pageStyles.managerWorkspace}>
      <div className={pageStyles.mailToolbar}>
        <div>
          <h2 className={pageStyles.sectionTitle}>Signature et sceau</h2>
          <p className={pageStyles.sectionSubtitle}>
            Apposés sur le rapport définitif du Tableau. Un projet de rapport n'est jamais signé.
          </p>
        </div>
      </div>

      {erreur && <div className={styles.erreur} role="alert">{erreur}</div>}
      {message && <div className={styles.succes} role="status">{message}</div>}

      {!etat ? (
        !erreur && <p className={styles.aide}>Chargement…</p>
      ) : (
        <div className={styles.grille}>
          <div className={styles.colonne}>
            <div className={styles.carte}>
              <h3 className={styles.titreCarte}>Signataire</h3>
              <div className={styles.champ}>
                <span className={styles.etiquette}>Commission</span>
                <span className={styles.valeurFixe}>{etat.commission}</span>
              </div>
              <label className={styles.champ}>
                <span className={styles.etiquette}>Nom du président</span>
                <input
                  value={nom}
                  onChange={e => setNom(e.target.value)}
                  placeholder={etat.nom_calcule || 'Aucun président désigné'}
                  maxLength={200}
                  disabled={!canEdit}
                />
                <span className={styles.aide}>
                  Vide : repris de la composition de la Commission Tableau
                  {etat.nom_calcule ? ` (${etat.nom_calcule})` : ', où aucun président n\'est désigné'}.
                </span>
              </label>
              <label className={styles.champ}>
                <span className={styles.etiquette}>Qualité</span>
                <input
                  value={qualite}
                  onChange={e => setQualite(e.target.value)}
                  placeholder={etat.qualite_calculee}
                  maxLength={120}
                  list="tableau-qualites-signataire"
                  disabled={!canEdit}
                />
                <datalist id="tableau-qualites-signataire">
                  <option value="Président" />
                  <option value="Présidente" />
                  <option value="Président a.i." />
                  <option value="Présidente a.i." />
                  <option value="Vice-président" />
                  <option value="Vice-présidente" />
                </datalist>
                <span className={styles.aide}>Vide : « {etat.qualite_calculee} », accordé selon le sexe du président.</span>
              </label>
              {canEdit && (
                <button
                  type="button"
                  className={`${pageStyles.secondaryButton} ${styles.principal}`}
                  onClick={() => void enregistrerSignataire()}
                  disabled={occupe !== null}
                >
                  <Save size={15} />
                  {occupe === 'signataire' ? 'Enregistrement…' : 'Enregistrer'}
                </button>
              )}
            </div>

            <CarteImage
              titre="Signature du président"
              icone={<SignatureIcon size={16} />}
              url={images.signature}
              vide="Aucune signature : la place reste blanche pour signer à la main."
              aide="Signez à l'encre foncée sur une feuille blanche, puis photographiez ou scannez. Le fond est retiré et l'image recadrée automatiquement."
              canEdit={canEdit}
              occupe={occupe}
              genre="signature"
              retirable={etat.a_signature}
              onEnvoyer={envoyer}
              onRetirer={retirer}
            />

            <CarteImage
              titre="Sceau de l'institution"
              icone={<Stamp size={16} />}
              url={images.sceau}
              vide="Aucun sceau."
              aide={`${libelleSourceSceau} Un sceau envoyé ici ne vaut que pour le Tableau ; les autres documents gardent celui des Paramètres.`}
              canEdit={canEdit}
              occupe={occupe}
              genre="sceau"
              retirable={etat.sceau_source === 'tableau'}
              onEnvoyer={envoyer}
              onRetirer={retirer}
            />
          </div>

          <div className={styles.carte}>
            <h3 className={styles.titreCarte}>Disposition en fin de rapport</h3>
            <EditeurDisposition
              etat={etat}
              images={images}
              commission={etat.commission}
              qualite={qualiteAffichee}
              nom={nomAffiche}
              canEdit={canEdit}
              occupe={occupe}
              onEnregistrer={disposition => executer(
                'disposition',
                () => updateTableauSignatureDisposition(disposition),
                disposition ? 'Disposition enregistrée.' : 'Disposition par défaut rétablie.',
              )}
            />
          </div>
        </div>
      )}
    </section>
  )
}

function CarteImage(props: {
  titre: string
  icone: React.ReactNode
  url: string | null
  vide: string
  aide: string
  canEdit: boolean
  occupe: string | null
  genre: TableauImageSignature
  retirable: boolean
  onEnvoyer: (genre: TableauImageSignature, fichier: File | undefined) => void
  onRetirer: (genre: TableauImageSignature) => void
}) {
  const champ = useRef<HTMLInputElement>(null)
  const { genre, occupe } = props
  return (
    <div className={styles.carte}>
      <h3 className={styles.titreCarte}>{props.icone}{props.titre}</h3>
      <div className={styles.apercuImage}>
        {props.url ? <img src={props.url} alt={props.titre} /> : <span className={styles.aide}>{props.vide}</span>}
      </div>
      <p className={styles.aide}>{props.aide}</p>
      {props.canEdit && (
        <div className={styles.actions}>
          <input
            ref={champ}
            type="file"
            accept={FORMATS}
            hidden
            onChange={e => { props.onEnvoyer(genre, e.target.files?.[0]); e.target.value = '' }}
          />
          <button type="button" className={pageStyles.secondaryButton} onClick={() => champ.current?.click()} disabled={occupe !== null}>
            <ImageUp size={15} />
            {occupe === `envoi-${genre}` ? 'Envoi…' : props.retirable ? 'Remplacer' : 'Envoyer une image'}
          </button>
          {props.retirable && (
            <button type="button" className={pageStyles.secondaryButton} onClick={() => props.onRetirer(genre)} disabled={occupe !== null}>
              <Trash2 size={15} />
              {occupe === `retrait-${genre}` ? 'Retrait…' : 'Retirer'}
            </button>
          )}
        </div>
      )}
    </div>
  )
}

// Mêmes valeurs que le serveur (signature.py) : un serveur plus ancien ne les envoie pas.
const ZONE_DEFAUT = { largeur: 80, hauteur: 36 }
const LARGEURS_DEFAUT: TableauSignatureEtat['largeurs'] = { signature: { min: 15, max: 80 }, sceau: { min: 12, max: 45 } }
const DISPOSITION_DEFAUT: TableauDispositionSignature = {
  signature: { x: 52, y: 18, largeur: 50 },
  sceau: { x: 24, y: 18, largeur: 30 },
  sceau_dessus: true,
}

/** Complète une réponse incomplète plutôt que de laisser l'écran tomber. */
function completerEtat(valeur: TableauSignatureEtat): TableauSignatureEtat {
  return {
    ...valeur,
    zone: valeur.zone ?? ZONE_DEFAUT,
    largeurs: valeur.largeurs ?? LARGEURS_DEFAUT,
    disposition: valeur.disposition ?? DISPOSITION_DEFAUT,
    disposition_personnalisee: valeur.disposition_personnalisee ?? false,
  }
}

/** Pixels d'écran par millimètre de la zone de signature. */
const ECHELLE = 4.5

const arrondi = (valeur: number) => Math.round(valeur * 10) / 10
const borne = (valeur: number, min: number, max: number) => Math.min(Math.max(valeur, min), max)

/** La zone de signature à l'échelle : chaque image se fait glisser, se redimensionne,
 *  et passe dessus ou dessous l'autre. Ce qui s'affiche ici est ce que le rapport pose. */
function EditeurDisposition(props: {
  etat: TableauSignatureEtat
  images: Record<TableauImageSignature, string | null>
  commission: string
  qualite: string
  nom: string
  canEdit: boolean
  occupe: string | null
  onEnregistrer: (disposition: TableauDispositionSignature | null) => Promise<void>
}) {
  const { etat, images, canEdit } = props
  const [dispo, setDispo] = useState<TableauDispositionSignature>(etat.disposition)
  const [ratios, setRatios] = useState<Record<TableauImageSignature, number>>({ signature: 0.4, sceau: 1 })
  const glisse = useRef<{ genre: TableauImageSignature; dx: number; dy: number } | null>(null)
  const zoneRef = useRef<HTMLDivElement>(null)
  // Ne repart de l'enregistré que s'il a changé : enregistrer le nom ne défait pas un placement en cours.
  const enregistree = JSON.stringify(etat.disposition)
  useEffect(() => { setDispo(etat.disposition) }, [enregistree])

  const modifie = JSON.stringify(dispo) !== JSON.stringify(etat.disposition)
  const { largeur: zoneL, hauteur: zoneH } = etat.zone
  const genres: TableauImageSignature[] = dispo.sceau_dessus ? ['signature', 'sceau'] : ['sceau', 'signature']
  const presents = genres.filter(genre => images[genre])

  const placer = (genre: TableauImageSignature, changement: Partial<TableauDispositionSignature['signature']>) =>
    setDispo(courant => {
      const suivant = { ...courant[genre], ...changement }
      const { min, max } = etat.largeurs[genre]
      return {
        ...courant,
        [genre]: {
          x: arrondi(borne(suivant.x, 0, zoneL)),
          y: arrondi(borne(suivant.y, 0, zoneH)),
          largeur: arrondi(borne(suivant.largeur, min, max)),
        },
      }
    })

  const position = (event: React.PointerEvent) => {
    const cadre = zoneRef.current!.getBoundingClientRect()
    return { x: (event.clientX - cadre.left) / ECHELLE, y: (event.clientY - cadre.top) / ECHELLE }
  }

  const debut = (genre: TableauImageSignature) => (event: React.PointerEvent<HTMLImageElement>) => {
    if (!canEdit) return
    event.preventDefault()
    event.currentTarget.setPointerCapture(event.pointerId)
    const point = position(event)
    glisse.current = { genre, dx: point.x - dispo[genre].x, dy: point.y - dispo[genre].y }
  }
  const deplacement = (event: React.PointerEvent<HTMLImageElement>) => {
    if (!glisse.current) return
    const point = position(event)
    placer(glisse.current.genre, { x: point.x - glisse.current.dx, y: point.y - glisse.current.dy })
  }
  const fin = () => { glisse.current = null }

  // Clavier : flèches = 1 mm (Maj : 5 mm), + et - = taille.
  const clavier = (genre: TableauImageSignature) => (event: React.KeyboardEvent) => {
    if (!canEdit) return
    const pas = event.shiftKey ? 5 : 1
    const actuel = dispo[genre]
    const actions: Record<string, Partial<TableauDispositionSignature['signature']>> = {
      ArrowLeft: { x: actuel.x - pas }, ArrowRight: { x: actuel.x + pas },
      ArrowUp: { y: actuel.y - pas }, ArrowDown: { y: actuel.y + pas },
      '+': { largeur: actuel.largeur + pas }, '=': { largeur: actuel.largeur + pas }, '-': { largeur: actuel.largeur - pas },
    }
    if (actions[event.key]) {
      event.preventDefault()
      placer(genre, actions[event.key])
    }
  }

  const libelles: Record<TableauImageSignature, string> = { signature: 'Signature', sceau: 'Sceau' }

  return (
    <div className={styles.editeur}>
      <div className={styles.feuille}>
        <div className={styles.blocSignature}>
          <strong>{props.commission}</strong>
          <span>{props.qualite}</span>
          <div
            ref={zoneRef}
            className={styles.zoneDisposition}
            style={{ width: zoneL * ECHELLE, height: zoneH * ECHELLE }}
            aria-label="Zone de signature"
          >
            {presents.length === 0 && <span className={styles.zoneVide}>Envoyez une signature ou un sceau pour les placer.</span>}
            {presents.map(genre => {
              const place = dispo[genre]
              const largeur = place.largeur * ECHELLE
              const hauteur = largeur * ratios[genre]
              return (
                <img
                  key={genre}
                  src={images[genre]!}
                  alt={libelles[genre]}
                  draggable={false}
                  tabIndex={canEdit ? 0 : -1}
                  className={`${styles.elementPlace} ${canEdit ? styles.deplacable : ''}`}
                  style={{ width: largeur, left: place.x * ECHELLE - largeur / 2, top: place.y * ECHELLE - hauteur / 2 }}
                  title={canEdit ? `${libelles[genre]} : faites glisser, ou flèches et + / -` : libelles[genre]}
                  onLoad={event => {
                    const { naturalWidth, naturalHeight } = event.currentTarget
                    if (naturalWidth) setRatios(r => ({ ...r, [genre]: naturalHeight / naturalWidth }))
                  }}
                  onPointerDown={debut(genre)}
                  onPointerMove={deplacement}
                  onPointerUp={fin}
                  onPointerCancel={fin}
                  onKeyDown={clavier(genre)}
                />
              )
            })}
          </div>
          {props.nom && <strong>{props.nom}</strong>}
        </div>
      </div>

      {canEdit && presents.length > 0 && (
        <div className={styles.reglages}>
          {(['signature', 'sceau'] as const).filter(genre => images[genre]).map(genre => (
            <label key={genre} className={styles.reglageTaille}>
              <span className={styles.etiquette}>Taille {genre === 'signature' ? 'de la signature' : 'du sceau'}</span>
              <input
                type="range"
                min={etat.largeurs[genre].min}
                max={etat.largeurs[genre].max}
                step={1}
                value={dispo[genre].largeur}
                onChange={event => placer(genre, { largeur: Number(event.target.value) })}
              />
              <span className={styles.valeurTaille}>{Math.round(dispo[genre].largeur)} mm</span>
            </label>
          ))}
          {images.signature && images.sceau && (
            <label className={styles.caseDessus}>
              <input
                type="checkbox"
                checked={dispo.sceau_dessus}
                onChange={event => setDispo(courant => ({ ...courant, sceau_dessus: event.target.checked }))}
              />
              Le sceau passe par-dessus la signature
            </label>
          )}
          <div className={styles.actions}>
            <button
              type="button"
              className={`${pageStyles.secondaryButton} ${styles.principal}`}
              onClick={() => void props.onEnregistrer(dispo)}
              disabled={!modifie || props.occupe !== null}
            >
              <Save size={15} />
              {props.occupe === 'disposition' ? 'Enregistrement…' : 'Enregistrer la disposition'}
            </button>
            {modifie && (
              <button type="button" className={pageStyles.secondaryButton} onClick={() => setDispo(etat.disposition)} disabled={props.occupe !== null}>
                Annuler les changements
              </button>
            )}
            {etat.disposition_personnalisee && !modifie && (
              <button type="button" className={pageStyles.secondaryButton} onClick={() => void props.onEnregistrer(null)} disabled={props.occupe !== null}>
                <RotateCcw size={15} /> Disposition par défaut
              </button>
            )}
          </div>
        </div>
      )}
      <p className={styles.aide}>
        {canEdit
          ? 'Faites glisser la signature et le sceau dans le cadre pointillé, réglez leur taille. Le rapport complet définitif, en PDF et en Excel, reprend cette disposition.'
          : 'Disposition reprise par le rapport complet définitif, en PDF et en Excel.'}
      </p>
    </div>
  )
}

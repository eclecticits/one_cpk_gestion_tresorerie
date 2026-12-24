import { useEffect, useState } from 'react'
import { Pencil, Undo2, X } from 'lucide-react'
import {
  annulerCorrectionMembre,
  corrigerMembre,
  getCorrectionsMembre,
  type TableauSituationCorrections,
} from '../api/tableau'
import { bouton, champ, saisie } from './DeliberationMembreModal'

/** Le membre de la ligne de la base : assez pour le désigner. */
export interface MembreCorrection {
  numero_ordre: string | null
  nom: string
  categorie: string
}

const dateFr = (valeur: string | null | undefined) => (valeur ? new Date(valeur).toLocaleDateString('fr-FR') : '')
const egal = (a: string | null | undefined, b: string | null | undefined) =>
  (a ?? '').trim().replace(/\s+/g, ' ').toLocaleLowerCase('fr') === (b ?? '').trim().replace(/\s+/g, ' ').toLocaleLowerCase('fr')

/**
 * Modifier les informations d'un membre de la Base, sauf son n° d'ordre.
 *
 * La correction est rangée à part : un réimport ne l'efface pas, elle vaut pour
 * tous les exercices. Un fichier daté après elle la remplace, sauf s'il laisse
 * le champ vide. NHV, assurance, chiffre d'affaires, cotisation et statut Actif
 * ne se modifient pas ici : ils ont leurs sources et leurs actions.
 */
export default function CorrectionMembreModal({
  membre,
  exercice,
  onClose,
  onSaved,
}: {
  membre: MembreCorrection
  exercice?: string
  onClose: () => void
  onSaved: () => void
}) {
  const [situation, setSituation] = useState<TableauSituationCorrections | null>(null)
  const [valeurs, setValeurs] = useState<Record<string, string>>({})
  const [motif, setMotif] = useState('')
  const [annulation, setAnnulation] = useState<{ id: number; motif: string } | null>(null)
  const [enCours, setEnCours] = useState(false)
  const [erreur, setErreur] = useState<string | null>(null)

  useEffect(() => {
    if (!membre.numero_ordre) return
    let actif = true
    getCorrectionsMembre(membre.numero_ordre, exercice)
      .then(donnees => {
        if (!actif) return
        setSituation(donnees)
        setValeurs(Object.fromEntries(donnees.champs.map(({ champ: c }) => [c, donnees.valeurs[c] ?? ''])))
      })
      .catch((error: any) => { if (actif) setErreur(error?.message || 'Le membre est introuvable dans la Base.') })
    return () => { actif = false }
  }, [membre.numero_ordre, exercice])

  const modifies = situation
    ? situation.champs.map(({ champ: c }) => c).filter(c => !egal(valeurs[c], situation.valeurs[c]))
    : []
  const manque = (() => {
    if (!membre.numero_ordre) return "Ce membre n'a pas de N° d'ordre."
    if (!situation) return null
    if (!modifies.length) return 'Aucune modification.'
    if (motif.trim().length < 3) return 'Indiquez le motif.'
    return null
  })()

  const enregistrer = async () => {
    if (manque || !situation) return
    setEnCours(true)
    setErreur(null)
    try {
      await corrigerMembre({
        numero_ordre: situation.numero_ordre,
        exercice: situation.exercice,
        changes: Object.fromEntries(modifies.map(c => [c, valeurs[c].trim() || null])),
        motif,
      })
      onSaved()
    } catch (error: any) {
      setErreur(error?.message || "La modification n'a pas pu être enregistrée.")
    } finally {
      setEnCours(false)
    }
  }

  const annuler = async () => {
    if (!annulation?.motif.trim()) return
    setEnCours(true)
    setErreur(null)
    try {
      await annulerCorrectionMembre(annulation.id, annulation.motif)
      onSaved()
    } catch (error: any) {
      setErreur(error?.message || "La correction n'a pas pu être annulée.")
    } finally {
      setEnCours(false)
    }
  }

  const anciennes = (situation?.historique ?? []).filter(item => item.annule_le)

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="tableau-correction-membre-title"
      style={{ position: 'fixed', inset: 0, zIndex: 80, background: 'rgba(17, 24, 39, 0.45)', display: 'grid', placeItems: 'center', padding: '16px' }}
      onMouseDown={event => { if (event.target === event.currentTarget && !enCours) onClose() }}
    >
      <div style={{ width: 'min(640px, 100%)', maxHeight: '90vh', overflowY: 'auto', background: '#fff', borderRadius: '8px', border: '1px solid #d8dadd', boxShadow: '0 20px 50px rgba(0,0,0,.22)' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '12px', padding: '16px 16px 0' }}>
          <div>
            <h2 id="tableau-correction-membre-title" style={{ margin: 0, fontSize: '17px' }}>Modifier les informations</h2>
            <p style={{ margin: '4px 0 0', fontSize: '13px', color: '#6b7280' }}>
              {membre.nom} · {membre.categorie}
            </p>
          </div>
          <button type="button" style={bouton} onClick={onClose} disabled={enCours} title="Fermer" aria-label="Fermer">
            <X size={16} />
          </button>
        </div>

        {!situation && !erreur && <p style={{ padding: '16px', margin: 0, fontSize: '13px', color: '#6b7280' }}>Chargement…</p>}

        {situation && (
          <div style={{ padding: '16px', display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: '12px' }}>
            <label style={champ}>
              N° d'ordre
              <input value={situation.numero_ordre} readOnly style={{ ...saisie, background: '#f3f4f6', color: '#6b7280' }} title="Le N° d'ordre ne se modifie pas" />
            </label>

            {situation.champs.map(({ champ: c, libelle }) => {
              const correction = situation.corrections[c]
              const fichier = situation.valeurs_fichier[c]
              const change = !egal(valeurs[c], situation.valeurs[c])
              const style = { ...saisie, ...(change ? { borderColor: '#1f6b5c', background: '#f2fbf8' } : {}) }
              const saisir = (valeur: string) => setValeurs(v => ({ ...v, [c]: valeur }))
              return (
                <div key={c} style={champ}>
                  <label htmlFor={`correction-${c}`}>{libelle}</label>
                  {c === 'categorie' ? (
                    <select id={`correction-${c}`} value={valeurs[c]} onChange={e => saisir(e.target.value)} style={style}>
                      {!situation.categories.includes(valeurs[c]) && <option value={valeurs[c]}>{valeurs[c] || '—'}</option>}
                      {situation.categories.map(cat => <option key={cat} value={cat}>{cat}</option>)}
                    </select>
                  ) : c === 'sexe' ? (
                    <select id={`correction-${c}`} value={valeurs[c]} onChange={e => saisir(e.target.value)} style={style}>
                      <option value="">—</option>
                      <option value="M">M</option>
                      <option value="F">F</option>
                    </select>
                  ) : (
                    <input
                      id={`correction-${c}`}
                      type={c === 'telephone' ? 'tel' : 'text'}
                      value={valeurs[c]}
                      onChange={e => saisir(e.target.value)}
                      maxLength={c === 'telephone' ? 100 : c === 'email' ? 500 : 300}
                      placeholder={c === 'email' ? 'plusieurs adresses : séparez par ;' : undefined}
                      style={style}
                    />
                  )}
                  {correction?.applique ? (
                    <span style={{ fontWeight: 400, color: '#1f6b5c', display: 'flex', gap: '6px', alignItems: 'center', flexWrap: 'wrap' }}>
                      Corrigé le {dateFr(correction.le)}{correction.par ? ` par ${correction.par}` : ''} · fichier : {fichier || 'vide'}
                      <button
                        type="button"
                        onClick={() => setAnnulation({ id: correction.id, motif: '' })}
                        disabled={enCours}
                        style={{ background: 'none', border: 'none', padding: 0, color: '#0f7b62', cursor: 'pointer', fontSize: '12px', textDecoration: 'underline' }}
                      >
                        Revenir au fichier
                      </button>
                    </span>
                  ) : correction ? (
                    <span style={{ fontWeight: 400, color: '#92400e' }}>
                      Correction du {dateFr(correction.le)} ({correction.valeur || 'vide'}) remplacée par un fichier plus récent
                    </span>
                  ) : null}
                </div>
              )
            })}

            {annulation && (
              <div style={{ gridColumn: '1 / -1', padding: '10px 12px', borderRadius: '6px', border: '1px solid #e5e7eb', display: 'grid', gap: '6px' }}>
                <label style={champ}>
                  Motif du retour à la valeur du fichier
                  <input value={annulation.motif} onChange={e => setAnnulation({ ...annulation, motif: e.target.value })} maxLength={2000} autoFocus style={saisie} />
                </label>
                <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                  <button type="button" style={bouton} onClick={() => setAnnulation(null)} disabled={enCours}>Retour</button>
                  <button type="button" style={bouton} onClick={() => void annuler()} disabled={enCours || !annulation.motif.trim()}>
                    <Undo2 size={14} /> Annuler la correction
                  </button>
                </div>
              </div>
            )}

            <label style={{ ...champ, gridColumn: '1 / -1' }}>
              Motif
              <textarea
                value={motif}
                onChange={e => setMotif(e.target.value)}
                rows={2}
                maxLength={2000}
                placeholder="Fiche erronée, information confirmée par le membre…"
                style={{ ...saisie, resize: 'vertical' }}
              />
            </label>

            <p style={{ gridColumn: '1 / -1', margin: 0, fontSize: '12px', color: '#4b5563' }}>
              La modification vaut pour tous les exercices et survit aux réimports. Un fichier daté après elle la remplace,
              sauf s'il laisse le champ vide. Heures, assurance, chiffre d'affaires, cotisation et statut Actif ne se modifient
              pas ici : ils viennent de leurs fichiers, des notes de débit ou des actions « Déclarer… » et « Délibérer ».
            </p>

            {anciennes.length > 0 && (
              <details style={{ gridColumn: '1 / -1', fontSize: '12px' }}>
                <summary style={{ cursor: 'pointer', fontWeight: 600 }}>Corrections précédentes ({anciennes.length})</summary>
                <ul style={{ margin: '6px 0 0', paddingLeft: '18px', display: 'grid', gap: '4px' }}>
                  {anciennes.map(item => (
                    <li key={item.id}>
                      {item.libelle} : {item.valeur || 'vide'} — le {dateFr(item.le)}{item.par ? ` par ${item.par}` : ''} ({item.motif})
                      {item.annule_le && <> — annulée le {dateFr(item.annule_le)}{item.motif_annulation ? ` (${item.motif_annulation})` : ''}</>}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </div>
        )}

        {erreur && <p role="alert" style={{ margin: '0 16px 12px', color: '#991b1b', fontSize: '13px' }}>{erreur}</p>}

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '8px', padding: '0 16px 16px', flexWrap: 'wrap', alignItems: 'center' }}>
          {manque && situation && <span style={{ fontSize: '12px', color: '#6b7280' }}>{manque}</span>}
          <button type="button" style={bouton} onClick={onClose} disabled={enCours}>Annuler</button>
          <button
            type="button"
            disabled={enCours || !!manque || !situation}
            onClick={() => void enregistrer()}
            style={{ ...bouton, background: 'var(--tenant-primary, #1f6b5c)', color: '#fff', borderColor: 'var(--tenant-primary, #1f6b5c)', opacity: enCours || manque || !situation ? 0.6 : 1 }}
          >
            <Pencil size={15} /> {enCours ? 'Enregistrement...' : `Enregistrer${modifies.length ? ` (${modifies.length})` : ''}`}
          </button>
        </div>
      </div>
    </div>
  )
}

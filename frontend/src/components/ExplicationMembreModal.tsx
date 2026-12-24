import { useEffect, useState } from 'react'
import { CheckCircle2, CircleHelp, Gavel, MinusCircle, Pencil, Send, X, XCircle } from 'lucide-react'
import { getExplicationMembre, type HeuresJugees, type TableauExplication } from '../api/tableau'
import { bouton } from './DeliberationMembreModal'

const heures = (valeur: number | null | undefined) =>
  valeur == null ? '—' : `${Number.isInteger(valeur) ? valeur : String(valeur).replace('.', ',')} h`

const COULEUR = { oui: '#166534', non: '#991b1b', inconnu: '#6b7280' }

function Etat({ conforme }: { conforme: boolean | null }) {
  if (conforme === true) return <CheckCircle2 size={16} color={COULEUR.oui} aria-label="Rempli" />
  if (conforme === false) return <XCircle size={16} color={COULEUR.non} aria-label="Non rempli" />
  return <MinusCircle size={16} color={COULEUR.inconnu} aria-label="Inconnu" />
}

const titre: React.CSSProperties = { margin: '0 0 6px', fontSize: '12px', fontWeight: 700, textTransform: 'uppercase', letterSpacing: '.03em', color: '#4b5563' }
const cellule: React.CSSProperties = { padding: '4px 8px', border: '1px solid #e5e7eb', textAlign: 'center' }

/**
 * Pourquoi un membre est, ou n'est pas, en règle. L'explication est calculée
 * par le serveur avec le relevé : elle dit ce que dira le message envoyé, et ce
 * qu'affiche la Base. Rien n'est envoyé d'ici ; les raccourcis ouvrent les
 * fenêtres habituelles.
 */
export default function ExplicationMembreModal({
  numeroOrdre,
  nom,
  exercice,
  onClose,
  onEnvoyer,
  onDeliberer,
  onCorriger,
  dernierEnvoi,
}: {
  /** Date du dernier relevé envoyé, pour ne pas renvoyer sans le savoir. */
  dernierEnvoi?: string | null
  numeroOrdre: string
  nom: string
  exercice?: string
  onClose: () => void
  onEnvoyer?: () => void
  onDeliberer?: () => void
  onCorriger?: () => void
}) {
  const [explication, setExplication] = useState<TableauExplication | null>(null)
  const [erreur, setErreur] = useState<string | null>(null)

  useEffect(() => {
    let actif = true
    getExplicationMembre(numeroOrdre, exercice)
      .then(donnees => { if (actif) setExplication(donnees) })
      .catch((error: any) => { if (actif) setErreur(error?.message || "L'explication n'a pas pu être calculée.") })
    return () => { actif = false }
  }, [numeroOrdre, exercice])

  const detail = explication?.formation_detail
  // Déclarées et retenues : seulement si le bilan importé les donne.
  const avecDeclarees = !!detail?.annees.some(a => a.declarees != null)
  const avecRetenues = !!detail?.annees.some(a => a.retenues != null)
  // Seuls les minimums réglés dans « Ce qui est exigé » s'affichent.
  const avecMinimum = !!detail && (!!detail.total_min || detail.annees.some(a => !!a.minimum))
  const couleurTotal = detail?.total_conforme === false ? COULEUR.non : detail?.total_conforme ? COULEUR.oui : undefined
  // En couleur, les heures que juge chaque minimum : validées, déclarées ou retenues.
  const styleAnnee = (sur: HeuresJugees, conforme: boolean | null): React.CSSProperties => detail?.minimum_sur !== sur ? cellule
    : { ...cellule, fontWeight: 600, color: conforme === false ? COULEUR.non : conforme ? COULEUR.oui : undefined }
  const styleTotal = (sur: HeuresJugees): React.CSSProperties => detail?.total_sur !== sur ? cellule
    : { ...cellule, fontWeight: 700, color: couleurTotal }
  const deliberation = explication?.deliberation
  const regle = explication?.regle_deliberation
  const couleurConclusion = !explication ? COULEUR.inconnu
    : explication.en_regle ? COULEUR.oui
    : explication.conclusion === 'À DÉLIBÉRER' ? '#92400e' : COULEUR.non

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="tableau-explication-title"
      style={{ position: 'fixed', inset: 0, zIndex: 80, background: 'rgba(17, 24, 39, 0.45)', display: 'grid', placeItems: 'center', padding: '16px' }}
      onMouseDown={event => { if (event.target === event.currentTarget) onClose() }}
    >
      <div style={{ width: 'min(640px, 100%)', maxHeight: '90vh', overflowY: 'auto', background: '#fff', borderRadius: '8px', border: '1px solid #d8dadd', boxShadow: '0 20px 50px rgba(0,0,0,.22)' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '12px', padding: '16px 16px 0' }}>
          <div>
            <h2 id="tableau-explication-title" style={{ margin: 0, fontSize: '17px', display: 'flex', alignItems: 'center', gap: '8px' }}>
              <CircleHelp size={18} /> Pourquoi cette conclusion ?
            </h2>
            <p style={{ margin: '4px 0 0', fontSize: '13px', color: '#6b7280' }}>
              {nom} · {numeroOrdre}
              {explication ? ` · ${explication.categorie || 'catégorie inconnue'} · exercice ${explication.exercice}` : ''}
            </p>
          </div>
          <button type="button" style={bouton} onClick={onClose} title="Fermer" aria-label="Fermer"><X size={16} /></button>
        </div>

        {!explication && !erreur && <p style={{ padding: '16px', margin: 0, fontSize: '13px', color: '#6b7280' }}>Calcul en cours…</p>}
        {erreur && <p style={{ padding: '16px', margin: 0, fontSize: '13px', color: COULEUR.non }}>{erreur}</p>}

        {explication && (
          <div style={{ padding: '16px', display: 'grid', gap: '16px', fontSize: '13px' }}>
            <div style={{ padding: '10px 12px', borderRadius: '6px', background: '#f3f4f6' }}>
              <div>Conclusion : <strong style={{ color: couleurConclusion }}>{explication.conclusion_libelle}</strong></div>
              {explication.motif_calcul && !explication.sortie && (
                <div style={{ marginTop: '4px', color: '#4b5563' }}>Calcul : {explication.motif_calcul}</div>
              )}
            </div>

            {!explication.sortie && explication.criteres.length > 0 && (
              <section>
                <h3 style={titre}>Critères exigés pour la catégorie</h3>
                <div style={{ display: 'grid', gap: '6px' }}>
                  {explication.criteres.map(critere => (
                    <div key={critere.critere} style={{ display: 'grid', gridTemplateColumns: '18px 1fr', gap: '8px', alignItems: 'start' }}>
                      <span style={{ marginTop: '1px' }}><Etat conforme={critere.conforme} /></span>
                      <div>
                        <strong>{critere.libelle}</strong> : {critere.valeur}
                        {critere.exigence && <div style={{ fontSize: '12px', color: '#6b7280' }}>{critere.exigence}</div>}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            )}

            {detail && !explication.sortie && (
              <section>
                <h3 style={titre}>Heures de formation retenues</h3>
                <table style={{ borderCollapse: 'collapse', fontSize: '13px' }}>
                  <thead>
                    <tr>
                      <th style={{ ...cellule, textAlign: 'left', background: '#f8fafc' }} />
                      {detail.ecartees.map(a => <th key={`e${a.annee}`} style={{ ...cellule, background: '#f8fafc', color: '#9ca3af' }}>{a.annee}</th>)}
                      {detail.annees.map(a => <th key={a.annee} style={{ ...cellule, background: '#f8fafc' }}>{a.annee}</th>)}
                      <th style={{ ...cellule, background: '#f8fafc' }}>Total retenu</th>
                    </tr>
                  </thead>
                  <tbody>
                    {avecDeclarees && (
                      <tr style={{ color: '#6b7280' }}>
                        <td style={{ ...cellule, textAlign: 'left' }}>Heures déclarées</td>
                        {detail.ecartees.map(a => <td key={`e${a.annee}`} style={{ ...cellule, color: '#9ca3af' }}>{heures(a.declarees)}</td>)}
                        {detail.annees.map(a => <td key={a.annee} style={styleAnnee('declarees', a.conforme)}>{heures(a.declarees)}</td>)}
                        <td style={styleTotal('declarees')}>{heures(detail.total_declarees)}</td>
                      </tr>
                    )}
                    <tr>
                      <td style={{ ...cellule, textAlign: 'left' }}>Heures validées</td>
                      {detail.ecartees.map(a => <td key={`e${a.annee}`} style={{ ...cellule, color: '#9ca3af' }} title="Année non retenue">{heures(a.heures)}</td>)}
                      {detail.annees.map(a => (
                        <td key={a.annee} style={styleAnnee('validees', a.conforme)}>{heures(a.heures)}</td>
                      ))}
                      <td style={styleTotal('validees')}>{heures(detail.total_validees)}</td>
                    </tr>
                    {avecRetenues && (
                      <tr>
                        <td style={{ ...cellule, textAlign: 'left' }}>Heures retenues</td>
                        {detail.ecartees.map(a => <td key={`e${a.annee}`} style={{ ...cellule, color: '#9ca3af' }}>{heures(a.retenues)}</td>)}
                        {detail.annees.map(a => <td key={a.annee} style={styleAnnee('retenues', a.conforme)}>{heures(a.retenues)}</td>)}
                        <td style={styleTotal('retenues')}>{heures(detail.total_retenues)}</td>
                      </tr>
                    )}
                    {avecMinimum && <tr style={{ color: '#6b7280' }}>
                      <td style={{ ...cellule, textAlign: 'left' }}>Minimum exigé</td>
                      {detail.ecartees.map(a => <td key={`e${a.annee}`} style={cellule}>non retenue</td>)}
                      {detail.annees.map(a => <td key={a.annee} style={cellule}>{a.minimum ? heures(a.minimum) : ''}</td>)}
                      <td style={cellule}>{detail.total_min ? heures(detail.total_min) : ''}</td>
                    </tr>}
                  </tbody>
                </table>
                {detail.note_deliberees && <p style={{ margin: '6px 0 0', color: '#4b5563' }}>{detail.note_deliberees}</p>}
                {detail.note_retenues && <p style={{ margin: '6px 0 0', color: '#4b5563' }}>{detail.note_retenues}</p>}
                {detail.note && <p style={{ margin: '6px 0 0', color: '#4b5563' }}>{detail.note}</p>}
              </section>
            )}

            {(deliberation || regle) && !explication.sortie && (
              <section>
                <h3 style={titre}>Délibération de la commission</h3>
                {deliberation ? (
                  <div style={{ display: 'grid', gap: '2px' }}>
                    <span>{deliberation.libelle}</span>
                    {deliberation.portee && (
                      <span style={{ color: '#4b5563' }}>
                        Portée : {deliberation.portee === 'derogation' ? 'dérogation, la condition reste à remplir' : 'condition justifiée'}
                        {deliberation.delai_regularisation ? `, à régulariser avant le ${new Date(deliberation.delai_regularisation).toLocaleDateString('fr-FR')}` : ''}
                      </span>
                    )}
                  </div>
                ) : regle && <span>Délibéré par la commission : {regle.libelle}</span>}
              </section>
            )}

            {explication.motifs.length > 0 && (
              <section>
                <h3 style={titre}>{explication.en_regle ? explication.titre_motifs || 'Ce que dit le relevé' : 'Ce qu’il faut régulariser'}</h3>
                <ul style={{ margin: 0, paddingLeft: '18px', display: 'grid', gap: '3px' }}>
                  {explication.motifs.map(motif => <li key={motif}>{motif}</li>)}
                </ul>
                {explication.consigne && <p style={{ margin: '6px 0 0', color: '#4b5563' }}>{explication.consigne}</p>}
              </section>
            )}

            {explication.avertissements.length > 0 && (
              <div style={{ padding: '8px 10px', borderRadius: '6px', background: '#fffbeb', border: '1px solid #fde68a', color: '#92400e' }}>
                {explication.avertissements.map(texte => <div key={texte}>{texte}</div>)}
              </div>
            )}

            <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'flex-end', alignItems: 'center', gap: '8px' }}>
              <span style={{ marginRight: 'auto', fontSize: '12px', color: '#6b7280' }}>
                {dernierEnvoi ? `Dernier relevé envoyé le ${new Date(dernierEnvoi).toLocaleDateString('fr-FR')}` : 'Aucun relevé envoyé'}
              </span>
              {onCorriger && <button type="button" style={bouton} onClick={onCorriger}><Pencil size={15} /> Corriger le dossier</button>}
              {onDeliberer && <button type="button" style={bouton} onClick={onDeliberer}><Gavel size={15} /> Délibérer</button>}
              {onEnvoyer && <button type="button" style={bouton} onClick={onEnvoyer}><Send size={15} /> Envoyer sa situation</button>}
              <button type="button" style={bouton} onClick={onClose}>Fermer</button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

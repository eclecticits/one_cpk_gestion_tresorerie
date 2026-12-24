import { auteurDuRejet, type Rejet } from '../utils/rejetRequisition'

/** Sous le badge « Rejetée » : qui, quand, et pourquoi. Le motif entier se lit au survol. */
export default function DetailRejet({ rejet, complet = false }: { rejet: Rejet; complet?: boolean }) {
  const auteur = auteurDuRejet(rejet)
  const coupe: React.CSSProperties = complet ? {} : {
    display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden',
  }
  return (
    <div style={{ marginTop: '3px', fontSize: '11px', lineHeight: 1.35, whiteSpace: 'normal', textAlign: 'left' }}>
      {auteur && <div style={{ color: '#64748b' }}>{auteur}</div>}
      <div style={{ color: '#991b1b', overflowWrap: 'anywhere', ...coupe }} title={rejet.motif || undefined}>
        {rejet.motif ? `Motif : ${rejet.motif}` : 'Motif non renseigné'}
      </div>
    </div>
  )
}

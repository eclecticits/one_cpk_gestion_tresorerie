import { useEffect, useState, type CSSProperties } from 'react'
import { listCaisses, type Caisse } from '../../api/caisses'

interface Props {
  /** Id de la caisse choisie, '' = au choix du guichet. */
  value: string
  onChange: (value: string) => void
  label?: string
  id?: string
  className?: string
  selectClassName?: string
  labelStyle?: CSSProperties
  selectStyle?: CSSProperties
  style?: CSSProperties
}

/**
 * Choix de la caisse qui paiera un volet en espèces. N'apparaît qu'avec
 * plusieurs caisses : avec une seule, il n'y a rien à choisir. Laissé vide,
 * c'est le guichet qui choisit au paiement (la caisse par défaut d'abord).
 */
export default function CaisseSelect({
  value,
  onChange,
  label = 'Caisse qui paie',
  id = 'caisse-ordre',
  className,
  selectClassName,
  labelStyle,
  selectStyle,
  style,
}: Props) {
  const [caisses, setCaisses] = useState<Caisse[]>([])

  useEffect(() => {
    let actif = true
    listCaisses()
      .then((items) => {
        if (actif) setCaisses(items)
      })
      .catch(() => {})
    return () => {
      actif = false
    }
  }, [])

  if (caisses.length <= 1) return null
  return (
    <div className={className} style={style}>
      <label htmlFor={id} style={labelStyle}>{label}</label>
      <select
        id={id}
        className={selectClassName}
        style={selectStyle}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="">Au choix du guichet</option>
        {caisses.map((caisse) => (
          <option key={caisse.id} value={String(caisse.id)}>{caisse.nom}</option>
        ))}
      </select>
    </div>
  )
}

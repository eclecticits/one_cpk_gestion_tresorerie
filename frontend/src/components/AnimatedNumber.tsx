import { useEffect, useRef, useState } from 'react'

interface AnimatedNumberProps {
  value: number
  format: (value: number) => string
  durationMs?: number
  className?: string
}

const prefersReducedMotion = () =>
  typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches

export default function AnimatedNumber({ value, format, durationMs = 700, className }: AnimatedNumberProps) {
  const [display, setDisplay] = useState(value)
  // La valeur réellement à l'écran, lue sans passer par React. L'ancienne
  // version la lisait dans une fonction de mise à jour de setDisplay, que
  // React n'exécute pas toujours sur-le-champ : l'animation se croyait déjà
  // arrivée et l'ancien montant restait affiché (changement de compte au
  // tableau de bord, puis retour).
  const affiche = useRef(value)

  useEffect(() => {
    const poser = (n: number) => {
      affiche.current = n
      setDisplay(n)
    }

    const from = affiche.current
    if (prefersReducedMotion() || from === value || !Number.isFinite(from)) {
      poser(value)
      return
    }

    const to = value
    const start = performance.now()
    let frame = 0

    const step = (now: number) => {
      const progress = Math.min((now - start) / durationMs, 1)
      const eased = 1 - Math.pow(1 - progress, 3)
      // La dernière image pose la valeur exacte, sans reste d'arrondi.
      poser(progress >= 1 ? to : from + (to - from) * eased)
      if (progress < 1) frame = requestAnimationFrame(step)
    }
    frame = requestAnimationFrame(step)
    // Une nouvelle valeur arrive en pleine animation : on repart de ce qui
    // est affiché, et l'animation interrompue ne touchera plus l'écran.
    return () => cancelAnimationFrame(frame)
  }, [value, durationMs])

  return <span className={className}>{format(display)}</span>
}

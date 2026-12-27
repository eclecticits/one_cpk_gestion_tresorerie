import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import PageHeader from '../../components/PageHeader'
import { Onglets } from './composants'
import Preter from './Preter'
import Rendre from './Rendre'
import circulation from './Circulation.module.css'

type Mode = 'preter' | 'rendre'

/** Écran de travail : on scanne, on valide avec Entrée, sans jamais toucher la souris. */
export default function Comptoir() {
  const [parametres, setParametres] = useSearchParams()
  const [mode, setMode] = useState<Mode>(parametres.get('onglet') === 'rendre' ? 'rendre' : 'preter')
  // Livre transmis par la fiche ouverte au téléphone : il reste à valider, une adresse n'enregistre jamais rien.
  const [initial] = useState(parametres.get('code') ?? '')
  const champ = useRef<HTMLInputElement>(null)

  useEffect(() => { champ.current?.focus() }, [mode])

  // Le champ de scan reste actif : une touche frappée hors d'un champ lui revient.
  useEffect(() => {
    const rediriger = (e: KeyboardEvent) => {
      const cible = e.target as HTMLElement
      if (e.ctrlKey || e.metaKey || e.altKey || document.querySelector('[role="dialog"]')) return
      if (cible.closest('input, textarea, select')) return
      // Entrée et Espace sur un bouton gardent leur sens ; un scan commence par un caractère.
      if (e.key.length === 1 && e.key !== ' ') champ.current?.focus()
    }
    document.addEventListener('keydown', rediriger)
    return () => document.removeEventListener('keydown', rediriger)
  }, [])

  return (
    <div className={circulation.comptoir}>
      <PageHeader
        title="Prêter / Rendre"
        actions={(
          <Onglets
            libelle="Opération" valeur={mode} choix={[['preter', 'Prêter'], ['rendre', 'Rendre']]}
            onChange={m => { setMode(m); setParametres({ onglet: m }, { replace: true }) }}
          />
        )}
      />
      {mode === 'preter' ? <Preter champ={champ} initial={initial} /> : <Rendre champ={champ} initial={initial} />}
    </div>
  )
}

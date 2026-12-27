import { useState, type FormEvent } from 'react'
import { ResponsiveModal } from '../../components/ResponsiveModal'
import { creer, modifier, type Lecteur } from '../../api/bibliotheque'
import { Champ, ChoixLecteur, Onglets, useOccupe } from './composants'
import { useAction } from './outils'
import styles from './Bibliotheque.module.css'

/** Nouveau lecteur, ou contact d'un lecteur existant. */
export default function FormulaireLecteur({ lecteur, onFermer, onFait }: {
  lecteur?: Lecteur; onFermer: () => void; onFait?: (l: Lecteur) => void
}) {
  const membre = Boolean(lecteur?.expert_id)
  const [genre, setGenre] = useState<'impetrant' | 'membre'>('impetrant')
  const [choisi, setChoisi] = useState<Lecteur | null>(null)
  const [nom, setNom] = useState(lecteur?.nom ?? '')
  const [email, setEmail] = useState(lecteur?.email ?? '')
  const [telephone, setTelephone] = useState(lecteur?.telephone ?? '')
  const action = useAction()
  const { occupe, lancer } = useOccupe()

  const envoyer = (e: FormEvent) => {
    e.preventDefault()
    void lancer(async () => {
      let resultat
      if (lecteur) {
        // On n'envoie que ce qui change : le contact d'un membre se corrige dans sa fiche d'origine.
        const saisi: Record<string, string> = { nom, email, telephone }
        const avant: Record<string, string | null> = { nom: lecteur.nom, email: lecteur.email, telephone: lecteur.telephone }
        const change = Object.fromEntries(Object.entries(saisi).filter(([k, v]) => v.trim() !== (avant[k] ?? '')))
        if (Object.keys(change).length === 0) { onFermer(); return }
        resultat = await action(() => modifier<Lecteur>(`/lecteurs/${lecteur.id}`, change), 'Lecteur modifié.')
      } else {
        const corps = genre === 'membre' ? { expert_id: choisi?.expert_id } : { nom, email, telephone }
        resultat = await action(() => creer<Lecteur>('/lecteurs', corps), 'Lecteur enregistré.')
      }
      if (resultat) { onFermer(); onFait?.(resultat.valeur) }
    })
  }

  return (
    <ResponsiveModal isOpen onClose={onFermer} title={lecteur ? 'Modifier le lecteur' : 'Ajouter un lecteur'} size="md">
      <form className={styles.formulaire} onSubmit={envoyer}>
        {!lecteur && <div><Onglets libelle="Genre de lecteur" valeur={genre} onChange={setGenre} choix={[['impetrant', 'Impétrant'], ['membre', "Membre de l'Ordre"]]} /></div>}
        {!lecteur && genre === 'membre' ? <ChoixLecteur membresSeuls valeur={choisi} onChange={setChoisi} libelle="Membre" /> : (
          <>
            {!membre && <Champ libelle="Nom complet">{id => <input id={id} required minLength={2} maxLength={200} value={nom} onChange={e => setNom(e.target.value)} />}</Champ>}
            <div className={styles.grille}>
              <Champ libelle="E-mail">{id => <input id={id} type="email" required={!membre} maxLength={200} value={email} onChange={e => setEmail(e.target.value)} />}</Champ>
              <Champ libelle="Téléphone" taille="moyen">{id => <input id={id} type="tel" required={!membre} maxLength={50} value={telephone} onChange={e => setTelephone(e.target.value)} />}</Champ>
            </div>
          </>
        )}
        {membre && <p className={styles.aide}>Un contact déjà inscrit dans la fiche du membre se corrige là-bas. Ici, on complète seulement ce qui manque.</p>}
        <div className={styles.boutons}>
          <button type="submit" className={styles.principal} disabled={occupe || (!lecteur && genre === 'membre' && !choisi)}>Enregistrer</button>
          <button type="button" className={styles.secondaire} onClick={onFermer}>Annuler</button>
        </div>
      </form>
    </ResponsiveModal>
  )
}

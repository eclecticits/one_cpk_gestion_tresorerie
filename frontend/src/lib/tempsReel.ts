// Canal temps réel : le serveur annonce chaque écriture de l'organisation (route
// /evenements, Server-Sent Events). On y oublie les données touchées et on prévient
// les écrans de la trésorerie, pour qu'une modification faite par un autre
// utilisateur apparaisse d'office.
//
// fetch plutôt qu'EventSource : le jeton d'accès vit en mémoire et part dans
// l'en-tête Authorization, qu'EventSource ne sait pas envoyer.
import { API_BASE_URL, getAuthHeaders } from './apiClient'
import { invaliderReferentielsTouches, oublierTout, queryClient, signalerTempsReel } from './queryClient'

/** Les écritures qui changent les soldes, la caisse ou le journal de trésorerie. */
const CHEMINS_TRESORERIE = [
  '/encaissements', '/sorties-fonds', '/clotures', '/caisses', '/comptes-bancaires', '/transferts-internes',
  '/fonds-tiers', '/requisitions', '/recettes-a-identifier', '/paiements', '/remboursements',
]

let rafraichissement: number | null = null

/** Les écrans de la trésorerie se relisent (soldes, état de la caisse, journal) ; une fois par rafale. */
function prevenirTresorerie(): void {
  if (rafraichissement !== null) return
  rafraichissement = window.setTimeout(() => {
    rafraichissement = null
    window.dispatchEvent(new CustomEvent('cash-closure-updated', { detail: { source: 'temps-reel' } }))
  }, 300)
}

function traiterAvis(donnees: string): void {
  let avis: { methode?: string; chemin?: string; tout?: boolean }
  try { avis = JSON.parse(donnees) } catch { return }
  if (avis.tout) {
    // Des avis se sont perdus : tout relire.
    oublierTout()
    void queryClient.invalidateQueries()
    prevenirTresorerie()
    return
  }
  const chemin = String(avis.chemin || '')
  invaliderReferentielsTouches(String(avis.methode || 'POST'), chemin)
  // Les écrans tenus par React Query (sorties, comptabilité…) : clé = ressource du chemin.
  const ressource = chemin.split('/')[1] || ''
  if (ressource) void queryClient.invalidateQueries({ predicate: requete => requete.queryKey[0] === ressource })
  window.dispatchEvent(new CustomEvent('donnees-modifiees', { detail: avis }))
  if (CHEMINS_TRESORERIE.some(prefixe => chemin === prefixe || chemin.startsWith(`${prefixe}/`))) prevenirTresorerie()
}

/** Ouvre le canal et le rouvre après une coupure ; renvoie de quoi le fermer. */
export function demarrerTempsReel(): () => void {
  const controleur = new AbortController()
  let attente = 2_000

  const boucle = async () => {
    while (!controleur.signal.aborted) {
      let sansRedis = false
      try {
        const reponse = await fetch(`${API_BASE_URL}/evenements`, {
          headers: { ...getAuthHeaders('/evenements'), Accept: 'text/event-stream' },
          credentials: 'include',
          cache: 'no-store',
          signal: controleur.signal,
        })
        if (!reponse.ok || !reponse.body) throw new Error(`flux ${reponse.status}`)
        const lecteur = reponse.body.getReader()
        const decodeur = new TextDecoder()
        let tampon = ''
        for (;;) {
          const { value, done } = await lecteur.read()
          if (done) break
          tampon += decodeur.decode(value, { stream: true })
          let fin: number
          while ((fin = tampon.indexOf('\n\n')) >= 0) {
            const bloc = tampon.slice(0, fin)
            tampon = tampon.slice(fin + 2)
            let evenement = 'message'
            const donnees: string[] = []
            for (const ligne of bloc.split('\n')) {
              if (ligne.startsWith('event:')) evenement = ligne.slice(6).trim()
              else if (ligne.startsWith('data:')) donnees.push(ligne.slice(5).trim())
            }
            if (!donnees.length) continue // battement
            if (evenement === 'etat') {
              const ouvert = Boolean(JSON.parse(donnees.join('\n'))?.temps_reel)
              sansRedis = !ouvert
              signalerTempsReel(ouvert)
              if (ouvert) attente = 2_000
            } else {
              traiterAvis(donnees.join('\n'))
            }
          }
        }
      } catch {
        if (controleur.signal.aborted) break
      }
      // Coupé : rien n'est plus gardé jusqu'à la reconnexion.
      signalerTempsReel(false)
      if (controleur.signal.aborted) break
      await new Promise(resolve => window.setTimeout(resolve, sansRedis ? 60_000 : attente))
      attente = Math.min(attente * 2, 30_000)
    }
  }
  void boucle()

  return () => {
    controleur.abort()
    signalerTempsReel(false)
  }
}

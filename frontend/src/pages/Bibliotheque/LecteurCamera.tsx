import { useEffect, useRef, useState } from 'react'
import jsQR from 'jsqr'
import { ResponsiveModal } from '../../components/ResponsiveModal'
import { Message } from './composants'
import styles from './Bibliotheque.module.css'

const REFUS: Record<string, string> = {
  NotAllowedError: "L'accès à la caméra est refusé. Autorisez-le dans les réglages du navigateur, ou tapez le code.",
  NotFoundError: "Aucune caméra sur cet appareil. Tapez le code écrit sous l'étiquette.",
  NotReadableError: 'La caméra est utilisée par une autre application. Fermez-la, puis réessayez.',
}

/** Lit un QR code avec la caméra, arrière de préférence, et rend son contenu une seule fois. */
export default function LecteurCamera({ onCode, onFermer }: { onCode: (code: string) => void; onFermer: () => void }) {
  const video = useRef<HTMLVideoElement>(null)
  const rappel = useRef(onCode)
  rappel.current = onCode
  const [erreur, setErreur] = useState('')

  useEffect(() => {
    let flux: MediaStream | null = null
    let minuterie = 0
    let fini = false
    const toile = document.createElement('canvas')
    const dessin = toile.getContext('2d', { willReadFrequently: true })

    const analyser = () => {
      const image = video.current
      if (fini || !image || !dessin) return
      if (image.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA && image.videoWidth) {
        // 640 points suffisent à lire l'étiquette, et un téléphone modeste suit.
        const echelle = Math.min(1, 640 / image.videoWidth)
        toile.width = Math.round(image.videoWidth * echelle)
        toile.height = Math.round(image.videoHeight * echelle)
        dessin.drawImage(image, 0, 0, toile.width, toile.height)
        const pixels = dessin.getImageData(0, 0, toile.width, toile.height)
        const lu = jsQR(pixels.data, toile.width, toile.height, { inversionAttempts: 'dontInvert' })
        if (lu?.data) {
          fini = true
          rappel.current(lu.data)
          return
        }
      }
      minuterie = window.setTimeout(analyser, 150)
    }

    const ouvrir = async () => {
      if (!navigator.mediaDevices?.getUserMedia) {
        setErreur("Ce navigateur ne donne pas accès à la caméra. Tapez le code écrit sous l'étiquette.")
        return
      }
      try {
        flux = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment', width: { ideal: 1280 } }, audio: false })
        if (fini || !video.current) {
          flux.getTracks().forEach(piste => piste.stop())
          return
        }
        video.current.srcObject = flux
        await video.current.play()
        analyser()
      } catch (e) {
        if (!fini) setErreur(REFUS[(e as Error).name] ?? "La caméra ne s'ouvre pas. Tapez le code écrit sous l'étiquette.")
      }
    }
    void ouvrir()
    return () => {
      fini = true
      window.clearTimeout(minuterie)
      flux?.getTracks().forEach(piste => piste.stop())
    }
  }, [])

  return (
    <ResponsiveModal isOpen onClose={onFermer} title="Lire un QR code" size="sm">
      {erreur ? <Message ton="danger">{erreur}</Message> : (
        <>
          <video ref={video} className={styles.video} muted playsInline aria-label="Image de la caméra" />
          <p className={styles.aide}>Placez le QR code de l'étiquette au centre de l'image.</p>
        </>
      )}
    </ResponsiveModal>
  )
}

import { Outlet } from 'react-router-dom'
import styles from './Bibliotheque.module.css'

/** Donne le même intervalle entre les blocs de tous les écrans du module. */
export default function Cadre() {
  return <div className={styles.ecran}><Outlet /></div>
}

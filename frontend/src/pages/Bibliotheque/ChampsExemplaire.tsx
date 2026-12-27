import type { Emplacement, Exemplaire } from '../../api/bibliotheque'
import { Champ } from './composants'
import { ETATS, ORIGINES } from './outils'
import styles from './Bibliotheque.module.css'
import fonds from './Fonds.module.css'

export interface ValeursExemplaire {
  cote: string; emplacement_id: string; etat: string; pret_autorise: boolean; origine: string; date_acquisition: string
  prix: string; devise: string
}

export const EXEMPLAIRE_NEUF: ValeursExemplaire = {
  cote: '', emplacement_id: '', etat: 'BON', pret_autorise: true, origine: 'ACHAT', date_acquisition: '', prix: '', devise: 'USD',
}

export const valeursDe = (e: Exemplaire): ValeursExemplaire => ({
  cote: e.cote, emplacement_id: e.emplacement_id ? String(e.emplacement_id) : '', etat: e.etat, pret_autorise: e.pret_autorise,
  origine: e.origine, date_acquisition: e.date_acquisition ?? '', prix: e.prix ?? '', devise: e.devise,
})

export const corpsExemplaire = (v: ValeursExemplaire) => ({
  ...v, cote: v.cote.trim() || null, emplacement_id: v.emplacement_id ? Number(v.emplacement_id) : null,
  date_acquisition: v.date_acquisition || null, prix: v.prix || null,
})

export function ChampsExemplaire({ valeurs, onChange, emplacements, coteAide }: {
  valeurs: ValeursExemplaire; onChange: (v: ValeursExemplaire) => void; emplacements: Emplacement[]; coteAide?: string
}) {
  const poser = (nouvelles: Partial<ValeursExemplaire>) => onChange({ ...valeurs, ...nouvelles })
  return (
    <>
      <Champ libelle="Cote" aide={coteAide}>{id => <input id={id} maxLength={60} required={!coteAide} value={valeurs.cote} onChange={e => poser({ cote: e.target.value })} />}</Champ>
      <Champ libelle="Emplacement">
        {id => (
          <select id={id} value={valeurs.emplacement_id} onChange={e => poser({ emplacement_id: e.target.value })}>
            <option value="">Non défini</option>
            {emplacements.map(e => <option key={e.id} value={e.id}>{e.libelle}</option>)}
          </select>
        )}
      </Champ>
      <Champ libelle="État" taille="moyen">{id => <select id={id} value={valeurs.etat} onChange={e => poser({ etat: e.target.value })}>{Object.entries(ETATS).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>}</Champ>
      <Champ libelle="Origine" taille="moyen">{id => <select id={id} value={valeurs.origine} onChange={e => poser({ origine: e.target.value })}>{Object.entries(ORIGINES).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>}</Champ>
      <Champ libelle="Date d'acquisition" taille="moyen">{id => <input id={id} type="date" value={valeurs.date_acquisition} onChange={e => poser({ date_acquisition: e.target.value })} />}</Champ>
      <Champ libelle="Prix" taille="moyen">
        {id => (
          <div className={styles.prix}>
            <input id={id} type="number" min={0} step="0.01" value={valeurs.prix} onChange={e => poser({ prix: e.target.value })} />
            <select aria-label="Devise" value={valeurs.devise} onChange={e => poser({ devise: e.target.value })}>
              {[...new Set(['USD', 'CDF', 'EUR', valeurs.devise])].map(d => <option key={d}>{d}</option>)}
            </select>
          </div>
        )}
      </Champ>
      <label className={`${styles.case} ${fonds.caseAlignee}`}><input type="checkbox" checked={valeurs.pret_autorise} onChange={e => poser({ pret_autorise: e.target.checked })} /> Peut sortir de la salle</label>
    </>
  )
}

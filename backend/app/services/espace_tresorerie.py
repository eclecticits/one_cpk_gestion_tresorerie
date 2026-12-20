"""Cloisonnement des espaces de trésorerie, côté serveur.

L'interface saisit chaque opération depuis un espace : une caisse précise ou
un compte bancaire précis. Une opération enregistrée depuis un espace ne
touche que la poche de cet espace — une sortie la débite, une entrée la
crédite. Sans ce contrôle, une réquisition réglée en espèces choisie depuis
l'espace Banque faisait sortir l'argent de la caisse (et inversement), parce
que le règlement imposé par la réquisition l'emportait sur l'espace.

Le formulaire déclare son espace (`espace_canal`, puis `espace_compte_bancaire_id`
ou `espace_caisse_id`) ; le serveur refuse ce qui toucherait une autre poche.
Un appel qui ne déclare pas d'espace (ancienne page hors espace, scripts) n'est
pas concerné : les autres règles — règlement imposé par la source, permission
`sorties_fonds_banque` — s'appliquent seules.
"""

from __future__ import annotations

from typing import Literal

from fastapi import HTTPException, status

Sens = Literal["sortie", "entree"]


def _nom_espace(canal: str) -> str:
    return "l'espace Caisse" if canal == "CAISSE" else "l'espace Banque"


def exiger_meme_espace(
    *,
    espace_canal: str | None,
    espace_compte_bancaire_id: int | None = None,
    espace_caisse_id: int | None = None,
    canal: str,
    compte_bancaire_id: int | None = None,
    caisse_id: int | None = None,
    sens: Sens = "sortie",
) -> None:
    """Refuse une opération qui toucherait une autre poche que celle de l'espace.

    `canal`, `compte_bancaire_id`, `caisse_id` : la poche que l'opération
    débite (sortie) ou crédite (entrée), une fois toutes les règles appliquées.
    `caisse_id` peut être omis tant que la caisse n'est pas encore résolue : le
    contrôle porte alors sur le canal et le compte seulement.
    """
    if not espace_canal:
        return
    espace = espace_canal.upper()
    poche = (canal or "CAISSE").upper()
    verbe = "sort de" if sens == "sortie" else "entre dans"
    if poche != espace:
        origine = "la caisse" if poche == "CAISSE" else "la banque"
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Cette opération {verbe} {origine} : elle ne s'enregistre pas depuis "
                f"{_nom_espace(espace)}. Enregistrez-la depuis {_nom_espace(poche)}."
            ),
        )
    if (
        espace == "BANQUE"
        and espace_compte_bancaire_id is not None
        and compte_bancaire_id is not None
        and int(compte_bancaire_id) != int(espace_compte_bancaire_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Cette opération {verbe} un autre compte bancaire : enregistrez-la "
                "depuis l'espace de ce compte."
            ),
        )
    if (
        espace == "CAISSE"
        and espace_caisse_id is not None
        and caisse_id is not None
        and int(caisse_id) != int(espace_caisse_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Cette opération {verbe} une autre caisse : enregistrez-la depuis "
                "l'espace de cette caisse."
            ),
        )

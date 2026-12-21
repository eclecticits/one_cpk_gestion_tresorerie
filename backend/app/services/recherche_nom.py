"""Recherche d'une personne par son nom : mots dans n'importe quel ordre, sans accents.

« Marie Kalala » trouve « KALALA Marie », « Andre » trouve « André », « Ngoy »
trouve « N'GOY ». Partagé par la recherche des experts et celle des notes
impayées saisies au nom libre.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from sqlalchemy import func

# Accents et séparateurs retirés côté base, sans dépendre de l'extension unaccent.
LETTRES_ACCENTUEES = "àáâãäåçèéêëìíîïñòóôõöùúûüýÿÀÁÂÃÄÅÇÈÉÊËÌÍÎÏÑÒÓÔÕÖÙÚÛÜÝ"
LETTRES_SIMPLES = "aaaaaaceeeeiiiinooooouuuuyyAAAAAACEEEEIIIINOOOOOUUUUY"
SEPARATEURS = " -'’./_,"


def sans_accents(valeur: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", valeur) if not unicodedata.combining(c))


def sans_accents_sql(colonne: Any) -> Any:
    return func.lower(func.translate(colonne, LETTRES_ACCENTUEES, LETTRES_SIMPLES))


def compact_sql(colonne: Any) -> Any:
    # Un caractère sans correspondant dans le 3e argument de translate est supprimé.
    return func.translate(sans_accents_sql(colonne), SEPARATEURS, "")


def mots_recherches(q: str | None) -> list[str]:
    return re.findall(r"[a-z0-9]+", sans_accents(q or "").lower())

"""ISBN, jetons, cotes et codes scannés : fonctions pures, sans base de données."""

from __future__ import annotations

import re
import secrets
from urllib.parse import urlsplit

from app.services.recherche_nom import sans_accents

# Sans 0, O, 1, I ni l : un jeton recopié à la main ne prête pas à confusion.
ALPHABET_JETON = "23456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
LONGUEUR_JETON = 10
_JETON = re.compile(f"^[{ALPHABET_JETON}]{{{LONGUEUR_JETON}}}$")
_CODE_INVENTAIRE = re.compile(r"^BIB-?(\d{1,9})$", re.IGNORECASE)


def normaliser_isbn(valeur: str | None) -> str | None:
    """ISBN-13 sans tirets, ou None si rien n'est saisi. ValueError si invalide."""
    brut = re.sub(r"[\s\-‐-―]", "", valeur or "").upper()
    if not brut:
        return None
    if re.fullmatch(r"[0-9]{9}[0-9X]", brut):
        somme = sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(brut))
        if somme % 11:
            raise ValueError("ISBN invalide : la clé de contrôle ne correspond pas.")
        debut = "978" + brut[:9]
        return debut + _cle_isbn13(debut)
    if re.fullmatch(r"97[89][0-9]{10}", brut):
        if _cle_isbn13(brut[:12]) != brut[12]:
            raise ValueError("ISBN invalide : la clé de contrôle ne correspond pas.")
        return brut
    raise ValueError("ISBN invalide : 10 ou 13 chiffres attendus.")


def _cle_isbn13(douze: str) -> str:
    somme = sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(douze))
    return str((10 - somme % 10) % 10)


def nouveau_jeton() -> str:
    return "".join(secrets.choice(ALPHABET_JETON) for _ in range(LONGUEUR_JETON))


def code_inventaire(numero: int) -> str:
    return f"BIB-{numero:05d}"


def texte_simple(valeur: str) -> str:
    """Minuscules, sans accents ni ligatures."""
    for ligature, lettres in (("œ", "oe"), ("Œ", "oe"), ("æ", "ae"), ("Æ", "ae")):
        valeur = valeur.replace(ligature, lettres)
    return sans_accents(valeur).lower()


def mots(valeur: str | None) -> list[str]:
    return re.findall(r"[a-z0-9]+", texte_simple(valeur or ""))


def texte_recherche(*champs: str | None) -> str:
    """Contenu de `recherche`. Un mot composé y figure aussi d'un seul tenant (« N'GOY » → « ngoy »)."""
    texte = texte_simple(" ".join(c for c in champs if c))
    soudes = [re.sub(r"[^a-z0-9]", "", mot) for mot in texte.split() if re.search(r"[a-z0-9][^a-z0-9]+[a-z0-9]", mot)]
    return " ".join([" ".join(texte.split()), *soudes]).strip()


def _nom_de_famille(auteur: str) -> str:
    """« MBAYE Keba », « Mbaye, Keba » et « Keba MBAYE » donnent MBAYE ; sinon l'auteur tel qu'écrit."""
    if "," in auteur:
        return auteur.split(",", 1)[0]
    capitales = [mot for mot in auteur.split() if len(mot) > 1 and mot.isalpha() and mot.isupper()]
    return capitales[0] if capitales else auteur


def proposer_cote(domaine: str, auteurs: list[str] | None, titre: str, annee: int | None) -> str:
    """`DOMAINE` + trois lettres du premier auteur (à défaut, du titre) + année : « AUD MBA 2021 »."""
    source = _nom_de_famille(auteurs[0]) if auteurs else titre
    lettres = re.sub(r"[^a-z0-9]", "", texte_simple(source))[:3].upper()
    return " ".join(m for m in (domaine.upper(), lettres, str(annee) if annee else "") if m)


def lire_code(valeur: str) -> tuple[str, str] | None:
    """Traduit une lecture (adresse complète, jeton, code d'inventaire) en ('jeton'|'code', valeur)."""
    brut = (valeur or "").strip()
    if "/" in brut:
        chemin = urlsplit(brut).path
        trouve = re.search(r"(?:^|/)b/([^/]+)/?$", chemin)
        if not trouve:
            return None
        brut = trouve.group(1)
        return ("jeton", brut) if _JETON.match(brut) else None
    numero = _CODE_INVENTAIRE.match(brut)
    if numero:
        return "code", code_inventaire(int(numero.group(1)))
    return ("jeton", brut) if _JETON.match(brut) else None

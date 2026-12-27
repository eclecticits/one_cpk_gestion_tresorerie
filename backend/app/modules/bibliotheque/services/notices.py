"""Notices en ligne : BnF, puis Open Library. Une panne ne bloque jamais la saisie.

Constaté sur les services réels le 27/12/2026 : la BnF n'indexe que le numéro
imprimé sur le livre. « 9782070368228 » ne trouve pas une édition de 1991, son
ISBN-10 oui. La requête porte donc les deux formes, avec `any`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

import httpx

from app.core.cache import cache_get, cache_set

from ..erreurs import invalide
from . import codes

logger = logging.getLogger("onec_cpk_api.bibliotheque")

HOTES = {"catalogue.bnf.fr", "openlibrary.org", "covers.openlibrary.org"}
DELAI_S = 5.0
POIDS_MAX = 2 * 1024 * 1024
# Un nom générique : l'application s'identifie sans dire chez qui elle tourne.
ENTETES = {"User-Agent": "ONEC-Smart-Bibliotheque/1.0"}
CACHE_TROUVE_S = 30 * 24 * 3600
CACHE_ABSENT_S = 24 * 3600
_LANGUES = {"fre": "fr", "fra": "fr", "eng": "en", "lin": "ln", "swa": "sw", "dut": "nl", "nld": "nl", "por": "pt", "spa": "es", "ger": "de", "deu": "de"}
_DC = "{http://purl.org/dc/elements/1.1/}"


class ServiceIndisponible(Exception):
    """Le service n'a pas répondu, ou pas ce qu'on attendait."""


async def _telecharger(adresse: str, parametres: dict | None = None) -> bytes | None:
    """Contenu, ou None si le service répond « inconnu ». Hôtes fixés ici, y compris après redirection."""
    try:
        async with asyncio.timeout(DELAI_S):
            async with httpx.AsyncClient(timeout=DELAI_S, headers=ENTETES, follow_redirects=False) as client:
                for _ in range(4):
                    decoupe = urlsplit(adresse)
                    if decoupe.scheme != "https" or decoupe.hostname not in HOTES:
                        raise ServiceIndisponible(f"adresse non autorisée : {decoupe.hostname}")
                    async with client.stream("GET", adresse, params=parametres) as reponse:
                        if reponse.is_redirect:
                            adresse, parametres = urljoin(str(reponse.url), reponse.headers.get("location", "")), None
                            continue
                        if reponse.status_code == 404:
                            return None
                        if reponse.status_code != 200:
                            raise ServiceIndisponible(f"HTTP {reponse.status_code}")
                        morceaux, poids = [], 0
                        async for morceau in reponse.aiter_bytes():
                            poids += len(morceau)
                            if poids > POIDS_MAX:
                                raise ServiceIndisponible("réponse trop lourde")
                            morceaux.append(morceau)
                        return b"".join(morceaux)
                raise ServiceIndisponible("trop de redirections")
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, OSError) as exc:
        raise ServiceIndisponible(type(exc).__name__) from exc


def _notice(source: str, **champs) -> dict:
    return {
        "source": source, "titre": "", "sous_titre": None, "auteurs": [], "editeur": None, "annee": None, "edition": None,
        "langue": "fr", "mots_cles": [], "resume": None, **champs,
    }


def _annee(texte: str | None) -> int | None:
    trouve = re.search(r"\b(1[4-9]\d\d|20\d\d)\b", texte or "")
    return int(trouve.group(1)) if trouve else None


def isbn10(isbn13: str) -> str | None:
    if not isbn13.startswith("978"):
        return None
    neuf = isbn13[3:12]
    cle = (11 - sum((10 - i) * int(c) for i, c in enumerate(neuf)) % 11) % 11
    return neuf + ("X" if cle == 10 else str(cle))


def analyser_bnf(contenu: bytes) -> dict | None:
    """Notice Dublin Core du service SRU."""
    # Le service n'envoie jamais de DTD : une déclaration d'entité est refusée avant l'analyse.
    if b"<!DOCTYPE" in contenu or b"<!ENTITY" in contenu:
        raise ServiceIndisponible("XML refusé")
    try:
        racine = ElementTree.fromstring(contenu)
    except ElementTree.ParseError as exc:
        raise ServiceIndisponible("XML illisible") from exc
    notice = next((e for e in racine.iter() if e.tag.endswith("}dc")), None)
    if notice is None:
        return None

    def textes(nom: str) -> list[str]:
        return [" ".join(e.text.split()) for e in notice.findall(f"{_DC}{nom}") if e.text and e.text.strip()]

    titres = textes("title")
    if not titres:
        return None
    # « Titre : complément (24e éd.) / Auteur ; préface… » : la mention d'auteur vient après la barre.
    propre = titres[0].split(" / ")[0]
    edition = re.search(r"\(([^()]*\bé[dD][^()]*)\)", propre)
    if edition:
        propre = propre[: edition.start()]
    titre, _, sous_titre = propre.partition(" : ")
    auteurs = []
    for auteur in textes("creator"):
        # « Orwell, George (1903-1950). Auteur du texte »
        nom = re.sub(r"\s*\([^)]*\)", "", re.sub(r"\.\s+(Auteur|Éditeur|Directeur|Préfac|Traduct|Collaborat|Adaptat).*$", "", auteur)).strip(" .")
        famille, virgule, prenom = nom.partition(", ")
        auteurs.append(f"{famille.upper()} {prenom}" if virgule else nom)
    editeurs = textes("publisher")
    langues = textes("language")
    sujets = list(dict.fromkeys(s.split(" -- ")[0] for s in textes("subject")))
    return _notice(
        "BNF", titre=titre.strip()[:500], sous_titre=sous_titre.strip()[:500] or None, auteurs=[a[:200] for a in auteurs[:20] if a],
        editeur=re.sub(r"\s*\([^)]*\)$", "", editeurs[0])[:200] if editeurs else None,
        annee=_annee(textes("date")[0]) if textes("date") else None, edition=edition.group(1)[:100] if edition else None,
        langue=_LANGUES.get(langues[0], langues[0])[:30] if langues else "fr", mots_cles=[s[:200] for s in sujets[:10]],
    )


def analyser_openlibrary(contenu: bytes, auteurs: list[str]) -> dict | None:
    try:
        lu = json.loads(contenu)
    except ValueError as exc:
        raise ServiceIndisponible("JSON illisible") from exc
    if not isinstance(lu, dict) or not str(lu.get("title") or "").strip():
        return None
    langues = [str(l.get("key", "")).rsplit("/", 1)[-1] for l in lu.get("languages") or [] if isinstance(l, dict)]
    editeurs = [str(e) for e in lu.get("publishers") or []]
    return _notice(
        "OPEN_LIBRARY", titre=str(lu["title"]).strip()[:500], sous_titre=str(lu.get("subtitle") or "").strip()[:500] or None,
        auteurs=auteurs, editeur=editeurs[0][:200] if editeurs else None, annee=_annee(str(lu.get("publish_date") or "")),
        edition=str(lu.get("edition_name") or "")[:100] or None,
        langue=_LANGUES.get(langues[0], langues[0])[:30] if langues else "fr",
    )


def _auteurs_openlibrary(contenu: bytes) -> list[str]:
    try:
        lu = json.loads(contenu)
        return [a["key"] for a in lu.get("authors") or [] if re.fullmatch(r"/authors/OL\d+A", str(a.get("key", "")))][:5]
    except (ValueError, AttributeError, TypeError):
        return []


def _nom_a_la_francaise(nom: str) -> str:
    """« George Orwell » devient « ORWELL George », la forme conseillée pour la cote."""
    prenoms, _, famille = " ".join(nom.split()).rpartition(" ")
    return f"{famille.upper()} {prenoms}" if prenoms else nom.strip()


async def _chez_bnf(isbn13: str) -> dict | None:
    ancien = isbn10(isbn13)
    numeros = f"{isbn13} {ancien}" if ancien else isbn13
    contenu = await _telecharger(
        "https://catalogue.bnf.fr/api/SRU",
        {
            "version": "1.2", "operation": "searchRetrieve", "query": f'bib.isbn any "{numeros}"',
            "recordSchema": "dublincore", "maximumRecords": "1",
        },
    )
    return analyser_bnf(contenu) if contenu else None


async def _chez_openlibrary(isbn13: str) -> dict | None:
    contenu = await _telecharger(f"https://openlibrary.org/isbn/{isbn13}.json")
    if contenu is None:
        return None
    auteurs = []
    for cle in _auteurs_openlibrary(contenu):
        try:
            fiche = await _telecharger(f"https://openlibrary.org{cle}.json")
            nom = str(json.loads(fiche).get("name") or "").strip() if fiche else ""
        except (ServiceIndisponible, ValueError, AttributeError):
            continue  # Un auteur manquant se saisit à la main.
        if nom:
            auteurs.append(_nom_a_la_francaise(nom)[:200])
    return analyser_openlibrary(contenu, auteurs)


async def chercher(isbn: str) -> dict:
    """{isbn13, trouve, indisponible, notice}. Ne lève que si l'ISBN est faux."""
    try:
        isbn13 = codes.normaliser_isbn(isbn)
    except ValueError as exc:
        raise invalide("ISBN_INVALIDE", str(exc)) from exc
    if isbn13 is None:
        raise invalide("ISBN_INVALIDE", "Indiquez un ISBN.")
    cle = f"biblio:notice:v1:{isbn13}"
    connu = await cache_get(cle)
    if connu is not None:
        return connu
    pannes = 0
    notice = None
    for service in (_chez_bnf, _chez_openlibrary):
        try:
            notice = await service(isbn13)
        except ServiceIndisponible as exc:
            pannes += 1
            logger.warning("biblio.notice service=%s isbn=%s panne=%s", service.__name__, isbn13, exc)
        except Exception:
            # Une réponse d'une forme inattendue ne doit pas empêcher la saisie.
            pannes += 1
            logger.exception("biblio.notice service=%s isbn=%s", service.__name__, isbn13)
        if notice:
            break
    resultat = {"isbn13": isbn13, "trouve": notice is not None, "indisponible": notice is None and pannes > 0, "notice": notice}
    if not resultat["indisponible"]:
        await cache_set(cle, resultat, ttl=CACHE_TROUVE_S if notice else CACHE_ABSENT_S)
    return resultat


async def couverture(isbn13: str) -> bytes | None:
    """Image proposée par Open Library, ou None (absente, ou service en panne)."""
    try:
        return await _telecharger(f"https://covers.openlibrary.org/b/isbn/{isbn13}-M.jpg", {"default": "false"})
    except ServiceIndisponible as exc:
        logger.warning("biblio.couverture isbn=%s panne=%s", isbn13, exc)
        return None

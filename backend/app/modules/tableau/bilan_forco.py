"""Lecture des deux modes d'import du BilanForco.

* Mode 1 (historique) : heures déclarées (Hd) et validées (Hv) par année. Les
  lignes viennent telles quelles de `parse_source_excel` ; rien n'y est changé.
* Mode 2 : une colonne de plus par année, les heures retenues (Hr). Σ est leur
  total, repris tel que le fichier le porte, jamais recalculé ni plafonné.

Les colonnes se reconnaissent à leur en-tête, jamais à leur position. En mode 2
elles sont rangées sous un nom unique (« HV 1 » devient « Hv1 ») : ce sont les
noms que lisent les règles, le relevé et la Base.
"""
from __future__ import annotations

import io
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from .source_adapters import ParsedSourceRow, _header_map, _json_value, _norm, parse_source_excel

MODE_HISTORIQUE = 1
MODE_RETENUES = 2
MODES = (MODE_HISTORIQUE, MODE_RETENUES)
LIBELLES_MODES = {
    MODE_HISTORIQUE: "Mode 1 : heures déclarées et validées",
    MODE_RETENUES: "Mode 2 : heures déclarées, validées et retenues",
}
SIGMA = "Σ"
#: Clé ajoutée à la ligne du bilan lue par la Base : le mode de l'import d'où elle vient.
CLE_MODE = "__mode"
#: Écart toléré entre Σ et HR1 + HR2 + HR3 : l'arrondi du fichier.
TOLERANCE = 0.01

_HEURES = re.compile(r"^(?:h ?([dvr])|(?:heures? )?(declaree|validee|retenue)s?)(?: annee)?(?: ?(\d{1,4}))?$")
_ANNEE = re.compile(r"^(?:annee|an) ?([1-9])$")
_NOMS = {"d": "déclarées (HD)", "v": "validées (HV)", "r": "retenues (HR)"}
_VIDES = {"", "-", "–", "—"}


@dataclass
class _Feuille:
    nom: str
    ligne_entete: int
    entetes: list[str]
    champs: dict[str, str]
    # (« d », « v » ou « r », rang de l'année ou None) → positions dans la ligne d'en-tête.
    heures: dict[tuple[str, int | None], list[int]]
    sigma: list[int]
    annees: dict[int, int]
    lignes: list[tuple[Any, ...]]
    # Les années écrites dans les en-têtes (« HV 2024 »), dans l'ordre.
    millesimes: list[int]

    def rangs(self, lettre: str) -> set[int]:
        return {rang for (l, rang) in self.heures if l == lettre and rang is not None}

    def entete(self, lettre: str, rang: int) -> str | None:
        positions = self.heures.get((lettre, rang))
        return self.entetes[positions[0]] if positions else None


@dataclass
class LectureBilan:
    mode_propose: int
    mode: int
    refus: list[str] = field(default_factory=list)
    avertissements: list[str] = field(default_factory=list)
    rows: list[ParsedSourceRow] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    # Colonnes de chaque feuille, dans l'ordre d'affichage (mode 2 seulement).
    colonnes: dict[str, list[str]] = field(default_factory=dict)
    # L'année de chaque rang, quand le fichier la donne : [2024, 2025, 2026].
    annees: list[int | None] = field(default_factory=lambda: [None, None, None])
    # Ce que le fichier porte, pour l'aperçu : {"Hd": False, "Hv": True, ...}.
    colonnes_presentes: dict[str, bool] = field(default_factory=dict)
    ecarts_sigma: int = 0


def nombre(valeur: Any) -> float | None:
    """La cellule en heures ; None si elle est vide ou illisible."""
    try:
        return float(str(valeur).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None


def _vide(valeur: Any) -> bool:
    return valeur is None or str(valeur).strip() in _VIDES


def _est_sigma(entete: str) -> bool:
    texte = entete.strip()
    if texte[:1] in ("Σ", "∑"):
        return _norm(texte[1:]) in {"", "hr", "heures retenues", "retenues"}
    return _norm(texte) in {"total hr", "total retenues", "total heures retenues", "total des heures retenues"}


def _lire_feuille(nom: str, rows: list[tuple[Any, ...]]) -> _Feuille | None:
    index = next(
        (i for i, row in enumerate(rows[:15]) if len(_header_map([str(v or "") for v in row])) >= 2), None,
    )
    if index is None:
        return None
    entetes = [str(v or "") for v in rows[index]]
    trouvees: list[tuple[str, int | None, int]] = []
    sigma: list[int] = []
    annees: dict[int, int] = {}
    for position, entete in enumerate(entetes):
        if _est_sigma(entete):
            sigma.append(position)
            continue
        texte = _norm(entete)
        if m := _HEURES.match(texte):
            trouvees.append((m[1] or m[2][0], int(m[3]) if m[3] else None, position))
        elif m := _ANNEE.match(texte):
            annees.setdefault(int(m[1]), position)
    # « HV 2024 » : l'année est dans l'en-tête, son rang est son ordre chronologique.
    millesimes = sorted({n for _, n, _ in trouvees if n is not None and n >= 2000})
    heures: dict[tuple[str, int | None], list[int]] = {}
    for lettre, numero, position in trouvees:
        rang = millesimes.index(numero) + 1 if numero in millesimes else numero
        heures.setdefault((lettre, rang), []).append(position)
    return _Feuille(nom, index, entetes, _header_map(entetes), heures, sigma, annees, rows[index + 1:], millesimes)


def _annees_feuille(feuille: _Feuille) -> list[int | None]:
    """L'année de chacun des trois rangs, d'après l'en-tête ou la colonne « Année n »."""
    if feuille.millesimes:
        return [*feuille.millesimes, None, None, None][:3]
    resultat: list[int | None] = []
    for rang in (1, 2, 3):
        position = feuille.annees.get(rang)
        valeurs = Counter(
            int(n) for ligne in feuille.lignes
            if position is not None and position < len(ligne)
            and (n := nombre(ligne[position])) is not None and 2000 <= n <= 2100
        )
        resultat.append(valeurs.most_common(1)[0][0] if valeurs else None)
    return resultat


def _refus_mode_1(feuille: _Feuille) -> list[str]:
    if any(lettre == "r" for lettre, _ in feuille.heures):
        return ["Ce fichier contient des heures retenues (HR) : choisissez le mode 2."]
    refus = []
    for rang in (1, 2, 3):
        # Les règles lisent « Hv1 » à la lettre près : un autre intitulé compterait 0 h à tous.
        if f"Hv{rang}" in feuille.entetes:
            continue
        ecrit = feuille.entete("v", rang)
        refus.append(
            f"La colonne « {ecrit} » doit s'intituler « Hv{rang} » en mode 1." if ecrit
            else f"Colonne des heures validées absente : « Hv{rang} »."
        )
    return refus


def _refus_mode_2(feuille: _Feuille) -> list[str]:
    if not any(lettre == "r" for lettre, _ in feuille.heures):
        return ["Ce fichier ne contient pas d'heures retenues (HR) : choisissez le mode 1."]
    refus = []
    sans_annee = sorted({l for l, rang in feuille.heures if rang is None})
    for lettre in sans_annee:
        refus.append(
            f"Les colonnes des heures {_NOMS[lettre]} ne disent pas leur année : "
            f"intitulez-les « H{lettre.upper()}1 », « H{lettre.upper()}2 » et « H{lettre.upper()}3 »."
        )
    if any(rang > 3 for lettre in "dvr" for rang in feuille.rangs(lettre)):
        return [*refus, "Le fichier porte plus de 3 années : le mode 2 en attend exactement 3."]
    for lettre in "vr":
        if lettre in sans_annee:
            continue
        absentes = [f"« H{lettre.upper()}{rang} »" for rang in (1, 2, 3) if rang not in feuille.rangs(lettre)]
        if absentes:
            refus.append(f"Colonne des heures {_NOMS[lettre]} absente : {', '.join(absentes)}.")
    for (lettre, rang), positions in sorted(feuille.heures.items(), key=lambda item: (item[0][1] or 0, item[0][0])):
        if rang is not None and len(positions) > 1:
            refus.append(f"La colonne « H{lettre.upper()}{rang} » figure {len(positions)} fois.")
    if not feuille.sigma:
        refus.append("Colonne « Σ » (total des heures retenues) absente.")
    elif len(feuille.sigma) > 1:
        refus.append("La colonne « Σ » figure plusieurs fois.")
    annees = [a for a in _annees_feuille(feuille) if a is not None]
    if annees != sorted(set(annees)):
        refus.append(
            f"Les années doivent aller de la plus ancienne à la plus récente (lu : {', '.join(map(str, annees))})."
        )
    return refus


def _colonnes_mode_2(feuille: _Feuille) -> list[tuple[str, int | None]]:
    """(nom, position dans le fichier) : l'identité, puis Année, HD, HV, HR de chaque année, Σ, le reste."""
    placees = {p for positions in feuille.heures.values() for p in positions} | {feuille.sigma[0]}
    placees |= {p for rang, p in feuille.annees.items() if rang <= 3}
    premiere = min(placees)
    noms = {
        i: entete or f"__col_{i + 1}" for i, entete in enumerate(feuille.entetes)
        if i not in placees and (entete or any(i < len(l) and not _vide(l[i]) for l in feuille.lignes))
    }
    colonnes: list[tuple[str, int | None]] = [(nom, i) for i, nom in noms.items() if i < premiere]
    for rang in (1, 2, 3):
        if rang in feuille.annees:
            colonnes.append((f"Année {rang}", feuille.annees[rang]))
        for lettre in "dvr":
            positions = feuille.heures.get((lettre, rang))
            # HD absente du fichier : la colonne reste, vide, jamais 0.
            colonnes.append((f"H{lettre}{rang}", positions[0] if positions else None))
    colonnes.append((SIGMA, feuille.sigma[0]))
    return colonnes + [(nom, i) for i, nom in noms.items() if i > premiere]


def _signalements_mode_2(raw: dict[str, Any], numero_ligne: int) -> list[dict[str, Any]]:
    signalements = []
    for colonne in [f"H{lettre}{rang}" for rang in (1, 2, 3) for lettre in "dvr"] + [SIGMA]:
        if raw[colonne] is not None and nombre(raw[colonne]) is None:
            signalements.append({"ligne": numero_ligne, "champ": colonne,
                                 "message": f"{colonne} n'est pas un nombre : « {raw[colonne]} »"})
    if signalements:
        return signalements
    somme = sum(nombre(raw[f"Hr{rang}"]) or 0 for rang in (1, 2, 3))
    sigma = nombre(raw[SIGMA])
    if abs((sigma or 0) - somme) > TOLERANCE + 1e-9:
        lu = "vide" if sigma is None else f"{sigma:g}".replace(".", ",")
        signalements.append({
            "ligne": numero_ligne, "champ": SIGMA, "code": "SIGMA_ECART",
            "message": f"Σ ({lu}) diffère de HR1 + HR2 + HR3 ({f'{somme:g}'.replace('.', ',')})",
        })
    return signalements


def _lignes_mode_2(feuille: _Feuille) -> tuple[list[ParsedSourceRow], list[str]]:
    colonnes = _colonnes_mode_2(feuille)
    propres = {f"H{lettre}{rang}" for rang in (1, 2, 3) for lettre in "dvr"} | {SIGMA}
    lignes = []
    for numero, valeurs in enumerate(feuille.lignes, start=feuille.ligne_entete + 2):
        if not any(v not in (None, "") for v in valeurs):
            continue
        raw: dict[str, Any] = {}
        for nom, position in colonnes:
            valeur = _json_value(valeurs[position]) if position is not None and position < len(valeurs) else None
            raw[nom] = None if nom in propres and _vide(valeur) else valeur
        champs: dict[str, Any] = {}
        for nom, champ in feuille.champs.items():
            champs.setdefault(champ, raw.get(nom))
        cle = str(champs.get("numero_ordre") or champs.get("membre") or "").strip() or None
        erreurs = _signalements_mode_2(raw, numero)
        if cle is None:
            erreurs.insert(0, {"ligne": numero, "champ": "numero_ordre", "message": "Clé métier absente"})
        lignes.append(ParsedSourceRow(feuille.nom, numero, raw, champs, cle, erreurs))
    return lignes, [nom for nom, _ in colonnes]


def lire_bilan(content: bytes, exercice_annee: int | None, mode: int | None = None) -> LectureBilan:
    """Lit et contrôle un bilan. Sans `mode`, celui que proposent les en-têtes.

    `refus` non vide : le fichier ne peut pas être importé dans ce mode, et
    aucune ligne n'est rendue.
    """
    import openpyxl

    try:
        classeur = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    except Exception:  # noqa: BLE001
        return LectureBilan(mode or MODE_HISTORIQUE, mode or MODE_HISTORIQUE, refus=[
            "Impossible de lire le fichier Excel. S'il est au format .xls, enregistrez-le en .xlsx.",
        ])
    feuilles = [f for f in (_lire_feuille(ws.title, list(ws.iter_rows(values_only=True))) for ws in classeur.worksheets) if f]
    # Une feuille annexe, sans aucune colonne d'heures, ne fait pas refuser le bilan.
    bilans = [f for f in feuilles if f.heures] or feuilles
    propose = MODE_RETENUES if any(l == "r" for f in bilans for l, _ in f.heures) else MODE_HISTORIQUE
    lecture = LectureBilan(propose, mode or propose)
    if not bilans:
        lecture.refus.append("Aucune feuille exploitable : les colonnes « N° ordre » et « Membre » sont attendues.")
        return lecture

    controle = _refus_mode_2 if lecture.mode == MODE_RETENUES else _refus_mode_1
    for feuille in bilans:
        refus = [
            f"Colonne « {libelle} » absente." for champ, libelle in (("numero_ordre", "N° ordre"), ("membre", "Membre"))
            if champ not in feuille.champs.values()
        ] + controle(feuille)
        lecture.refus += [f"Feuille « {feuille.nom} » : {r}" if len(bilans) > 1 else r for r in refus]
    lecture.annees = _annees_feuille(bilans[0])
    lecture.colonnes_presentes = {
        "Hd": any(f.rangs("d") for f in bilans), "Hv": any(f.rangs("v") for f in bilans),
        "Hr": any(f.rangs("r") for f in bilans), SIGMA: any(f.sigma for f in bilans),
        "Province": any("province_attache" in f.champs.values() for f in bilans),
    }
    if lecture.refus:
        return lecture

    derniere = lecture.annees[2]
    if derniere and exercice_annee and derniere != exercice_annee:
        lecture.avertissements.append(
            f"La 3e année du fichier est {derniere}, l'exercice choisi est {exercice_annee} : "
            f"ses heures compteront pour {exercice_annee}."
        )
    if lecture.mode == MODE_HISTORIQUE:
        if any(SIGMA not in f.entetes for f in bilans):
            lecture.avertissements.append("Colonne « Σ » absente : le total de chaque membre comptera pour 0 h.")
        if any(rang > 3 for f in bilans for rang in f.rangs("v")):
            lecture.avertissements.append("Le fichier porte plus de 3 années : seules Hv1, Hv2 et Hv3 sont jugées.")
        brut = parse_source_excel(content, "bilan_forco")
        lecture.rows, lecture.errors = brut.rows, brut.errors
        return lecture

    for feuille in bilans:
        lignes, colonnes = _lignes_mode_2(feuille)
        lecture.rows += lignes
        lecture.colonnes[feuille.nom] = colonnes
    lecture.errors = [{**e, "feuille": row.feuille} for row in lecture.rows for e in row.errors]
    lecture.ecarts_sigma = sum(1 for e in lecture.errors if e.get("code") == "SIGMA_ECART")
    if not lecture.colonnes_presentes["Hd"]:
        lecture.avertissements.append("Heures déclarées (HD) absentes du fichier : la colonne affichera « — ».")
    if not lecture.rows:
        lecture.refus.append("Le fichier ne contient aucune ligne de membre.")
    return lecture

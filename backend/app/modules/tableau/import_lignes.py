"""Relecture d'un import : ses lignes telles que le fichier Excel les portait.

Les colonnes sont celles du fichier, dans son ordre (`colonnes_source`, gardé à
l'import puisque `raw_data` en JSONB ne le conserve pas). Rien n'est recalculé :
c'est ce qui a été importé, avec les signalements posés à la normalisation.
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import and_, case, func, literal_column, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .excel_import import _strip_accents
from .models import TableauSourceRow
from .import_report import avec_province, province_reprise
from .repository import _sans_accents_sql, cle_numero_sql, get_import, provinces_par_membre


def _texte(valeur: Any) -> str | None:
    if valeur is None:
        return None
    texte = str(valeur)
    # Les dates passées par openpyxl arrivent en ISO avec une heure nulle.
    if len(texte) == 19 and texte.endswith("T00:00:00"):
        annee, mois, jour = texte[:10].split("-")
        return f"{jour}/{mois}/{annee}"
    return texte


def _sans_accents(texte: str) -> str:
    return _strip_accents(texte).lower()


async def lignes_import(
    db: AsyncSession,
    organisation_id: int,
    import_id: int,
    *,
    feuille: str | None = None,
    recherche: str | None = None,
    signalees: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    imp = await get_import(db, organisation_id, import_id)
    if imp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import introuvable")
    colonnes_par_feuille: dict[str, list[str]] = (imp.metadata_json or {}).get("colonnes_source") or {}

    # BilanForco : la province absente du fichier se lit dans la Base, sans toucher à la ligne importée.
    provinces: dict[str, str] | None = None
    if imp.source_type == "bilan_forco":
        provinces = {
            numero: province
            for (_, numero), province in (await provinces_par_membre(db, [organisation_id], imp.exercice)).items()
        }
    bilan = {"bilan_mode": imp.bilan_mode, "annees": (imp.metadata_json or {}).get("annees")}

    base = [TableauSourceRow.import_id == imp.id, TableauSourceRow.organisation_id == organisation_id]
    comptes = (await db.execute(
        select(TableauSourceRow.feuille, func.count())
        .where(*base)
        .group_by(TableauSourceRow.feuille)
    )).all()
    lignes_par_feuille = {nom: total for nom, total in comptes}
    # L'ordre des feuilles est celui du classeur ; une feuille sans colonnes connues vient après.
    feuilles = [nom for nom in colonnes_par_feuille if nom in lignes_par_feuille]
    feuilles += sorted(nom for nom in lignes_par_feuille if nom not in colonnes_par_feuille)
    if not feuilles:
        return {
            "import_id": imp.id, "source_type": imp.source_type, **bilan, "feuilles": [], "feuille": None,
            "colonnes": [], "total": 0, "total_signalees": 0, "limit": limit, "offset": offset, "lignes": [],
        }
    courante = feuille if feuille in feuilles else feuilles[0]

    filtres = [*base, TableauSourceRow.feuille == courante]
    # Une ligne sans erreur porte un `null` JSON (pas un NULL SQL) : on ne mesure que les tableaux.
    erreurs = TableauSourceRow.normalization_errors
    signalee = case(
        (func.jsonb_typeof(erreurs) == "array", func.jsonb_array_length(erreurs)),
        else_=0,
    ) > 0
    total_signalees = (await db.execute(select(func.count()).where(*filtres, signalee))).scalar_one()
    if signalees:
        filtres.append(signalee)
    if (recherche or "").split():
        # Les valeurs seulement : chercher « Assureur » ne doit pas ramener toutes les lignes.
        valeurs = (
            select(func.string_agg(literal_column("value"), " "))
            .select_from(func.jsonb_each_text(TableauSourceRow.raw_data))
            .scalar_subquery()
        )
        for mot in recherche.split():
            cherche = _sans_accents(mot)
            condition = _sans_accents_sql(valeurs).like(f"%{cherche}%")
            if provinces is not None:
                # « 38,5 » trouve aussi 38.5, et la province affichée se cherche même reprise de la Base.
                if re.fullmatch(r"\d+,\d+", cherche):
                    condition = or_(condition, _sans_accents_sql(valeurs).like(f"%{cherche.replace(',', '.')}%"))
                numeros = [numero for numero, province in provinces.items() if cherche in _sans_accents(province)]
                if numeros:
                    _, colonne = avec_province(list(colonnes_par_feuille.get(courante) or []))
                    condition = or_(condition, and_(
                        func.coalesce(func.trim(TableauSourceRow.raw_data[colonne].astext), "") == "",
                        cle_numero_sql(TableauSourceRow.business_key_candidate).in_(numeros),
                    ))
            filtres.append(condition)
    total = (await db.execute(select(func.count()).where(*filtres))).scalar_one()
    rows = (await db.execute(
        select(TableauSourceRow)
        .where(*filtres)
        .order_by(TableauSourceRow.line_number.asc(), TableauSourceRow.id.asc())
        .limit(limit)
        .offset(offset)
    )).scalars().all()

    colonnes = list(colonnes_par_feuille.get(courante) or [])
    # Une clé présente dans les lignes mais absente de l'en-tête mémorisé reste visible.
    for row in rows:
        for cle in row.raw_data or {}:
            if cle not in colonnes:
                colonnes.append(cle)
    reprises: dict[int, str] = {}
    colonne_province = None
    if provinces is not None:
        colonnes, colonne_province = avec_province(colonnes)
        for row in rows:
            reprise = province_reprise(row.raw_data or {}, colonne_province, row.business_key_candidate, provinces)
            if reprise:
                reprises[row.id] = reprise
    return {
        "import_id": imp.id,
        "source_type": imp.source_type,
        **bilan,
        "feuilles": [{"nom": nom, "lignes": lignes_par_feuille.get(nom, 0)} for nom in feuilles],
        "feuille": courante,
        "colonnes": colonnes,
        "total": total,
        "total_signalees": total_signalees,
        "limit": limit,
        "offset": offset,
        "lignes": [
            {
                "id": row.id,
                "ligne": row.line_number,
                "valeurs": [
                    reprises[row.id] if colonne == colonne_province and row.id in reprises
                    else _texte((row.raw_data or {}).get(colonne))
                    for colonne in colonnes
                ],
                "province_reprise": row.id in reprises,
                "signalements": list(dict.fromkeys(
                    str(erreur.get("message")) for erreur in (row.normalization_errors or [])
                    if isinstance(erreur, dict) and erreur.get("message")
                )),
            }
            for row in rows
        ],
    }

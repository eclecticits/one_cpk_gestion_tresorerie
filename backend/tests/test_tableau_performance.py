"""Base du Tableau : les deux garde-fous de performance.

1. La recherche de la ligne d'un membre dans les bilans Forco doit garder
   l'expression de l'index `ix_tableau_source_rows_cle_normalisee`, constantes
   écrites en clair : passées en paramètres, Postgres finit par choisir un plan
   générique qui ignore l'index, et la Base retombe de 1,5 s à plus de 10 s.
2. Les heures du bilan se cherchent une fois par membre retenu, après le
   dédoublonnage et les filtres : pas pour chaque instantané importé, ni pour
   compter.
"""

from __future__ import annotations

from sqlalchemy import literal, select
from sqlalchemy.dialects import postgresql

from app.modules.tableau import repository as R
from app.modules.tableau.models import TableauSourceRow

EXPRESSION_INDEX = "upper(replace(business_key_candidate, ' ', ''))"


def _sql(requete) -> str:
    return str(requete.compile(dialect=postgresql.dialect()))


def test_la_recherche_dans_les_bilans_garde_l_expression_de_l_index():
    index = next(i for i in TableauSourceRow.__table__.indexes if i.name == "ix_tableau_source_rows_cle_normalisee")
    assert EXPRESSION_INDEX in str(index.expressions[1])
    sql = _sql(select(R.cle_normalisee_source(TableauSourceRow.business_key_candidate)))
    # Constantes en clair, pas de paramètres liés : l'index reste reconnu par tout plan.
    assert "upper(replace(tableau_source_rows.business_key_candidate, ' ', ''))" in sql
    assert "%(" not in sql and "$" not in sql


def test_les_heures_du_bilan_se_cherchent_apres_le_tri_des_fiches():
    """Dédoublonnage, filtres et comptage se font sans les bilans Forco ; les
    heures ne s'ajoutent qu'aux lignes retenues, une recherche par membre."""
    union, _ = R._membres_a_completer([1], "2026")
    # Les heures viennent des lignes importées (tableau_source_rows) : la sélection des fiches n'en lit aucune.
    assert "tableau_source_rows AS" not in _sql(select(union))
    colonnes = R._avec_heures_bilan(union.select().add_columns(literal(1).label("ordre_page")).subquery(), "2026")
    assert "tableau_source_rows AS" in _sql(select(*colonnes))
    # Mêmes colonnes, dans le même ordre ; le rang de page ne sort pas.
    assert [c.name for c in colonnes] == [c.name for c in union.c]

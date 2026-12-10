"""Stagiaires : import dédié, liste à part, année de stage et inscription au Tableau."""
import uuid
from datetime import date, datetime, timedelta

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select

from app.api.deps import get_current_user
from app.api.v1.endpoints.experts import _import_experts_payload, _parse_date_stage, _row_to_import_row
from app.main import app
from app.models.expert_comptable import ExpertComptable
from app.schemas.expert import ExpertImportRequest

BASE = "/api/v1/experts-comptables"


@pytest_asyncio.fixture(loop_scope="session")
async def client_admin(app_client: AsyncClient, test_admin_user):
    test_admin_user.role = "super_admin"
    app.dependency_overrides[get_current_user] = lambda: test_admin_user
    yield app_client
    app.dependency_overrides.pop(get_current_user, None)
    test_admin_user.role = "admin"


def _numero(prefixe: str = "ECS") -> str:
    return f"{prefixe}/{uuid.uuid4().hex[:10]}"


def _il_y_a(jours: int) -> date:
    return date.today() - timedelta(days=jours)


def _stagiaire(**champs) -> dict:
    return {
        "numero_ordre": _numero(),
        "nom_denomination": f"STAGIAIRE {uuid.uuid4().hex[:6]}",
        "type_ec": "EC",
        "categorie_personne": "Personne Physique",
        "statut_professionnel": "Stagiaire",
        **champs,
    }


def test_ligne_du_fichier_des_stagiaires():
    ligne = _row_to_import_row("stagiaires", {
        "N° d'ordre": "ECS/24.99001",
        "Noms": "MUKENDI Anne",
        "Sexe": "f",
        "N° de téléphone": "0812345678",
        "E-mail": "anne@exemple.cd",
        "Province d'attache": "Kinshasa",
        "Situation": "Actif",
        "Maitre de stage": "KALALA Marie",  # sans accent : toléré
        "Cabinet de stage": "Cabinet Conseil",
        "Date de début du stage": datetime(2024, 9, 2),  # cellule date d'Excel
    })
    assert ligne.statut_professionnel == "Stagiaire"
    assert ligne.sexe == "F"
    assert ligne.active is True
    assert ligne.maitre_stage == "KALALA Marie"
    assert ligne.cabinet_stage == "Cabinet Conseil"
    assert ligne.date_debut_stage == "2024-09-02"


@pytest.mark.parametrize("texte,attendu", [
    ("2024-09-02", date(2024, 9, 2)),
    ("02/09/2024", date(2024, 9, 2)),
    ("", None),
])
def test_date_de_debut_lue_en_deux_formats(texte, attendu):
    assert _parse_date_stage(texte) == attendu


def test_date_illisible_levee():
    with pytest.raises(ValueError):
        _parse_date_stage("septembre 2024")


@pytest.mark.asyncio
async def test_import_cree_les_stagiaires_et_protege_les_experts(db_session, test_admin_user):
    expert = ExpertComptable(
        numero_ordre=_numero("EC"), nom_denomination="EXPERT inscrit",
        statut_professionnel="Indépendant", active=True,
    )
    db_session.add(expert)
    await db_session.commit()

    nouveau, date_illisible = _numero(), _numero()
    payload = ExpertImportRequest(
        category="stagiaires",
        filename="stagiaires.xlsx",
        rows=[
            _row_to_import_row("stagiaires", {
                "N° d'ordre": nouveau, "Noms": "NOUVEAU Stagiaire",
                "Maître de stage": "KALALA Marie", "Date de début du stage": "02/09/2024",
            }),
            _row_to_import_row("stagiaires", {
                "N° d'ordre": date_illisible, "Noms": "DATE Illisible",
                "Date de début du stage": "rentrée 2024",
            }),
            _row_to_import_row("stagiaires", {"N° d'ordre": expert.numero_ordre, "Noms": "Ne doit pas déclasser"}),
        ],
    )
    reponse = await _import_experts_payload(payload, test_admin_user, db_session)

    assert reponse.created == 2
    assert reponse.skipped == 1
    champs = {(e["champ"], e["ligne"]) for e in reponse.errors}
    assert ("date_debut_stage", 3) in champs
    assert ("numero_ordre", 4) in champs

    cree = (await db_session.execute(
        select(ExpertComptable).where(ExpertComptable.numero_ordre == nouveau)
    )).scalar_one()
    assert cree.statut_professionnel == "Stagiaire"
    assert cree.maitre_stage == "KALALA Marie"
    assert cree.date_debut_stage == date(2024, 9, 2)
    assert cree.active is True

    sans_date = (await db_session.execute(
        select(ExpertComptable).where(ExpertComptable.numero_ordre == date_illisible)
    )).scalar_one()
    assert sans_date.date_debut_stage is None

    await db_session.refresh(expert)
    assert expert.statut_professionnel == "Indépendant"
    assert expert.nom_denomination == "EXPERT inscrit"


@pytest.mark.asyncio
async def test_chaque_liste_a_ses_membres_et_ses_compteurs(client_admin: AsyncClient) -> None:
    province = f"Prov-{uuid.uuid4().hex[:6]}"
    stagiaire = (await client_admin.post(BASE, json=_stagiaire(province_attache=province))).json()
    expert = (await client_admin.post(BASE, json={
        "numero_ordre": _numero("EC"), "nom_denomination": "EXPERT salarié",
        "type_ec": "EC", "categorie_personne": "Personne Physique",
        "statut_professionnel": "Salarié", "nom_employeur": "ABC", "province_attache": province,
    })).json()

    experts = (await client_admin.get(BASE, params={
        "province_attache": province, "sans_stagiaires": True, "include_summary": True,
    })).json()
    assert [e["id"] for e in experts["items"]] == [expert["id"]]
    assert experts["summary"]["total"] == 1

    stagiaires = (await client_admin.get(BASE, params={
        "province_attache": province, "category": "Stagiaire", "include_summary": True,
    })).json()
    assert [e["id"] for e in stagiaires["items"]] == [stagiaire["id"]]
    assert stagiaires["summary"]["total"] == 1
    assert stagiaires["summary"]["stagiaire"] == 1

    # L'encaissement ne filtre pas : il trouve le stagiaire, qui paie lui aussi.
    tous = (await client_admin.get(BASE, params={"province_attache": province})).json()
    assert {e["id"] for e in tous} == {stagiaire["id"], expert["id"]}


@pytest.mark.asyncio
async def test_annee_de_stage_en_annees_revolues(client_admin: AsyncClient) -> None:
    province = f"Prov-{uuid.uuid4().hex[:6]}"
    debuts = {
        "1": _il_y_a(30),
        "2": _il_y_a(430),
        "3": _il_y_a(800),
        "terme": _il_y_a(1200),
        "inconnue": None,
    }
    ids = {}
    for annee, debut in debuts.items():
        cree = await client_admin.post(BASE, json=_stagiaire(
            province_attache=province,
            date_debut_stage=debut.isoformat() if debut else None,
        ))
        assert cree.status_code == 201, cree.text
        ids[annee] = cree.json()["id"]

    for annee, attendu in ids.items():
        liste = (await client_admin.get(BASE, params={
            "province_attache": province, "category": "Stagiaire", "annee_stage": annee,
        })).json()
        assert [e["id"] for e in liste] == [attendu], annee

    resume = (await client_admin.get(BASE, params={
        "province_attache": province, "category": "Stagiaire", "include_summary": True,
    })).json()["summary"]
    assert (resume["stage_1"], resume["stage_2"], resume["stage_3"]) == (1, 1, 1)
    assert (resume["stage_terme"], resume["stage_inconnue"]) == (1, 1)


@pytest.mark.asyncio
async def test_inscription_au_tableau_change_le_numero_et_garde_le_stage(client_admin: AsyncClient) -> None:
    stagiaire = (await client_admin.post(BASE, json=_stagiaire(
        maitre_stage="KALALA Marie", date_debut_stage="2022-09-01",
    ))).json()
    numero_expert = _numero("EC")

    resp = await client_admin.post(f"{BASE}/category-change", json={
        "expert_id": stagiaire["id"],
        "new_category": "en_cabinet",
        "cabinet_attache": "Cabinet Conseil",
        "nouveau_numero_ordre": numero_expert,
        "reason": "Inscription au Tableau",
    })
    assert resp.status_code == 200, resp.text
    historique = resp.json()
    assert historique["old_category"] == "stagiaire"
    assert historique["old_data"]["numero_ordre"] == stagiaire["numero_ordre"]

    fiche = (await client_admin.get(f"{BASE}/{stagiaire['id']}")).json()
    assert fiche["numero_ordre"] == numero_expert
    assert fiche["statut_professionnel"] == "En Cabinet"
    # Le stage accompli reste sur la fiche.
    assert fiche["maitre_stage"] == "KALALA Marie"
    assert fiche["date_debut_stage"] == "2022-09-01"


@pytest.mark.asyncio
async def test_numero_deja_pris_ou_expert_deja_inscrit_refuses(client_admin: AsyncClient) -> None:
    stagiaire = (await client_admin.post(BASE, json=_stagiaire())).json()
    autre = (await client_admin.post(BASE, json=_stagiaire())).json()

    pris = await client_admin.post(f"{BASE}/category-change", json={
        "expert_id": stagiaire["id"], "new_category": "salarie", "nom_employeur": "ABC",
        "nouveau_numero_ordre": autre["numero_ordre"],
    })
    assert pris.status_code == 409

    # Un expert déjà inscrit ne change pas de numéro par cette voie.
    expert = (await client_admin.post(BASE, json={
        "numero_ordre": _numero("EC"), "nom_denomination": "EXPERT", "type_ec": "EC",
        "categorie_personne": "Personne Physique", "statut_professionnel": "Salarié", "nom_employeur": "ABC",
    })).json()
    refuse = await client_admin.post(f"{BASE}/category-change", json={
        "expert_id": expert["id"], "new_category": "independant", "nif": "A1X",
        "nouveau_numero_ordre": _numero("EC"),
    })
    assert refuse.status_code == 400

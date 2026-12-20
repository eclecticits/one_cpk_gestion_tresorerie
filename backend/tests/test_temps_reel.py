"""Canal temps réel : une écriture réussie prévient les navigateurs de son organisation."""

import asyncio
import json
import uuid

import pytest

from app.api.v1.endpoints import evenements
from app.core import temps_reel


def test_seules_les_ecritures_reussies_s_annoncent():
    assert temps_reel.chemin_a_publier("POST", "/api/v1/caisses", 201) == "/caisses"
    assert temps_reel.chemin_a_publier("PATCH", "/api/v1/comptes-bancaires/3", 200) == "/comptes-bancaires/3"
    assert temps_reel.chemin_a_publier("GET", "/api/v1/caisses", 200) is None
    assert temps_reel.chemin_a_publier("POST", "/api/v1/caisses", 422) is None
    # La connexion et le flux lui-même ne changent aucune donnée partagée.
    assert temps_reel.chemin_a_publier("POST", "/api/v1/auth/login", 200) is None
    assert temps_reel.chemin_a_publier("POST", "/api/v1/evenements", 200) is None


async def test_une_ecriture_reussie_est_publiee_pour_son_organisation(
    app_client, admin_access_token, test_admin_user, monkeypatch,
):
    publies = []

    async def publier(organisation_id, methode, chemin):
        publies.append((organisation_id, methode, chemin))

    monkeypatch.setattr(temps_reel, "publier", publier)
    entetes = {"Authorization": f"Bearer {admin_access_token}", "X-Tenant-ID": str(test_admin_user.organisation_id)}
    code = f"TR-{uuid.uuid4().hex[:8]}"
    reponse = await app_client.post("/api/v1/projets-activites", json={"code": code, "libelle": "Temps réel"}, headers=entetes)
    assert reponse.status_code == 201, reponse.text
    assert publies == [(test_admin_user.organisation_id, "POST", "/projets-activites")]

    # Refusée : rien n'est annoncé.
    publies.clear()
    refusee = await app_client.post("/api/v1/projets-activites", json={}, headers=entetes)
    assert refusee.status_code == 422
    assert publies == []


class _Requete:
    def __init__(self):
        self.parti = False

    async def is_disconnected(self):
        return self.parti


async def test_le_flux_relaie_les_avis_de_son_organisation_seulement(monkeypatch):
    monkeypatch.setattr(temps_reel, "redis_disponible", lambda: True)

    async def sans_redis():
        await asyncio.sleep(3600)

    monkeypatch.setattr(temps_reel, "_ecouter", sans_redis)
    requete = _Requete()
    flux = evenements.flux_evenements(requete, 7, battement=0.05)
    assert json.loads((await flux.__anext__()).split("data: ")[1]) == {"temps_reel": True}

    suivant = asyncio.ensure_future(flux.__anext__())
    await asyncio.sleep(0.01)
    temps_reel._distribuer(8, json.dumps({"methode": "POST", "chemin": "/caisses"}))  # autre organisation
    temps_reel._distribuer(7, json.dumps({"methode": "PATCH", "chemin": "/caisses/1"}))
    assert await suivant == 'data: {"methode": "PATCH", "chemin": "/caisses/1"}\n\n'
    # Sans avis, un battement garde la connexion ouverte.
    assert await flux.__anext__() == ": battement\n\n"

    requete.parti = True
    with pytest.raises(StopAsyncIteration):
        await flux.__anext__()
    assert 7 not in temps_reel._abonnes
    if temps_reel._ecoute is not None:
        temps_reel._ecoute.cancel()
        temps_reel._ecoute = None


async def test_sans_redis_le_flux_le_dit_et_s_arrete(monkeypatch):
    monkeypatch.setattr(temps_reel, "redis_disponible", lambda: False)
    morceaux = [m async for m in evenements.flux_evenements(_Requete(), 7)]
    assert morceaux == ['event: etat\ndata: {"temps_reel": false}\n\n']

"""Statut d'abonnement lu à chaque écriture : une console muette n'est pas réinterrogée à chaque requête."""

from app.api import deps


def _faux_cache(monkeypatch):
    stock: dict = {}

    async def get(cle):
        return stock.get(cle)

    async def set_(cle, valeur, ttl=None):
        stock[cle] = valeur
        return True

    monkeypatch.setattr(deps, "cache_get", get)
    monkeypatch.setattr(deps, "cache_set", set_)
    return stock


async def test_une_console_muette_n_est_interrogee_qu_une_fois(monkeypatch):
    stock = _faux_cache(monkeypatch)
    appels = []

    async def console(tenant_id):
        appels.append(tenant_id)
        return None

    monkeypatch.setattr(deps, "_fetch_saas_status", console)
    assert await deps.get_cached_saas_status(7) is None
    assert await deps.get_cached_saas_status(7) is None
    assert appels == [7]
    assert stock["saas:status:7"] == ""


async def test_un_statut_rendu_par_la_console_est_garde(monkeypatch):
    _faux_cache(monkeypatch)
    appels = []

    async def console(tenant_id):
        appels.append(tenant_id)
        return "ACTIVE"

    monkeypatch.setattr(deps, "_fetch_saas_status", console)
    assert await deps.get_cached_saas_status(3) == "ACTIVE"
    assert await deps.get_cached_saas_status(3) == "ACTIVE"
    assert appels == [3]

"""Accès à l'API Xtream du fournisseur."""
import httpx

from . import config


def api_url() -> str:
    return f"{config.PROVIDER_URL}/player_api.php"


def base_params() -> dict:
    return {"username": config.PROVIDER_USER, "password": config.PROVIDER_PASS}


def get(action: str | None = None, timeout: float = 300, **params):
    query = base_params()
    if action:
        query["action"] = action
    query.update({k: v for k, v in params.items() if v is not None})
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        r = client.get(api_url(), params=query)
        r.raise_for_status()
        return r.json()


async def aget(action: str, **params):
    query = base_params()
    query["action"] = action
    query.update({k: v for k, v in params.items() if v is not None})
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        r = await client.get(api_url(), params=query)
        r.raise_for_status()
        return r.json()


def stream_url(kind: str, stream_file: str) -> str:
    """kind = live | movie | series ; stream_file = '4521.ts' par ex."""
    return f"{config.PROVIDER_URL}/{kind}/{config.PROVIDER_USER}/{config.PROVIDER_PASS}/{stream_file}"

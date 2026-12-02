"""Access to Copernicus Sentinel data through openEO on the Copernicus Data Space Ecosystem.

Requires the optional dependency group `eo` (pip install -e ".[eo]").
The free tier gives a monthly openEO credit allowance; keep areas small while developing.
"""

from __future__ import annotations

from sinon.config import settings

CDSE_OPENEO_URL = "openeo.dataspace.copernicus.eu"


def connect():
    """Return an authenticated openEO connection."""
    try:
        import openeo
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError('install the "eo" extra: pip install -e ".[eo]"') from exc

    conn = openeo.connect(CDSE_OPENEO_URL)
    if settings.cdse_client_id and settings.cdse_client_secret:
        conn.authenticate_oidc_client_credentials(
            client_id=settings.cdse_client_id, client_secret=settings.cdse_client_secret
        )
    else:
        # Interactive device-code login, convenient on a laptop.
        conn.authenticate_oidc()
    return conn


# TODO v0.1: load_collection helpers for SENTINEL1_GRD, SENTINEL2_L2A, SENTINEL_5P_L2
# with a bbox + date range, and download to cache/ (never to the repo).

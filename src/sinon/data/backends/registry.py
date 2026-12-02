"""Pick a backend for a collection: free and account-less first."""

from __future__ import annotations

from sinon.data.backends.base import DataBackend
from sinon.data.backends.stac import CopernicusDataSpace, EarthSearch, PlanetaryComputer

# Order matters: the first backend that serves a collection wins.
DEFAULT_PRIORITY: tuple[type[DataBackend], ...] = (EarthSearch, PlanetaryComputer, CopernicusDataSpace)

BACKENDS: dict[str, type[DataBackend]] = {cls.name: cls for cls in DEFAULT_PRIORITY}


def get_backend(name: str, **kwargs) -> DataBackend:
    if name not in BACKENDS:
        raise ValueError(f"unknown backend {name!r}; choose from {sorted(BACKENDS)}")
    return BACKENDS[name](**kwargs)


def choose_backend(
    collection: str,
    *,
    allow_account: bool = False,
    allow_paid: bool = False,
    **kwargs,
) -> DataBackend:
    for cls in DEFAULT_PRIORITY:
        if cls.requires_account and not allow_account:
            continue
        if cls.collections.get(collection) is None:
            continue
        backend = cls(**kwargs)
        if backend.supports(collection, allow_paid=allow_paid):
            return backend
    raise LookupError(
        f"no backend serves {collection!r} with allow_account={allow_account}, "
        f"allow_paid={allow_paid}"
    )

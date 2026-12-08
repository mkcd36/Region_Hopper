"""Registry of tour-operator adapters. Intrepid is the only one implemented."""

from __future__ import annotations

from region_hopper.adapters.base import SiteAdapter
from region_hopper.adapters.intrepid import IntrepidAdapter
from region_hopper.errors import RegionHopperError

ADAPTERS: tuple[SiteAdapter, ...] = (IntrepidAdapter(),)


def adapter_for(url: str) -> SiteAdapter:
    for adapter in ADAPTERS:
        if adapter.matches(url):
            return adapter
    raise RegionHopperError(
        "No site adapter matches this URL. Supported operators: Intrepid Travel "
        "(www.intrepidtravel.com trip pages)."
    )

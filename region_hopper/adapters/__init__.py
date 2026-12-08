"""Operator adapters. Intrepid is the only implementation."""

from region_hopper.adapters.intrepid import IntrepidAdapter

ADAPTERS = (IntrepidAdapter(),)


def adapter_for(url: str):
    for adapter in ADAPTERS:
        if adapter.matches(url):
            return adapter
    known = ", ".join(adapter.name for adapter in ADAPTERS)
    raise ValueError(
        f"no adapter matches {url}. Supported operators: {known}. "
        "G Adventures, Exodus, and others are not implemented."
    )

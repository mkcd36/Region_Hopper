"""Operator adapters. Add one line to ADAPTERS per operator."""

from region_hopper.adapters.exodus import ExodusAdapter
from region_hopper.adapters.intrepid import IntrepidAdapter
from region_hopper.adapters.rcl import RclAdapter

ADAPTERS = (IntrepidAdapter(), ExodusAdapter(), RclAdapter())


def adapter_for(url: str):
    for adapter in ADAPTERS:
        if adapter.matches(url):
            return adapter
    known = ", ".join(adapter.name for adapter in ADAPTERS)
    raise ValueError(
        f"no adapter matches {url}. Supported operators: {known}. "
        "Others are not implemented."
    )

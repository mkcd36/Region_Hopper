"""Errors a caller can catch. These are failures of the run, not missing prices."""


class RegionHopperError(Exception):
    """The comparison could not be started or finished.

    A region that hides its price is not this error. That region is a row
    with status "unavailable" and a reason.
    """

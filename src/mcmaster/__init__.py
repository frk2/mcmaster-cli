"""mcmaster — search McMaster-Carr, read pricing, and download images and CAD.

Quick start::

    from mcmaster import McMaster

    with McMaster() as mcm:
        results = mcm.search("socket head cap screw", limit=5)
        for listing in results:
            print(listing.part_number, listing.price_text)

        item = mcm.item("91290A115")
        print(item.title, item.price_text, item.stock)

        mcm.download_cad("91290A115", "models", fmt="step")
        mcm.download_image("91290A115", "images")
"""

from __future__ import annotations

from .api import CAD_FORMATS, McMaster, from_url
from .errors import (
    AuthenticationError,
    DownloadError,
    McMasterError,
    NoResults,
    NotFound,
    RateLimited,
    SessionError,
)
from .models import (
    CadFile,
    Family,
    Image,
    Item,
    Listing,
    PriceBreak,
    SearchResults,
    SpecGroup,
)

__version__ = "0.1.0"

__all__ = [
    "McMaster",
    "CAD_FORMATS",
    "from_url",
    "SearchResults",
    "Listing",
    "Item",
    "CadFile",
    "Image",
    "PriceBreak",
    "SpecGroup",
    "Family",
    "McMasterError",
    "SessionError",
    "AuthenticationError",
    "RateLimited",
    "NotFound",
    "NoResults",
    "DownloadError",
    "__version__",
]

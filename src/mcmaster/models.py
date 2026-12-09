"""Data model returned by the McMaster API.

Everything is a plain dataclass, so results serialise with ``.to_dict()`` and
``json.dumps``.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterator, List, Optional


class Serializable:
    """Mixin adding ``to_dict()`` for JSON-friendly output."""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)  # type: ignore[arg-type]

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)


@dataclass
class Image(Serializable):
    """A product image (one image, several render sizes)."""

    thumbnail_url: str = ""
    small_url: str = ""
    large_url: str = ""
    url: str = ""  #: large image, absolute
    width: Optional[int] = None
    height: Optional[int] = None
    id: Optional[int] = None
    alt: str = ""
    caption: str = ""


@dataclass
class CadFile(Serializable):
    """One downloadable CAD file offered for a part."""

    name: str = ""  #: McMaster's label, e.g. ``3-D STEP``
    path: str = ""  #: path as returned by the site, e.g. ``/mvD/Library/CAD2/.../X.STEP``
    url: str = ""  #: absolute download URL
    extension: str = ""  #: ``STEP``, ``IGS``, ``X_T``, ...
    dimension: str = ""  #: ``2-D`` or ``3-D``
    simplified: bool = False
    preference: str = ""

    @property
    def filename(self) -> str:
        """Original filename from the site (URL-decoded)."""
        from urllib.parse import unquote

        return unquote(self.path.rsplit("/", 1)[-1])


@dataclass
class PriceBreak(Serializable):
    """One row of a quantity/price break table."""

    quantity: str = ""  #: e.g. ``1-24 Each``
    price_text: str = ""  #: e.g. ``$8.18``
    price: Optional[float] = None
    level: Optional[int] = None


@dataclass
class SpecGroup(Serializable):
    """A group of related specs, e.g. ``Thread`` -> ``Size``, ``Spacing``."""

    name: str = ""
    specs: List[Dict[str, str]] = field(default_factory=list)


@dataclass
class Listing(Serializable):
    """A row from a search result table."""

    part_number: str = ""
    specs: Dict[str, str] = field(default_factory=dict)
    price: Optional[float] = None
    price_text: Optional[str] = None
    package_quantity: Optional[int] = None
    unit_price: Optional[float] = None
    unit: Optional[str] = None
    url: str = ""
    product_family: Optional[str] = None
    item: Optional["Item"] = None  #: populated by ``search(details=N)``

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        price = self.price_text or "n/a"
        return f"{self.part_number}  {price}"


@dataclass
class Item(Serializable):
    """Full detail for a single part number."""

    part_number: str = ""
    title: str = ""
    short_title: str = ""
    variant_description: str = ""
    description: str = ""
    url: str = ""
    specs: Dict[str, str] = field(default_factory=dict)
    spec_groups: List[SpecGroup] = field(default_factory=list)
    images: List[Image] = field(default_factory=list)
    cad_files: List[CadFile] = field(default_factory=list)
    price_text: Optional[str] = None
    price: Optional[float] = None
    price_breaks: List[PriceBreak] = field(default_factory=list)
    unit: Optional[str] = None
    stock: Optional[str] = None
    discontinued: bool = False
    discontinued_message: str = ""
    breadcrumbs: List[str] = field(default_factory=list)

    @property
    def dimensions(self) -> str:
        """The part's ``2-D``/``3-D`` availability summary, e.g. ``2-D, 3-D``."""
        seen = []
        for cad in self.cad_files:
            if cad.dimension and cad.dimension not in seen:
                seen.append(cad.dimension)
        return ", ".join(seen)

    def cad(self, name: str) -> Optional[CadFile]:
        """Look up a CAD file by label or extension (case-insensitive)."""

        def normalise(value: str) -> str:
            return re.sub(r"[\s_-]+", " ", (value or "").strip().lower())

        want = normalise(name)
        for cad in self.cad_files:
            if want in (normalise(cad.name), normalise(cad.extension), normalise(cad.preference)):
                return cad
        for cad in self.cad_files:
            if want and want in normalise(cad.name):
                return cad
        return None

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        return f"{self.part_number}  {self.title}"


@dataclass
class Family(Serializable):
    """A product-family card or an outline entry, e.g. ``Steel Socket Head Screws``."""

    title: str = ""
    product_count: int = 0
    family_id: str = ""
    attr_ids: List[str] = field(default_factory=list)
    value_ids: List[str] = field(default_factory=list)
    kind: str = ""  #: ``ORGANIZING`` (family card) or ``PRODUCT_OUTLINE`` (category list)


@dataclass
class SearchResults(Serializable):
    """The result of :meth:`mcmaster.McMaster.search`."""

    query: str = ""
    url: str = ""
    search_type: str = "term"  #: ``term`` or ``part``
    total: int = 0
    listings: List[Listing] = field(default_factory=list)
    result_id: Optional[int] = None
    product_family: Optional[str] = None
    search_name: Optional[str] = None
    families: List[Family] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.listings)

    def __iter__(self) -> Iterator[Listing]:
        return iter(self.listings)

    def __getitem__(self, index: int) -> Listing:
        return self.listings[index]

    @property
    def part_numbers(self) -> List[str]:
        return [listing.part_number for listing in self.listings]

    def cheapest(self) -> Optional[Listing]:
        priced = [l for l in self.listings if l.price is not None]
        return min(priced, key=lambda l: l.price or 0.0) if priced else None

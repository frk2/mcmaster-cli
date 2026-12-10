"""High level McMaster-Carr API.

Example
-------
>>> from mcmaster import McMaster
>>> mcm = McMaster()
>>> results = mcm.search("socket head cap screw", limit=10)
>>> results[0].part_number
'91290A115'
>>> item = mcm.item("91290A115")
>>> item.price_text
'$13.23 per pack of 100'
>>> mcm.download_cad("91290A115", "models/")
[PosixPath('models/91290A115.step')]
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from . import models
from ._parse import (
    SearchAnswer,
    absolutise,
    build_filter_index,
    find_tables,
    find_tiles,
    loads,
    parse_item,
    parse_pricing,
    parse_search_answer,
    parse_stock,
    parse_table,
    pick_family,
)
from .client import BASE, Session
from .errors import McMasterError, NoResults

#: Canonical CAD format name -> (label fragment, extension, simplified)
CAD_FORMATS: Dict[str, tuple] = {
    "step": ("3-D STEP", "STEP", False),
    "step-simplified": ("3-D STEP", "STEP", True),
    "iges": ("3-D IGES", "IGS", False),
    "igs": ("3-D IGES", "IGS", False),
    "sat": ("3-D SAT", "SAT", False),
    "parasolid": ("3-D PARASOLID", "X_T", False),
    "x_t": ("3-D PARASOLID", "X_T", False),
    "solidworks": ("3-D SOLIDWORKS", "SLDPRT", False),
    "sldprt": ("3-D SOLIDWORKS", "SLDPRT", False),
    "pdf-3d": ("3-D PDF", "PDF", False),
    "dxf": ("2-D DXF", "DXF", False),
    "dwg": ("2-D DWG", "DWG", False),
    "edrw": ("2-D EDRW", "EDRW", False),
    "pdf": ("2-D PDF", "PDF", False),
    "solidworks-2d": ("2-D SOLIDWORKS", "SLDDRW", False),
    "slddrw": ("2-D SOLIDWORKS", "SLDDRW", False),
}

SEARCH_TERM_URL = BASE + "/products/?searchTerm={query}"
#: How many category/family steps we will walk before giving up on a grid.
NAVIGATION_HOPS = 3
CONTENT_FEATURES = (
    "disabledraftpns,enableclosealternativescalculation,enableetorightclick,"
    "enablemnitpns,expdjrnyrtrk,mostlikelyproductsexpansion,retirelegacyimagedecider,"
    "rmvvwprtpflp,servertableestimation,showaionnav,showclosealternatives,"
    "showpresentationvideos,sortsequencedpfattributevaluesfirst"
)
ITEM_FEATURES = (
    "enablebreadcrumbs,enableetorightclick,enablepresentationcrumb,"
    "enablerewriteetoeventchain,ipv,rtrvcadviarps,showaionpd,"
    "sortsequencedpfattributevaluesfirst"
)


class McMaster:
    """Client for searching McMaster-Carr and pulling product data and CAD files."""

    def __init__(
        self,
        *,
        cache_dir: Optional[str | Path] = None,
        session_file: Optional[str | Path] = None,
        min_interval: float = 1.0,
        timeout: float = 40.0,
        headless: bool = True,
        auto_refresh: bool = True,
        log: Optional[Any] = None,
    ) -> None:
        self.session = Session(
            cache_dir=cache_dir,
            session_file=session_file,
            min_interval=min_interval,
            timeout=timeout,
            headless=headless,
            auto_refresh=auto_refresh,
            log=log,
        )
        self._items: Dict[str, models.Item] = {}

    # ------------------------------------------------------------------ helpers
    @property
    def api_version(self) -> str:
        return self.session.api_version

    def __enter__(self) -> "McMaster":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    def close(self) -> None:
        self.session.close()

    def _path(self, endpoint: str) -> str:
        return f"/{self.api_version}/{endpoint.lstrip('/')}"

    # ------------------------------------------------------------------ searching
    def _search_answer(self, query: str):
        response = self.session.get(
            self._path("Search/WebSrchEng.aspx"),
            params={
                "inpArgTxt": query,
                "ignoreTranslationTooLong": "true",
                "useComponentPNSearch": "true",
                "usePNDescSearch": "true",
                "promptCfg": "mpn:mpn-v2.1",
            },
            referer=BASE + "/",
        )
        return parse_search_answer(json.loads(response.text.lstrip("\ufeff")))

    def _content_webpart(
        self,
        result_id: int,
        search_name: str,
        events: List[Dict[str, Any]],
    ):
        response = self.session.get(
            self._path("Navigate/ContentWebPart.aspx"),
            params={
                "cntnrIDtxt": "ProdPageContent",
                "srchidtxt": str(result_id),
                "srchrslttxt": search_name,
                "cssAlias": "undefined",
                "useSpecSearchConversionLogicToggle": "true",
                "ServerHorizontalPivotNonNullCheck": "true",
                "clientNavigationEvents": json.dumps(events, separators=(",", ":")),
                "useEs6": "true",
                "features": CONTENT_FEATURES,
            },
            referer=SEARCH_TERM_URL.format(query=search_name.replace(" ", "+")),
        )
        return loads(response.text)

    def _fetch_table(
        self,
        result_id: int,
        search_name: str,
        family: Optional[str] = None,
        spec_entities: Optional[Sequence[str]] = None,
    ):
        """Walk McMaster's navigation until a product grid comes back.

        A narrow search answers with a grid straight away; a broad one ("screws")
        answers with a list of product categories and, once ``family`` is chosen,
        family cards and then a grid.  Without ``family`` the categories are
        returned as-is for the caller to pick one.  Each step replays the search
        plus the accumulated navigation events.

        ``spec_entities`` are underlying attribute-value IDs selected with a
        ``SPEC`` event (McMaster's live filter), so the returned grid is already
        narrowed server-side.
        """
        search_event = {
            "values": {"searchTerms": [result_id]},
            "selectionType": "SEARCH",
            "type": "SEARCHTERM",
        }
        events: List[Dict[str, Any]] = [search_event]
        if spec_entities:
            events.append(_spec_event(spec_entities))
        payload = self._content_webpart(result_id, search_name, events)
        families: List[models.Family] = []
        chosen: Optional[models.Family] = None
        matched = False
        used: set = set()

        for _ in range(NAVIGATION_HOPS):
            if find_tables(payload):
                break
            candidates = find_tiles(payload)
            if not candidates:
                break
            families.extend(candidates)

            # A broad query lands on a list of product *categories* (outline
            # tiles) first; return them for the caller to pick one rather than
            # silently drilling into the first.  ``--family`` selects a category.
            if family is None and candidates[0].kind != "ORGANIZING":
                break

            tile = pick_family(candidates, family)
            if tile is None:
                tile = candidates[0]
            elif family:
                matched = True

            key = (tile.kind, tile.family_id)
            if key in used:
                break
            used.add(key)

            events.append(_tile_event(tile))
            payload = self._content_webpart(result_id, search_name, events)
            chosen = tile

        unique: List[models.Family] = []
        seen: set = set()
        for item in families:
            key = (item.title, item.family_id, item.kind)
            if key not in seen:
                seen.add(key)
                unique.append(item)
        return payload, chosen, unique, matched

    def search(
        self,
        query: str,
        *,
        limit: Optional[int] = None,
        offset: int = 0,
        details: int = 0,
        include_stock: bool = False,
        filters: Optional[Dict[str, str]] = None,
        family: Optional[str] = None,
        sort: Optional[str] = None,
    ) -> models.SearchResults:
        """Search the catalog.

        Parameters
        ----------
        query:
            Free text ("socket head cap screw") or a part number ("91290A115").
        limit / offset:
            Slice the result rows.  The full table is still downloaded (McMaster
            returns it in one payload).
        details:
            Enrich the first *N* listings with full item data (unit price, price
            breaks, images, CAD files, specs).
        include_stock:
            Also fetch the delivery estimate for enriched listings.
        filters:
            Plain substring filters applied to spec columns, e.g.
            ``{"Thread Size": "M3", "Material": "steel"}``.
        family:
            Which product family's grid to return.  Searches often span several
            families ("Steel Socket Head Screws", "Stainless Steel …"); the first
            one is used by default.  Use :attr:`SearchResults.families` to see them.
        sort:
            ``price``, ``price-desc``, ``part`` or a spec column name.
        """
        query = (query or "").strip()
        if not query:
            raise McMasterError("query must not be empty")

        answer = self._search_answer(query)
        if answer.kind == "part" and answer.part_number:
            item = self.item(answer.part_number, include_stock=include_stock)
            listing = models.Listing(
                part_number=item.part_number,
                specs=dict(item.specs),
                price=item.price,
                price_text=item.price_text,
                unit=item.unit,
                url=item.url,
                item=item,
            )
            return models.SearchResults(
                query=query,
                url=item.url,
                search_type="part",
                total=1,
                listings=[listing],
                search_name=answer.name,
            )

        if not answer.result_id:
            # McMaster read the query as specs rather than a term (``-1`` id);
            # ``Unions.Results`` carries the real searches it would offer.
            if answer.unions:
                first = answer.unions[0]
                # Fold the first ambiguous reading in as a best guess, so a query
                # like "608" actually narrows to the 608 bearing trade number.
                specs = list(first["specs"])
                for group in first["ambiguous_specs"]:
                    if group and group[0].get("value_id") is not None:
                        specs.append(group[0])
                        break
                answer = SearchAnswer(
                    kind="term",
                    result_id=first["result_id"],
                    name=first["name"] or None,
                    specs=specs,
                )
            else:
                readings = _describe_specs(answer.specs, answer.ambiguous_specs)
                if readings:
                    raise NoResults(query, f"McMaster reads {query!r} as {readings}")
                raise NoResults(query)

        # Specs McMaster already parsed out of the query ("M6 × 40 mm") narrow the
        # grid server-side; we only need their underlying value IDs.
        spec_entities: List[str] = [
            str(spec["value_id"]) for spec in answer.specs if spec.get("value_id") is not None
        ]

        # Explicit ``filters`` need the table's value metadata to resolve to entity
        # IDs, so fetch once (no filter) to build the index when they are present.
        if filters:
            probe, _, _, _ = self._fetch_table(answer.result_id, answer.name or query, family)
            spec_entities.extend(_resolve_spec_entities(build_filter_index(probe), filters))

        payload, tile, tiles, matched = self._fetch_table(
            answer.result_id,
            answer.name or query,
            family,
            spec_entities=spec_entities or None,
        )
        if family and tiles and not matched:
            available = ", ".join(f.title for f in tiles[:8])
            raise McMasterError(f"no product family matching {family!r} (available: {available})")

        table = parse_table(
            payload,
            product_family=(tile.title if tile else None),
            families=tiles,
        )
        if not table.rows and not find_tables(payload):
            if tiles:
                # A broad query landed on a list of product categories; hand them
                # back for the caller to pick one instead of raising "no results".
                return models.SearchResults(
                    query=query,
                    url=SEARCH_TERM_URL.format(query=query.replace(" ", "+")),
                    search_type="term",
                    total=sum(f.product_count for f in tiles),
                    listings=[],
                    result_id=answer.result_id,
                    product_family=None,
                    search_name=answer.name,
                    families=tiles,
                )
            raise NoResults(query)

        listings = table.rows
        if filters:
            # Server-side narrowing handles the resolvable specs; this catches any
            # filter that did not map to an entity (unknown column or value).
            listings = [l for l in listings if _matches(l, filters)]

        if sort:
            listings = sort_listings(listings, sort)

        total = len(listings)
        listings = listings[offset:] if offset else listings
        if limit is not None:
            listings = listings[:limit]

        if details:
            for listing in listings[:details]:
                try:
                    listing.item = self.item(
                        listing.part_number, include_stock=include_stock
                    )
                except McMasterError:
                    listing.item = None

        return models.SearchResults(
            query=query,
            url=SEARCH_TERM_URL.format(query=query.replace(" ", "+")),
            search_type="term",
            total=total,
            listings=listings,
            result_id=answer.result_id,
            product_family=table.product_family,
            search_name=answer.name,
            families=table.families,
        )

    # ------------------------------------------------------------- filter facets
    def facets(
        self,
        query: str,
        *,
        family: Optional[str] = None,
    ) -> Dict[str, List[str]]:
        """The live-filter values available for a search, keyed by spec column.

        Returns ``{column: [value, ...]}`` in McMaster's own sort order, e.g.
        ``{"Thread Size": ["M3 × 0.5 mm", "M4 × 0.7 mm", ...], ...}``.  These are
        the same values the site's filter panel offers after a search.
        """
        query = (query or "").strip()
        if not query:
            raise McMasterError("query must not be empty")
        answer = self._search_answer(query)
        if answer.kind == "part" or not answer.result_id:
            return {}
        payload, _, _, _ = self._fetch_table(answer.result_id, answer.name or query, family)
        return {
            column: [value for value, _ in values]
            for column, values in build_filter_index(payload).items()
        }

    # ------------------------------------------------------------------ items
    def item(
        self,
        part_number: str,
        *,
        include_stock: bool = True,
        include_price: bool = True,
        use_cache: bool = True,
    ) -> models.Item:
        """Fetch full details for one part number."""
        part_number = (part_number or "").strip()
        if not part_number:
            raise McMasterError("part number must not be empty")
        key = part_number.upper()
        if use_cache and key in self._items:
            cached = self._items[key]
            if include_stock and cached.stock is None:
                cached.stock = self._stock(part_number)
            return cached

        referer = f"{BASE}/{part_number}/"
        events = [
            {
                "type": "ORDERINGMASTERPARTNUMBER",
                "selectionType": "SELECTION",
                "values": {"entities": part_number, "preselectedComponentPartNumber": ""},
            }
        ]
        response = self.session.get(
            self._path("Navigate/ItmPrsnttnWebPart.aspx"),
            params={
                "partnbrtxt": part_number,
                "componentpartnbrtxt": "",
                "possiblecompnbrtxt": "",
                "attrcompitmids": "",
                "attrnm": "",
                "attrval": "",
                "cntnridtxt": "MainContent",
                "proddtllnkclickedInd": "false",
                "printprsnttnInd": "false",
                "cssAlias": "undefined",
                "clientNavigationEvents": json.dumps(events, separators=(",", ":")),
                "screenDensity": "1",
                "useEs6": "true",
                "features": ITEM_FEATURES,
            },
            referer=referer,
        )
        from ._parse import loads

        payload = loads(response.text)
        item = parse_item(payload)
        if not item.part_number:
            item.part_number = part_number
            item.url = referer

        if include_price:
            pricing = self._pricing(part_number)
            item.price_text = pricing.price_text
            item.price = pricing.price
            item.unit = pricing.unit
            item.price_breaks = pricing.breaks
            item.discontinued = pricing.discontinued
            item.discontinued_message = pricing.discontinued_message

        if include_stock:
            item.stock = self._stock(part_number)

        if use_cache:
            self._items[key] = item
        return item

    def _pricing(self, part_number: str):
        response = self.session.get(
            self._path("WebParts/OrderServer/ItmPrsnttnDynamicDat.aspx"),
            params={
                "acttxt": "dynamicdat",
                "partnbrtxt": part_number,
                "possiblecompnbrtxt": "",
                "isinlnspec": "false",
                "attrCompIds": "",
                "attrnm": "",
                "attrval": "",
                "cssAlias": "undefined",
                "useEs6": "true",
            },
            referer=f"{BASE}/{part_number}/",
        )
        return parse_pricing(json.loads(response.text.lstrip("\ufeff")))

    def _stock(self, part_number: str) -> Optional[str]:
        response = self.session.get(
            self._path("WebParts/OrderServer/ItmPrsnttnDynamicDat.aspx"),
            params={
                "acttxt": "getstockstatus",
                "partnbrtxt": part_number,
                "possiblecompnbrtxt": "",
                "isinlnspec": "false",
                "attrCompIds": "",
                "attrnm": "",
                "attrval": "",
                "cssAlias": "undefined",
                "useEs6": "true",
            },
            referer=f"{BASE}/{part_number}/",
        )
        return parse_stock(json.loads(response.text.lstrip("\ufeff")))

    def price(self, part_number: str) -> models.Listing:
        """Return just the price information for a part."""
        pricing = self._pricing(part_number)
        return models.Listing(
            part_number=part_number,
            price=pricing.price,
            price_text=pricing.price_text,
            unit=pricing.unit,
            url=f"{BASE}/{part_number}/",
        )

    # ------------------------------------------------------------------ CAD
    def cad_files(self, part_number: str) -> List[models.CadFile]:
        """All 2-D/3-D CAD files McMaster offers for a part."""
        return self.item(part_number, include_stock=False, include_price=False).cad_files

    def download_cad(
        self,
        part_number: str,
        dest: str | Path = ".",
        fmt: str = "step",
        *,
        formats: Optional[Sequence[str]] = None,
        all_formats: bool = False,
        keep_names: bool = False,
        overwrite: bool = False,
    ) -> List[Path]:
        """Download CAD files for a part.

        ``fmt`` may be ``step``, ``step-simplified``, ``iges``, ``sat``,
        ``parasolid``, ``solidworks``, ``dxf``, ``dwg``, ``pdf`` and friends.
        """
        item = self.item(part_number, include_stock=False, include_price=False)
        if not item.cad_files:
            raise McMasterError(f"no CAD files are published for {part_number}")

        wanted: List[models.CadFile]
        if all_formats:
            wanted = list(item.cad_files)
        else:
            wanted = []
            for name in formats or [fmt]:
                match = _find_cad(item.cad_files, name)
                if match is None:
                    available = ", ".join(sorted({c.name for c in item.cad_files}))
                    raise McMasterError(
                        f"{part_number} has no {name!r} file (available: {available})"
                    )
                wanted.append(match)

        dest_dir = Path(dest)
        dest_dir.mkdir(parents=True, exist_ok=True)
        saved: List[Path] = []
        used: Dict[str, str] = {}
        for cad in wanted:
            filename = _cad_filename(item.part_number, cad, keep_names=keep_names)
            previous = used.get(filename)
            if previous is not None and previous != cad.name:
                stem, dot, extension = filename.rpartition(".")
                suffix = _variant_slug(cad.name)
                filename = f"{stem}-{suffix}.{extension}" if dot else f"{filename}-{suffix}"
            used[filename] = cad.name
            target = dest_dir / filename
            if target.exists() and not overwrite:
                saved.append(target)
                continue
            self.session.download(cad.url, target, referer=f"{BASE}/{part_number}/")
            saved.append(target)
        return saved

    # ------------------------------------------------------------------ images
    def image_url(self, part_number: str, *, size: str = "large", index: int = 0) -> str:
        item = self.item(part_number, include_stock=False, include_price=False)
        if not item.images:
            raise McMasterError(f"no images published for {part_number}")
        if size not in ("large", "small", "thumbnail"):
            raise McMasterError("size must be 'large', 'small' or 'thumbnail'")
        try:
            image = item.images[index]
        except IndexError as exc:
            raise McMasterError(
                f"{part_number} has {len(item.images)} image(s); index {index} is out of range"
            ) from exc
        return {
            "large": image.large_url,
            "small": image.small_url,
            "thumbnail": image.thumbnail_url,
        }[size]

    def download_image(
        self,
        part_number: str,
        dest: str | Path = ".",
        *,
        size: str = "large",
        index: int = 0,
        all_images: bool = False,
        overwrite: bool = False,
    ) -> List[Path]:
        item = self.item(part_number, include_stock=False, include_price=False)
        if not item.images:
            raise McMasterError(f"no images published for {part_number}")
        images = item.images if all_images else [item.images[index]]
        dest_dir = Path(dest)
        dest_dir.mkdir(parents=True, exist_ok=True)
        saved: List[Path] = []
        for position, image in enumerate(images):
            url = {
                "large": image.large_url,
                "small": image.small_url,
                "thumbnail": image.thumbnail_url,
            }[size]
            if not url:
                continue
            suffix = Path(url.split("?")[0]).suffix or ".png"
            number = item.images.index(image) + 1 if all_images else index + 1
            name = f"{item.part_number}{'_' + str(number) if all_images else ''}{suffix}"
            target = dest_dir / name
            if target.exists() and not overwrite:
                saved.append(target)
                continue
            self.session.download(url, target, referer=f"{BASE}/{part_number}/")
            saved.append(target)
        return saved

    def download_images(self, part_number: str, dest: str | Path = ".", **kwargs: Any) -> List[Path]:
        kwargs.setdefault("all_images", True)
        return self.download_image(part_number, dest, **kwargs)

    # ------------------------------------------------------------------ bulk
    def download_cads(
        self,
        part_numbers: Iterable[str],
        dest: str | Path = ".",
        fmt: str = "step",
        **kwargs: Any,
    ) -> tuple:
        """Download one format for many parts.

        Returns ``(saved, errors)`` where ``saved`` maps part number to files and
        ``errors`` maps part number to the failure reason.
        """
        saved: Dict[str, List[Path]] = {}
        errors: Dict[str, str] = {}
        for part_number in part_numbers:
            try:
                saved[part_number] = self.download_cad(part_number, dest, fmt, **kwargs)
            except McMasterError as exc:
                saved[part_number] = []
                errors[part_number] = str(exc)
        return saved, errors


# --------------------------------------------------------------------------- helpers
def _tile_event(tile: models.Family) -> Dict[str, Any]:
    """The navigation event that selects a family card or a category entry."""
    if tile.kind.upper().startswith("PRODUCT_OUTLINE"):
        return {
            "values": {"ProductOutlineEntryId": tile.family_id},
            "selectionType": "SELECTION",
            "type": "PRODUCTOUTLINETILE",
        }
    return {
        "values": {
            "ProductFamilyId": tile.family_id,
            "ProductFamilyAttrIds": tile.attr_ids,
            "AttrValueIds": tile.value_ids,
        },
        "selectionType": "SELECTION",
        "type": "ORGANIZINGTILE",
    }


def _spec_event(entities: Sequence[str]) -> Dict[str, Any]:
    """The navigation event that narrows a grid by spec value (the live filter)."""
    return {
        "values": {"entities": [str(entity) for entity in entities]},
        "selectionType": "SELECTION",
        "type": "SPEC",
    }


def _resolve_spec_entities(
    index: Dict[str, List[Tuple[str, Tuple[str, ...]]]],
    filters: Dict[str, str],
) -> List[str]:
    """Resolve ``{column: value}`` filters to ``SPEC`` entity IDs.

    A composite value ("M6 × 1 mm" → ``[m6, 1 mm]``) is narrowed to the *shared*
    entity across every matching value, so "M6" selects the diameter while "M6 ×
    1 mm" selects that exact thread.  Filters that match nothing are skipped.
    """
    entities: List[str] = []
    for column, wanted in (filters or {}).items():
        bucket = next(
            (values for name, values in index.items() if _column_matches(name, column)),
            None,
        )
        if not bucket:
            continue
        matched = [set(ids) for value, ids in bucket if _value_matches(value, wanted)]
        if not matched:
            continue
        common = matched[0]
        for ids in matched[1:]:
            common &= ids
        entities.extend(sorted(common))
    return entities


def _column_matches(name: str, column: str) -> bool:
    """Match a spec column against a filter, ignoring the unit suffix.

    McMaster appends the unit once a grid is narrowed ("Lg." becomes "Lg., mm"),
    so a filter written against the unfiltered name must still match.
    """
    name = (name or "").strip().lower()
    column = (column or "").strip().lower()
    if not column:
        return False
    return name == column or name.startswith(column + ",") or name.startswith(column + " ")


def _describe_specs(
    specs: List[Dict[str, Any]],
    ambiguous_specs: List[List[Dict[str, Any]]],
) -> str:
    """Human description of the specs McMaster parsed out of a query."""
    parts: List[str] = []
    for spec in specs:
        parts.append(f"{spec['attribute']} {spec['value']}")
    for group in ambiguous_specs:
        by_attribute: Dict[str, List[str]] = {}
        for spec in group:
            by_attribute.setdefault(spec.get("attribute", ""), []).append(spec.get("value", ""))
        for attribute, values in by_attribute.items():
            parts.append(f"{attribute} ({', '.join(values)})")
    return "; ".join(part for part in parts if part)


def _value_matches(value: str, wanted: str) -> bool:
    """Token-boundary match: "40" matches "40 mm" but not "140 mm"."""
    value = (value or "").lower()
    wanted = (wanted or "").strip().lower()
    if not wanted:
        return False
    return re.search(r"(?<![a-z0-9])" + re.escape(wanted) + r"(?![a-z0-9])", value) is not None


def _matches(listing: models.Listing, filters: Dict[str, str]) -> bool:
    for column, wanted in filters.items():
        value = ""
        for name, spec in listing.specs.items():
            if _column_matches(name, column):
                value = spec
                break
        if not _value_matches(value, wanted):
            return False
    return True


def sort_listings(listings: List[models.Listing], order: str) -> List[models.Listing]:
    """Sort by ``price``, ``price-desc``, ``part`` or a spec column name."""
    key = (order or "").strip().lower()
    if key in ("price", "price-asc", "cheapest"):
        return sorted(listings, key=lambda l: (l.price is None, l.price or 0.0))
    if key in ("price-desc", "expensive"):
        return sorted(listings, key=lambda l: (l.price is None, -(l.price or 0.0)))
    if key == "part":
        return sorted(listings, key=lambda l: l.part_number)

    def spec_value(listing: models.Listing) -> str:
        for name, value in listing.specs.items():
            if name.lower() == key:
                return value
        return ""

    return sorted(listings, key=lambda l: spec_value(l).lower())


def _find_cad(cad_files: List[models.CadFile], fmt: str) -> Optional[models.CadFile]:
    key = (fmt or "step").strip().lower().replace("_", "-")
    spec = CAD_FORMATS.get(key)
    if spec is None:
        # Allow matching on a label or extension directly.
        for cad in cad_files:
            if key in (cad.name.lower(), cad.extension.lower()):
                return cad
        spec = (fmt.strip(), "", False)

    label, extension, simplified = spec
    candidates = [c for c in cad_files if c.simplified == simplified]
    for cad in candidates:
        if label and cad.name.lower() == label.lower():
            return cad
    if extension:
        for cad in candidates:
            if cad.extension.upper() == extension.upper():
                return cad
    for cad in candidates:
        if label and label.lower() in cad.name.lower():
            return cad
    return None


def _slug(text: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", (text or "").lower())).strip("-")


_FORMAT_WORDS = {
    "step", "iges", "igs", "sat", "parasolid", "solidworks", "pdf", "dxf", "dwg",
    "edrw", "sldprt", "slddrw", "x_t", "d", "3", "2",
}


def _variant_slug(name: str) -> str:
    """Turn ``3-D STEP no threads`` into ``no-threads``."""
    words = [w for w in re.split(r"[^a-z0-9]+", (name or "").lower()) if w]
    kept = [w for w in words if w not in _FORMAT_WORDS]
    return _slug(" ".join(kept)) or _slug(name)


def _cad_filename(part_number: str, cad: models.CadFile, *, keep_names: bool = False) -> str:
    extension = (cad.extension or "bin").lower()
    if keep_names:
        name = cad.filename or f"{part_number}.{extension}"
        if cad.simplified and "simplified" not in name.lower():
            stem, _, ext = name.rpartition(".")
            name = f"{stem}-simplified.{ext or extension}"
        return name
    suffix = "-simplified" if cad.simplified else ""
    return f"{part_number}{suffix}.{extension}"


def from_url(url: str) -> str:
    """Extract a part number from a McMaster URL or pasted text."""
    match = re.search(r"mcmaster\.com/(?:product/)?([0-9A-Z]{5,})", url or "", re.IGNORECASE)
    if match:
        return match.group(1).upper()
    match = re.search(r"\b(\d{3,}[0-9A-Z]{2,})\b", url or "", re.IGNORECASE)
    return match.group(1).upper() if match else (url or "").strip().upper()


__all__ = ["McMaster", "CAD_FORMATS", "from_url", "absolutise"]

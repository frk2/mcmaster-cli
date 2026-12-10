"""Parsers for McMaster's internal API payloads.

The site serves JSON either raw or wrapped as ``<10-digit length><json><html>``;
product tables arrive as deeply nested JSON whose markup is rendered client side.
"""

from __future__ import annotations

import html as html_lib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import models
from .errors import McMasterError

LENGTH_PREFIX = re.compile(r"^(\d{10})")
PLACEHOLDER_NAME = re.compile(r"^G[A-Z]\s*\d*\s*-\s*\S", re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")
MONEY_RE = re.compile(r"\$?\s*([\d,]+(?:\.\d+)?)")
NULL_VALUES = {"", "__", "-"}


# --------------------------------------------------------------------------- payloads
def unwrap(raw: str) -> str:
    """Strip the ``<length>`` prefix that some webparts prepend to their JSON."""
    if not raw:
        return raw
    stripped = raw.lstrip("\ufeff")
    if stripped[:1] in "{[":
        return stripped
    match = LENGTH_PREFIX.match(stripped)
    if match:
        length = int(match.group(1))
        body = stripped[10 : 10 + length]
        if body[:1] in "{[":
            return body
    return stripped


def loads(raw: str) -> Any:
    try:
        return json.loads(unwrap(raw))
    except ValueError as exc:
        raise McMasterError(f"unexpected payload from McMaster: {raw[:160]!r}") from exc


_NO_SPACE_BEFORE = set("\"'’”)]]}%°×·;:")


def join_components(components: Optional[Iterable[Dict[str, Any]]]) -> str:
    """Join McMaster's text fragments the way their UI does.

    Fragments are pre-split for styling (e.g. ``1/16`` + ``"``), so a naive
    ``" ".join`` would render ``1/16 "``.
    """
    if not components:
        return ""
    out = ""
    for component in components:
        text = (component.get("Text") or "")
        if not text:
            continue
        if out and not out.endswith(" ") and not text.startswith(" "):
            if text[0] not in _NO_SPACE_BEFORE and out[-1] not in "(/":
                out += " "
        out += text
    return re.sub(r"\s+", " ", out).strip()


def strip_html(text: str) -> str:
    return re.sub(r"\s+", " ", html_lib.unescape(TAG_RE.sub("", text or ""))).strip()


def clean_text(text: str) -> str:
    """Strip inline markup (fraction spans etc.) and entity noise from a value."""
    return strip_html(text)


def parse_money(text: str) -> Optional[float]:
    if not text:
        return None
    match = MONEY_RE.search(text.replace(",", ""))
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:  # pragma: no cover - defensive
        return None


# --------------------------------------------------------------------------- search
@dataclass
class SearchAnswer:
    """First meaningful interpretation of a search query."""

    kind: str = "term"  #: ``part`` or ``term``
    part_number: Optional[str] = None
    result_id: Optional[int] = None
    name: Optional[str] = None
    page_count: Optional[int] = None
    discontinued: bool = False
    specs: List[Dict[str, Any]] = field(default_factory=list)  #: unambiguous II specs
    ambiguous_specs: List[List[Dict[str, Any]]] = field(default_factory=list)
    #: Real search results when McMaster read the query as specs (``-1`` id).
    #: Each entry is ``{result_id, name, specs, ambiguous_specs}``.
    unions: List[Dict[str, Any]] = field(default_factory=list)


def _parse_spec(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Normalise one parsed spec (``{attribute, value, attribute_id, value_id}``)."""
    return {
        "attribute": (entry.get("Attribute") or "").strip(),
        "value": (entry.get("Value") or "").strip(),
        "attribute_id": entry.get("AttributeId"),
        "value_id": entry.get("ValueId"),
    }


def _parse_union(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Normalise one ``Unions.Results`` entry into a usable search target."""
    return {
        "result_id": int(entry.get("SearchResultId")),
        "name": (entry.get("SearchResultName") or "").strip(),
        "specs": [_parse_spec(s) for s in (entry.get("IISpecsUnambiguous") or [])],
        # Union results list their alternatives flat, not grouped like the top
        # level, so wrap them in a single group.
        "ambiguous_specs": [
            [_parse_spec(s) for s in (entry.get("IISpecsAmbiguous") or [])]
        ],
    }


def parse_search_answer(payload: Any) -> SearchAnswer:
    """Interpret ``WebSrchEng.aspx`` (a list of candidate interpretations).

    The engine also parses specs out of the query ("M6 × 40 mm" → thread size,
    length) and returns them in ``IISpecsUnambiguous`` / ``IISpecsAmbiguous``;
    we surface those so the caller can filter server-side.

    When McMaster reads the query as a *spec* rather than a search term, it
    answers ``SearchResultId: -1``; that id is not a valid ``ContentWebPart``
    search, so it is mapped to ``None`` here and the real searches are kept in
    :attr:`SearchAnswer.unions` from ``Unions.Results``.
    """
    if isinstance(payload, dict):
        payload = [payload]
    if not isinstance(payload, list) or not payload:
        return SearchAnswer()

    for entry in payload:
        kind = (entry or {}).get("Type") or ""
        response = (entry or {}).get("Response") or {}
        if kind == "McMPartNbr":
            part = response.get("PartNbr") or response.get("ComponentPartNumber")
            if part:
                return SearchAnswer(
                    kind="part",
                    part_number=str(part),
                    name=str(part),
                    discontinued=bool(response.get("DiscontinuedInd")),
                )
        if kind == "Term":
            raw_id = response.get("SearchResultId")
            name = response.get("SearchResultName")
            page_count = response.get("PageCount")
            specs = [_parse_spec(s) for s in (response.get("IISpecsUnambiguous") or [])]
            ambiguous = [
                [_parse_spec(s) for s in group]
                for group in (response.get("IISpecsAmbiguous") or [])
            ]
            unions = [
                _parse_union(u)
                for u in ((response.get("Unions") or {}).get("Results") or [])
                if u.get("SearchResultId") is not None
            ]
            # ``-1`` (and anything non-positive) is a spec reading, not a term.
            result_id = int(raw_id) if raw_id is not None and int(raw_id) > 0 else None
            if result_id is not None or unions or specs or ambiguous:
                return SearchAnswer(
                    kind="term",
                    result_id=result_id,
                    name=name or None,
                    page_count=int(page_count or 0),
                    specs=specs,
                    ambiguous_specs=ambiguous,
                    unions=unions,
                )
    return SearchAnswer()


# --------------------------------------------------------------------------- tables
@dataclass
class Column:
    id: str
    name: str
    kind: str
    attr_ids: Tuple[str, ...] = ()
    header: str = ""
    pivoted: bool = False


@dataclass
class TableData:
    columns: List[Column] = field(default_factory=list)
    rows: List[Listing] = field(default_factory=list)
    total: int = 0
    product_family: Optional[str] = None
    families: List["models.Family"] = field(default_factory=list)


def find_tables(node: Any) -> List[Dict[str, Any]]:
    """Collect every product table in a ContentWebPart payload."""
    found: List[Dict[str, Any]] = []
    stack: List[Any] = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            if "Rows" in current and "ColumnIds" in current and "PartNumbers" in current:
                found.append(current)
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return found


def pick_table(payload: Any) -> Optional[Dict[str, Any]]:
    tables = find_tables(payload)
    if not tables:
        return None
    return max(tables, key=lambda t: len(t.get("Rows") or []))


def find_tiles(payload: Any) -> List["models.Family"]:
    """Navigation tiles: family cards ("organizing") or category entries (outline)."""
    families: List["models.Family"] = []
    seen: set = set()

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            navigation = node.get("NavigationData") or {}
            tile_type = str(navigation.get("TileType") or "")
            is_outline = tile_type.upper().startswith("PRODUCT_OUTLINE")
            if (tile_type == "ORGANIZING" or is_outline) and node.get("Title"):
                entry_id = str(
                    navigation.get("ProductFamilyId")
                    or navigation.get("ProductOutlineEntryId")
                    or ""
                )
                title = str(node.get("Title") or "").strip()
                key = (title, entry_id, tile_type)
                if key not in seen:
                    seen.add(key)
                    families.append(
                        models.Family(
                            title=title,
                            product_count=int(node.get("ProductCount") or 0),
                            family_id=entry_id,
                            attr_ids=[str(a) for a in navigation.get("ProductFamilyAttrIds") or []],
                            value_ids=[str(v) for v in navigation.get("AttrValueIds") or []],
                            kind="PRODUCT_OUTLINE" if is_outline else "ORGANIZING",
                        )
                    )
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(payload)
    return families


def pick_family(families: List["models.Family"], wanted: Optional[str]) -> Optional["models.Family"]:
    if not families:
        return None
    if not wanted:
        return families[0]
    needle = wanted.strip().lower()
    for family in families:
        if family.title.lower() == needle:
            return family
    for family in families:
        if needle in family.title.lower():
            return family
    return None


def _column_label(meta: Dict[str, Any], fallback: str) -> str:
    name = join_components((meta.get("Name") or {}).get("Components"))
    name = re.sub(r"\s*-\s*$", "", name)
    if name and not PLACEHOLDER_NAME.match(name):
        return name
    header = str(meta.get("Header") or "").strip()
    return header or fallback


def build_columns(table: Dict[str, Any]) -> List[Column]:
    metadata = ((table.get("Metadata") or {}).get("ColumnIdToMetadata")) or {}
    transformations = table.get("Transformations") or {}
    stack = transformations.get("StackPivoting") or {}
    stack_levels = [
        level.get("ColumnId")
        for level in (stack.get("OrderedStackPivotLevels") or [])
        if level.get("ColumnId")
    ]
    grouping = (transformations.get("HorizontalPivoting") or {}).get("GroupingColumnId")

    columns: List[Column] = []
    seen: Dict[str, int] = {}
    placeholder_count = 0

    for column_id in table.get("ColumnIds") or []:
        meta = metadata.get(column_id) or {}
        kind = meta.get("Type") or "Attribute"
        raw_name = join_components((meta.get("Name") or {}).get("Components"))
        if not raw_name or PLACEHOLDER_NAME.match(raw_name):
            placeholder_count += 1
            if column_id == grouping:
                fallback = "pack"
            elif column_id in stack_levels:
                fallback = f"group_{stack_levels.index(column_id) + 1}"
            else:
                fallback = f"option_{placeholder_count}"
        else:
            fallback = f"attribute_{len(columns) + 1}"

        name = _column_label(meta, fallback)
        count = seen.get(name, 0) + 1
        seen[name] = count
        if count > 1:
            name = f"{name} ({count})"

        columns.append(
            Column(
                id=column_id,
                name=name,
                kind=kind,
                attr_ids=tuple(str(a) for a in (meta.get("ProductFamilyAttrIds") or [])),
                header=str(meta.get("Header") or ""),
                pivoted=column_id in (transformations.get("HorizontalPivoting") or {}).get(
                    "ColumnIdsToIncludeUnderPivots", []
                ),
            )
        )
    return columns


def _cell_values(
    row: Dict[str, Any],
    cells: Dict[str, Any],
    values: Dict[str, Any],
) -> Dict[str, Tuple[str, Tuple[str, ...], List[str]]]:
    """Map column id -> (text, metadata types, part numbers)."""
    mapping = row.get("ColumnIdToCellIdMap") or {}
    decoded: Dict[str, Tuple[str, Tuple[str, ...], List[str]]] = {}
    for column_id, cell_id in mapping.items():
        cell = cells.get(str(cell_id)) or {}
        if not cell:
            continue
        texts: List[str] = []
        types: List[str] = []
        for value_id in cell.get("ValueMetadataIds") or []:
            meta = values.get(str(value_id)) or {}
            text = join_components((meta.get("Name") or {}).get("Components"))
            if meta.get("Type"):
                types.append(str(meta["Type"]))
            if text and text not in NULL_VALUES:
                texts.append(text)
        decoded[column_id] = (" / ".join(texts), tuple(types), list(cell.get("PartNumbers") or []))
    return decoded



def parse_table(
    payload: Any,
    *,
    product_family: Optional[str] = None,
    families: Optional[List["models.Family"]] = None,
) -> TableData:
    table = pick_table(payload)
    if table is None:
        return TableData(families=families or [])

    columns = build_columns(table)
    metadata = ((table.get("Metadata") or {}).get("CellIdToCellMetadata")) or {}
    values = ((table.get("Metadata") or {}).get("ValueMetadataIdToValueMetadata")) or {}

    total = 0
    for entry in table.get("PartNumbers") or []:
        total += 1
    total = max(total, len(table.get("Rows") or []))

    listings: List[Listing] = []
    for row in table.get("Rows") or []:
        listings.extend(_parse_row(row, columns, metadata, values, product_family))

    # McMaster repeats part numbers in horizontally pivoted tables.
    deduped: List[Listing] = []
    seen: set = set()
    for listing in listings:
        key = (listing.part_number, listing.price_text, listing.package_quantity)
        if listing.part_number and key not in seen:
            seen.add(key)
            deduped.append(listing)

    return TableData(
        columns=columns,
        rows=deduped,
        total=total or len(deduped),
        product_family=product_family,
        families=families or [],
    )


def build_filter_index(payload: Any) -> Dict[str, List[Tuple[str, Tuple[str, ...]]]]:
    """Map each spec column to its values and the entity IDs a filter needs.

    McMaster's live filter narrows by sending the *underlying attribute-value
    IDs* of a spec value (a ``SPEC`` navigation event's ``entities``).  This
    returns ``{column_name: [(value, entity_ids), ...]}`` in McMaster's own sort
    order, so callers can both list the available values and resolve filters.
    """
    table = pick_table(payload)
    if table is None:
        return {}
    metadata = table.get("Metadata") or {}
    columns = build_columns(table)
    values = metadata.get("ValueMetadataIdToValueMetadata") or {}
    cells = metadata.get("CellIdToCellMetadata") or {}

    per_column: Dict[str, Dict[str, Tuple[int, List[str]]]] = {}
    for row in table.get("Rows") or []:
        mapping = row.get("ColumnIdToCellIdMap") or {}
        for column in columns:
            if column.kind in ("PART_NUMBER", "PRICING"):
                continue
            cell = cells.get(str(mapping.get(column.id))) or {}
            for vid in cell.get("ValueMetadataIds") or []:
                vm = values.get(str(vid)) or {}
                text = join_components((vm.get("Name") or {}).get("Components"))
                entity_ids = [str(u) for u in (vm.get("UnderlyingAttrValueIds") or [])]
                if not text or not entity_ids:
                    continue
                bucket = per_column.setdefault(column.name, {})
                if text not in bucket:
                    bucket[text] = (int(vm.get("SortOrder") or 0), entity_ids)

    index: Dict[str, List[Tuple[str, Tuple[str, ...]]]] = {}
    for name, bucket in per_column.items():
        ordered = sorted(bucket.items(), key=lambda kv: kv[1][0])
        index[name] = [(text, tuple(ids)) for text, (_, ids) in ordered]
    return index


def _parse_row(
    row: Dict[str, Any],
    columns: List[Column],
    cells: Dict[str, Any],
    values: Dict[str, Any],
    product_family: Optional[str],
) -> List[Listing]:
    decoded = _cell_values(row, cells, values)
    if not decoded:
        return []

    specs: Dict[str, str] = {}
    row_package_quantity: Optional[int] = None
    for column in columns:
        if column.kind in ("PART_NUMBER", "PRICING"):
            continue
        text, types, _ = decoded.get(column.id, ("", (), []))
        if "PACKAGE_QUANTITY" in types:
            try:
                quantity = int(text.replace(",", ""))
            except ValueError:
                quantity = row_package_quantity
            if row_package_quantity is None:
                row_package_quantity = quantity
            continue
        if text:
            specs[column.name] = text

    pn_indices = [i for i, c in enumerate(columns) if c.kind == "PART_NUMBER"]
    if not pn_indices:
        return []

    entries: List[Tuple[str, Optional[str], Optional[int]]] = []
    for position, index in enumerate(pn_indices):
        part_number, _, _ = decoded.get(columns[index].id, ("", (), []))
        if not part_number:
            continue
        part_number = part_number.split(" / ")[0].strip()
        if not re.search(r"\d", part_number):
            continue

        boundary = pn_indices[position + 1] if position + 1 < len(pn_indices) else len(columns)
        price_text: Optional[str] = None
        package_quantity = row_package_quantity
        for column in columns[index + 1 : boundary]:
            text, types, _ = decoded.get(column.id, ("", (), []))
            if column.kind == "PRICING" and price_text is None and text:
                price_text = text
            if "PACKAGE_QUANTITY" in types and text:
                try:
                    package_quantity = int(text.replace(",", ""))
                except ValueError:
                    pass
        if price_text is None:
            # Some layouts put the price before the part number.
            for column in reversed(columns[:index]):
                if column.kind == "PRICING" and decoded.get(column.id, ("", (), []))[0]:
                    price_text = decoded[column.id][0]
                    break
        entries.append((part_number, price_text, package_quantity))

    listings: List[Listing] = []
    for part_number, price_text, package_quantity in entries:
        price = parse_money(price_text) if price_text else None
        unit_price = None
        unit = None
        if price is not None and package_quantity:
            unit_price = round(price / package_quantity, 6)
            unit = "each" if package_quantity == 1 else f"pack of {package_quantity}"
        listings.append(
            models.Listing(
                part_number=part_number,
                specs=dict(specs),
                price=price,
                price_text=f"${price:,.2f}" if price is not None else price_text,
                package_quantity=package_quantity,
                unit_price=unit_price,
                unit=unit,
                url=f"https://www.mcmaster.com/{part_number}/",
                product_family=product_family,
            )
        )
    return listings


# --------------------------------------------------------------------------- item
def absolutise(path: str) -> str:
    if not path:
        return ""
    if path.startswith("http"):
        return path
    return "https://www.mcmaster.com" + ("" if path.startswith("/") else "/") + path


def parse_specs(entries: Iterable[Dict[str, Any]]) -> Tuple[Dict[str, str], List[models.SpecGroup]]:
    flat: Dict[str, str] = {}
    groups: List[models.SpecGroup] = []
    current: Optional[models.SpecGroup] = None

    for entry in entries:
        if not isinstance(entry, dict) or entry.get("Type") != "TableEntrySpec":
            continue
        name = clean_text(entry.get("Name") or "")
        value = clean_text(entry.get("Value") or "")
        if not name:
            continue
        indented = bool(entry.get("IsIndented"))
        if not indented and not value:
            current = models.SpecGroup(name=name, specs=[])
            groups.append(current)
            continue
        if value in NULL_VALUES:
            continue

        if indented and current is not None:
            current.specs.append({"name": name, "value": value})
            flat[f"{current.name} {name}"] = value
        else:
            current = None
            groups.append(models.SpecGroup(name=name, specs=[{"name": name, "value": value}]))
            flat[name] = value
    return flat, [group for group in groups if group.specs]


def parse_images(payload: Dict[str, Any]) -> List[models.Image]:
    layout = payload.get("ImageLayoutComponentDat") or {}
    images: List[models.Image] = []
    for data in layout.get("ImageDataList") or []:
        large = absolutise(data.get("ImageSrcLarge") or data.get("ImageSrcSmall") or "")
        small = absolutise(data.get("ImageSrcSmall") or "")
        thumb = absolutise(data.get("ThumbnailSrc") or small)
        if not (large or small or thumb):
            continue
        images.append(
            models.Image(
                thumbnail_url=thumb,
                small_url=small,
                large_url=large,
                url=large or small,
                width=data.get("ImageSrcSmallWidth"),
                height=data.get("ImageSrcSmallHeight"),
                id=data.get("ImageId"),
                alt=(data.get("ImageAltTxt") or "").strip(),
                caption=(data.get("ImageCaption") or "").strip(),
            )
        )
    return images


CAD_FIELDS = (("TwoDDownloads", "2-D"), ("ThreeDDownloads", "3-D"))


def parse_cad(payload: Dict[str, Any]) -> List[models.CadFile]:
    cad: List[models.CadFile] = []
    available = ((payload.get("CadDownloadInfo") or {}).get("AvailableCAD")) or {}
    for field_name, dimension in CAD_FIELDS:
        for entry in available.get(field_name) or []:
            path = entry.get("FilePath") or ""
            if not path:
                continue
            extension = path.rsplit(".", 1)[-1].upper() if "." in path else ""
            name = (entry.get("DisplayName") or "").strip()
            simplified = (
                bool(entry.get("IsSimplified"))
                or "simplified" in name.lower()
                or "_SIMPLIFIED" in path.upper()
            )
            cad.append(
                models.CadFile(
                    name=name,
                    path=path,
                    url=absolutise(path),
                    extension=extension,
                    dimension=dimension,
                    simplified=simplified,
                    preference=(entry.get("PreferenceNm") or "").strip(),
                )
            )
    return cad


def parse_description(copies: Optional[List[str]]) -> str:
    if not copies:
        return ""
    cleaned = [strip_html(chunk) for chunk in copies if chunk]
    return "\n\n".join(part for part in cleaned if part)


def parse_item(payload: Dict[str, Any]) -> models.Item:
    react = payload.get("ReactData") or {}
    headers = react.get("Headers") or {}
    breadcrumbs = [str(b.get("Name")) for b in (react.get("Breadcrumbs") or []) if b.get("Name")]
    specs, groups = parse_specs(react.get("TableEntries") or [])

    part_number = clean_text(payload.get("PartNbrTxt") or "")
    title = clean_text(payload.get("TitleTxt") or "")
    if not title:
        title = " ".join(x for x in (headers.get("Primary"), headers.get("Secondary")) if x)

    return models.Item(
        part_number=part_number,
        title=title,
        short_title=clean_text(headers.get("Primary") or ""),
        variant_description=clean_text(headers.get("Secondary") or ""),
        description=parse_description(react.get("Copies")),
        url=f"https://www.mcmaster.com/{part_number}/" if part_number else "",
        specs=specs,
        spec_groups=groups,
        images=parse_images(payload),
        cad_files=parse_cad(payload),
        breadcrumbs=breadcrumbs,
    )


@dataclass
class Pricing:
    price_text: Optional[str] = None
    price: Optional[float] = None
    unit: Optional[str] = None
    breaks: List[models.PriceBreak] = field(default_factory=list)
    discontinued: bool = False
    discontinued_message: str = ""


def parse_pricing(payload: Dict[str, Any]) -> Pricing:
    text = (payload.get("PrceTxt") or "").strip()
    price = parse_money(text) if text else None
    unit = None
    if text:
        match = re.search(r"\bper\s+(.+)$", text, re.IGNORECASE)
        if match:
            unit = match.group(1).strip()
        else:
            match = re.search(r"\d\s*([A-Za-z].*)$", text)
            if match:
                unit = match.group(1).strip()
    breaks: List[models.PriceBreak] = []
    for tier in payload.get("PrceTiers") or []:
        tier_text = (tier.get("PrceTierPrceTxt") or "").strip()
        breaks.append(
            models.PriceBreak(
                quantity=(tier.get("PrceTierQtyTxt") or "").strip(),
                price_text=tier_text,
                price=parse_money(tier_text),
                level=tier.get("PrceLvl"),
            )
        )
    return Pricing(
        price_text=text or None,
        price=price,
        unit=unit,
        breaks=breaks,
        discontinued=bool(payload.get("IsDiscontinued")),
        discontinued_message=(payload.get("DiscontinuedMessage") or payload.get("CustomWarningMessage") or "").strip(),
    )


def parse_stock(payload: Dict[str, Any]) -> Optional[str]:
    message = payload.get("StkMsgTxt") or ""
    if not message:
        return None
    return strip_html(message.replace("&nbsp;", " "))

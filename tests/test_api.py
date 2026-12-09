from __future__ import annotations

import pytest

from mcmaster import models
from mcmaster.api import (
    CAD_FORMATS,
    _cad_filename,
    _find_cad,
    _matches,
    _tile_event,
    _variant_slug,
    from_url,
    sort_listings,
)
from mcmaster._parse import find_tables


def cad(name, extension, simplified=False, dimension="3-D"):
    return models.CadFile(
        name=name,
        path=f"/mvD/Library/CAD2/1234/ABCD/91290A115_Some Part.{extension}",
        url="https://www.mcmaster.com" + f"/mvD/x.{extension}",
        extension=extension,
        dimension=dimension,
        simplified=simplified,
    )


@pytest.fixture
def cad_files():
    return [
        cad("2-D DXF", "DXF", dimension="2-D"),
        cad("2-D PDF", "PDF", dimension="2-D"),
        cad("3-D STEP", "STEP"),
        cad("3-D STEP simplified", "STEP", simplified=True),
        cad("3-D STEP no threads", "STEP"),
        cad("3-D IGES", "IGS"),
        cad("3-D Solidworks", "SLDPRT"),
    ]


def test_find_cad_prefers_exact_label(cad_files):
    assert _find_cad(cad_files, "step").name == "3-D STEP"
    assert _find_cad(cad_files, "STEP").name == "3-D STEP"
    simplified = _find_cad(cad_files, "step-simplified")
    assert simplified.simplified is True
    assert _find_cad(cad_files, "dxf").dimension == "2-D"
    assert _find_cad(cad_files, "iges").extension == "IGS"
    assert _find_cad(cad_files, "sldprt").name == "3-D Solidworks"
    assert _find_cad(cad_files, "nope") is None


def test_cad_formats_cover_common_names():
    for name in ("step", "step-simplified", "iges", "sat", "parasolid", "solidworks", "dxf", "dwg", "pdf"):
        assert name in CAD_FORMATS


def test_cad_filename_modes(cad_files):
    step = _find_cad(cad_files, "step")
    assert _cad_filename("91290A115", step) == "91290A115.step"

    simplified = _find_cad(cad_files, "step-simplified")
    assert _cad_filename("91290A115", simplified) == "91290A115-simplified.step"

    kept = _cad_filename("91290A115", step, keep_names=True)
    assert kept == "91290A115_Some Part.STEP"


def test_variant_slug_strips_format_words():
    assert _variant_slug("3-D STEP no threads") == "no-threads"
    assert _variant_slug("3-D Parasolid simplified") == "simplified"
    assert _variant_slug("3-D Solidworks simplified") == "simplified"


def test_from_url_extracts_part_numbers():
    assert from_url("https://www.mcmaster.com/91290A115/") == "91290A115"
    assert from_url("91290A115") == "91290A115"
    assert from_url("part 92196a102 please") == "92196A102"


def test_sort_listings_by_price():
    listings = [
        models.Listing(part_number="A", price=12.0),
        models.Listing(part_number="B", price=None),
        models.Listing(part_number="C", price=3.0),
    ]
    assert [l.part_number for l in sort_listings(listings, "price")] == ["C", "A", "B"]
    assert [l.part_number for l in sort_listings(listings, "price-desc")] == ["A", "C", "B"]
    assert [l.part_number for l in sort_listings(listings, "part")] == ["A", "B", "C"]


def test_sort_listings_by_spec():
    listings = [
        models.Listing(part_number="A", specs={"Thread Size": "M4"}),
        models.Listing(part_number="B", specs={"Thread Size": "M3"}),
    ]
    assert [l.part_number for l in sort_listings(listings, "thread size")] == ["B", "A"]


def test_matches_filters():
    listing = models.Listing(part_number="A", specs={"Thread Size": "M3 × 0.5 mm"})
    assert _matches(listing, {"Thread Size": "m3"})
    assert _matches(listing, {"thread size": "0.5"})
    assert not _matches(listing, {"Thread Size": "M4"})
    assert not _matches(listing, {"Material": "steel"})


# --------------------------------------------------------------------------- navigation
def _outline_payload(*families):
    tiles = [
        {
            "NavigationData": {"TileType": "PRODUCT_OUTLINETILE", "ProductOutlineEntryId": entry_id},
            "Title": title,
            "ProductCount": count,
        }
        for title, entry_id, count in families
    ]
    return {"ChldWebParts": [{"Data": [{"Data": {"Groups": [{"Tiles": tiles}]}}]}]}


def _organizing_payload(*families):
    tiles = [
        {
            "NavigationData": {
                "TileType": "ORGANIZING",
                "ProductFamilyId": family_id,
                "ProductFamilyAttrIds": ["1", "2"],
                "AttrValueIds": ["3"],
            },
            "Title": title,
            "ProductCount": count,
        }
        for title, family_id, count in families
    ]
    return {"ChldWebParts": [{"Data": [{"Data": {"Groups": [{"Tiles": tiles}]}}]}]}


def test_tile_event_types():
    outline = models.Family(title="Socket Head Screws", family_id="111", kind="PRODUCT_OUTLINE")
    organizing = models.Family(title="Steel Socket Head Screws", family_id="222", kind="ORGANIZING", attr_ids=["1"])
    assert _tile_event(outline) == {
        "values": {"ProductOutlineEntryId": "111"},
        "selectionType": "SELECTION",
        "type": "PRODUCTOUTLINETILE",
    }
    event = _tile_event(organizing)
    assert event["type"] == "ORGANIZINGTILE"
    assert event["values"]["ProductFamilyId"] == "222"
    assert event["values"]["ProductFamilyAttrIds"] == ["1"]


def test_fetch_table_walks_category_then_family(table_payload):
    """A broad query ("screws") needs three hops: category -> family -> grid."""
    from mcmaster.api import McMaster

    client = McMaster.__new__(McMaster)  # no session, no network
    responses = [
        _outline_payload(("Socket Head Screws", "111", 9000), ("Hex Head Screws", "112", 8000)),
        _organizing_payload(
            ("Steel Socket Head Screws", "111", 3587),
            ("Stainless Steel Socket Head Screws", "111", 2676),
        ),
        table_payload,
    ]
    calls = []

    def fake_webpart(result_id, name, events):
        calls.append([event["type"] for event in events])
        return responses.pop(0)

    client._content_webpart = fake_webpart  # type: ignore[method-assign]
    payload, tile, families, matched = client._fetch_table(1, "screws")

    assert [c for c in calls] == [
        ["SEARCHTERM"],
        ["SEARCHTERM", "PRODUCTOUTLINETILE"],
        ["SEARCHTERM", "PRODUCTOUTLINETILE", "ORGANIZINGTILE"],
    ]
    assert find_tables(payload)
    assert tile is not None and tile.title == "Steel Socket Head Screws"
    assert matched is False
    assert families[0].title == "Socket Head Screws"
    assert any(f.title == "Stainless Steel Socket Head Screws" for f in families)


def test_fetch_table_honours_family_at_any_stage(table_payload):
    from mcmaster.api import McMaster

    client = McMaster.__new__(McMaster)
    responses = [
        _outline_payload(("Socket Head Screws", "111", 9000), ("Hex Head Screws", "112", 8000)),
        _organizing_payload(
            ("Steel Socket Head Screws", "111", 3587),
            ("Stainless Steel Socket Head Screws", "111", 2676),
        ),
        table_payload,
    ]
    client._content_webpart = lambda *args, **kwargs: responses.pop(0)  # type: ignore[method-assign]

    payload, tile, families, matched = client._fetch_table(1, "screws", family="stainless")
    assert matched is True
    assert tile is not None and tile.title == "Stainless Steel Socket Head Screws"
    assert find_tables(payload)


def test_fetch_table_stops_on_direct_grid(table_payload):
    from mcmaster.api import McMaster

    client = McMaster.__new__(McMaster)
    calls = []

    def fake_webpart(result_id, name, events):
        calls.append(len(events))
        return table_payload

    client._content_webpart = fake_webpart  # type: ignore[method-assign]
    payload, tile, families, matched = client._fetch_table(1, "91290A115")
    assert calls == [1]
    assert tile is None and families == [] and matched is False
    assert find_tables(payload)


def test_item_helpers():
    item = models.Item(
        part_number="91290A115",
        cad_files=[cad("2-D DXF", "DXF", dimension="2-D"), cad("3-D STEP", "STEP")],
    )
    assert item.dimensions == "2-D, 3-D"
    assert item.cad("step").name == "3-D STEP"

    results = models.SearchResults(
        listings=[models.Listing(part_number="A", price=5.0), models.Listing(part_number="B", price=2.0)]
    )
    assert results.part_numbers == ["A", "B"]
    assert len(results) == 2
    assert results.cheapest().part_number == "B"

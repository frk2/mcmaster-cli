from __future__ import annotations

import json

import pytest

from mcmaster import models
from mcmaster._parse import (
    build_columns,
    build_filter_index,
    find_tiles,
    join_components,
    loads,
    parse_item,
    parse_money,
    parse_pricing,
    parse_search_answer,
    parse_specs,
    parse_stock,
    parse_table,
    pick_family,
    unwrap,
)

PREFIXED = '0000000012{"a": 1}'


def test_unwrap_handles_length_prefix_and_plain_json():
    assert unwrap(PREFIXED) == '{"a": 1}'
    assert unwrap('{"a": 2}') == '{"a": 2}'
    assert unwrap("\ufeff[1, 2]") == "[1, 2]"
    assert loads(PREFIXED) == {"a": 1}


def test_join_components_respects_fractions_and_units():
    assert (
        join_components(
            [
                {"Text": "Thread", "Type": "PLAINTEXT"},
                {"Text": "Size", "Type": "PLAINTEXT"},
            ]
        )
        == "Thread Size"
    )
    assert (
        join_components(
            [
                {"Text": "1/16", "Type": "FRACTION"},
                {"Text": '"', "Type": "PLAINTEXT"},
            ]
        )
        == '1/16"'
    )


@pytest.mark.parametrize(
    "text,expected",
    [("$13.23 per pack of 100", 13.23), ("14.70", 14.70), ("$1,234.00 Each", 1234.0), ("", None)],
)
def test_parse_money(text, expected):
    assert parse_money(text) == expected


def test_parse_search_answer_for_part_number(part_search_payload):
    answer = parse_search_answer(part_search_payload)
    assert answer.kind == "part"
    assert answer.part_number == "91290A115"
    assert answer.discontinued is False


def test_parse_search_answer_for_term(word_search_payload):
    answer = parse_search_answer(word_search_payload)
    assert answer.kind == "term"
    assert answer.result_id
    assert answer.name == "socket head cap screws"


def test_parse_search_answer_extracts_specs():
    payload = [
        {
            "Type": "Term",
            "Response": {
                "SearchResultId": 123,
                "SearchResultName": "socket head screws",
                "IISpecsUnambiguous": [
                    {"AttributeId": 10000000008187, "ValueId": 10000000148470, "Attribute": "Thread Size", "Value": "m6"},
                    {"AttributeId": 10000000007169, "ValueId": 10000001598300, "Attribute": "Length", "Value": "40mm"},
                ],
                "IISpecsAmbiguous": [
                    [{"AttributeId": 10000003488293, "ValueId": 10000003488448, "Attribute": "Drive Size", "Value": "6mm"}]
                ],
            },
        }
    ]
    answer = parse_search_answer(payload)
    assert answer.specs == [
        {"attribute": "Thread Size", "value": "m6", "attribute_id": 10000000008187, "value_id": 10000000148470},
        {"attribute": "Length", "value": "40mm", "attribute_id": 10000000007169, "value_id": 10000001598300},
    ]
    assert answer.ambiguous_specs == [
        [{"attribute": "Drive Size", "value": "6mm", "attribute_id": 10000003488293, "value_id": 10000003488448}]
    ]


def test_parse_search_answer_ignores_unknown_entries():
    answer = parse_search_answer([{"Type": "Suggestion", "Response": {}}])
    assert answer.kind == "term"
    assert answer.result_id is None


def test_parse_search_answer_maps_negative_id_to_unions(spec_608_payload):
    """A query read as a spec answers ``SearchResultId: -1``; never use that id."""
    answer = parse_search_answer(spec_608_payload)
    assert answer.kind == "term"
    assert answer.result_id is None
    assert answer.unions
    bearings = answer.unions[0]
    assert bearings["name"] == "bearings"
    assert bearings["result_id"] > 0
    # 608 -> bearing trade number readings (flat list, wrapped into one group)
    assert bearings["ambiguous_specs"][0][0]["value"] == "608"


def test_parse_search_answer_union_carries_unambiguous_specs(spec_6061_payload):
    answer = parse_search_answer(spec_6061_payload)
    assert answer.result_id is None
    assert [u["name"] for u in answer.unions] == ["shafts", "materials"]
    shafts = answer.unions[0]
    assert shafts["specs"][0]["attribute"] == "material"
    assert shafts["specs"][0]["value"] == "6061 aluminum"


def test_build_filter_index_maps_values_to_entities():
    payload = {
        "ChldWebParts": [
            {
                "Data": [
                    {
                        "Data": [
                            {
                                "Table": {
                                    "ColumnIds": ["c_size", "c_pn"],
                                    "Rows": [
                                        {"ColumnIdToCellIdMap": {"c_size": "1", "c_pn": "3"}},
                                        {"ColumnIdToCellIdMap": {"c_size": "2", "c_pn": "4"}},
                                    ],
                                    "PartNumbers": ["A", "B"],
                                    "Metadata": {
                                        "ColumnIdToMetadata": {
                                            "c_size": {
                                                "Type": "Attribute",
                                                "Name": {"Components": [{"Text": "Thread Size", "Type": "PLAINTEXT"}]},
                                            },
                                            "c_pn": {"Type": "PART_NUMBER"},
                                        },
                                        "CellIdToCellMetadata": {
                                            "1": {"ValueMetadataIds": ["10"]},
                                            "2": {"ValueMetadataIds": ["11"]},
                                            "3": {"ValueMetadataIds": ["20"]},
                                            "4": {"ValueMetadataIds": ["21"]},
                                        },
                                        "ValueMetadataIdToValueMetadata": {
                                            "10": {
                                                "Type": "AttrValue",
                                                "Name": {"Components": [{"Text": "M6 × 1 mm", "Type": "PLAINTEXT"}]},
                                                "SortOrder": 1,
                                                "UnderlyingAttrValueIds": ["10000000148470", "10000001459513"],
                                            },
                                            "11": {
                                                "Type": "AttrValue",
                                                "Name": {"Components": [{"Text": "M6 × 0.75 mm", "Type": "PLAINTEXT"}]},
                                                "SortOrder": 2,
                                                "UnderlyingAttrValueIds": ["10000001461111", "10000000148470"],
                                            },
                                        },
                                    },
                                }
                            }
                        ]
                    }
                ]
            }
        ]
    }
    index = build_filter_index(payload)
    assert index["Thread Size"] == [
        ("M6 × 1 mm", ("10000000148470", "10000001459513")),
        ("M6 × 0.75 mm", ("10000001461111", "10000000148470")),
    ]


def test_parse_table_decodes_rows_specs_and_prices(table_payload):
    table = parse_table(table_payload)

    assert [l.part_number for l in table.rows] == ["91000A001", "91000A002"]
    assert table.total == 2

    first = table.rows[0]
    assert first.price == 14.70
    assert first.price_text == "$14.70"
    assert first.package_quantity == 10
    assert first.unit_price == pytest.approx(1.47)
    assert first.unit == "pack of 10"
    assert first.specs["Thread Size"] == "M3 × 0.5 mm"
    assert first.specs["group_1"] == "Black-Oxide Alloy Steel"
    assert first.specs["pack"] == "Small Pack"
    assert "c_pn" not in first.specs

    second = table.rows[1]
    assert second.part_number == "91000A002"
    assert second.price == 75.0
    assert second.package_quantity == 100
    assert second.unit_price == pytest.approx(0.75)


def test_build_columns_labels_placeholders(table_payload):
    table = table_payload["ChldWebParts"][0]["Data"][0]["Data"][0]["Table"]
    columns = {c.id: c.name for c in build_columns(table)}
    assert columns["c_material"] == "group_1"
    assert columns["c_pack"] == "pack"
    assert columns["c_thread"] == "Thread Size"
    assert columns["c_price"] == "Pkg."


def test_parse_table_without_table_returns_empty():
    assert parse_table({"ChldWebParts": []}).rows == []


def test_parse_item(item_payload):
    item = parse_item(item_payload)

    assert item.part_number == "91290A115"
    assert item.title.startswith("Black-Oxide Alloy Steel Socket Head Screw")
    assert item.specs["Thread Size"] == "M3 × 0.5 mm"
    assert item.specs["Material"] == "Black-Oxide Alloy Steel"
    assert len(item.images) == 3
    assert item.images[0].large_url.endswith(".png?ver=ImageNotFound")
    assert item.images[0].large_url.startswith("https://www.mcmaster.com/mvD/")

    step = item.cad("step")
    assert step is not None
    assert step.extension == "STEP"
    assert step.simplified is False
    assert step.url.startswith("https://www.mcmaster.com/mvD/Library/CAD2/")

    simplified = item.cad("step-simplified")
    assert simplified is not None and simplified.simplified is True
    assert item.cad("dxf").extension == "DXF"

    assert item.breadcrumbs[:2] == ["Fastening and Joining", "Fastening"]
    assert "steel" in item.description.lower()
    assert "<span" not in item.description


def test_parse_specs_nests_indented_entries():
    entries = [
        {"Type": "TableEntrySpec", "Name": "Thread", "Value": "", "IsIndented": False},
        {"Type": "TableEntrySpec", "Name": "Size", "Value": "M3", "IsIndented": True},
        {"Type": "TableEntrySpec", "Name": "Spacing", "Value": "Coarse", "IsIndented": True},
        {"Type": "TableEntrySpec", "Name": "Material", "Value": "Steel", "IsIndented": False},
        {"Type": "TableEntrySpec", "Name": "Empty", "Value": "", "IsIndented": False},
        {"Type": "Other", "Name": "Ignored", "Value": "x"},
    ]
    flat, groups = parse_specs(entries)
    assert flat == {"Thread Size": "M3", "Thread Spacing": "Coarse", "Material": "Steel"}
    assert [g.name for g in groups] == ["Thread", "Material"]


def test_parse_pricing_with_breaks():
    pricing = parse_pricing(
        {
            "PrceTxt": "",
            "PrceTiers": [
                {"PrceLvl": 1, "PrceTierQtyTxt": "1-24 Each", "PrceTierPrceTxt": "$8.18"},
                {"PrceLvl": 2, "PrceTierQtyTxt": "25-99", "PrceTierPrceTxt": "$7.36"},
            ],
        }
    )
    assert pricing.price is None
    assert [b.price for b in pricing.breaks] == [8.18, 7.36]
    assert pricing.breaks[0].quantity == "1-24 Each"


def test_parse_pricing_unit():
    pricing = parse_pricing({"PrceTxt": "$13.23 per pack of 100"})
    assert pricing.price == 13.23
    assert pricing.unit == "pack of 100"


def test_parse_stock_cleans_entities():
    assert parse_stock({"StkMsgTxt": "Delivers&nbsp;tomorrow 7-9&nbsp;am"}) == "Delivers tomorrow 7-9 am"
    assert parse_stock({}) is None


def test_find_tiles_and_pick_family():
    payload = {
        "ChldWebParts": [
            {
                "Data": [
                    {
                        "Data": {
                            "Groups": [
                                {
                                    "Tiles": [
                                        {
                                            "NavigationData": {"TileType": "ORGANIZING", "ProductFamilyId": "11"},
                                            "Title": "Steel Socket Head Screws",
                                            "ProductCount": 3587,
                                        },
                                        {
                                            "NavigationData": {"TileType": "ORGANIZING", "ProductFamilyId": "22"},
                                            "Title": "Stainless Steel Socket Head Screws",
                                            "ProductCount": 2676,
                                        },
                                    ]
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    families = find_tiles(payload)
    assert [f.title for f in families] == ["Steel Socket Head Screws", "Stainless Steel Socket Head Screws"]
    assert families[0].product_count == 3587
    assert pick_family(families, None).family_id == "11"
    assert pick_family(families, "stainless").family_id == "22"
    assert pick_family(families, "nope") is None


def test_models_serialise():
    listing = models.Listing(part_number="91290A115", specs={"Lg.": '1/16"'} , price=1.5)
    payload = listing.to_dict()
    assert payload["part_number"] == "91290A115"
    assert json.loads(json.dumps(payload))["specs"] == {"Lg.": '1/16"'}

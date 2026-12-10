"""Fixture helpers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def item_payload_text() -> str:
    return (FIXTURES / "item_91290A115.payload").read_text()


@pytest.fixture(scope="session")
def item_payload(item_payload_text: str):
    from mcmaster._parse import loads

    return loads(item_payload_text)


@pytest.fixture(scope="session")
def part_search_payload():
    return json.loads((FIXTURES / "search_term.json").read_text())


@pytest.fixture(scope="session")
def word_search_payload():
    return json.loads((FIXTURES / "search_words.json").read_text())


@pytest.fixture(scope="session")
def spec_608_payload():
    """McMaster's ``-1`` answer for ``608`` (a bearing trade number)."""
    return json.loads((FIXTURES / "search_spec_608.json").read_text())


@pytest.fixture(scope="session")
def spec_6061_payload():
    """McMaster's ``-1`` answer for ``6061`` (a material)."""
    return json.loads((FIXTURES / "search_spec_6061.json").read_text())


def cell(*value_ids: int, part_number: str = "") -> dict:
    return {
        "ValueMetadataIds": [str(v) for v in value_ids],
        "PartNumbers": [part_number] if part_number else [],
        "ValueMetadataIdToComponentPartNumber": None,
    }


def attr_value(text: str) -> dict:
    return {"Type": "AttrValue", "Name": {"Components": [{"Text": text, "Type": "PLAINTEXT"}]}}


@pytest.fixture(scope="session")
def table_payload() -> dict:
    """A small product-table payload with the same shape McMaster returns."""
    metadata = {
        "ColumnIdToMetadata": {
            "c_material": {
                "Type": "Attribute",
                "Name": {"Components": [{"Text": "GS 1 - Base ", "Type": "PLAINTEXT"}]},
                "ProductFamilyAttrIds": ["1", "2"],
            },
            "c_thread": {
                "Type": "Attribute",
                "Name": {
                    "Components": [
                        {"Text": "Thread", "Type": "PLAINTEXT"},
                        {"Text": "Size", "Type": "PLAINTEXT"},
                    ]
                },
            },
            "c_length": {
                "Type": "Attribute",
                "Name": {"Components": [{"Text": "Lg.", "Type": "PLAINTEXT"}]},
            },
            "c_pack": {
                "Type": "Attribute",
                "Name": {"Components": [{"Text": "GH - Default", "Type": "PLAINTEXT"}]},
            },
            "c_qty": {
                "Type": "Attribute",
                "Name": {"Components": [{"Text": "Pkg.", "Type": "PLAINTEXT"}, {"Text": "Qty.", "Type": "PLAINTEXT"}]},
            },
            "c_pn": {"Type": "PART_NUMBER", "Name": {"Components": [{"Text": "", "Type": "PLAINTEXT"}]}},
            "c_price": {"Type": "PRICING", "Name": {"Components": [{"Text": "Pkg.", "Type": "PLAINTEXT"}]}},
            "c_pn2": {"Type": "PART_NUMBER", "Name": {"Components": [{"Text": "", "Type": "PLAINTEXT"}]}},
            "c_price2": {"Type": "PRICING", "Name": {"Components": [{"Text": "Pkg.", "Type": "PLAINTEXT"}]}},
            "c_qty2": {
                "Type": "Attribute",
                "Name": {"Components": [{"Text": "Pkg.", "Type": "PLAINTEXT"}, {"Text": "Qty.", "Type": "PLAINTEXT"}]},
            },
        },
        "ValueMetadataIdToValueMetadata": {
            "1": attr_value("Black-Oxide Alloy Steel"),
            "2": attr_value("M3 × 0.5 mm"),
            "3": attr_value("10 mm"),
            "4": attr_value("Small Pack"),
            "5": {"Type": "PART_NUMBER", "Name": {"Components": [{"Text": "91000A001", "Type": "PLAINTEXT"}]}},
            "6": {"Type": "PRICING", "Name": {"Components": [{"Text": "14.70", "Type": "PLAINTEXT"}]}},
            "7": {"Type": "PART_NUMBER", "Name": {"Components": [{"Text": "91000A002", "Type": "PLAINTEXT"}]}},
            "8": {"Type": "PRICING", "Name": {"Components": [{"Text": "75.00", "Type": "PLAINTEXT"}]}},
            "9": {"Type": "PACKAGE_QUANTITY", "Name": {"Components": [{"Text": "10", "Type": "PLAINTEXT"}]}},
            "10": {"Type": "PACKAGE_QUANTITY", "Name": {"Components": [{"Text": "100", "Type": "PLAINTEXT"}]}},
            "11": {"Type": "PACKAGE_QUANTITY", "Name": {"Components": [{"Text": "10", "Type": "PLAINTEXT"}]}},
        },
        "CellIdToCellMetadata": {
            "1": cell(1, part_number="91000A001"),
            "2": cell(2, part_number="91000A001"),
            "3": cell(3, part_number="91000A001"),
            "4": cell(4, part_number="91000A001"),
            "5": cell(5, part_number="91000A001"),
            "28": cell(11, part_number="91000A001"),
            "6": cell(6, part_number="91000A001"),
            "21": cell(1, part_number="91000A002"),
            "22": cell(2, part_number="91000A002"),
            "23": cell(3, part_number="91000A002"),
            "24": cell(4, part_number="91000A002"),
            "25": cell(7, part_number="91000A002"),
            "26": cell(8, part_number="91000A002"),
            "27": cell(10, part_number="91000A002"),
        },
    }
    rows = [
        {
            "ColumnIdToCellIdMap": {
                "c_material": "1",
                "c_thread": "2",
                "c_length": "3",
                "c_pack": "4",
                "c_qty": "28",
                "c_pn": "5",
                "c_price": "6",
            }
        },
        {
            "ColumnIdToCellIdMap": {
                "c_material": "21",
                "c_thread": "22",
                "c_length": "23",
                "c_pack": "24",
                "c_pn2": "25",
                "c_price2": "26",
                "c_qty2": "27",
            }
        },
    ]
    return {
        "ChldWebParts": [
            {
                "Data": [
                    {
                        "Data": [
                            {
                                "Table": {
                                    "Rows": rows,
                                    "ColumnIds": [
                                        "c_material",
                                        "c_thread",
                                        "c_length",
                                        "c_pack",
                                        "c_qty",
                                        "c_pn",
                                        "c_price",
                                        "c_pn2",
                                        "c_price2",
                                        "c_qty2",
                                    ],
                                    "PartNumbers": ["91000A001", "91000A002"],
                                    "Metadata": metadata,
                                    "Transformations": {
                                        "StackPivoting": {"OrderedStackPivotLevels": [{"ColumnId": "c_material"}]},
                                        "HorizontalPivoting": {"GroupingColumnId": "c_pack"},
                                    },
                                }
                            }
                        ]
                    }
                ]
            }
        ]
    }

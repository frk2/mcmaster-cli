from __future__ import annotations

import pytest
import typer
from typer.testing import CliRunner

from mcmaster import models
from mcmaster.cli import _parse_filters, _spec_columns, app

runner = CliRunner()


def test_version_command():
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert "mcmaster" in result.stdout


def test_help_lists_commands():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in ("search", "item", "cad", "image", "auth"):
        assert command in result.stdout


def test_parse_filters():
    assert _parse_filters(["Thread Size=M3", "Material=steel"]) == {
        "Thread Size": "M3",
        "Material": "steel",
    }
    assert _parse_filters(None) == {}
    with pytest.raises(typer.BadParameter):
        _parse_filters(["oops"])


def test_spec_columns_prefers_readable_columns():
    listings = [
        models.Listing(
            part_number="A",
            specs={"Thread Size": "M3", "Lg.": "10 mm", "Country of Origin": "US", "Tensile Strength": "170,000"},
        ),
        models.Listing(part_number="B", specs={"Thread Size": "M4", "Lg.": "12 mm"}),
    ]
    columns = _spec_columns(listings, limit=3)
    assert columns[0] == "Thread Size"
    assert "Lg." in columns
    # Numeric specs are prioritised over text descriptors.
    assert columns[2] == "Tensile Strength"
    assert "Country of Origin" not in columns


def test_spec_columns_prioritises_dimensions_over_text():
    listings = [
        models.Listing(
            part_number="A",
            specs={
                "For Shaft Dia.": '1/8"',
                "For Housing ID": '3/8"',
                "Wd.": '5/32"',
                "Material": "Steel",
                "ABEC Rating": "1",
                "Bearing Seal Type": "Open",
            },
        ),
        models.Listing(
            part_number="B",
            specs={
                "For Shaft Dia.": '3/16"',
                "For Housing ID": '1/2"',
                "Wd.": '5/32"',
                "Material": "Steel",
                "ABEC Rating": "Not Rated",
                "Bearing Seal Type": "Open",
            },
        ),
    ]
    assert _spec_columns(listings, limit=4) == [
        "For Shaft Dia.",
        "For Housing ID",
        "Wd.",
        "Material",
    ]


def test_spec_columns_prioritises_numeric_over_text_fallback():
    listings = [
        models.Listing(
            part_number="A",
            specs={"Load Cap., lb.": "140", "Seal Type": "Open", "Inner Ring Type": "Standard"},
        ),
        models.Listing(
            part_number="B",
            specs={"Load Cap., lb.": "290", "Seal Type": "Sealed", "Inner Ring Type": "Standard"},
        ),
    ]
    # Nothing in these specs is a preferred column, so the numeric one wins the
    # tie-break over the alphabetical order that would otherwise put "Inner
    # Ring Type" first.
    assert _spec_columns(listings, limit=3) == [
        "Load Cap., lb.",
        "Inner Ring Type",
        "Seal Type",
    ]

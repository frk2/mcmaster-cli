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
            specs={"Thread Size": "M3", "Lg.": "10 mm", "Country of Origin": "US", "Tensile Strength": "1"},
        ),
        models.Listing(part_number="B", specs={"Thread Size": "M4", "Lg.": "12 mm"}),
    ]
    columns = _spec_columns(listings, limit=3)
    assert columns[0] == "Thread Size"
    assert "Lg." in columns
    assert "Country of Origin" in columns

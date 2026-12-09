"""Live smoke tests against mcmaster.com.

Run with ``MCMASTER_E2E=1 pytest tests/test_live.py``; skipped by default so the
normal test suite never touches the network.
"""

from __future__ import annotations

import os

import pytest

from mcmaster import McMaster

pytestmark = [
    pytest.mark.network,
    pytest.mark.skipif(os.environ.get("MCMASTER_E2E") != "1", reason="set MCMASTER_E2E=1 to run"),
]


@pytest.fixture(scope="module")
def mcm():
    client = McMaster(min_interval=1.0)
    yield client
    client.close()


def test_search_returns_listings(mcm):
    results = mcm.search("socket head cap screw", limit=5)
    assert results.total > 100
    assert len(results.listings) == 5
    listing = results.listings[0]
    assert listing.part_number
    assert listing.price is not None
    assert listing.specs


def test_item_details(mcm):
    item = mcm.item("91290A115", include_stock=False)
    assert item.part_number == "91290A115"
    assert "Socket Head Screw" in item.title
    assert item.price and item.price > 0
    assert item.images
    assert item.cad("step") is not None
    assert item.specs["Thread Size"].startswith("M3")


def test_step_download(mcm, tmp_path):
    files = mcm.download_cad("91290A115", tmp_path, "step")
    assert len(files) == 1
    data = files[0].read_bytes()
    assert data.startswith(b"ISO-10303-21")
    assert len(data) > 10_000

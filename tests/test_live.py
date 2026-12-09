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


def test_broad_query_screws_returns_socket_head_step(mcm, tmp_path):
    """A one-word category query must still reach a grid and a usable STEP file."""
    results = mcm.search("screws", limit=10)

    assert results.total > 100, "broad queries must not come back empty"
    assert results.listings, results.families[:3]
    assert "Socket Head" in (results.product_family or ""), results.product_family

    socket_screws = [
        listing
        for listing in results.listings
        if "socket head" in listing.specs.get("Head Type", "").lower()
        or "Thread Size" in listing.specs
    ]
    assert socket_screws, "expected socket head screws in the grid"

    part_number = socket_screws[0].part_number
    item = mcm.item(part_number, include_stock=False)
    assert "Socket Head Screw" in item.title

    files = mcm.download_cad(part_number, tmp_path, "step")
    assert len(files) == 1 and files[0].suffix == ".step"
    data = files[0].read_bytes()
    assert data.startswith(b"ISO-10303-21"), "downloaded file is not a STEP model"
    assert b"FILE_NAME" in data[:2000]
    assert len(data) > 1_000


def test_server_side_spec_filter_is_precise(mcm):
    """Filters narrow server-side, and "40" must not match a 140 mm length."""
    results = mcm.search(
        "socket head cap screw", filters={"Thread Size": "M6", "Lg.": "40"}
    )
    assert results.total > 0
    for listing in results.listings:
        thread = listing.specs.get("Thread Size", "")
        length = listing.specs.get("Lg.", listing.specs.get("Lg., mm", ""))
        assert thread.startswith("M6"), (thread, length)
        assert "140" not in length, (thread, length)


def test_facets_list_available_filter_values(mcm):
    facets = mcm.facets("socket head cap screw")
    assert "Thread Size" in facets
    assert "Lg." in facets
    assert any("M6" in value for value in facets["Thread Size"])

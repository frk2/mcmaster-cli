"""Unit tests for the HTTP transport's session-refresh handling.

These never touch the network: they fake the httpx client and the browser
bootstrap so we can assert that a ``410`` "page expired" rejection refreshes the
session and retries, exactly like a ``401``/``403``.
"""

from __future__ import annotations

import pytest

from mcmaster.client import SESSION_REJECTED, Session
from mcmaster.errors import AuthenticationError, DownloadError


class _Response:
    def __init__(self, status_code: int):
        self.status_code = status_code
        self.text = ""

    def close(self) -> None:
        pass


class _GetClient:
    def __init__(self, statuses):
        self._statuses = list(statuses)

    def get(self, url, params=None, headers=None):
        return _Response(self._statuses.pop(0))


class _StreamBody:
    def __init__(self, status_code: int, data: bytes):
        self.status_code = status_code
        self._data = data

    def iter_bytes(self, size):
        yield self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class _DownloadClient:
    def __init__(self, statuses, data=b"ISO-10303-21; DATA;"):
        self._statuses = list(statuses)
        self._data = data

    def stream(self, method, url, headers=None):
        return _StreamBody(self._statuses.pop(0), self._data)


def _session(monkeypatch, statuses, *, client=None):
    monkeypatch.setattr("mcmaster.client.time.sleep", lambda *_: None)
    session = Session.__new__(Session)
    session.min_interval = 0.0
    session.auto_refresh = True
    session.api_version = "mv1"
    session._last_request = 0.0
    session._refreshes = 0
    session._log = lambda *_: None
    session._client = client if client is not None else _GetClient(statuses)
    refreshes = []

    def refresh():
        refreshes.append(1)

    session.refresh = refresh
    return session, refreshes


def test_session_rejected_includes_410():
    assert 410 in SESSION_REJECTED
    assert 403 in SESSION_REJECTED


def test_get_refreshes_on_410_page_expired(monkeypatch):
    session, refreshes = _session(monkeypatch, [410, 200])
    response = session.get("/products/")
    assert response.status_code == 200
    assert refreshes == [1]


def test_get_raises_after_refresh_limit(monkeypatch):
    session, refreshes = _session(monkeypatch, [410, 410, 410, 410, 410])
    with pytest.raises(AuthenticationError):
        session.get("/products/")
    assert refreshes == [1, 1]


def test_get_404_is_still_not_found(monkeypatch):
    session, refreshes = _session(monkeypatch, [404])
    with pytest.raises(Exception) as exc:
        session.get("/products/")
    assert "not found" in str(exc.value)
    assert refreshes == []


def test_download_refreshes_on_410(monkeypatch, tmp_path):
    client = _DownloadClient([410, 200])
    session, refreshes = _session(monkeypatch, [], client=client)
    path = session.download("/mvD/library/x.step", tmp_path / "x.step")
    assert path.read_bytes().startswith(b"ISO-10303-21")
    assert refreshes == [1]


def test_download_raises_after_refresh_limit(monkeypatch, tmp_path):
    client = _DownloadClient([410, 410, 410, 410])
    session, refreshes = _session(monkeypatch, [], client=client)
    with pytest.raises(DownloadError):
        session.download("/mvD/library/x.step", tmp_path / "x.step")
    assert refreshes == [1, 1]

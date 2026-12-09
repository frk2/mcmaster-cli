"""HTTP session/transport for mcmaster.com.

Wraps :mod:`httpx` with the Chrome-shaped headers Akamai expects, request
throttling, and transparent session refresh when the bot check starts rejecting
us.
"""

from __future__ import annotations

import json
import os
import random
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import unquote

import httpx

from ._browse import SessionData, bootstrap_session
from .errors import AuthenticationError, DownloadError, McMasterError, SessionError

BASE = "https://www.mcmaster.com"
DEFAULT_CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")) / "mcmaster"
DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
#: Status codes Akamai's bot manager answers with when it rejects a session.
#: ``410`` ("This page has expired") shows up once the sensor cookies go stale,
#: and is not a "part not found" — so treat it like 401/403 and refresh.
SESSION_REJECTED = (401, 403, 410)


def _client_hints(user_agent: str) -> Dict[str, str]:
    match = re.search(r"Chrome/(\d+)", user_agent or "")
    major = match.group(1) if match else "131"
    platform = "Windows" if "Windows" in user_agent else "macOS" if "Mac OS X" in user_agent else "Linux"
    mobile = "?1" if "Mobile" in user_agent else "?0"
    return {
        "sec-ch-ua": f'"Chromium";v="{major}", "Not_A Brand";v="24", "Google Chrome";v="{major}"',
        "sec-ch-ua-mobile": mobile,
        "sec-ch-ua-platform": f'"{platform}"',
    }


class Session:
    """A throttled, self-refreshing HTTP session against mcmaster.com."""

    def __init__(
        self,
        *,
        cache_dir: Optional[str | Path] = None,
        session_file: Optional[str | Path] = None,
        timeout: float = 40.0,
        min_interval: float = 1.0,
        max_age: float = 6 * 3600,
        headless: bool = True,
        auto_refresh: bool = True,
        log: Optional[Any] = None,
    ) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir else DEFAULT_CACHE_DIR
        env_path = os.environ.get("MCMASTER_SESSION_FILE")
        if session_file:
            self.session_file = Path(session_file)
        elif env_path:
            self.session_file = Path(env_path)
        else:
            self.session_file = self.cache_dir / "session.json"
        self.min_interval = max(0.0, float(min_interval))
        self.timeout = timeout
        self.max_age = max_age
        self.headless = headless
        self.auto_refresh = auto_refresh
        self._log = log or (lambda *_: None)
        self._last_request = 0.0
        self._refreshes = 0
        self.data: SessionData = SessionData(user_agent=DEFAULT_UA)
        self._client = httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            http2=False,
            headers={
                "User-Agent": DEFAULT_UA,
                "Accept": "*/*",
                "Accept-Language": "en-US,en;q=0.9",
                "sec-fetch-site": "same-origin",
                "sec-fetch-mode": "cors",
                "sec-fetch-dest": "empty",
                "Referer": BASE + "/",
                **_client_hints(DEFAULT_UA),
            },
        )
        self._load()

    # ------------------------------------------------------------------ session
    def _load(self) -> None:
        """Load the cached session, minting a new one when needed.

        Every entry point funnels through here, so callers never have to run an
        "auth" step: a missing, unreadable, stale or incomplete session simply
        triggers a fresh browser bootstrap.
        """
        data: Optional[SessionData] = None
        if self.session_file.exists():
            try:
                data = SessionData.from_dict(json.loads(self.session_file.read_text()))
            except (OSError, ValueError) as exc:
                self._log(f"cached session is unreadable ({exc}); creating a new one")
                data = None

        if data is not None and self.max_age and time.time() - data.created > self.max_age:
            self._log("cached session is stale; creating a new one")
            data = None
        if data is not None and (not data.cookies or not data.api_version):
            self._log("cached session is incomplete; creating a new one")
            data = None

        if data is None:
            data = self._bootstrap()
        self._apply(data)

    def _bootstrap(self) -> SessionData:
        last_error: Optional[Exception] = None
        for attempt in range(2):
            try:
                data = bootstrap_session(headless=self.headless, log=self._log)
                self._save(data)
                return data
            except SessionError as exc:
                last_error = exc
                if attempt == 0:
                    self._log(f"session bootstrap failed ({exc}); retrying once")
                    time.sleep(3.0)
        raise SessionError(
            f"could not create a McMaster session after two attempts: {last_error}"
        ) from last_error

    def _save(self, data: SessionData) -> None:
        try:
            self.session_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.session_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data.to_dict(), indent=1))
            tmp.replace(self.session_file)
            self.session_file.chmod(0o600)
        except OSError as exc:  # pragma: no cover - disk problems
            self._log(f"could not cache session: {exc}")

    def _apply(self, data: SessionData) -> None:
        self.data = data
        self.api_version = data.api_version
        jar = httpx.Cookies()
        for cookie in data.cookies:
            jar.set(
                cookie["name"],
                cookie["value"],
                domain=cookie.get("domain") or "www.mcmaster.com",
                path=cookie.get("path") or "/",
            )
        self._client.cookies = jar
        self._client.headers["User-Agent"] = data.user_agent or DEFAULT_UA
        for key, value in _client_hints(data.user_agent or DEFAULT_UA).items():
            self._client.headers[key] = value

    def refresh(self) -> None:
        """Mint a brand new browser session and swap it in."""
        if not self.auto_refresh:
            raise AuthenticationError(
                "McMaster rejected the request and auto-refresh is disabled"
            )
        if self._refreshes >= 3:
            raise AuthenticationError(
                "McMaster keeps rejecting this client even after refreshing the session. "
                "The IP may be temporarily blocked; wait a few minutes and retry."
            )
        self._refreshes += 1
        self._log("McMaster rejected the session; creating a new one")
        self._apply(self._bootstrap())
        self._last_request = 0.0

    @property
    def session_age(self) -> float:
        return time.time() - self.data.created

    # ------------------------------------------------------------------ requests
    def _throttle(self) -> None:
        if not self.min_interval:
            return
        elapsed = time.time() - self._last_request
        wait = self.min_interval - elapsed + random.uniform(0, self.min_interval * 0.25)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.time()

    def url_for(self, path_or_url: str) -> str:
        if path_or_url.startswith("http://") or path_or_url.startswith("https://"):
            return path_or_url
        return BASE + ("" if path_or_url.startswith("/") else "/") + path_or_url

    def get(
        self,
        path_or_url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        referer: Optional[str] = None,
    ) -> httpx.Response:
        """GET a URL, transparently replacing the session if Akamai rejects us."""
        url = self.url_for(path_or_url)
        headers = {"Referer": referer} if referer else None
        refreshes_used = 0
        last_error = ""

        for attempt in range(5):
            self._throttle()
            try:
                response = self._client.get(url, params=params, headers=headers)
            except httpx.HTTPError as exc:
                last_error = str(exc)
                time.sleep(1.0 + attempt)
                continue

            if response.status_code == 200:
                self._refreshes = 0
                return response

            if response.status_code in SESSION_REJECTED:
                last_error = f"HTTP {response.status_code}"
                response.close()
                if self.auto_refresh and refreshes_used < 2:
                    refreshes_used += 1
                    self.refresh()
                    time.sleep(1.0 + refreshes_used)
                    continue
                raise AuthenticationError(
                    "McMaster's bot check refused this request even after two fresh sessions. "
                    "It is usually temporary: wait a minute and run the command again, or force "
                    "a new session with `mcm auth --refresh` (add `--headed` if that also fails)."
                )

            if response.status_code in (429, 502, 503, 504):
                last_error = f"HTTP {response.status_code}"
                response.close()
                time.sleep(min(10.0, 1.5 * (attempt + 1)) + random.random())
                continue

            if response.status_code == 404:
                response.close()
                raise McMasterError(f"not found: {url}")

            last_error = f"HTTP {response.status_code}"
            response.close()
            break

        raise McMasterError(f"request failed ({last_error}): {url}")

    def download(self, path_or_url: str, destination: str | Path, *, referer: Optional[str] = None) -> Path:
        """Download a file (CAD/image) to ``destination``."""
        url = self.url_for(path_or_url)
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        headers = {"Referer": referer} if referer else None
        refreshes_used = 0

        for attempt in range(4):
            self._throttle()
            try:
                with self._client.stream("GET", url, headers=headers) as response:
                    if response.status_code == 200:
                        tmp = destination.with_name(destination.name + ".part")
                        with tmp.open("wb") as handle:
                            for chunk in response.iter_bytes(65536):
                                handle.write(chunk)
                        size = tmp.stat().st_size
                        if size == 0:
                            tmp.unlink(missing_ok=True)
                            raise DownloadError(f"empty file returned for {url}")
                        tmp.replace(destination)
                        self._refreshes = 0
                        return destination
                    if response.status_code in SESSION_REJECTED and self.auto_refresh and refreshes_used < 2:
                        refreshes_used += 1
                        self.refresh()
                        time.sleep(1.0 + refreshes_used)
                        continue
                    raise DownloadError(
                        f"HTTP {response.status_code} while downloading {unquote(url)}"
                    )
            except httpx.HTTPError as exc:
                if attempt == 3:
                    raise DownloadError(f"download failed for {url}: {exc}") from exc
                time.sleep(1.0 + attempt)
        raise DownloadError(f"download failed for {url}")

    def get_json(self, path_or_url: str, **kwargs: Any) -> Any:
        response = self.get(path_or_url, **kwargs)
        text = response.text.lstrip("\ufeff")
        try:
            return json.loads(text)
        except ValueError as exc:
            raise McMasterError(f"expected JSON from {path_or_url}, got: {text[:120]!r}") from exc

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

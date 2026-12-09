"""Browser bootstrap for McMaster's Akamai bot protection.

McMaster sits behind Akamai Bot Manager.  Plain HTTP clients are rejected with a
small obfuscated 403 page until the site has handed out its sensor cookies
(``_abck``, ``bid``, ``ak_bmsc``, ...) to a real JavaScript runtime.

We therefore use a headless browser *once* to mint those cookies, cache them on
disk (they stay valid for hours, tied to the IP + user agent), and then speak
plain HTTP with :mod:`httpx` for everything else.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .errors import SessionError

HOME = "https://www.mcmaster.com/"
#: Cookies that only appear once the Akamai sensor script has run.
SENSOR_COOKIES = ("_abck", "ak_bmsc", "bm_sz", "bid")


@dataclass
class SessionData:
    """Serialisable snapshot of a browser session."""

    user_agent: str
    cookies: List[Dict[str, Any]] = field(default_factory=list)
    api_version: str = ""
    created: float = field(default_factory=time.time)

    def cookie_dict(self) -> Dict[str, str]:
        return {c["name"]: c["value"] for c in self.cookies}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": 1,
            "created": self.created,
            "user_agent": self.user_agent,
            "api_version": self.api_version,
            "cookies": self.cookies,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SessionData":
        return cls(
            user_agent=data.get("user_agent", ""),
            cookies=data.get("cookies", []),
            api_version=data.get("api_version", ""),
            created=float(data.get("created", 0)),
        )


def find_chrome() -> Optional[str]:
    """Return a Chrome/Chromium executable path, if one can be found."""
    import glob
    import os
    import shutil

    env = os.environ.get("MCMASTER_CHROME") or os.environ.get("CHROME_PATH")
    if env and os.path.exists(env):
        return env
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        path = shutil.which(name)
        if path:
            return path
    for pattern in (
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome"),
        os.path.expanduser("~/Library/Caches/ms-playwright/chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium"),
    ):
        matches = glob.glob(pattern)
        if matches:
            return sorted(matches)[-1]
    return None


def _detect_version(html: str, cookies: Dict[str, str]) -> str:
    """Find the ``mv<digits>`` build tag used in API paths."""
    volver = cookies.get("volver", "")
    if re.fullmatch(r"mv\d{6,}", volver or ""):
        return volver
    match = re.search(r"\bmv(\d{7,})\b", html or "")
    return f"mv{match.group(1)}" if match else ""


def _desktop_user_agent(browser_version: str) -> str:
    """A normal desktop Chrome UA string (headless UA gets flagged)."""
    import platform as _platform

    major = (browser_version or "131.0.0.0").split(".")[0]
    system = _platform.system()
    if system == "Windows":
        platform_token = "Windows NT 10.0; Win64; x64"
    elif system == "Darwin":
        platform_token = "Macintosh; Intel Mac OS X 10_15_7"
    else:
        platform_token = "X11; Linux x86_64"
    return (
        f"Mozilla/5.0 ({platform_token}) AppleWebKit/537.36 "
        f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
    )


def bootstrap_session(
    *,
    headless: bool = True,
    timeout_ms: int = 60_000,
    wait_for_sensor: float = 20.0,
    log: Optional[Any] = None,
) -> SessionData:
    """Open a headless browser, let the bot check run, and return the cookies."""
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise SessionError(
            "Playwright is required to create a McMaster session.\n"
            "Install it with:  pip install 'mcmaster[browser]' && playwright install chromium"
        ) from exc

    say = log or (lambda *_: None)
    errors: List[str] = []

    with sync_playwright() as playwright:
        attempts: List[Dict[str, Any]] = []
        chrome = find_chrome()
        if chrome:
            attempts.append({"executable_path": chrome})
        attempts.append({"channel": "chrome"})
        attempts.append({})  # playwright's bundled chromium

        browser = None
        for kwargs in attempts:
            try:
                browser = playwright.chromium.launch(headless=headless, args=["--disable-blink-features=AutomationControlled"], **kwargs)
                break
            except Exception as exc:  # noqa: BLE001 - try the next strategy
                errors.append(f"{kwargs or 'bundled chromium'}: {exc}")
        if browser is None:
            raise SessionError(
                "could not launch a browser for the McMaster session:\n  " + "\n  ".join(errors)
            )

        try:
            desktop = _desktop_user_agent(browser.version)
            context = browser.new_context(
                viewport={"width": 1440, "height": 1000},
                locale="en-US",
                timezone_id="America/Los_Angeles",
                user_agent=desktop,
            )
            page = context.new_page()
            response = page.goto(HOME, wait_until="domcontentloaded", timeout=timeout_ms)
            if response is not None and response.status >= 400:
                raise SessionError(f"McMaster returned HTTP {response.status} while bootstrapping")
            page.wait_for_timeout(1200)

            # Wait for the Akamai sensor cookie; the site sets it after its JS runs.
            deadline = time.time() + wait_for_sensor
            while time.time() < deadline:
                names = {c["name"] for c in context.cookies()}
                if {"_abck", "bid"} <= names:
                    break
                page.wait_for_timeout(500)

            page.wait_for_timeout(800)
            cookies = context.cookies()
            user_agent = page.evaluate("navigator.userAgent")
            html = page.content()
        finally:
            browser.close()

    names = {c["name"] for c in cookies}
    if "bid" not in names:
        raise SessionError(
            "the browser did not receive McMaster's session cookies — "
            "the site may be blocking this machine or network"
        )

    api_version = _detect_version(html, {c["name"]: c["value"] for c in cookies})
    if not api_version:
        raise SessionError("could not determine McMaster's API version (``volver`` cookie missing)")

    say(f"session established ({len(cookies)} cookies, api version {api_version})")
    return SessionData(user_agent=user_agent, cookies=cookies, api_version=api_version)

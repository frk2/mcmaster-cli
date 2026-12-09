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


def _has_display() -> bool:
    """True when a visible browser window could actually open."""
    import os
    import platform as _platform

    if _platform.system() in ("Darwin", "Windows"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _capture(
    playwright: Any,
    *,
    headless: bool,
    timeout_ms: int,
    wait_for_sensor: float,
    say: Any,
) -> Optional[SessionData]:
    """One browser attempt. Returns None when the bot check did not hand out cookies."""
    attempts: List[Dict[str, Any]] = []
    chrome = find_chrome()
    if chrome:
        attempts.append({"executable_path": chrome})
    attempts.append({"channel": "chrome"})
    attempts.append({})  # playwright's bundled chromium

    browser = None
    errors: List[str] = []
    for kwargs in attempts:
        try:
            browser = playwright.chromium.launch(
                headless=headless,
                args=["--disable-blink-features=AutomationControlled"],
                **kwargs,
            )
            break
        except Exception as exc:  # noqa: BLE001 - try the next strategy
            errors.append(f"{kwargs or 'bundled chromium'}: {exc}")
    if browser is None:
        raise SessionError(
            "could not launch a browser for the McMaster session:\n  " + "\n  ".join(errors)
        )

    #: Cookies the SPA sets only after its JS has actually run. Requiring them
    #: avoids capturing a half-initialised session that Akamai then rejects.
    REQUIRED = {"bid", "volver", "ak_bmsc", "cat"}

    def have_cookies() -> bool:
        return REQUIRED <= {c["name"] for c in context.cookies()}

    def wait_for_cookies(seconds: float) -> bool:
        deadline = time.time() + seconds
        while True:
            if have_cookies():
                return True
            if time.time() >= deadline:
                return False
            time.sleep(0.5)

    try:
        desktop = _desktop_user_agent(browser.version)
        context = browser.new_context(
            viewport={"width": 1440, "height": 1000},
            locale="en-US",
            timezone_id="America/Los_Angeles",
            user_agent=desktop,
        )
        page = context.new_page()
        try:
            response = page.goto(HOME, wait_until="domcontentloaded", timeout=timeout_ms)
        except Exception as exc:  # noqa: BLE001 - network hiccup, try a reload below
            say(f"page load failed ({exc}); retrying once")
            response = None

        if response is not None and response.status >= 400:
            say(f"McMaster answered HTTP {response.status}; retrying once")
            wait_for_cookies(1.0)
        else:
            wait_for_cookies(wait_for_sensor)

        if not wait_for_cookies(0.0):
            # The sensor occasionally needs a second document load to settle.
            try:
                page.reload(wait_until="domcontentloaded", timeout=timeout_ms)
            except Exception:  # noqa: BLE001 - best effort
                pass
            wait_for_cookies(min(wait_for_sensor, 12.0))

        page.wait_for_timeout(600)
        cookies = context.cookies()
        if not {"bid", "volver"} <= {c["name"] for c in cookies}:
            return None

        user_agent = page.evaluate("navigator.userAgent")
        html = page.content()
    finally:
        browser.close()

    api_version = _detect_version(html, {c["name"]: c["value"] for c in cookies})
    if not api_version:
        return None

    say(f"session established ({len(cookies)} cookies, api version {api_version})")
    return SessionData(user_agent=user_agent, cookies=cookies, api_version=api_version)


def bootstrap_session(
    *,
    headless: bool = True,
    timeout_ms: int = 60_000,
    wait_for_sensor: float = 20.0,
    log: Optional[Any] = None,
) -> SessionData:
    """Open a browser, let the bot check run, and return the cookies.

    Headless first; if the site withholds its sensor cookies and a display is
    available, retry once with a visible window (McMaster is harder on headless
    browsers). Callers never need to ask the user to do this manually.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise SessionError(
            "Playwright is required to create a McMaster session.\n"
            "Install it with:  pip install 'mcmaster[browser]' && playwright install chromium"
        ) from exc

    say = log or (lambda *_: None)
    say("creating a McMaster session (this happens automatically, once every few hours)")

    with sync_playwright() as playwright:
        data = _capture(
            playwright,
            headless=headless,
            timeout_ms=timeout_ms,
            wait_for_sensor=wait_for_sensor,
            say=say,
        )
        if data is None and headless and _has_display():
            say("headless browser was blocked; retrying with a visible window")
            data = _capture(
                playwright,
                headless=False,
                timeout_ms=timeout_ms,
                wait_for_sensor=wait_for_sensor,
                say=say,
            )
        if data is None:
            raise SessionError(
                "McMaster did not hand out a session cookie (the bot check blocked this "
                "browser). This is usually temporary; retry in a minute, or run "
                "`mcm --headed auth --refresh` to watch the browser."
            )
        return data

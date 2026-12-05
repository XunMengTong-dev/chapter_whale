"""Shared browser launch/context profile for Fanqie Playwright sessions.

The stealth library is best-effort: it removes the most obvious automation
signals and aligns the UA, navigator platform, locale and timezone.  It cannot
guarantee bypassing a site's risk controls; platform interactions remain
fail-closed and dependent on real login evidence.
"""
from __future__ import annotations

import os
import platform

try:
    from playwright_stealth import Stealth
except ImportError:  # pragma: no cover - made explicit in environment checks
    Stealth = None

DEFAULT_LOCALE = "zh-CN"
DEFAULT_TIMEZONE = "Asia/Shanghai"
DEFAULT_ACCEPT_LANGUAGE = "zh-CN,zh;q=0.9,en;q=0.8"
DEFAULT_VIEWPORT = {"width": 1440, "height": 900}


def stealth_available() -> bool:
    return Stealth is not None


def _browser_profile() -> str:
    requested = os.getenv("BROWSER_PROFILE", "").strip().lower()
    if requested in {"windows", "win32", "win"}:
        return "windows"
    if requested in {"linux", "x11"}:
        return "linux"
    return "windows" if platform.system().lower() == "windows" else "linux"


def user_agent(browser_version: str | None = None) -> str:
    override = os.getenv("BROWSER_USER_AGENT", "").strip()
    if override:
        return override
    major = str(os.getenv("BROWSER_UA_MAJOR", "") or browser_version or "153").split(".", 1)[0]
    if _browser_profile() == "windows":
        platform_token = "Windows NT 10.0; Win64; x64"
    else:
        platform_token = "X11; Linux x86_64"
    return (
        f"Mozilla/5.0 ({platform_token}) AppleWebKit/537.36 "
        f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
    )


def launch_args() -> list[str]:
    """Chrome flags that reduce the most obvious automation fingerprints."""
    return [
        "--disable-blink-features=AutomationControlled",
        "--disable-infobars",
        "--no-default-browser-check",
        "--no-first-run",
        f"--lang={DEFAULT_LOCALE}",
        f"--accept-lang={DEFAULT_ACCEPT_LANGUAGE}",
        "--window-size=1440,900",
    ]


def context_options(*, browser_version: str | None = None,
                    storage_state: str | None = None,
                    viewport: dict | None = None) -> dict:
    options = {
        "user_agent": user_agent(browser_version),
        "locale": DEFAULT_LOCALE,
        "timezone_id": DEFAULT_TIMEZONE,
        "viewport": dict(viewport or DEFAULT_VIEWPORT),
        "extra_http_headers": {"Accept-Language": DEFAULT_ACCEPT_LANGUAGE},
    }
    if storage_state:
        options["storage_state"] = storage_state
    return options


def apply_stealth(context, *, browser_version: str | None = None) -> None:
    """Apply playwright-stealth before any page is created in this context."""
    if Stealth is None:
        return
    profile = _browser_profile()
    stealth = Stealth(
        navigator_languages_override=("zh-CN", "zh"),
        navigator_platform_override="Win32" if profile == "windows" else "Linux x86_64",
        navigator_user_agent_override=user_agent(browser_version),
        navigator_vendor_override="Google Inc.",
        chrome_runtime=True,
    )
    stealth.apply_stealth_sync(context)
    # Keep a small deterministic fallback in case a future stealth release drops
    # the webdriver evasion or an extension page initializes very early.
    context.add_init_script("""
        try {
            Object.defineProperty(navigator, 'webdriver', {
                get: () => undefined,
                configurable: true,
            });
        } catch (e) {}
        if (!window.chrome) window.chrome = {};
        if (!window.chrome.runtime) window.chrome.runtime = {};
    """)


def launch_context(playwright, *, headless: bool, storage_state: str | None = None,
                   viewport: dict | None = None):
    """Launch Chromium and return ``(browser, stealth_context)``."""
    browser = playwright.chromium.launch(headless=headless, args=launch_args())
    context = browser.new_context(
        **context_options(browser_version=browser.version, storage_state=storage_state,
                          viewport=viewport)
    )
    apply_stealth(context, browser_version=browser.version)
    return browser, context

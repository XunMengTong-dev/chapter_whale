"""Interactive or headless Fanqie login with durable Playwright storage state.

The QR image is written to ``backend/fanqie_auto_publish/qrcode.png`` by
default.  Cookies/localStorage are saved as a Playwright storage-state JSON file
in the current working directory (or the path supplied by the caller), which is
the same file ``publish.py`` injects through ``browser.new_context()``.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

try:
    from .browser_stealth import launch_context, stealth_available
except ImportError:
    from browser_stealth import launch_context, stealth_available

ROOT = Path(__file__).resolve().parent
DEFAULT_STATE_FILE = "state.json"
DEFAULT_QRCODE_PATH = ROOT / "qrcode.png"
LOGIN_URL = "https://fanqienovel.com/main/writer/?enter_from=author_zone"

QR_SELECTORS = (
    '[data-testid="fanqie-qr"]',
    'img[class*="qrcode"]',
    'img[class*="qr"]',
    '.slogin-qrcode-scan-page__content__code__img',
    '.slogin-qrcode-scan-page__content__code',
    '[class*="qrcode"] img',
    '[class*="qr"] img',
    'img[src*="qrcode"]',
    'img[src*="qr"]',
    '[class*="qr"] canvas',
    '[class*="qrcode"] canvas',
    'canvas',
)
QR_CONTAINER_SELECTORS = (
    '.slogin-qrcode-scan-page__content',
    '.slogin-pc-login-form__form-container',
    '.writer-login__content__form',
    '#slogin-pc-login-form',
)
QR_SWITCH_SELECTORS = (
    '.slogin-pc-form-header__title__tab',
    "[class*='login-form-header'] [class*='tab']",
    "[aria-label*='扫码']",
    "[title*='扫码']",
    "button[class*='tab']",
    "[role='button'][class*='tab']",
)
QR_READY_SELECTORS = (
    '.slogin-qrcode-scan-page',
    '.slogin-qrcode-scan-page__content__code__img',
    'img[class*="qrcode"]',
)
LOGIN_TEXTS = ("扫码登录", "二维码登录", "密码登录", "验证码登录")
LOGGED_IN_TEXTS = ("章节管理", "作品管理", "创作中心", "创建新书", "作家后台")
SESSION_COOKIE_NAMES = {"sessionid", "sessionid_ss", "sid_guard", "sid_tt"}

# Directly running from the repository should use the already-installed kernel.
_BUNDLED_BROWSERS = ROOT.parent / "playwright-browsers"
if _BUNDLED_BROWSERS.is_dir():
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(_BUNDLED_BROWSERS))


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "y", "on"}:
        return True
    if value in {"0", "false", "no", "n", "off"}:
        return False
    return default


def _env_float(name: str, default: float) -> float:
    try:
        return max(10.0, float(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


HEADLESS = _env_bool("HEADLESS", _env_bool("NOVEL_HELPER_HEADLESS", False))
LOGIN_TIMEOUT = _env_float("NOVEL_HELPER_LOGIN_TIMEOUT", 300.0)


def _visible_text(page, values, timeout: int = 500) -> bool:
    for value in values:
        try:
            if page.get_by_text(value, exact=False).first.is_visible(timeout=timeout):
                return True
        except Exception:
            continue
    return False


def _has_session_cookie(context) -> bool:
    try:
        cookies = context.cookies("https://fanqienovel.com")
    except Exception:
        return False
    return any(
        cookie.get("name") in SESSION_COOKIE_NAMES
        and str(cookie.get("value") or "")
        and "fanqienovel.com" in str(cookie.get("domain") or "")
        for cookie in cookies
    )


def is_logged_in(page, context) -> bool:
    """Conservative login check: visible author UI or a Fanqie session cookie."""
    try:
        url = str(page.url or "").lower()
        if any(marker in url for marker in ("login", "passport", "sso")):
            return False
        if _visible_text(page, LOGIN_TEXTS, timeout=200):
            return False
        if _visible_text(page, LOGGED_IN_TEXTS, timeout=500):
            return True
        return "fanqienovel.com" in url and _has_session_cookie(context)
    except Exception:
        return False


def _qr_page_ready(page) -> bool:
    for selector in QR_READY_SELECTORS:
        try:
            if page.locator(selector).first.is_visible(timeout=300):
                return True
        except Exception:
            continue
    return False


def _text_of(locator) -> str:
    try:
        return (locator.inner_text(timeout=500) or "").strip()
    except Exception:
        return ""


def switch_to_qr_login(page) -> bool:
    """Click a visible QR-login tab/icon and wait for the QR UI to render.

    Fanqie currently renders ``扫码登录`` as a clickable header tab rather than a
    button.  Try the site-specific tab class first, then semantic/text fallbacks.
    Returns True after a click and the 2-3 second render wait.
    """
    labels = ("扫码登录", "二维码登录", "扫码")
    clicked = False

    for selector in QR_SWITCH_SELECTORS:
        try:
            candidates = page.locator(selector)
            for index in range(min(candidates.count(), 30)):
                target = candidates.nth(index)
                label = " ".join(filter(None, (
                    _text_of(target),
                    target.get_attribute("aria-label") or "",
                    target.get_attribute("title") or "",
                )))
                if not any(value in label for value in labels):
                    continue
                if not target.is_visible(timeout=300):
                    continue
                try:
                    target.scroll_into_view_if_needed(timeout=2000)
                    target.click(timeout=3000)
                except Exception:
                    try:
                        target.evaluate("el => el.click()")
                    except Exception:
                        continue
                clicked = True
                break
            if clicked:
                break
        except Exception:
            continue

    if not clicked:
        for label in labels:
            try:
                candidates = page.get_by_text(label, exact=True)
                for index in range(min(candidates.count(), 20)):
                    target = candidates.nth(index)
                    if not target.is_visible(timeout=300):
                        continue
                    try:
                        target.click(timeout=3000)
                    except Exception:
                        target.evaluate("el => el.click()")
                    clicked = True
                    break
                if clicked:
                    break
            except Exception:
                continue

    if not clicked:
        print("[扫码登录] 未找到扫码切换按钮，将截取完整登录框。")
        return False

    # Fanqie swaps the login form asynchronously.  Wait long enough for the QR
    # container and its image/canvas to finish rendering before any screenshot.
    page.wait_for_timeout(2500)
    if _qr_page_ready(page):
        print("[扫码登录] 已切换并检测到二维码区域。")
    else:
        print("[扫码登录] 已点击扫码切换，但未检测到二维码区域；将截取完整登录框。")
    return True


def _harden_local_file(path: Path) -> None:
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def capture_qr_screenshot(page, output: Path = DEFAULT_QRCODE_PATH) -> Path:
    """Save the visible QR code, falling back to a viewport screenshot."""
    output = Path(output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    for selectors in (QR_SELECTORS, QR_CONTAINER_SELECTORS):
        for selector in selectors:
            try:
                locator = page.locator(selector).first
                locator.wait_for(state="visible", timeout=700)
                box = locator.bounding_box()
                if not box or box.get("width", 0) < 80 or box.get("height", 0) < 80:
                    continue
                try:
                    page.screenshot(path=str(output), clip=box)
                except Exception:
                    locator.screenshot(path=str(output))
                if output.is_file() and output.stat().st_size > 500:
                    _harden_local_file(output)
                    return output
            except Exception:
                continue
    page.screenshot(path=str(output), full_page=False)
    if not output.is_file() or output.stat().st_size == 0:
        raise RuntimeError(f"二维码截图失败：{output}")
    _harden_local_file(output)
    return output


def save_storage_state(context, state_file: Path) -> Path:
    """Persist cookies and local storage for reuse by publish.py."""
    state_file = Path(state_file).expanduser().resolve()
    state_file.parent.mkdir(parents=True, exist_ok=True)
    context.storage_state(path=str(state_file))
    _harden_local_file(state_file)
    # Validate that the file is a usable Playwright storage-state document.
    document = json.loads(state_file.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or not isinstance(document.get("cookies"), list):
        raise RuntimeError(f"登录状态文件格式无效：{state_file}")
    print(f"[登录状态] 已保存 Cookie/Storage State：{state_file}")
    return state_file


def login(
    *,
    headless: bool | None = None,
    state_file: Path | str | None = None,
    qrcode_path: Path | str | None = None,
    timeout: float | None = None,
) -> bool:
    """Open Fanqie, persist the QR code, and save storage state after login.

    In headless mode the QR code is written to disk and the process polls until
    the account has logged in or ``NOVEL_HELPER_LOGIN_TIMEOUT`` expires.
    """
    headless = HEADLESS if headless is None else bool(headless)
    state_path = Path(
        state_file or os.getenv("NOVEL_HELPER_STATE_FILE", DEFAULT_STATE_FILE)
    ).expanduser().resolve()
    qr_path = Path(
        qrcode_path or os.getenv("NOVEL_HELPER_QRCODE_PATH", str(DEFAULT_QRCODE_PATH))
    ).expanduser().resolve()
    wait_seconds = LOGIN_TIMEOUT if timeout is None else max(10.0, float(timeout))

    print(f"准备启动浏览器（{'无头模式' if headless else '有头模式'}）...")
    print(f"反检测伪装：{'playwright-stealth 已启用' if stealth_available() else '未安装，仅使用启动参数伪装'}")
    with sync_playwright() as playwright:
        browser = None
        context = None
        try:
            if state_path.is_file():
                print(f"找到已有登录状态，将注入：{state_path}")
            browser, context = launch_context(
                playwright,
                headless=headless,
                storage_state=str(state_path) if state_path.is_file() else None,
            )
            page = context.new_page()
            print("正在打开番茄小说作家后台...")
            try:
                page.goto(LOGIN_URL, timeout=60000, wait_until="domcontentloaded")
            except Exception as exc:
                print(f"打开网页遇到问题，请检查网络：{exc}", file=sys.stderr)

            # domcontentloaded fires before Fanqie's login SPA has rendered the
            # header tabs.  Wait for the form and one render beat before looking
            # for the QR switch; otherwise the first scan misses the tab.
            try:
                page.wait_for_selector(
                    "#slogin-pc-login-form, .writer-login__content__form",
                    state="visible", timeout=15000,
                )
            except Exception:
                pass
            page.wait_for_timeout(1500)

            if is_logged_in(page, context):
                print("检测到现有登录状态仍然有效，无需重新扫码。")
                save_storage_state(context, state_path)
                return True

            switch_to_qr_login(page)
            deadline = time.monotonic() + wait_seconds
            last_capture = 0.0
            prompted = False
            while time.monotonic() < deadline:
                if is_logged_in(page, context):
                    print("检测到扫码登录成功。")
                    save_storage_state(context, state_path)
                    return True

                now = time.monotonic()
                if now - last_capture >= 5:
                    try:
                        saved = capture_qr_screenshot(page, qr_path)
                        last_capture = now
                        if not prompted:
                            print(f"[QR] 截图成功：{saved}")
                            print("请使用手机番茄小说 App 扫描；登录成功后会自动保存状态。")
                            prompted = True
                    except Exception as exc:
                        if not prompted:
                            print(f"[扫码登录] 暂未截到二维码，将继续重试：{exc}", file=sys.stderr)
                page.wait_for_timeout(1000)

            print(
                f"登录等待超时（{wait_seconds:.0f} 秒）。最后二维码截图：{qr_path}",
                file=sys.stderr,
            )
            return False
        finally:
            if context is not None:
                try:
                    context.close()
                except Exception:
                    pass
            if browser is not None:
                browser.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="番茄小说 Playwright 扫码登录")
    parser.add_argument("--headless", action="store_true", help="无头模式（也可设置 HEADLESS=True）")
    parser.add_argument("--state-file", help="storage state 保存路径，默认当前目录 state.json")
    parser.add_argument("--qrcode", help="二维码截图路径，默认 backend/fanqie_auto_publish/qrcode.png")
    parser.add_argument("--timeout", type=float, help="登录等待秒数，默认 300")
    args = parser.parse_args(argv)
    ok = login(
        headless=True if args.headless else None,
        state_file=args.state_file,
        qrcode_path=args.qrcode,
        timeout=args.timeout,
    )
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())

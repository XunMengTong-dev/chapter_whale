#!/usr/bin/env python3
"""Manual smoke test for headless browser startup, QR capture and persistence.

Default mode is a safe dry-run: it launches Chromium headlessly, captures a
local synthetic QR image to ``qrcode.png``, verifies a Playwright storage-state
round trip, and validates a disposable publish plan without writing to Fanqie.

Set ``TEST_PUBLISH_REAL_SUBMIT=1`` (or pass ``--real-submit``) to invoke the
real publisher with the supplied test text. A valid ``--state-file`` is then
required. Use ``--live-login`` to exercise the real Fanqie QR login page.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# Manual tests default to headless while still allowing HEADLESS=False.
os.environ.setdefault("HEADLESS", "True")
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(BACKEND / "playwright-browsers"))

from playwright.sync_api import sync_playwright

from fanqie_auto_publish import browser_stealth, login, publish
from fanqie_auto_publish.publication_safety import (
    body_digest,
    creative_contract_hash,
    digest_file,
    validate_origin_plan,
)
from integration import bridge

DEFAULT_TEXT = "这是码章鲸 Linux 无头发布链路测试正文。仅用于本地预检，不会默认提交到平台。"
DEFAULT_STATE = ROOT / "state.json"
DEFAULT_QRCODE = ROOT / "qrcode.png"
RUNS_DIR = ROOT / ".publication" / "test-runs"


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


def _build_publish_fixture(
    base: Path,
    text: str,
    *,
    book: str,
    account: str,
    title: str,
    chapter: int,
) -> dict:
    """Create a disposable, review-bound source/queue/plan for publisher preflight.

    The requested platform book name must also name the local queue directory;
    otherwise preflight can pass while the Playwright publisher later opens a
    different book.
    """
    book = str(book or "").strip()
    title = str(title or "").strip()
    if not book:
        raise ValueError("书名不能为空")
    if not title:
        raise ValueError("章节标题不能为空")
    if type(chapter) is not int or chapter <= 0:
        raise ValueError("章节序号必须是正整数")

    project = base / "project"
    source_dir = project / "正文"
    source_dir.mkdir(parents=True)
    (project / ".webnovel").mkdir()
    markdown = f"# 第{chapter}章 {title}\n\n{text.strip()}\n"
    source = source_dir / f"{chapter:04d} 第{chapter}章 {title}.md"
    source.write_text(markdown, encoding="utf-8", newline="\n")

    queue_root = base / "fanqie"
    queue_book = bridge.safe_dir_name(book)
    queue_dir = queue_root / "chapters" / queue_book
    queue_dir.mkdir(parents=True)
    queued = queue_dir / bridge.output_filename(chapter, title)
    queued.write_text(text.strip() + "\n", encoding="utf-8", newline="\n")

    body_sha = body_digest(markdown)
    contract = creative_contract_hash(project)
    receipt = {
        "destination": str(source.resolve()),
        "sha256": digest_file(source),
        "creative_contract_hash": contract,
        "review": {
            "review_decision": "human_approved",
            "human_review_approved": True,
            "body_sha256": body_sha,
        },
    }
    (project / ".webnovel" / "writer_receipts.json").write_text(
        json.dumps({str(chapter): receipt}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    plan = {
        "schema": 1,
        "book": book,
        "queue_book": queue_book,
        "project": str(project.resolve()),
        "account": account,
        "chapters": [{
            "chapter_id": chapter,
            "filename": queued.name,
            "source": str(source.resolve()),
            "source_sha256": digest_file(source),
            "file_sha256": digest_file(queued),
            "review_status": "human_approved",
        }],
        "allow_typo_advisory": False,
        "reconcile_only": False,
    }
    validate_origin_plan(plan, [queued], book, account)

    parsed = publish.parse_chapter(queued)
    if plan["book"] != book or plan["queue_book"] != queued.parent.name:
        raise RuntimeError("发布计划书名与队列目录不一致")
    if parsed["chapter_id"] != chapter or parsed["title"] != title:
        raise RuntimeError("命令行的章节序号或标题没有传入待发队列")
    return {
        "project": project,
        "queue_root": queue_root,
        "queue_book": queue_book,
        "queued": queued,
        "plan": plan,
        "chapter": chapter,
        "title": title,
    }


def _synthetic_qr_smoke(qrcode_path: Path, state_path: Path, text: str) -> None:
    """Exercise stealth launch, QR capture, typing and state injection."""
    html = """<!doctype html><meta charset="utf-8">
    <style>body{margin:0;background:#fff}canvas{display:block;margin:40px}</style>
    <canvas data-testid="fanqie-qr" width="320" height="320"></canvas>
    <script>
      const c=document.querySelector('canvas'),x=c.getContext('2d');
      x.fillStyle='#fff';x.fillRect(0,0,320,320);x.fillStyle='#111';
      for(let i=0;i<20;i++)for(let j=0;j<20;j++)if((i*j+i+j)%3===0)x.fillRect(20+i*14,20+j*14,14,14);
      x.fillRect(20,20,84,84);x.fillRect(216,20,84,84);x.fillRect(20,216,84,84);
    </script>"""
    with sync_playwright() as playwright:
        browser, context = browser_stealth.launch_context(
            playwright, headless=publish.HEADLESS, viewport={"width": 1200, "height": 800},
        )
        try:
            page = context.new_page()
            page.set_content(html)
            fingerprint = page.evaluate("""() => ({
                webdriver: Boolean(navigator.webdriver),
                language: navigator.language,
                languages: navigator.languages,
                timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
                userAgent: navigator.userAgent
            })""")
            if fingerprint["webdriver"]:
                raise RuntimeError("navigator.webdriver 仍为 true")
            if not str(fingerprint["language"]).lower().startswith("zh-cn"):
                raise RuntimeError(f"语言伪装失败：{fingerprint['language']}")
            if fingerprint["timezone"] != "Asia/Shanghai":
                raise RuntimeError(f"时区伪装失败：{fingerprint['timezone']}")
            if "HeadlessChrome" in fingerprint["userAgent"]:
                raise RuntimeError("User-Agent 仍暴露 HeadlessChrome")
            print(f"[STEALTH] webdriver={fingerprint['webdriver']} language={fingerprint['language']} timezone={fingerprint['timezone']}")

            saved = login.capture_qr_screenshot(page, qrcode_path)
            if not saved.is_file() or saved.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
                raise RuntimeError(f"二维码截图无效：{saved}")
            print(f"[QR] 截图成功：{saved}")

            typing_text = text.strip()[:160]
            page.set_content('<div id="editor" contenteditable="true" style="min-height:300px"><p>旧内容</p></div>')
            editor = page.locator("#editor")
            adapter = publish.FanqieDOM.__new__(publish.FanqieDOM)
            adapter._human_type_body(editor, typing_text, structured=True)
            if publish.body_digest(editor.inner_text()) != publish.body_digest(typing_text):
                raise RuntimeError("模拟打字后的正文摘要不一致")
            print("[TYPING] 分段模拟打字与正文回读一致")

            context.add_cookies([{
                "name": "sessionid",
                "value": "test-only-not-a-real-session",
                "url": "https://fanqienovel.com",
            }])
            login.save_storage_state(context, state_path)
            reloaded = browser.new_context(storage_state=str(state_path))
            try:
                cookie_names = {item["name"] for item in reloaded.cookies("https://fanqienovel.com")}
            finally:
                reloaded.close()
            if "sessionid" not in cookie_names:
                raise RuntimeError("Storage State 回注失败")
            print("[AUTH] Storage State 保存并重新注入成功")
        finally:
            context.close()
            browser.close()


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description="码章鲸无头发布链路测试")
    parser.add_argument("--text", default=os.getenv("TEST_PUBLISH_TEXT", DEFAULT_TEXT),
                        help="测试章节正文")
    parser.add_argument("--book", default=os.getenv("TEST_PUBLISH_BOOK", "测试书"))
    parser.add_argument("--title", default=os.getenv("TEST_PUBLISH_TITLE", "自动化测试章节"),
                        help="测试章节标题，默认：自动化测试章节")
    parser.add_argument("--chapter", type=int, default=int(os.getenv("TEST_PUBLISH_CHAPTER", "1")),
                        help="测试章节序号；老书请使用一个尚未占用的序号")
    parser.add_argument("--account", default=os.getenv("TEST_PUBLISH_ACCOUNT", "test-account"))
    parser.add_argument("--state-file", default=os.getenv("NOVEL_HELPER_STATE_FILE", str(DEFAULT_STATE)))
    parser.add_argument("--qrcode", default=str(DEFAULT_QRCODE))
    parser.add_argument("--live-login", action="store_true",
                        help="打开真实番茄登录页并等待扫码，而不是使用本地模拟二维码")
    parser.add_argument("--real-submit", action="store_true",
                        help="真实调用 publish.main；默认只做 dry-run")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = _parse_args(argv)
    if not args.text.strip():
        print("测试正文不能为空", file=sys.stderr)
        return 2
    if not str(args.book or "").strip():
        print("书名不能为空", file=sys.stderr)
        return 2
    if not str(args.title or "").strip():
        print("章节标题不能为空", file=sys.stderr)
        return 2
    if type(args.chapter) is not int or args.chapter <= 0:
        print("章节序号必须是正整数", file=sys.stderr)
        return 2
    body_chars = publish.body_character_count(args.text)
    if body_chars < publish.MIN_SUBMISSION_CHARS:
        print(
            f"[ERROR] 正文少于{publish.MIN_SUBMISSION_CHARS}字，平台拒绝提交："
            f"实际 {body_chars} 字。",
            file=sys.stderr,
        )
        return 2

    state_path = Path(args.state_file).expanduser().resolve()
    qrcode_path = Path(args.qrcode).expanduser().resolve()
    real_submit = args.real_submit or _env_bool("TEST_PUBLISH_REAL_SUBMIT", False)
    started = time.monotonic()

    print("=" * 64)
    print(f"HEADLESS={publish.HEADLESS}")
    print(f"OVERWRITE_DRAFT={publish.OVERWRITE_DRAFT}")
    print(f"REAL_SUBMIT={real_submit}")
    print(f"book={args.book}")
    print(f"queue_book={bridge.safe_dir_name(args.book)}")
    print(f"chapter={args.chapter}")
    print(f"title={args.title}")
    print(f"body_chars={body_chars}")
    print(f"state_file={state_path}")
    print(f"qrcode={qrcode_path}")
    print("=" * 64)

    if args.live_login:
        if not login.login(headless=publish.HEADLESS, state_file=state_path,
                           qrcode_path=qrcode_path):
            print("真实扫码登录未完成。", file=sys.stderr)
            return 2
    else:
        with tempfile.TemporaryDirectory(prefix="chapter-whale-qr-") as temporary:
            # A real-submit run must not overwrite the user's live login QR.
            smoke_qrcode = qrcode_path if not real_submit else Path(temporary) / "qrcode-smoke.png"
            _synthetic_qr_smoke(
                smoke_qrcode, Path(temporary) / "test-state.json", args.text,
            )

    if not real_submit:
        with tempfile.TemporaryDirectory(prefix="chapter-whale-publish-") as temporary:
            fixture = _build_publish_fixture(
                Path(temporary), args.text, book=args.book, account=args.account,
                title=args.title, chapter=args.chapter,
            )
            print(f"[PREFLIGHT] 测试正文、审查回执与发布计划校验通过：{fixture['queued']}")
            print("[DRY-RUN] 浏览器启动、二维码截图、状态持久化和发布预检均通过。")
            print("[DRY-RUN] 未调用 FanqieDOM，也未向平台写入；设置 TEST_PUBLISH_REAL_SUBMIT=1 可启用真实提交。")
            print(f"耗时：{time.monotonic() - started:.1f}s")
            return 0

    if not state_path.is_file():
        print(f"真实提交需要有效登录状态文件：{state_path}", file=sys.stderr)
        print("请先运行：HEADLESS=True python login.py", file=sys.stderr)
        return 2

    # Real runs keep the disposable project, queue, journal, plan and report so
    # that a click with an uncertain platform result can still be reconciled.
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
    run_dir = RUNS_DIR / run_id
    workspace = run_dir / "workspace"
    run_dir.mkdir(parents=True, exist_ok=False)
    fixture = _build_publish_fixture(
        workspace, args.text, book=args.book, account=args.account,
        title=args.title, chapter=args.chapter,
    )
    print(f"[PREFLIGHT] 测试正文、审查回执与发布计划校验通过：{fixture['queued']}")

    publish.CHAPTERS_DIR = str(fixture["queue_root"] / "chapters")
    publish.UPLOADED_DIR = str(fixture["queue_root"] / "uploaded")
    report = run_dir / "report.json"
    plan_path = run_dir / "plan.json"
    publish.atomic_json(plan_path, fixture["plan"])
    print(f"[REAL SUBMIT] platform_book={args.book!r} queue_book={fixture['queue_book']!r}")
    print(f"[REAL SUBMIT] chapter={fixture['chapter']} title={fixture['title']!r}")
    print("[REAL SUBMIT] 正在调用 publish.main 触发真实发布流程…")
    previous_cwd = Path.cwd()
    os.chdir(ROOT)
    try:
        code = publish.main([
            "--book", args.book,
            "--queue-book", fixture["queue_book"],
            "--count", "1",
            "--state-file", str(state_path),
            "--account", args.account,
            "--report", str(report),
            "--plan", str(plan_path),
        ])
    finally:
        os.chdir(previous_cwd)
    print(f"[REAL SUBMIT] exit_code={code}")
    print(f"[REAL SUBMIT] report={report}")
    print(f"[REAL SUBMIT] workspace={workspace}")
    return int(code)


if __name__ == "__main__":
    raise SystemExit(main())

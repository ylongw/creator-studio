#!/usr/bin/env python3
"""One-click video draft uploader for Douyin & Bilibili via Codex Computer Use.

Runs Codex's built-in macOS Computer Use (`cua_repl` + `SkyComputerUseService`)
against a real logged-in Google Chrome (zero CDP automation fingerprint),
uploading a video + 4:3 / 3:4 dual covers + title, description, and tags
strictly into the platform's **Draft Box (草稿箱)** — NEVER clicking Publish.

Lessons learned & baked-in guardrails:
1. ~3 ms CoreGraphics lock-screen preflight (exit code 2, zero tokens wasted).
2. Zero-copy ASCII hardlink staging (`video.mp4`, `cover_4x3.jpg`, `cover_3x4.jpg`)
   so macOS Open Dialog (`super+shift+g` + `app.setValue`) never trips on CJK/IME.
3. Strict MRTR batching discipline (<= 2-3 actions / <= 1-2 tags per `cua_repl` call)
   to prevent `input_required did not complete within 10 MRTR rounds`.
4. Cover modal confirmation via AX button elements + mandatory screenshot check
   of the main form & draft box thumbnail (never blind-guess scaled coordinates).
5. Automatic `SkyComputerUseService` cleanup in `finally:` + saved verification screenshots.
"""
from __future__ import annotations

import argparse
import base64
import ctypes
import json
import os
import pathlib
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from typing import Any

BUNDLED_CODEX = (
    "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
)
DEFAULT_HOST = os.environ.get("CREATOR_DRAFT_HOST", "local")
DEFAULT_MODEL = os.environ.get("CREATOR_DRAFT_MODEL", "codex/gpt-6.1-terra")
DEFAULT_EFFORT = os.environ.get("CREATOR_DRAFT_EFFORT", "low")
DEFAULT_SERVICE_TIER = os.environ.get("CREATOR_DRAFT_SERVICE_TIER", "fast")
DEFAULT_TIMEOUT = int(os.environ.get("CREATOR_DRAFT_TIMEOUT", "540"))
SKY_PROC = "SkyComputerUseService"
EXIT_SCREEN_LOCKED = 2


@dataclass(frozen=True)
class PlatformSpec:
    key: str
    name: str
    upload_url: str
    draft_button_hint: str
    publish_button_forbidden: str
    max_title_chars: int
    extra_rules: str


PLATFORMS: dict[str, PlatformSpec] = {
    "bilibili": PlatformSpec(
        key="bilibili",
        name="B 站创作者中心",
        upload_url="https://member.bilibili.com/platform/upload/video/frame",
        draft_button_hint="存草稿",
        publish_button_forbidden="立即投稿",
        max_title_chars=80,
        extra_rules=(
            "- **封面设置（优先 4:3 横版封面；若有 3:4 槽位再补传 3:4）**：B 站新版横屏视频「封面制作」弹窗通常展示 **4:3（首页推荐）+ 16:9（个人空间）** 双比例同步预览（无独立 3:4 槽位时只上传 `4:3` 封面即可；若页面确有 3:4 独立槽位再补传 `3:4` 封面）。"
            "打开「更改封面 / 上传封面」→ 切到「上传封面」上传 `4:3` 封面；"
            "确认按钮处理：先查是否有独立 AX `button`「完成」；**若 B 站弹窗将底部「取消 完成」合并为文本节点未暴露独立 AX 按钮 ID，直接按当前 `getAXStateAndScreenshot()` 截图中右下角蓝色「完成」按钮的视觉坐标 `await app.click([x, y])` 点击**，随后立刻截屏核验弹窗已关闭且主表单封面缩略图已清晰显示。\n"
            "- **类型与分区**：确认类型为「自制」（若页面展示该项），分区按给定 `--partition` 选择（默认「科技数码」）。\n"
            "- **标签**：先清理无关自动标签，再逐个填入目标标签（每次 `cua_repl` 最多填 1–2 个标签 + `Return`，严禁一次堆叠 3 个以上 `setValue`）。\n"
            "- **草稿保存**：确认视频显示「上传完成」且封面缩略图已生效后，滚到底部点击「存草稿」，等待跳转到草稿箱并截屏核验草稿列表缩略图。"
        ),
    ),
    "douyin": PlatformSpec(
        key="douyin",
        name="抖音创作者中心",
        upload_url="https://creator.douyin.com/creator-micro/content/upload",
        draft_button_hint="暂存离开",
        publish_button_forbidden="发布",
        max_title_chars=30,
        extra_rules=(
            "- **双比例封面（横封面 4:3 + 竖封面 3:4）**：抖音投稿页支持分别设置横版封面（4:3）与竖版封面（3:4）。"
            "请在视频开始上传后，点击「选择封面 / 更改封面」或「设置横封面 / 设置竖封面」，在「上传封面」选项卡中："
            "为横封面（4:3）上传 `4:3` 封面文件，为竖封面（3:4）上传 `3:4` 封面文件；"
            "每张封面选完后务必按 AX 元素点击弹窗里的「完成 / 确定」按钮，回到主表单后截屏确认双封面缩略图已生效。\n"
            "- **作品标题（≤ 30 字）与作品简介 + #话题**：抖音标题输入框字数上限通常为 30 字，请填入完整标题；"
            "简介框（contenteditable 富文本区）建议先点击聚焦，若 `setValue` 无效则用 `app.paste(...)` 填入完整简介与 `#话题`。"
            "注意：直接整段粘贴的 `#话题` 在抖音富文本编辑器中可能仍为纯文本，若页面提供「#添加话题」按钮可顺手选 1–2 个核心话题，或在最终核验清单里明示需人工点选话题标签。\n"
            "- **草稿保存**：等待视频上传进度达到 100% / 上传完成（4K 大文件可能需要 3–4 分钟，期间每 15–20 秒检查一次，不必高频刷屏），"
            "确认双封面、标题、简介均已就位后，滚到底部点击 **「暂存离开」**（若弹出二次确认框则确认「暂存离开」），等待进入草稿提示页或草稿箱后截屏验证。"
        ),
    ),
}


def is_local_host(host: str) -> bool:
    if host in ("local", "localhost"):
        return True
    hostname = socket.gethostname()
    if host == "macmini" and hostname.startswith("Yunlongs-Mac-mini"):
        return True
    return False


def check_gui_session() -> dict[str, Any]:
    """Read-only macOS CoreGraphics check (~3 ms) for screen lock / console GUI."""
    info: dict[str, Any] = {
        "host": socket.gethostname(),
        "has_session": None,
        "screen_locked": None,
        "on_console": None,
    }
    if sys.platform != "darwin":
        return info
    try:
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        cg.CGSessionCopyCurrentDictionary.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        cf.CFDictionaryGetValue.restype = ctypes.c_void_p
        cf.CFGetTypeID.argtypes = [ctypes.c_void_p]
        cf.CFGetTypeID.restype = ctypes.c_ulong
        cf.CFBooleanGetTypeID.restype = ctypes.c_ulong
        cf.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
        cf.CFBooleanGetValue.restype = ctypes.c_bool
        cf.CFNumberGetTypeID.restype = ctypes.c_ulong
        cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        cf.CFNumberGetValue.restype = ctypes.c_bool
        cf.CFRelease.argtypes = [ctypes.c_void_p]

        def _read_bool(d: Any, key: bytes) -> bool:
            k = cf.CFStringCreateWithCString(None, key, 0x08000100)
            try:
                v = cf.CFDictionaryGetValue(d, k)
                if not v:
                    return False
                tid = cf.CFGetTypeID(v)
                if tid == cf.CFBooleanGetTypeID():
                    return bool(cf.CFBooleanGetValue(v))
                if tid == cf.CFNumberGetTypeID():
                    out = ctypes.c_int(0)
                    if cf.CFNumberGetValue(v, 9, ctypes.byref(out)):
                        return bool(out.value)
                return False
            finally:
                cf.CFRelease(k)

        d = cg.CGSessionCopyCurrentDictionary()
        if not d:
            info["has_session"] = False
            info["screen_locked"] = True
            info["on_console"] = False
            return info
        try:
            info["has_session"] = True
            info["screen_locked"] = _read_bool(d, b"CGSSessionScreenIsLocked")
            info["on_console"] = _read_bool(d, b"kCGSSessionOnConsoleKey")
        finally:
            cf.CFRelease(d)
    except Exception as exc:
        info["error"] = str(exc)
    return info


def stop_sky(wait_before: float = 0.5, timeout: float = 4.0) -> dict[str, Any]:
    if wait_before > 0:
        time.sleep(wait_before)
    proc = subprocess.run(["pgrep", "-x", SKY_PROC], capture_output=True, text=True, check=False)
    pids = [int(x) for x in proc.stdout.split() if x.isdigit()]
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rem = subprocess.run(["pgrep", "-x", SKY_PROC], capture_output=True, text=True, check=False)
        if not rem.stdout.strip():
            return {"stopped_pids": pids, "clean_exit": True}
        time.sleep(0.2)
    rem = subprocess.run(["pgrep", "-x", SKY_PROC], capture_output=True, text=True, check=False)
    still = [int(x) for x in rem.stdout.split() if x.isdigit()]
    return {"stopped_pids": pids, "still_running": still, "clean_exit": len(still) == 0}


def resolve_codex_bin() -> str:
    if os.path.isfile(BUNDLED_CODEX) and os.access(BUNDLED_CODEX, os.X_OK):
        return BUNDLED_CODEX
    found = shutil.which("codex")
    if found:
        return found
    raise FileNotFoundError("Codex CLI not found. Install ChatGPT/Codex app with Computer Use on macOS.")


def stage_ascii_asset(src: pathlib.Path, dst_dir: pathlib.Path, target_name: str) -> pathlib.Path:
    """Return a pure-ASCII path for reliable macOS Open Dialog entry.

    If ``src`` already has a pure-ASCII path (e.g. a persistent staging file),
    reuse it directly so an early abort never unlinks a file Chrome is still
    chunk-uploading. Otherwise create a zero-copy pure-ASCII hardlink.
    """
    src_resolved = src.expanduser().resolve()
    if not src_resolved.is_file():
        raise FileNotFoundError(f"Asset file not found: {src_resolved}")
    src_str = str(src_resolved)
    if src_str.isascii() and not any(ch.isspace() for ch in src_str):
        return src_resolved
    suffix = src_resolved.suffix.lower() or ".bin"
    dst = dst_dir / f"{target_name}{suffix}"
    if dst.exists():
        dst.unlink()
    try:
        os.link(src_resolved, dst)
    except OSError:
        shutil.copy2(src_resolved, dst)
    return dst


def build_cua_prompt(
    spec: PlatformSpec,
    *,
    video_path: pathlib.Path,
    cover_4x3_path: pathlib.Path | None,
    cover_3x4_path: pathlib.Path | None,
    title: str,
    description: str,
    tags: list[str],
    partition: str,
    reuse_tab: bool,
) -> str:
    video_mib = video_path.stat().st_size / (1024 * 1024)
    cover_lines = []
    if cover_4x3_path:
        cover_lines.append(f"- **4:3 横版封面（纯 ASCII 路径）**：`{cover_4x3_path}`")
    if cover_3x4_path:
        cover_lines.append(f"- **3:4 竖版封面（纯 ASCII 路径）**：`{cover_3x4_path}`")
    if not cover_lines:
        cover_lines.append("- （未指定封面文件，保持页面默认封面）")

    tab_instruction = (
        f"直接在 `Google Chrome` 当前已打开的 {spec.name} 标签页继续操作（不要新建重复标签页）。"
        if reuse_tab
        else f"在 `Google Chrome` 中新建标签页（`super+t`），导航到 `{spec.upload_url}`；严禁关闭用户已有标签页。"
    )
    tags_block = "、".join(f"`{t}`" for t in tags) if tags else "（无额外标签）"
    part_line = f"- **目标分区**：`{partition}`\n" if partition else ""

    return f"""你是专注「{spec.name}」视频自动存草稿的 macOS 桌面自动化助手。请仅通过 `cua_repl` 操作本机 `Google Chrome`（及系统原生文件选择框），高效完成以下视频上传、双封面设置与表单填充，并**仅保存为草稿**。

## 一、绝对安全红线
1. **严禁点击最终发布按钮（`「{spec.publish_button_forbidden}」`）！** 本次只允许上传视频、设置封面、填好标题/简介/标签并点击 **`「{spec.draft_button_hint}」`** 存入草稿箱，由创作者后续亲自核验并决定是否发布。
2. **禁止绕过登录、扫码、短信校验或滑块/图形验证码**：若页面跳转登录页或出现任何验证拦截，**立即停止操作**，截屏并如实汇报当前 URL 与拦截类型，绝不尝试绕过。
3. **仅限操作 Chrome 与文件选择弹窗**：不关闭用户已有标签页，不操作无关桌面应用。

## 二、已验证的高效避坑规范（务必遵守，提速且零报错）
1. **原生文件选择框极速选文件**：点击网页上传按钮唤起 macOS Open 弹窗后，按 `super+shift+g` 打开路径跳转框，用 `await app.setValue(<路径输入框id>, '<纯ASCII绝对路径>')` + `Return` + `Return` 直接选中文件（不要用慢速 `pbcopy` 切 shell 粘贴路径，也不要手动逐级点目录）。
2. **严格控制单次 `cua_repl` 动作数（防 MRTR 超限）**：每次 `cua_repl` 调用最多执行 **2–3 个交互动作**；输入多个标签时每次最多填 **1–2 个标签**，严禁一次堆叠 4 个以上 `setValue`。
3. **正文/中文输入**：单行输入框优先 `app.setValue(id, text)`；若富文本简介框忽略 `setValue`，先点击聚焦再用 `await app.paste(text)` 直接粘贴，避免触发中文输入法错乱。
4. **封面弹窗确认 + 主页截图复核**：封面上传后，优先找独立 AX「完成 / 确定」按钮点击（`app.click(axId)`）；若弹窗未暴露独立 AX 按钮（如将「取消 完成」合并为文本节点），直接按最新 `getAXStateAndScreenshot()` 截图中右下角蓝色「完成 / 确定」按钮中心坐标 `app.click([x, y])` 点击，回到主编辑页后必须截屏确认封面缩略图已清晰生效，再保存草稿。

## 三、本次投稿素材与表单内容
- **目标平台**：{spec.name}（`{spec.upload_url}`）
- **视频文件（纯 ASCII 路径）**：`{video_path}`（约 `{video_mib:.1f} MiB`）
{chr(10).join(cover_lines)}
- **标题（建议 ≤ {spec.max_title_chars} 字）**：`{title}`
{part_line}- **标签 / 话题**：{tags_block}
- **简介 / 描述正文**：
```text
{description}
```

## 四、执行流程
1. {tab_instruction}等待页面加载并检查登录态（若未登录或遇验证码立即停手回报）。
2. 点击上传视频按钮，用「避坑规范 #1」直接选中 `{video_path}` 开始上传。
3. 视频后台上传期间即可并行填写表单（不必干等）：
{spec.extra_rules}
4. 全部填完并确认视频上传进度达到 **100% / 上传完成** 且封面缩略图已生效后，点击 **`「{spec.draft_button_hint}」`**（再次重申：**绝不点击「{spec.publish_button_forbidden}」**！）。
5. 保留该 Chrome 标签页打开，最后截一张最终页面图（草稿箱列表或暂存成功提示），输出简洁中文核验清单：
   - 登录态 / 是否触发风控验证
   - 视频上传进度与状态
   - 4:3 与 3:4 双封面是否均已生效（如某比例未生效请如实说明）
   - 标题、分区/类型、标签、简介核验结果
   - 草稿保存状态与后续人工一键发布前需留意的字段
"""


def extract_last_screenshots(ev_path: pathlib.Path, out_dir: pathlib.Path, limit: int = 2) -> list[str]:
    imgs: list[str] = []
    for line in ev_path.read_text(errors="replace").splitlines():
        try:
            ev = json.loads(line)
        except Exception:
            continue
        if ev.get("type") == "item.completed" and isinstance(ev.get("item"), dict):
            it = ev["item"]
            if it.get("type") == "mcp_tool_call":
                res = it.get("result") or {}
                for chunk in res.get("content") or []:
                    if isinstance(chunk, dict) and chunk.get("type") == "image" and chunk.get("data"):
                        imgs.append(chunk["data"])
    saved: list[str] = []
    if imgs:
        out_dir.mkdir(parents=True, exist_ok=True)
        for idx, data in enumerate(imgs[-limit:], 1):
            fp = out_dir / f"verify_{idx}.jpg"
            fp.write_bytes(base64.b64decode(data))
            saved.append(str(fp))
    return saved


def run_local(args: argparse.Namespace) -> int:
    t0 = time.monotonic()
    spec = PLATFORMS[args.platform]

    if not args.skip_lock_check:
        gui = check_gui_session()
        if gui.get("screen_locked") is True or gui.get("has_session") is False:
            host = gui.get("host", socket.gethostname())
            msg = (
                f"[锁屏预警] 无法执行 {spec.name} 自动存草稿：目标主机 {host} 当前处于锁屏/无 GUI 会话状态"
                f"（screen_locked={gui.get('screen_locked')}, on_console={gui.get('on_console')}）。"
                "已提前拦截（0 token 消耗）。请解锁目标主机后重试。\n"
            )
            sys.stdout.write(msg)
            sys.stderr.write(
                "[creator-draft-upload] "
                + json.dumps({"host": host, "blocked_reason": "screen_locked", "exit_code": EXIT_SCREEN_LOCKED}, ensure_ascii=False)
                + "\n"
            )
            return EXIT_SCREEN_LOCKED

    title = args.title.strip() if args.title else ""
    if args.title_file:
        title = pathlib.Path(args.title_file).expanduser().read_text(encoding="utf-8").strip()
    if not title:
        raise ValueError("Provide --title or --title-file.")

    description = args.desc.strip() if args.desc else ""
    if args.desc_file:
        description = pathlib.Path(args.desc_file).expanduser().read_text(encoding="utf-8").strip()

    tags = [t.strip() for t in (args.tags or "").split(",") if t.strip()]

    codex_bin = resolve_codex_bin()
    rc = 1
    timed_out = False
    usage: dict[str, Any] = {}
    cua_calls = 0
    saved_shots: list[str] = []

    stage_base = "/tmp" if os.path.isdir("/tmp") else None
    with tempfile.TemporaryDirectory(prefix="cua-draft-", dir=stage_base) as tmp:
        tmp_dir = pathlib.Path(tmp)
        stage_dir = tmp_dir / "stage"
        stage_dir.mkdir(parents=True, exist_ok=True)

        video_staged = stage_ascii_asset(pathlib.Path(args.video), stage_dir, "video")
        c43_staged = (
            stage_ascii_asset(pathlib.Path(args.cover_4x3), stage_dir, "cover_4x3")
            if args.cover_4x3
            else None
        )
        c34_staged = (
            stage_ascii_asset(pathlib.Path(args.cover_3x4), stage_dir, "cover_3x4")
            if args.cover_3x4
            else None
        )

        prompt = build_cua_prompt(
            spec,
            video_path=video_staged,
            cover_4x3_path=c43_staged,
            cover_3x4_path=c34_staged,
            title=title,
            description=description,
            tags=tags,
            partition=args.partition or "",
            reuse_tab=args.reuse_tab,
        )

        if args.dry_run:
            sys.stdout.write(prompt)
            return 0

        ev_path = tmp_dir / "events.jsonl"
        err_path = tmp_dir / "stderr.log"
        res_path = tmp_dir / "result.md"

        cmd = [
            codex_bin, "exec",
            "--ephemeral", "--skip-git-repo-check",
            "-m", args.model,
            "-c", f'model_reasoning_effort="{args.effort}"',
            "--json",
            "-o", str(res_path),
            "-",
        ]
        if args.service_tier and args.service_tier != "default":
            cmd.insert(-3, "-c")
            cmd.insert(-3, f'service_tier="{args.service_tier}"')

        caff_proc: subprocess.Popen[Any] | None = None
        try:
            with ev_path.open("w") as evf, err_path.open("w") as errf:
                proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=evf, stderr=errf, text=True)
                if sys.platform == "darwin" and os.path.isfile("/usr/bin/caffeinate"):
                    try:
                        caff_proc = subprocess.Popen(
                            ["/usr/bin/caffeinate", "-diu", "-w", str(proc.pid)],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                    except OSError:
                        caff_proc = None
                try:
                    proc.communicate(input=prompt, timeout=args.timeout)
                    rc = proc.returncode
                except subprocess.TimeoutExpired:
                    timed_out = True
                    proc.kill()
                    proc.wait()
                    rc = 124
        finally:
            if caff_proc is not None and caff_proc.poll() is None:
                caff_proc.terminate()
            cleanup = stop_sky()

        for line in ev_path.read_text(errors="replace").splitlines():
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if ev.get("type") == "turn.completed" and ev.get("usage"):
                usage = ev["usage"]
            elif ev.get("type") == "item.completed" and isinstance(ev.get("item"), dict):
                it = ev["item"]
                if it.get("type") == "mcp_tool_call" and it.get("server") in ("cua_repl", "node_repl"):
                    cua_calls += 1

        if args.screenshot_dir:
            shot_dir = pathlib.Path(args.screenshot_dir).expanduser().resolve()
            saved_shots = extract_last_screenshots(ev_path, shot_dir, limit=2)
            # Persist full events trace for debugging if requested
            if args.save_trace:
                shutil.copy2(ev_path, shot_dir / "events.jsonl")

        out_text = res_path.read_text(encoding="utf-8", errors="replace") if res_path.exists() else ""
        if not out_text and err_path.exists():
            err_tail = err_path.read_text(errors="replace").strip().splitlines()[-10:]
            if err_tail:
                sys.stderr.write("\n".join(err_tail) + "\n")

    draft_not_saved = any(kw in out_text for kw in ("尚未保存草稿", "草稿尚未保存", "未保存草稿", "尚未点击「存草稿」"))
    ledger_updated = False
    if rc == 0 and not draft_not_saved and getattr(args, "project", ""):
        try:
            from creator_kit.publish_ledger import record_platform_status
            record_platform_status(
                args.project,
                args.platform,
                "draft",
                server=getattr(args, "ledger_server", ""),
                ledger_file=getattr(args, "ledger_file", ""),
            )
            ledger_updated = True
        except Exception as exc:
            sys.stderr.write(f"[creator-draft-upload] Ledger auto-update skipped: {exc}\n")

    summary = {
        "host": socket.gethostname(),
        "platform": args.platform,
        "model": args.model,
        "effort": args.effort,
        "service_tier": args.service_tier,
        "wall_sec": round(time.monotonic() - t0, 2),
        "exit_code": rc,
        "timed_out": timed_out,
        "cua_calls": cua_calls,
        "usage": usage,
        "sky_cleanup": cleanup,
        "saved_screenshots": saved_shots,
        "ledger_updated": ledger_updated,
    }
    sys.stderr.write("[creator-draft-upload] " + json.dumps(summary, ensure_ascii=False) + "\n")
    if args.out and out_text:
        pathlib.Path(args.out).expanduser().write_text(out_text.rstrip() + "\n", encoding="utf-8")
    if out_text:
        sys.stdout.write(out_text.rstrip() + "\n")
    return rc


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="creator-draft-upload",
        description="Upload video + 4:3/3:4 dual covers + metadata into Douyin / Bilibili Draft Box via Codex Computer Use (Chrome). Never clicks Publish.",
    )
    p.add_argument("--platform", choices=sorted(PLATFORMS.keys()), default="douyin", help="Target video platform (douyin or bilibili)")
    p.add_argument("--project", default="", help="Optional project ID to auto-mark as 'draft' in publish ledger on success")
    p.add_argument("--ledger-server", dest="ledger_server", default="", help="Optional review server URL for ledger auto-update")
    p.add_argument("--ledger-file", dest="ledger_file", default="", help="Optional local publish_ledger.json path for ledger auto-update")
    p.add_argument("--video", help="Path to final rendered MP4 video")
    p.add_argument("--cover-4x3", dest="cover_4x3", default="", help="Path to 4:3 horizontal cover image")
    p.add_argument("--cover-3x4", dest="cover_3x4", default="", help="Path to 3:4 vertical cover image")
    p.add_argument("--title", default="", help="Video title text")
    p.add_argument("--title-file", dest="title_file", default="", help="Read video title from UTF-8 file")
    p.add_argument("--desc", default="", help="Video description / hashtags text")
    p.add_argument("--desc-file", dest="desc_file", default="", help="Read video description from UTF-8 file")
    p.add_argument("--tags", default="", help="Comma-separated tags (e.g. 'ADAM Audio D3V,桌面音箱,PS5 Pro')")
    p.add_argument("--partition", default="", help="Optional platform category/partition (e.g. '科技数码')")
    p.add_argument("--reuse-tab", action="store_true", help="Reuse already-open platform tab instead of opening a new tab")
    p.add_argument("--host", default=DEFAULT_HOST, help="Execution host: 'local' (default) or SSH alias like 'macmini'")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--effort", default=DEFAULT_EFFORT)
    p.add_argument("--service-tier", default=DEFAULT_SERVICE_TIER, choices=["default", "fast", "ultrafast"])
    p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    p.add_argument("--screenshot-dir", default="", help="Directory to save final verification screenshots")
    p.add_argument("--save-trace", action="store_true", help="Also save events.jsonl inside --screenshot-dir")
    p.add_argument("--out", default="", help="Optional path to save final Markdown verification report")
    p.add_argument("--check-lock", action="store_true", help="Check target host GUI screen lock state and exit")
    p.add_argument("--skip-lock-check", action="store_true", help="Skip preflight macOS lock-screen guard")
    p.add_argument("--stop-only", action="store_true", help="Stop SkyComputerUseService cleanly and exit")
    p.add_argument("--dry-run", action="store_true", help="Validate assets and print generated CUA prompt without launching Codex")
    return p


def run_remote(args: argparse.Namespace) -> int:
    """Dispatch upload to a remote macOS host (e.g. office Mac mini) so MacBook focus is never stolen."""
    host = args.host
    # 1. Zero-token lock-screen preflight before transferring a large 4K file over network
    if not args.skip_lock_check:
        chk = subprocess.run(
            [
                "ssh", "-o", "ConnectTimeout=8", host,
                'PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH" creator-draft-upload --host local --check-lock',
            ],
            capture_output=True,
            text=True,
        )
        if chk.returncode == EXIT_SCREEN_LOCKED:
            sys.stdout.write(
                f"[锁屏预警] 远程主机 {host} 当前锁屏，已提前拦截（0 文件传输 / 0 token 消耗）：{chk.stdout.strip()}\n"
                f"请先解锁 {host} 后重试，或改用 `--host local` 在本机执行。\n"
            )
            return EXIT_SCREEN_LOCKED
        if chk.returncode != 0:
            sys.stderr.write(f"[creator-draft-upload] Remote preflight failed on {host}: {chk.stderr or chk.stdout}\n")
            return chk.returncode

    title = args.title.strip() if args.title else ""
    if args.title_file:
        title = pathlib.Path(args.title_file).expanduser().read_text(encoding="utf-8").strip()
    if not title:
        raise ValueError("Provide --title or --title-file.")
    description = args.desc.strip() if args.desc else ""
    if args.desc_file:
        description = pathlib.Path(args.desc_file).expanduser().read_text(encoding="utf-8").strip()

    remote_dir = f"/tmp/cua-remote-{os.getpid()}-{int(time.time())}"
    subprocess.run(["ssh", "-o", "ConnectTimeout=8", host, f"mkdir -p {shlex.quote(remote_dir)}/shots"], check=True)

    try:
        with tempfile.TemporaryDirectory(prefix="cua-rstage-", dir="/tmp" if os.path.isdir("/tmp") else None) as ltmp:
            ltmp_dir = pathlib.Path(ltmp)
            vid = stage_ascii_asset(pathlib.Path(args.video), ltmp_dir, "video")
            to_push = [str(vid)]
            r_c43 = ""
            r_c34 = ""
            if args.cover_4x3:
                c43 = stage_ascii_asset(pathlib.Path(args.cover_4x3), ltmp_dir, "cover_4x3")
                to_push.append(str(c43))
                r_c43 = f"{remote_dir}/{c43.name}"
            if args.cover_3x4:
                c34 = stage_ascii_asset(pathlib.Path(args.cover_3x4), ltmp_dir, "cover_3x4")
                to_push.append(str(c34))
                r_c34 = f"{remote_dir}/{c34.name}"
            (ltmp_dir / "title.txt").write_text(title, encoding="utf-8")
            (ltmp_dir / "desc.txt").write_text(description, encoding="utf-8")
            to_push.extend([str(ltmp_dir / "title.txt"), str(ltmp_dir / "desc.txt")])

            subprocess.run(["scp", "-q", *to_push, f"{host}:{remote_dir}/"], check=True)

        rargs = [
            "creator-draft-upload",
            "--host", "local",
            "--platform", args.platform,
            "--video", f"{remote_dir}/{vid.name}",
            "--title-file", f"{remote_dir}/title.txt",
            "--desc-file", f"{remote_dir}/desc.txt",
            "--model", args.model,
            "--effort", args.effort,
            "--service-tier", args.service_tier,
            "--timeout", str(args.timeout),
            "--screenshot-dir", f"{remote_dir}/shots",
        ]
        if r_c43:
            rargs.extend(["--cover-4x3", r_c43])
        if r_c34:
            rargs.extend(["--cover-3x4", r_c34])
        if args.tags:
            rargs.extend(["--tags", args.tags])
        if args.partition:
            rargs.extend(["--partition", args.partition])
        if args.reuse_tab:
            rargs.append("--reuse-tab")
        if args.save_trace:
            rargs.append("--save-trace")
        if args.skip_lock_check:
            rargs.append("--skip-lock-check")

        inner = 'PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH" ' + " ".join(
            shlex.quote(x) for x in rargs
        )
        proc = subprocess.run(["ssh", "-o", "ServerAliveInterval=30", host, inner])

        if args.screenshot_dir:
            local_shots = pathlib.Path(args.screenshot_dir).expanduser().resolve()
            local_shots.mkdir(parents=True, exist_ok=True)
            subprocess.run(["scp", "-q", f"{host}:{remote_dir}/shots/*", str(local_shots) + "/"], check=False)
        return proc.returncode
    finally:
        subprocess.run(["ssh", "-o", "ConnectTimeout=8", host, f"rm -rf {shlex.quote(remote_dir)}"], check=False)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.check_lock:
        if not is_local_host(args.host):
            proc = subprocess.run(
                [
                    "ssh", "-o", "ConnectTimeout=8", args.host,
                    'PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH" creator-draft-upload --host local --check-lock',
                ]
            )
            return proc.returncode
        gui = check_gui_session()
        print(json.dumps(gui, ensure_ascii=False))
        return EXIT_SCREEN_LOCKED if (gui.get("screen_locked") is True or gui.get("has_session") is False) else 0

    if args.stop_only:
        if not is_local_host(args.host):
            proc = subprocess.run(
                [
                    "ssh", "-o", "ConnectTimeout=8", args.host,
                    'PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH" creator-draft-upload --host local --stop-only',
                ]
            )
            return proc.returncode
        print(json.dumps(stop_sky(wait_before=0.0), ensure_ascii=False))
        return 0

    if not args.video:
        parser.error("--video is required unless --check-lock or --stop-only is set.")
    if not is_local_host(args.host):
        return run_remote(args)
    return run_local(args)


if __name__ == "__main__":
    raise SystemExit(main())

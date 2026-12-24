#!/usr/bin/env python3
"""CLI & helper client for the Douyin + Bilibili publishing ledger (/api/ledger or local file)."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request

from server.ledger import PLATFORMS, VALID_STATUSES, PublishLedgerStore

STATUS_LABELS = {
    "todo": "未上传",
    "draft": "草稿箱",
    "scheduled": "已定时",
    "published": "已发布",
    "skipped": "不发此端",
}


def resolve_server_and_token(server: str = "", token: str = "") -> tuple[str, str]:
    repo_root = Path(__file__).resolve().parent.parent
    local_cfg_path = repo_root / "local.config.json"
    cfg: dict = {}
    if local_cfg_path.is_file():
        try:
            cfg = json.loads(local_cfg_path.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    srv = (
        server
        or os.environ.get("CREATOR_REVIEW_URL")
        or str(cfg.get("review_base_url") or "")
    ).strip().rstrip("/")
    tok = (
        token
        or os.environ.get("REVIEW_AUTH_TOKEN")
        or str(cfg.get("review_auth_token") or "")
    ).strip()
    return srv, tok


def _http_json(url: str, *, method: str = "GET", payload: dict | None = None, token: str = "") -> dict:
    headers = {"Accept": "application/json"}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            err_msg = json.loads(raw).get("error") or raw
        except Exception:
            err_msg = raw
        raise RuntimeError(f"HTTP {exc.code}: {err_msg}") from exc


def record_platform_status(
    project_id: str,
    platform: str,
    status: str,
    *,
    scheduled_at: str = "",
    published_at: str = "",
    title: str = "",
    note: str = "",
    server: str = "",
    token: str = "",
    ledger_file: str = "",
) -> dict:
    """Update a single platform's publishing status via REST server or direct ledger JSON file."""
    if platform not in PLATFORMS:
        raise ValueError(f"Unsupported platform {platform!r}; expected one of {PLATFORMS}")
    if status not in VALID_STATUSES:
        raise ValueError(f"Unsupported status {status!r}; expected one of {sorted(VALID_STATUSES)}")

    plat_patch = {
        platform: {
            "status": status,
            "scheduled_at": scheduled_at,
            "published_at": published_at,
        }
    }
    if ledger_file:
        store = PublishLedgerStore(Path(ledger_file).expanduser())
        return store.upsert(
            project_id,
            title=title or None,
            note=note if note else None,
            platforms_patch=plat_patch,
        )

    srv, tok = resolve_server_and_token(server, token)
    if not srv:
        raise RuntimeError("No review server URL configured (pass --server, set CREATOR_REVIEW_URL, or pass --file).")
    body: dict = {"id": project_id, "platforms": plat_patch}
    if title:
        body["title"] = title
    if note:
        body["note"] = note
    res = _http_json(f"{srv}/api/ledger", method="POST", payload=body, token=tok)
    return res.get("item", res)


def _format_cell(p_entry: dict) -> str:
    st = p_entry.get("status", "todo")
    label = STATUS_LABELS.get(st, st)
    if st == "scheduled" and p_entry.get("scheduled_at"):
        return f"{label} {p_entry['scheduled_at'].replace('T', ' ')}"
    if st == "published" and p_entry.get("published_at"):
        return f"{label} {p_entry['published_at']}"
    return label


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m creator_kit.publish_ledger",
        description="Manage Douyin + Bilibili video publishing ledger and daily schedule slots.",
    )
    p.add_argument("--server", default="", help="Review server base URL (e.g. https://review.example.com)")
    p.add_argument("--token", default="", help="Optional Bearer auth token")
    p.add_argument("--file", default="", help="Direct path to publish_ledger.json (offline/local mode)")

    sub = p.add_subparsers(dest="cmd", required=True)

    sp_list = sub.add_parser("list", help="List all projects and next available daily 18:30 publish slots")
    sp_list.add_argument("--json", action="store_true", help="Output raw JSON")

    sp_set = sub.add_parser("set", help="Set publishing status for a project")
    sp_set.add_argument("project_id", help="Project directory/slug ID (e.g. 2026-12-21_DIY-EInk-HA-Dashboard)")
    sp_set.add_argument("--platform", choices=[*PLATFORMS, "both"], required=True)
    sp_set.add_argument("--status", choices=sorted(VALID_STATUSES), required=True)
    sp_set.add_argument("--at", default="", help="Scheduled time (YYYY-MM-DD HH:MM) or published date (YYYY-MM-DD)")
    sp_set.add_argument("--title", default="", help="Optional human-readable display title")
    sp_set.add_argument("--note", default="", help="Optional note/remark")

    sp_del = sub.add_parser("delete", help="Remove a project entry from publish_ledger.json")
    sp_del.add_argument("project_id")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.cmd == "list":
        if args.file:
            view = PublishLedgerStore(Path(args.file).expanduser()).build_view()
        else:
            srv, tok = resolve_server_and_token(args.server, args.token)
            if not srv:
                sys.stderr.write("Error: specify --server or --file (or set review_base_url in local.config.json).\n")
                return 2
            view = _http_json(f"{srv}/api/ledger", token=tok)

        if args.json:
            print(json.dumps(view, ensure_ascii=False, indent=2))
            return 0

        summary = view.get("summary") or {}
        slots = summary.get("next_slots") or {}
        print(
            f"项目总数: {summary.get('total_projects', 0)} | 待推进: {summary.get('pending_projects', 0)} | "
            f"下一空档 -> 抖音: {slots.get('douyin', '-').replace('T', ' ')} / "
            f"B站: {slots.get('bilibili', '-').replace('T', ' ')}"
        )
        for col in summary.get("collisions") or []:
            print(f"[撞车提醒] {col['platform']} 在 {col['date']} 同日排了 {col['count']} 条: {', '.join(col['projects'])}")
        print("-" * 92)
        for item in view.get("items") or []:
            plats = item.get("platforms") or {}
            dy = _format_cell(plats.get("douyin") or {})
            bl = _format_cell(plats.get("bilibili") or {})
            note_sfx = f"  ({item['note']})" if item.get("note") else ""
            print(f"{item['id']:<42} | 抖音: {dy:<20} | B站: {bl:<20}{note_sfx}")
        return 0

    if args.cmd == "set":
        targets = list(PLATFORMS) if args.platform == "both" else [args.platform]
        sched = args.at if args.status == "scheduled" else ""
        pub = args.at if args.status == "published" else ""
        last = {}
        for plat in targets:
            last = record_platform_status(
                args.project_id,
                plat,
                args.status,
                scheduled_at=sched,
                published_at=pub,
                title=args.title,
                note=args.note,
                server=args.server,
                token=args.token,
                ledger_file=args.file,
            )
        print(json.dumps(last, ensure_ascii=False))
        return 0

    if args.cmd == "delete":
        if args.file:
            deleted = PublishLedgerStore(Path(args.file).expanduser()).delete(args.project_id)
            print(json.dumps({"ok": True, "deleted": deleted}))
            return 0
        srv, tok = resolve_server_and_token(args.server, args.token)
        q = urllib.parse.urlencode({"id": args.project_id})
        res = _http_json(f"{srv}/api/ledger?{q}", method="DELETE", token=tok)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

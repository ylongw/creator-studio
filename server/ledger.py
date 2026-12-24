"""Thread-safe Douyin + Bilibili publishing ledger & daily cadence scheduler."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import threading

SHANGHAI_TZ = timezone(timedelta(hours=8))
PLATFORMS: tuple[str, ...] = ("douyin", "bilibili")
VALID_STATUSES: frozenset[str] = frozenset({"todo", "draft", "scheduled", "published", "skipped"})
PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9._\-\u4e00-\u9fff ]{1,140}$")
DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}(?:-\d{2})?)[_ ]+")


class CorruptLedgerError(RuntimeError):
    """Raised when publish_ledger.json exists on disk but cannot be parsed."""


class LedgerConflictError(RuntimeError):
    """Raised when expected_revision does not match current project revision."""

    def __init__(self, current_item: dict):
        super().__init__("Ledger item was modified by another client")
        self.current_item = current_item


def now_shanghai() -> datetime:
    return datetime.now(SHANGHAI_TZ)


def now_iso() -> str:
    return now_shanghai().isoformat(timespec="seconds")


def default_title_from_id(project_id: str) -> str:
    cleaned = DATE_PREFIX_RE.sub("", project_id.strip())
    return cleaned.replace("_", " ").strip() or project_id.strip()


def infer_date_from_id(project_id: str) -> str:
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", project_id.strip())
    if m:
        return m.group(1)
    m2 = re.match(r"^(\d{4}-\d{2})(?:[_ ]|$)", project_id.strip())
    if m2:
        return f"{m2.group(1)}-01"
    return ""


def _extract_day(ts: str) -> str:
    s = (ts or "").strip()
    if len(s) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    return ""


def _normalize_datetime_str(raw: str, *, allow_date_only: bool = True) -> str:
    s = (raw or "").strip().replace(" ", "T")
    if not s:
        return ""
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return s if allow_date_only else f"{s}T18:30"
    m = re.match(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})", s)
    if m:
        # Validate calendar date & time
        datetime.strptime(f"{m.group(1)}T{m.group(2)}", "%Y-%m-%dT%H:%M")
        return f"{m.group(1)}T{m.group(2)}"
    raise ValueError(f"Invalid date/time format: {raw!r} (expected YYYY-MM-DD or YYYY-MM-DDTHH:MM)")


def _default_platform_entry() -> dict:
    return {
        "status": "todo",
        "scheduled_at": "",
        "published_at": "",
        "updated_at": "",
    }


def normalize_platform_entry(raw: dict | None, prev: dict | None = None, *, ts: str = "") -> dict:
    base = dict(prev or _default_platform_entry())
    if not isinstance(raw, dict):
        return base

    status = str(raw.get("status", base.get("status", "todo"))).strip().lower()
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status: {status!r}")

    sched = base.get("scheduled_at", "")
    pub = base.get("published_at", "")
    if "scheduled_at" in raw:
        sched = _normalize_datetime_str(str(raw.get("scheduled_at") or ""), allow_date_only=False)
    if "published_at" in raw:
        pub = _normalize_datetime_str(str(raw.get("published_at") or ""), allow_date_only=True)

    if status == "scheduled" and not sched:
        raise ValueError("scheduled_at is required when status is 'scheduled'")
    if status == "published" and not pub:
        pub = (ts or now_iso())[:10]
    if status in ("todo", "draft", "skipped"):
        sched = ""
        pub = ""
    elif status == "scheduled":
        pub = ""
    elif status == "published":
        sched = ""

    changed = (
        status != base.get("status")
        or sched != base.get("scheduled_at")
        or pub != base.get("published_at")
    )
    return {
        "status": status,
        "scheduled_at": sched,
        "published_at": pub,
        "updated_at": (ts or now_iso()) if (changed or not base.get("updated_at")) else base.get("updated_at", ""),
    }


class PublishLedgerStore:
    """Persistent JSON store tracking Douyin + Bilibili publishing state and daily cadence."""

    def __init__(self, ledger_path: Path):
        self.ledger_path = ledger_path.resolve()
        self._lock = threading.RLock()

    def _load_raw_unlocked(self) -> dict[str, dict]:
        if not self.ledger_path.is_file():
            return {}
        try:
            data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CorruptLedgerError(f"Corrupt publish ledger {self.ledger_path.name}: {exc}") from exc
        if not isinstance(data, dict):
            raise CorruptLedgerError(f"Corrupt publish ledger {self.ledger_path.name}: expected JSON object")
        items = data.get("projects", data)
        if not isinstance(items, dict):
            raise CorruptLedgerError(f"Corrupt publish ledger {self.ledger_path.name}: invalid 'projects' map")
        out: dict[str, dict] = {}
        for pid, entry in items.items():
            if not isinstance(entry, dict):
                continue
            platforms = entry.get("platforms") if isinstance(entry.get("platforms"), dict) else {}
            out[str(pid)] = {
                "id": str(pid),
                "title": str(entry.get("title") or default_title_from_id(str(pid))).strip(),
                "created_date": str(entry.get("created_date") or infer_date_from_id(str(pid))),
                "note": str(entry.get("note") or "").strip(),
                "revision": int(entry.get("revision") or 1),
                "updated_at": str(entry.get("updated_at") or ""),
                "platforms": {
                    p: {
                        "status": str((platforms.get(p) or {}).get("status") or "todo"),
                        "scheduled_at": str((platforms.get(p) or {}).get("scheduled_at") or ""),
                        "published_at": str((platforms.get(p) or {}).get("published_at") or ""),
                        "updated_at": str((platforms.get(p) or {}).get("updated_at") or ""),
                    }
                    for p in PLATFORMS
                },
            }
        return out

    def _save_raw_unlocked(self, projects_map: dict[str, dict]) -> None:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "platforms": list(PLATFORMS),
            "updated_at": now_iso(),
            "projects": projects_map,
        }
        tmp = self.ledger_path.with_name(f".{self.ledger_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, self.ledger_path)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    def upsert(
        self,
        project_id: str,
        *,
        title: str | None = None,
        note: str | None = None,
        created_date: str | None = None,
        platforms_patch: dict[str, dict] | None = None,
        expected_revision: int | None = None,
    ) -> dict:
        pid = (project_id or "").strip()
        if not pid or not PROJECT_ID_RE.match(pid) or "/" in pid or "\\" in pid or pid in (".", ".."):
            raise ValueError("Invalid project id")

        with self._lock:
            store = self._load_raw_unlocked()
            existing = store.get(pid)
            if expected_revision is not None and existing is not None:
                if int(existing.get("revision", 1)) != int(expected_revision):
                    raise LedgerConflictError(existing)

            ts = now_iso()
            prev_platforms = (existing or {}).get("platforms") or {}
            next_platforms: dict[str, dict] = {}
            for p in PLATFORMS:
                patch = (platforms_patch or {}).get(p)
                if patch is not None:
                    next_platforms[p] = normalize_platform_entry(patch, prev_platforms.get(p), ts=ts)
                elif p in prev_platforms:
                    next_platforms[p] = dict(prev_platforms[p])
                else:
                    next_platforms[p] = _default_platform_entry()

            if platforms_patch:
                unknown = set(platforms_patch.keys()) - set(PLATFORMS)
                if unknown:
                    raise ValueError(f"Unsupported platform(s): {', '.join(sorted(unknown))}")

            next_title = (
                title.strip()
                if title is not None and title.strip()
                else ((existing or {}).get("title") or default_title_from_id(pid))
            )
            next_note = (
                note.strip()[:500]
                if note is not None
                else str((existing or {}).get("note") or "")
            )
            next_date = (
                created_date.strip()[:10]
                if created_date is not None and created_date.strip()
                else ((existing or {}).get("created_date") or infer_date_from_id(pid))
            )
            rev = int((existing or {}).get("revision") or 0) + 1
            record = {
                "id": pid,
                "title": next_title,
                "created_date": next_date,
                "note": next_note,
                "revision": rev,
                "updated_at": ts,
                "platforms": next_platforms,
            }
            store[pid] = record
            self._save_raw_unlocked(store)
            return record

    def delete(self, project_id: str) -> bool:
        pid = (project_id or "").strip()
        with self._lock:
            store = self._load_raw_unlocked()
            if pid not in store:
                return False
            del store[pid]
            self._save_raw_unlocked(store)
            return True

    def build_view(self, scanned_projects: list[dict] | None = None, *, now: datetime | None = None) -> dict:
        """Merge scanned 01_Review projects with persisted ledger entries and compute daily schedule cadence."""
        ref_now = (now or now_shanghai()).astimezone(SHANGHAI_TZ)
        with self._lock:
            stored = self._load_raw_unlocked()

        scanned_map: dict[str, dict] = {}
        for proj in scanned_projects or []:
            pid = str(proj.get("id") or "").strip()
            if pid:
                scanned_map[pid] = proj

        all_ids = set(stored.keys()) | set(scanned_map.keys())
        items: list[dict] = []

        for pid in all_ids:
            rec = stored.get(pid)
            scan = scanned_map.get(pid)
            covers = (scan or {}).get("covers") or []
            videos = (scan or {}).get("videos") or []
            cover_item = next((c for c in covers if c.get("aspect") == "4:3"), None) or (covers[0] if covers else None)
            latest_video = videos[0] if videos else None

            created_date = (
                (rec or {}).get("created_date")
                or infer_date_from_id(pid)
                or ((scan or {}).get("latest_mtime_iso") or "")[:10]
            )
            platforms = (rec or {}).get("platforms") or {p: _default_platform_entry() for p in PLATFORMS}
            items.append(
                {
                    "id": pid,
                    "title": (rec or {}).get("title") or default_title_from_id(pid),
                    "created_date": created_date,
                    "note": (rec or {}).get("note") or "",
                    "revision": int((rec or {}).get("revision") or 0),
                    "persisted": rec is not None,
                    "in_review": scan is not None,
                    "video_count": len(videos),
                    "cover_count": len(covers),
                    "cover_rel": cover_item.get("rel", "") if cover_item else "",
                    "video_rel": latest_video.get("rel", "") if latest_video else "",
                    "latest_mtime": float((scan or {}).get("latest_mtime") or 0.0),
                    "updated_at": (rec or {}).get("updated_at") or "",
                    "platforms": platforms,
                }
            )

        # Sort newest first by created_date, then latest_mtime, then id descending
        items.sort(
            key=lambda x: (x.get("created_date") or "", x.get("latest_mtime") or 0.0, x["id"]),
            reverse=True,
        )

        summary = compute_schedule_summary(items, ref_now=ref_now)
        return {
            "platforms": list(PLATFORMS),
            "items": items,
            "summary": summary,
        }


def compute_schedule_summary(items: list[dict], *, ref_now: datetime | None = None) -> dict:
    """Compute counts, same-day single-platform collisions, and next conflict-free daily 18:30 slots."""
    now_dt = (ref_now or now_shanghai()).astimezone(SHANGHAI_TZ)
    today_str = now_dt.strftime("%Y-%m-%d")

    counts = {
        p: {"todo": 0, "draft": 0, "scheduled": 0, "published": 0, "skipped": 0}
        for p in PLATFORMS
    }
    occupied_by_platform: dict[str, dict[str, list[str]]] = {p: {} for p in PLATFORMS}

    pending_projects = 0
    for item in items:
        plats = item.get("platforms") or {}
        any_pending = False
        for p in PLATFORMS:
            st = str((plats.get(p) or {}).get("status") or "todo")
            if st not in counts[p]:
                st = "todo"
            counts[p][st] += 1
            if st in ("todo", "draft", "scheduled"):
                any_pending = True

            day = ""
            if st == "scheduled":
                day = _extract_day((plats.get(p) or {}).get("scheduled_at", ""))
            elif st == "published":
                day = _extract_day((plats.get(p) or {}).get("published_at", ""))
            if day:
                occupied_by_platform[p].setdefault(day, []).append(item["id"])
        if any_pending:
            pending_projects += 1

    collisions: list[dict] = []
    for p in PLATFORMS:
        for day, pids in sorted(occupied_by_platform[p].items()):
            if day >= today_str and len(pids) >= 2:
                collisions.append({"platform": p, "date": day, "projects": pids, "count": len(pids)})

    # If before 17:30 Shanghai time, today's 18:30 slot is still usable if unoccupied; else start tomorrow.
    start_offset = 0 if (now_dt.hour, now_dt.minute) < (17, 30) else 1
    base_date = now_dt.date()

    next_slots: dict[str, str] = {}
    for p in PLATFORMS:
        occ = occupied_by_platform[p]
        d = base_date + timedelta(days=start_offset)
        for _ in range(365):
            ds = d.strftime("%Y-%m-%d")
            if ds not in occ:
                next_slots[p] = f"{ds}T18:30"
                break
            d += timedelta(days=1)

    # Also compute next day free on BOTH Douyin and Bilibili simultaneously (for dual-platform sync release)
    d_both = base_date + timedelta(days=start_offset)
    next_both = ""
    for _ in range(365):
        ds = d_both.strftime("%Y-%m-%d")
        if ds not in occupied_by_platform["douyin"] and ds not in occupied_by_platform["bilibili"]:
            next_both = f"{ds}T18:30"
            break
        d_both += timedelta(days=1)

    return {
        "today": today_str,
        "total_projects": len(items),
        "pending_projects": pending_projects,
        "counts": counts,
        "collisions": collisions,
        "next_slots": {
            **next_slots,
            "both": next_both,
        },
    }

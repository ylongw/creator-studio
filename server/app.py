"""ReviewApp orchestrator and HTTP request router (SPA routes + REST API + streaming media)."""
from __future__ import annotations

from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import time
from urllib.parse import parse_qs, urlparse

from . import __version__
from .config import ServerConfig, get_local_addresses
from .http_utils import read_json_body, safe_resolve_project_path, send_json, serve_file_range
from .ledger import CorruptLedgerError, LedgerConflictError, PublishLedgerStore
from .media import DOC_EXTS, IMAGE_EXTS, MEDIA_EXTS, VIDEO_EXTS, MediaProbeCache
from .notes import CorruptNotesError, NoteConflictError, NoteStore
from .proxy import ProxyManager
from .scanner import ProjectScanner


class ReviewApp:
    """Centralized application container owning caches, note store, proxy pool, and project scanner."""

    def __init__(self, config: ServerConfig):
        self.config = config
        self.projects_root = config.projects_root.resolve()
        self.proxy_cache_dir = config.proxy_cache_dir.resolve()
        self.proxy_cache_dir.mkdir(parents=True, exist_ok=True)
        self.notes_root = config.notes_root.resolve() if config.notes_root else None
        self.static_dir = config.static_dir.resolve()
        self.auth_token = config.auth_token
        self.start_time = time.time()

        self.proxies = ProxyManager(
            self.proxy_cache_dir,
            max_height=config.proxy_max_height,
            video_bitrate=config.proxy_video_bitrate,
            enabled=config.proxy_enabled,
        )
        self.scanner: ProjectScanner | None = None
        self.probes = MediaProbeCache(
            self.proxy_cache_dir / "media_meta_cache.json",
            on_enrich=self._invalidate_scanner,
            ffprobe_enabled=config.ffprobe_enabled,
        )
        self.notes = NoteStore(
            on_change=self._invalidate_scanner,
            projects_root=self.projects_root,
            notes_root=self.notes_root,
        )
        default_ledger = (
            self.notes_root.parent / "publish_ledger.json"
            if self.notes_root
            else self.proxy_cache_dir / "publish_ledger.json"
        )
        self.ledger_path = (config.ledger_path or default_ledger).resolve()
        self.ledger = PublishLedgerStore(self.ledger_path)
        self.scanner = ProjectScanner(
            self.projects_root,
            probes=self.probes,
            notes=self.notes,
            proxies=self.proxies,
            ttl_s=config.scan_ttl_s,
        )

    def _invalidate_scanner(self):
        if self.scanner is not None:
            self.scanner.invalidate()

    def resolve_path(self, rel: str) -> Path | None:
        return safe_resolve_project_path(self.projects_root, rel)

    def warm(self):
        assert self.scanner is not None
        self.scanner.warm_async()

    def shutdown(self):
        self.probes.shutdown()
        self.proxies.shutdown()


class ReviewHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def app(self) -> ReviewApp:
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):
        if getattr(self.server, "quiet", False):
            return
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[{ts}] {self.client_address[0]} {fmt % args}", flush=True)

    def _check_cross_site_write(self) -> bool:
        sec_fetch = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        return sec_fetch != "cross-site"

    def _check_auth(self, parsed) -> bool:
        token = self.app.auth_token
        if not token:
            return True
        qs = parse_qs(parsed.query)
        q_tok = (qs.get("token") or [""])[0]
        h_tok = self.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        cookie = self.headers.get("Cookie", "")
        c_tok = ""
        for part in cookie.split(";"):
            k, _, v = part.strip().partition("=")
            if k == "review_token":
                c_tok = v
        return token in (q_tok, h_tok, c_tok)

    def do_HEAD(self):
        self._handle_get(head_only=True)

    def do_GET(self):
        self._handle_get(head_only=False)

    def _handle_get(self, *, head_only: bool):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/api/health":
            send_json(
                self,
                {
                    "ok": True,
                    "service": "creator-studio",
                    "version": __version__,
                    "proxy_enabled": self.app.config.proxy_enabled,
                    "ffprobe_enabled": self.app.config.ffprobe_enabled,
                    "notes_mode": "external" if self.app.notes_root else "inline",
                },
                head_only=head_only,
            )
            return

        if not self._check_auth(parsed):
            send_json(self, {"error": "Unauthorized"}, status=HTTPStatus.UNAUTHORIZED, head_only=head_only)
            return

        # Dedicated SPA page routes (/ for Cinema Video Studio, /covers for Cover Studio, /schedule for Publish Schedule)
        if path in ("/", "/index.html", "/covers", "/covers/", "/schedule", "/schedule/"):
            q_tok = (qs.get("token") or [""])[0]
            if self.app.auth_token and q_tok == self.app.auth_token:
                # Persist token in HttpOnly cookie so subsequent /api and /media requests succeed seamlessly
                self.send_response(HTTPStatus.FOUND)
                self.send_header("Set-Cookie", f"review_token={q_tok}; Path=/; HttpOnly; SameSite=Lax")
                self.send_header("Location", path)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            serve_file_range(
                self,
                self.app.static_dir / "index.html",
                head_only=head_only,
                cache_control="no-cache",
                allow_gzip=True,
            )
            return

        if path.startswith("/static/"):
            rel = path.removeprefix("/static/")
            fp = (self.app.static_dir / rel).resolve()
            if fp.is_relative_to(self.app.static_dir) and fp.is_file():
                serve_file_range(self, fp, head_only=head_only, cache_control="no-cache", allow_gzip=True)
                return
            send_json(self, {"error": "Static asset not found"}, status=HTTPStatus.NOT_FOUND, head_only=head_only)
            return

        if path == "/api/info":
            net = get_local_addresses()
            send_json(
                self,
                {
                    "service": "video-review-tool",
                    "version": __version__,
                    "port": int(self.server.server_port),
                    "projects_root": str(self.app.projects_root),
                    "proxy_enabled": self.app.config.proxy_enabled,
                    "ffprobe_enabled": self.app.config.ffprobe_enabled,
                    "notes_mode": "external" if self.app.notes_root else "inline",
                    "uptime_s": round(time.time() - self.app.start_time, 1),
                    "local_hostname": net["local_hostname"],
                    "addresses": net["addresses"],
                },
                head_only=head_only,
            )
            return

        if path == "/api/projects":
            assert self.app.scanner is not None
            force = (qs.get("refresh") or ["0"])[0] == "1"
            projects, etag = self.app.scanner.get_snapshot(force=force)
            send_json(
                self,
                {"projects": projects},
                etag=etag,
                cache_control="no-cache",
                head_only=head_only,
            )
            return

        if path == "/api/ledger":
            assert self.app.scanner is not None
            projects, _ = self.app.scanner.get_snapshot(force=False)
            try:
                view = self.app.ledger.build_view(projects)
            except CorruptLedgerError as exc:
                send_json(self, {"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR, head_only=head_only)
                return
            send_json(self, view, cache_control="no-cache", head_only=head_only)
            return

        if path == "/api/doc":
            rel = (qs.get("path") or [""])[0]
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in DOC_EXTS:
                send_json(self, {"error": "Document not found"}, status=HTTPStatus.NOT_FOUND, head_only=head_only)
                return
            if fp.stat().st_size > self.app.config.max_doc_bytes:
                send_json(self, {"error": "Document too large"}, status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE, head_only=head_only)
                return
            send_json(
                self,
                {"path": rel, "name": fp.name, "content": fp.read_text(encoding="utf-8", errors="replace")},
                head_only=head_only,
            )
            return

        if path == "/api/notes":
            rel = (qs.get("path") or [""])[0]
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in MEDIA_EXTS:
                send_json(self, {"error": "Media not found"}, status=HTTPStatus.NOT_FOUND, head_only=head_only)
                return
            send_json(
                self,
                {
                    "path": rel,
                    "kind": "image" if fp.suffix.lower() in IMAGE_EXTS else "video",
                    "notes": self.app.notes.load(fp),
                },
                head_only=head_only,
            )
            return

        if path == "/api/proxy":
            rel = (qs.get("path") or [""])[0]
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in VIDEO_EXTS:
                send_json(self, {"error": "Video not found"}, status=HTTPStatus.NOT_FOUND, head_only=head_only)
                return
            send_json(self, self.app.proxies.status_for(fp), head_only=head_only)
            return

        if path.startswith("/media/"):
            rel = path.removeprefix("/media/")
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file():
                send_json(self, {"error": "Media not found"}, status=HTTPStatus.NOT_FOUND, head_only=head_only)
                return
            want_proxy = (qs.get("proxy") or ["0"])[0] == "1"
            download = (qs.get("download") or ["0"])[0] == "1"
            if want_proxy and fp.suffix.lower() in VIDEO_EXTS:
                if not self.app.proxies.enabled:
                    send_json(
                        self,
                        {"error": "Server-side proxy transcoding is disabled"},
                        status=HTTPStatus.FORBIDDEN,
                        head_only=head_only,
                    )
                    return
                p_fp = self.app.proxies.path_for(fp)
                if p_fp.is_file() and p_fp.stat().st_size > 1024:
                    serve_file_range(self, p_fp, head_only=head_only, download=download)
                    return
                send_json(self, {"error": "Proxy not ready yet"}, status=HTTPStatus.CONFLICT, head_only=head_only)
                return
            serve_file_range(self, fp, head_only=head_only, download=download)
            return

        send_json(self, {"error": "Not found"}, status=HTTPStatus.NOT_FOUND, head_only=head_only)

    def do_POST(self):
        parsed = urlparse(self.path)
        if not self._check_cross_site_write():
            send_json(self, {"error": "Forbidden cross-site request"}, status=HTTPStatus.FORBIDDEN)
            return
        if not self._check_auth(parsed):
            send_json(self, {"error": "Unauthorized"}, status=HTTPStatus.UNAUTHORIZED)
            return

        body = read_json_body(self)
        if body is None:
            send_json(self, {"error": "Invalid JSON"}, status=HTTPStatus.BAD_REQUEST)
            return

        if parsed.path == "/api/notes":
            rel = str(body.get("path", ""))
            text = str(body.get("text", "")).strip()
            device = str(body.get("device", ""))
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in MEDIA_EXTS:
                send_json(self, {"error": "Media not found"}, status=HTTPStatus.NOT_FOUND)
                return
            if not text:
                send_json(self, {"error": "Empty note"}, status=HTTPStatus.BAD_REQUEST)
                return

            try:
                time_s = float(body.get("time_s", 0.0)) if body.get("time_s") is not None else 0.0
            except (TypeError, ValueError):
                time_s = 0.0

            try:
                note, saved = self.app.notes.create(
                    fp,
                    text=text,
                    device=device,
                    time_s=time_s,
                    raw_pin=body.get("pin"),
                    media_dims=self.app.probes.probe_dimensions(fp),
                )
            except CorruptNotesError as exc:
                send_json(self, {"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            send_json(self, {"ok": True, "note": note, "notes": saved}, status=HTTPStatus.CREATED)
            return

        if parsed.path == "/api/proxy":
            if not self.app.proxies.enabled:
                send_json(
                    self,
                    {"status": "disabled", "enabled": False, "error": "Server-side proxy transcoding is disabled"},
                    status=HTTPStatus.FORBIDDEN,
                )
                return
            rel = str(body.get("path", ""))
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in VIDEO_EXTS:
                send_json(self, {"error": "Video not found"}, status=HTTPStatus.NOT_FOUND)
                return
            send_json(self, self.app.proxies.ensure(fp))
            return

        if parsed.path == "/api/ledger":
            pid = str(body.get("id", "")).strip()
            title = body.get("title") if "title" in body else None
            note = body.get("note") if "note" in body else None
            created_date = body.get("created_date") if "created_date" in body else None
            platforms_patch = body.get("platforms") if isinstance(body.get("platforms"), dict) else None
            expected_rev = None
            if body.get("expected_revision") is not None:
                try:
                    expected_rev = int(body["expected_revision"])
                except (TypeError, ValueError):
                    send_json(self, {"error": "Invalid expected_revision"}, status=HTTPStatus.BAD_REQUEST)
                    return
            try:
                saved = self.app.ledger.upsert(
                    pid,
                    title=str(title) if title is not None else None,
                    note=str(note) if note is not None else None,
                    created_date=str(created_date) if created_date is not None else None,
                    platforms_patch=platforms_patch,
                    expected_revision=expected_rev,
                )
                assert self.app.scanner is not None
                projects, _ = self.app.scanner.get_snapshot(force=False)
                view = self.app.ledger.build_view(projects)
            except LedgerConflictError as exc:
                send_json(
                    self,
                    {"error": str(exc), "item": exc.current_item},
                    status=HTTPStatus.CONFLICT,
                )
                return
            except CorruptLedgerError as exc:
                send_json(self, {"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            except ValueError as exc:
                send_json(self, {"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            send_json(self, {"ok": True, "item": saved, **view})
            return

        send_json(self, {"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def do_PATCH(self):
        parsed = urlparse(self.path)
        if not self._check_cross_site_write():
            send_json(self, {"error": "Forbidden cross-site request"}, status=HTTPStatus.FORBIDDEN)
            return
        if not self._check_auth(parsed):
            send_json(self, {"error": "Unauthorized"}, status=HTTPStatus.UNAUTHORIZED)
            return

        body = read_json_body(self)
        if body is None:
            send_json(self, {"error": "Invalid JSON"}, status=HTTPStatus.BAD_REQUEST)
            return

        if parsed.path == "/api/notes":
            rel = str(body.get("path", ""))
            nid = str(body.get("id", ""))
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in MEDIA_EXTS:
                send_json(self, {"error": "Media not found"}, status=HTTPStatus.NOT_FOUND)
                return

            new_text = None
            if "text" in body:
                new_text = str(body["text"]).strip()
                if not new_text:
                    send_json(self, {"error": "Empty note"}, status=HTTPStatus.BAD_REQUEST)
                    return

            expected_rev = None
            if body.get("expected_revision") is not None:
                try:
                    expected_rev = int(body["expected_revision"])
                except (TypeError, ValueError):
                    send_json(self, {"error": "Invalid expected_revision"}, status=HTTPStatus.BAD_REQUEST)
                    return

            try:
                target, saved = self.app.notes.update(
                    fp,
                    nid,
                    text=new_text,
                    resolved=body["resolved"] if "resolved" in body else None,
                    pin_present="pin" in body,
                    raw_pin=body.get("pin"),
                    media_dims=self.app.probes.probe_dimensions(fp),
                    expected_revision=expected_rev,
                )
            except NoteConflictError as exc:
                send_json(
                    self,
                    {"error": "Note was modified by another device", "note": exc.note, "notes": exc.notes},
                    status=HTTPStatus.CONFLICT,
                )
                return
            except CorruptNotesError as exc:
                send_json(self, {"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            if not target:
                send_json(self, {"error": "Note not found"}, status=HTTPStatus.NOT_FOUND)
                return
            send_json(self, {"ok": True, "note": target, "notes": saved})
            return

        send_json(self, {"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        if not self._check_cross_site_write():
            send_json(self, {"error": "Forbidden cross-site request"}, status=HTTPStatus.FORBIDDEN)
            return
        if not self._check_auth(parsed):
            send_json(self, {"error": "Unauthorized"}, status=HTTPStatus.UNAUTHORIZED)
            return
        qs = parse_qs(parsed.query)
        if parsed.path == "/api/notes":
            rel = (qs.get("path") or [""])[0]
            nid = (qs.get("id") or [""])[0]
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in MEDIA_EXTS:
                send_json(self, {"error": "Media not found"}, status=HTTPStatus.NOT_FOUND)
                return
            try:
                saved = self.app.notes.delete(fp, nid)
            except CorruptNotesError as exc:
                send_json(self, {"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            send_json(self, {"ok": True, "notes": saved})
            return
        if parsed.path == "/api/ledger":
            pid = (qs.get("id") or [""])[0].strip()
            if not pid:
                send_json(self, {"error": "Missing project id"}, status=HTTPStatus.BAD_REQUEST)
                return
            try:
                deleted = self.app.ledger.delete(pid)
                assert self.app.scanner is not None
                projects, _ = self.app.scanner.get_snapshot(force=False)
                view = self.app.ledger.build_view(projects)
            except CorruptLedgerError as exc:
                send_json(self, {"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            send_json(self, {"ok": True, "deleted": deleted, **view})
            return
        send_json(self, {"error": "Not found"}, status=HTTPStatus.NOT_FOUND)


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, server_address, handler_cls, app: ReviewApp, *, quiet: bool = False):
        self.app = app
        self.quiet = quiet
        super().__init__(server_address, handler_cls)

    def handle_error(self, request, client_address):
        import sys
        _, exc, _ = sys.exc_info()
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)):
            return
        super().handle_error(request, client_address)

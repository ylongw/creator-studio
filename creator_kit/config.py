"""Local configuration and .env loader (keeps all personal paths, IPs, and API keys outside Git)."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import platform

REPO_ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path | None = None) -> dict[str, str]:
    """Load KEY=VALUE pairs from a local .env file into os.environ (without overwriting existing vars)."""
    candidates = [path] if path else [REPO_ROOT / ".env", Path.cwd() / ".env"]
    loaded: dict[str, str] = {}
    for p in candidates:
        if not p or not p.is_file():
            continue
        for raw in p.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            key = k.strip()
            val = v.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, val)
                loaded[key] = os.environ[key]
        break
    return loaded


def _default_workspace_root() -> Path:
    if platform.system() == "Darwin":
        return Path.home() / "Movies" / "ContentCreator"
    if platform.system() == "Windows":
        return Path("C:/ContentCreator")
    return Path.home() / "ContentCreator"


@dataclass
class CreatorConfig:
    workspace_root: Path
    projects_root: Path
    library_root: Path
    nas_raw_luna: str = ""
    nas_raw_sony: str = ""
    nas_review_dir: str = ""
    nas_output_dir: str = ""
    nas_ssh_host: str = ""
    nas_ssh_raw_luna: str = ""
    nas_ssh_review_dir: str = ""
    immich_url: str = ""
    immich_album_name: str = "Creator_Out"
    review_url: str = ""
    bark_push_url: str = ""
    font_sans_override: str = ""
    font_latin_override: str = ""
    font_mono_override: str = ""
    gyroflow_bin: str = ""

    @property
    def immich_api_key(self) -> str:
        return os.environ.get("IMMICH_API_KEY", "").strip()

    @property
    def review_token(self) -> str:
        return (os.environ.get("REVIEW_AUTH_TOKEN") or os.environ.get("REVIEW_TOKEN") or "").strip()


def load_creator_config(
    config_path: Path | None = None,
    env_path: Path | None = None,
) -> CreatorConfig:
    load_dotenv(env_path)

    raw: dict = {}
    candidates = (
        [config_path]
        if config_path
        else [
            Path(os.environ["CREATOR_CONFIG"]).expanduser()
            if os.environ.get("CREATOR_CONFIG")
            else None,
            REPO_ROOT / "local.config.json",
            Path.cwd() / "local.config.json",
        ]
    )
    for p in candidates:
        if p and p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                raw.update(data)
            break

    ws_str = os.environ.get("CREATOR_WORKSPACE") or raw.get("workspace_root") or str(_default_workspace_root())
    ws = Path(ws_str).expanduser().resolve()
    projects = Path(raw.get("projects_root") or (ws / "10_Projects")).expanduser().resolve()
    library = Path(raw.get("library_root") or (ws / "20_Library")).expanduser().resolve()

    return CreatorConfig(
        workspace_root=ws,
        projects_root=projects,
        library_root=library,
        nas_raw_luna=str(os.environ.get("NAS_RAW_LUNA") or raw.get("nas_raw_luna") or ""),
        nas_raw_sony=str(os.environ.get("NAS_RAW_SONY") or raw.get("nas_raw_sony") or ""),
        nas_review_dir=str(os.environ.get("NAS_REVIEW_DIR") or raw.get("nas_review_dir") or ""),
        nas_output_dir=str(os.environ.get("NAS_OUTPUT_DIR") or raw.get("nas_output_dir") or ""),
        nas_ssh_host=str(os.environ.get("NAS_SSH_HOST") or raw.get("nas_ssh_host") or ""),
        nas_ssh_raw_luna=str(os.environ.get("NAS_SSH_RAW_LUNA") or raw.get("nas_ssh_raw_luna") or ""),
        nas_ssh_review_dir=str(os.environ.get("NAS_SSH_REVIEW_DIR") or raw.get("nas_ssh_review_dir") or ""),
        immich_url=str(os.environ.get("IMMICH_URL") or raw.get("immich_url") or "").rstrip("/"),
        immich_album_name=str(os.environ.get("IMMICH_ALBUM_NAME") or raw.get("immich_album_name") or "Creator_Out"),
        review_url=str(os.environ.get("REVIEW_URL") or raw.get("review_url") or "").rstrip("/"),
        bark_push_url=str(os.environ.get("BARK_PUSH_URL") or raw.get("bark_push_url") or "").strip(),
        font_sans_override=str(os.environ.get("CREATOR_FONT_SANS") or raw.get("font_sans_override") or ""),
        font_latin_override=str(os.environ.get("CREATOR_FONT_LATIN") or raw.get("font_latin_override") or ""),
        font_mono_override=str(os.environ.get("CREATOR_FONT_MONO") or raw.get("font_mono_override") or ""),
        gyroflow_bin=str(os.environ.get("GYROFLOW_BIN") or raw.get("gyroflow_bin") or ""),
    )

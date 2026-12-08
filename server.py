#!/usr/bin/env python3
"""Local HTTP bridge and async job runner for TikTok Affiliate Google Flow Studio."""

from __future__ import annotations

import base64
import hashlib
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

BASE_DIR = Path(__file__).resolve().parent
OUTPUTS_DIR = BASE_DIR / "outputs"
CONFIG_FILE = BASE_DIR / ".flow_config.json"
HISTORY_FILE = OUTPUTS_DIR / "history.json"
INDEX_FILE = BASE_DIR / "index.html"

DEFAULT_PORT = int(os.environ.get("FLOW_PORT", "8765"))
MAX_IMAGE_BYTES = 20 * 1024 * 1024
ALLOWED_IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp"}
TRYON_MODEL = "gemini-nano-banana-2.1"
VISION_PROMPT_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-4-hydrogen",
    "gemma-4-31b-it",
    "gemma-4-26b-a4b-it",
)
VISION_RETRY_BACKOFF_BASE = 1.0

GOOGLE_OAUTH_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_OAUTH_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GOOGLE_OAUTH_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GOOGLE_OAUTH_SCOPES = "openid email profile https://www.googleapis.com/auth/cloud-platform"

# Explicit model registry with documented capabilities and constraints.
MODEL_REGISTRY: dict[str, dict] = {
    "gemini-omni-1.2-flash": {
        "id": "gemini-omni-1.2-flash",
        "label": "Google Flow · Omni Flash 1.2",
        "badge": "Chuẩn API Key · 3–15s · 360p–4K",
        "family": "omni",
        "vertex_only": False,
        "aspect_ratios": ["9:16", "16:9"],
        "resolutions": ["360p", "720p", "1080p", "4k"],
        "duration_mode": "range",
        "min_duration": 3,
        "max_duration": 15,
        "extend_max_duration": 10,
        "default_duration": 8,
        "high_res_requires_8s": False,
        "max_reference_images": 6,
        "supports_extend": True,
        "auth_targets": ["api_key", "gcloud_oauth_gemini"],
        "provenance": "Gemini API Interactions (/v1beta/interactions) · gemini-omni-1.2-flash",
    },
    "veo-3.1-fast-generate-001": {
        "id": "veo-3.1-fast-generate-001",
        "label": "Google Flow · Veo 3.1 Fast",
        "badge": "Nhanh · Âm thanh gốc",
        "family": "veo",
        "vertex_only": True,
        "aspect_ratios": ["9:16", "16:9"],
        "resolutions": ["720p", "1080p", "4k"],
        "duration_mode": "discrete",
        "allowed_durations": [4, 6, 8],
        "default_duration": 8,
        "high_res_requires_8s": True,
        "max_reference_images": 3,
        "supports_extend": False,
        "auth_targets": ["api_key", "gcloud_oauth_vertex", "gcloud_oauth_gemini"],
        "provenance": "Gemini API / Vertex AI (:predictLongRunning) · veo-3.1-fast-generate-001",
    },
    "veo-3.1-generate-001": {
        "id": "veo-3.1-generate-001",
        "label": "Google Flow · Veo 3.1 Flagship",
        "badge": "Chất lượng cao nhất",
        "family": "veo",
        "vertex_only": True,
        "aspect_ratios": ["9:16", "16:9"],
        "resolutions": ["720p", "1080p", "4k"],
        "duration_mode": "discrete",
        "allowed_durations": [4, 6, 8],
        "default_duration": 8,
        "high_res_requires_8s": True,
        "max_reference_images": 3,
        "supports_extend": False,
        "auth_targets": ["api_key", "gcloud_oauth_vertex", "gcloud_oauth_gemini"],
        "provenance": "Gemini API / Vertex AI (:predictLongRunning) · veo-3.1-generate-001",
    },
    "veo-3.1-lite-generate-001": {
        "id": "veo-3.1-lite-generate-001",
        "label": "Google Flow · Veo 3.1 Lite",
        "badge": "Tiết kiệm · Tối đa 1080p",
        "family": "veo",
        "vertex_only": True,
        "aspect_ratios": ["9:16", "16:9"],
        "resolutions": ["720p", "1080p"],
        "duration_mode": "discrete",
        "allowed_durations": [4, 6, 8],
        "default_duration": 8,
        "high_res_requires_8s": True,
        "max_reference_images": 3,
        "supports_extend": False,
        "auth_targets": ["api_key", "gcloud_oauth_vertex", "gcloud_oauth_gemini"],
        "provenance": "Gemini API / Vertex AI (:predictLongRunning) · veo-3.1-lite-generate-001",
    },
}

GARMENT_CATEGORIES = {
    "tshirt": "t-shirt",
    "polo": "polo shirt",
    "shirt": "button-up shirt",
    "hoodie": "hoodie / sweatshirt",
    "jacket": "jacket / outerwear",
    "dress": "dress / outfit set",
}

GARMENT_FITS = {
    "oversize": "relaxed oversized fit with natural drape",
    "regular": "classic regular fit",
    "slim": "tailored slim fit",
    "croptop": "cropped waist-length fit",
}

CAMERA_MOVES = {
    "mirror_full": "fixed full-body head-to-toe mirror selfie POV captured on an iPhone 15 Pro 24mm lens, rounded brass-framed full-length standing mirror framing the entire body from head to shoes, deep depth of field with background hallway fully in focus",
    "static_pose": "locked smartphone full-body vertical frame from 2.5 meters away, 24mm lens with deep depth of field and zero artificial background blur",
    "walk_follow": "casual handheld smartphone tracking shot from full-body distance with subtle natural walking sway, 24mm lens deep focus",
    "detail_to_full": "casual handheld smartphone starting briefly on real garment fabric texture and stepping back smoothly to a full-body mirror reflection, deep depth of field",
    "orbit_360": "casual handheld smartphone gently shifting from front to 45-degree side silhouette from full-body distance, 24mm lens deep depth of field",
    "push_in": "gentle casual handheld smartphone step slightly closer from full-body to three-quarter framing in natural daylight, deep focus",
    "low_angle_up": "low-angle smartphone placed near knee height angled gently upward to elongate legs and show full outfit silhouette, 24mm lens with deep depth of field",
    "eye_level_tripod": "locked chest-to-eye-level tripod smartphone full-body vertical frame from 2.2 meters away, true-to-life body proportions with 24mm lens deep focus",
    "fabric_pull_test": "handheld smartphone starting close on the garment fabric weave, stitching, and gentle hand stretch test, then smoothly pulling back to three-quarter and full-body view, deep focus",
    "elevator_mirror_pov": "handheld iPhone mirror selfie inside a brushed metal residential apartment elevator mirror framing the outfit naturally from head to knees, 24mm deep focus",
    "top_down_flatlay": "locked 90-degree overhead top-down smartphone shot looking straight down at the garment laid neatly on a light linen bedsheet or wooden table, sharp deep focus, no face shown",
    "seated_three_quarter": "casual handheld smartphone seated across a small neighborhood coffee table at eye level, three-quarter framing with 24mm deep depth of field",
}

LIGHTING_STYLES = {
    "apartment_daylight": "flat natural indoor Vietnamese apartment ceiling lighting blended with soft morning sunlight streaming through sheer white window curtains onto glossy grey porcelain floor tiles, authentic unedited smartphone auto-exposure",
    "cozy_room": "everyday lived-in bedroom ambient light with soft side window daylight, authentic unedited smartphone exposure",
    "morning_sun": "natural everyday morning outdoor daylight with realistic soft street shadows and unedited smartphone exposure",
    "shop_fitting": "everyday boutique fitting room overhead warm lighting with natural reflections and realistic skin tone",
    "studio_clean": "flat natural indoor Vietnamese apartment ceiling lighting blended with soft morning sunlight streaming through sheer white window curtains onto glossy grey porcelain floor tiles, authentic unedited smartphone auto-exposure",
    "neon_street": "everyday evening city street ambient lighting captured on a smartphone camera with realistic grain",
    "elevator_overhead": "real residential elevator cool-neutral overhead ceiling panel lighting with subtle stainless-steel reflections and authentic unedited smartphone auto-exposure",
    "lobby_daylight": "bright modern Vietnamese apartment glass lobby and shaded outdoor walkway daylight with realistic natural reflections and unedited smartphone exposure",
    "afternoon_cafe": "warm natural late-afternoon side window sunlight inside a casual Vietnamese neighborhood coffee shop with realistic shadows and unedited smartphone exposure",
}

AUDIO_MODES = {
    "mute": "No spoken dialogue. No sound effects. Quiet natural room tone.",
    "upbeat_bgm": "Soft trendy Vietnamese TikTok background music beat. No spoken dialogue.",
    "ambient": "Soft natural everyday indoor or street ambient room tone. No spoken dialogue.",
}

MIRROR_CAMERA_MOVES = {"mirror_full", "elevator_mirror_pov", "detail_to_full"}
STATIONARY_CAMERA_MOVES = {"eye_level_tripod", "static_pose", "low_angle_up", "top_down_flatlay"}


def get_camera_style_mode(camera_move: str) -> str:
    """Maps a camera_move key to its framing/prop mode: mirror, flatlay, seated, or direct."""
    if camera_move in MIRROR_CAMERA_MOVES:
        return "mirror"
    if camera_move == "top_down_flatlay":
        return "flatlay"
    if camera_move == "seated_three_quarter":
        return "seated"
    return "direct"

_STATE_LOCK = threading.Lock()
_SESSION_AUTH: dict = {}
_OAUTH_PENDING: dict[str, dict] = {}
_JOBS: dict[str, dict] = {}
_JOB_CANCEL_FLAGS: dict[str, threading.Event] = {}


def sanitize_secret_text(text: str | None) -> str:
    """Redacts API keys, OAuth tokens, and sensitive query parameters from logs and errors."""
    if not text:
        return ""
    cleaned = str(text)
    cleaned = re.sub(r"AIza[0-9A-Za-z_\-]{20,}", "[REDACTED_KEY]", cleaned)
    cleaned = re.sub(r"AQ\.[0-9A-Za-z_\-]{16,}", "[REDACTED_KEY]", cleaned)
    cleaned = re.sub(r"GOCSPX-[0-9A-Za-z_\-]+", "[REDACTED_OAUTH_SECRET]", cleaned)
    cleaned = re.sub(r"1//[0-9A-Za-z_\-\.]+", "[REDACTED_REFRESH_TOKEN]", cleaned)
    cleaned = re.sub(r"ya29\.[0-9A-Za-z_\-\.]+", "[REDACTED_TOKEN]", cleaned)
    cleaned = re.sub(r"Bearer\s+[A-Za-z0-9_\-\.]+", "Bearer [REDACTED_TOKEN]", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"([?&](?:key|api_key|apiKey|access_token|refresh_token|client_secret|token|auth|signature)=)[^&\s\"'<>()]+",
        r"\1[REDACTED]",
        cleaned,
    )
    if len(cleaned) > 900:
        cleaned = cleaned[:897] + "..."
    return cleaned


def _is_transient_overload_error(exc: Exception) -> bool:
    """Returns True when the exception indicates a temporary Google API capacity spike (HTTP 500/502/503/504)."""
    low = str(exc or "").lower()
    return any(
        tok in low
        for tok in ("http 503", "http 500", "http 502", "http 504", "high demand", "overloaded", "unavailable", "try again later")
    )


def format_api_error(exc: Exception) -> str:
    """Formats API errors cleanly and explains Free-Tier media limits or 503 surges in Vietnamese."""
    msg = sanitize_secret_text(str(exc))
    if "limit: 0" in msg and "Free Tier" in msg:
        return (
            "API Key hiện đang ở bậc Free Tier (Google khóa 0 lượt/ngày cho model xuất ảnh/video trực tiếp). "
            "Để dùng miễn phí với key này, hãy bấm nút '✨ AI Đọc Mẫu Áo & Viết Prompt (Free Tier)' rồi copy sang Google Flow Web, "
            f"hoặc bật Billing Tier 1 tại aistudio.google.com/apikey. Chi tiết: {msg}"
        )
    if _is_transient_overload_error(exc):
        return (
            "Máy chủ AI Free Tier của Google đang quá tải tạm thời (HTTP 503 — không phải lỗi đăng nhập hay cấu hình). "
            "Bạn hãy đợi 5–10 giây rồi bấm '✨ AI Đọc Mẫu Áo & Viết Prompt' lại, "
            "hoặc bấm luôn 'Mở Google Flow Web + Copy Prompt' / 'TẠO VIDEO AI 1-CLICK' để dùng Prompt KOC chuẩn dựng sẵn. "
            f"Chi tiết: {msg}"
        )
    return msg


def mask_secret(value: str | None) -> str:
    """Returns a non-sensitive masked preview of a secret string."""
    if not value:
        return ""
    val = value.strip()
    if len(val) <= 8:
        return "****"
    return f"{val[:4]}...{val[-4:]}"


def ensure_outputs_dir() -> None:
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)


def load_saved_auth() -> dict:
    """Loads persisted local auth configuration if present."""
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError):
            return {}
    return {}


def resolve_auth(override: dict | None = None) -> dict:
    """Resolves active credentials from request override, session memory, saved file, or env."""
    with _STATE_LOCK:
        session_copy = dict(_SESSION_AUTH)
    saved = load_saved_auth()
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()

    merged: dict = {}
    for layer in (saved, session_copy, override or {}):
        if not isinstance(layer, dict):
            continue
        for k, v in layer.items():
            if v is not None and v != "":
                merged[k] = v

    mode = merged.get("auth_mode") or ("api_key" if (merged.get("api_key") or env_key) else "")
    api_key = (merged.get("api_key") or env_key or "").strip()
    access_token = (merged.get("access_token") or "").strip()
    refresh_token = (merged.get("refresh_token") or "").strip()
    oauth_client_id = (merged.get("oauth_client_id") or "").strip()
    oauth_client_secret = (merged.get("oauth_client_secret") or "").strip()
    oauth_client_type = (merged.get("oauth_client_type") or "").strip()
    try:
        token_expires_at = float(merged.get("token_expires_at") or 0)
    except (TypeError, ValueError):
        token_expires_at = 0.0
    oauth_email = (merged.get("oauth_email") or "").strip()
    oauth_name = (merged.get("oauth_name") or "").strip()
    oauth_picture = (merged.get("oauth_picture") or "").strip()
    project_id = (merged.get("project_id") or "").strip()
    location = (merged.get("location") or "us-central1").strip()
    use_vertex = bool(merged.get("use_vertex", False))
    use_gcloud_cli = bool(merged.get("use_gcloud_cli", False))

    return {
        "auth_mode": mode,
        "api_key": api_key,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "oauth_client_id": oauth_client_id,
        "oauth_client_secret": oauth_client_secret,
        "oauth_client_type": oauth_client_type,
        "token_expires_at": token_expires_at,
        "oauth_email": oauth_email,
        "oauth_name": oauth_name,
        "oauth_picture": oauth_picture,
        "project_id": project_id,
        "location": location,
        "use_vertex": use_vertex,
        "use_gcloud_cli": use_gcloud_cli,
    }


def save_auth_fields(
    updates: dict,
    persist: bool | None = None,
    clear_keys: set[str] | None = None,
) -> dict:
    """Merges auth updates non-destructively into session and optional persisted config."""
    with _STATE_LOCK:
        base = load_saved_auth()
        base.update(_SESSION_AUTH)
        for key in (clear_keys or ()):
            base.pop(key, None)
        for key, val in (updates or {}).items():
            if val is None or val == "":
                continue
            base[key] = val
        _SESSION_AUTH.clear()
        _SESSION_AUTH.update(base)

        should_persist = CONFIG_FILE.exists() if persist is None else bool(persist)
        if should_persist:
            CONFIG_FILE.write_text(json.dumps(base, ensure_ascii=False, indent=2), encoding="utf-8")
        elif persist is False and CONFIG_FILE.exists():
            CONFIG_FILE.unlink()
    return get_auth_status_summary()


def inspect_oauth_client_secret(secret: str | None) -> tuple[bool, str]:
    """Checks an OAuth Client Secret for common mistakes (API keys, masks, whitespace) without exposing its value."""
    val = str(secret or "").strip()
    if not val:
        return False, "Thiếu OAuth Client Secret."
    if val.startswith(("AQ.", "AIza")):
        return (
            False,
            "Giá trị trong ô OAuth Client Secret là Gemini/Cloud API Key (do trình duyệt tự động điền mật khẩu hoặc dán nhầm khóa), "
            "không phải Client Secret (thường bắt đầu bằng GOCSPX-). Hãy bấm 'Tải tệp client_secret_*.json' lại để nạp đúng Client Secret.",
        )
    if val.startswith(("ya29.", "1//")):
        return (
            False,
            "Giá trị nhập là Access Token / Refresh Token thay vì OAuth Client Secret. Hãy nạp lại tệp client_secret_*.json.",
        )
    if any(marker in val for marker in ("•", "●", "◦", "∙", "*", "...")):
        return (
            False,
            "OAuth Client Secret chứa ký tự che mật khẩu (dấu chấm hoặc dấu sao). Hãy để trống ô mật khẩu hoặc tải lại tệp client_secret_*.json.",
        )
    if any(ch.isspace() for ch in val) or not val.isascii() or len(val) < 12:
        return (
            False,
            "OAuth Client Secret không đúng định dạng (quá ngắn hoặc chứa khoảng trắng/ký tự lạ). Hãy tải lại tệp client_secret_*.json.",
        )
    return True, ""


def validate_oauth_client_secret(secret: str | None) -> str:
    """Validates an OAuth Client Secret string and returns the trimmed value or raises ValueError."""
    val = str(secret or "").strip()
    ok, issue = inspect_oauth_client_secret(val)
    if not ok:
        raise ValueError(issue)
    return val


def validate_oauth_client_id(client_id: str | None) -> str:
    """Validates a Google OAuth 2.0 Client ID format without exposing secrets."""
    val = str(client_id or "").strip()
    if not val or any(ch.isspace() for ch in val) or not val.endswith(".apps.googleusercontent.com"):
        raise ValueError(
            "OAuth Client ID không hợp lệ (phải kết thúc bằng '.apps.googleusercontent.com'). Hãy tải tệp client_secret_*.json từ Google Cloud Console."
        )
    return val


def parse_google_oauth_client_json(raw_json_str: str) -> dict:
    """Parses Google Cloud OAuth2 client_secret_*.json (installed or web) into client_id/secret/project_id/type."""
    raw_clean = str(raw_json_str or "").lstrip("\ufeff").strip()
    if not raw_clean:
        raise ValueError("Tệp JSON OAuth Client rỗng.")
    try:
        parsed = json.loads(raw_clean)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Tệp JSON OAuth Client không hợp lệ: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Cấu trúc JSON OAuth Client phải là object.")

    if isinstance(parsed.get("installed"), dict):
        client_type = "installed"
        node = parsed["installed"]
    elif isinstance(parsed.get("web"), dict):
        client_type = "web"
        node = parsed["web"]
    else:
        client_type = "unknown"
        node = parsed

    if not isinstance(node, dict):
        raise ValueError("Không tìm thấy khối 'installed' hoặc 'web' trong tệp client_secret JSON.")

    client_id = str(node.get("client_id") or "").strip()
    client_secret = str(node.get("client_secret") or "").strip()
    project_id = str(node.get("project_id") or "").strip()
    raw_uris = node.get("redirect_uris")
    redirect_uris = [str(u).strip() for u in raw_uris if str(u).strip()] if isinstance(raw_uris, list) else []

    if not client_id or not client_secret:
        raise ValueError("Tệp JSON thiếu 'client_id' hoặc 'client_secret'. Hãy tải lại JSON từ Google Cloud Credentials.")

    client_id = validate_oauth_client_id(client_id)
    client_secret = validate_oauth_client_secret(client_secret)

    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "project_id": project_id,
        "client_type": client_type,
        "redirect_uris": redirect_uris,
    }


def build_oauth_pkce_pair() -> tuple[str, str]:
    """Generates RFC 7636 PKCE (code_verifier, S256 code_challenge)."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _http_form_request(url: str, form_data: dict, timeout: int = 30) -> dict:
    """Sends an application/x-www-form-urlencoded POST request and parses JSON response."""
    encoded = urllib.parse.urlencode(form_data).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=encoded,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        err_raw = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        try:
            err_json = json.loads(err_raw)
            msg = err_json.get("error_description") or err_json.get("error") or err_raw
        except json.JSONDecodeError:
            msg = err_raw
        raise RuntimeError(f"HTTP {exc.code}: {sanitize_secret_text(str(msg))}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Lỗi kết nối mạng OAuth: {sanitize_secret_text(str(exc.reason))}") from exc


def refresh_oauth_access_token(auth: dict) -> str:
    """Refreshes an expired Google OAuth2 access token using the saved refresh_token."""
    refresh_token = auth.get("refresh_token") or ""
    client_id = auth.get("oauth_client_id") or ""
    client_secret = auth.get("oauth_client_secret") or ""
    if not (refresh_token and client_id and client_secret):
        raise RuntimeError("Phiên đăng nhập Google đã hết hạn. Vui lòng bấm 'Đăng nhập Google' lại.")

    tok = _http_form_request(
        GOOGLE_OAUTH_TOKEN_URL,
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    new_access = str(tok.get("access_token") or "").strip()
    if not new_access:
        raise RuntimeError("Google OAuth không trả về access_token mới khi làm mới phiên.")
    expires_in = int(tok.get("expires_in") or 3600)
    expires_at = time.time() + max(60, expires_in)
    save_auth_fields(
        {
            "access_token": new_access,
            "token_expires_at": expires_at,
        }
    )
    return new_access


def get_valid_oauth_access_token(auth: dict) -> str:
    """Returns a non-expired OAuth2 access token, refreshing automatically or falling back to gcloud CLI."""
    if auth.get("use_gcloud_cli") and not auth.get("refresh_token") and not auth.get("access_token"):
        return fetch_gcloud_access_token()

    token = auth.get("access_token") or ""
    expires_at = float(auth.get("token_expires_at") or 0)
    if token and (expires_at == 0 or time.time() < (expires_at - 60)):
        return token
    if auth.get("refresh_token") and auth.get("oauth_client_id") and auth.get("oauth_client_secret"):
        return refresh_oauth_access_token(auth)
    if auth.get("use_gcloud_cli"):
        return fetch_gcloud_access_token()
    if token:
        return token
    raise RuntimeError("Chưa đăng nhập tài khoản Google (thiếu OAuth2 Access Token).")


def get_gcloud_info() -> dict:
    """Inspects whether gcloud CLI is installed and returns active account/project without secrets."""
    info = {"installed": False, "account": "", "project": ""}
    try:
        proc = subprocess.run(
            ["gcloud", "config", "list", "--format=json"],
            capture_output=True,
            text=True,
            timeout=6,
            shell=(os.name == "nt"),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            info["installed"] = True
            parsed = json.loads(proc.stdout)
            core = parsed.get("core", {}) if isinstance(parsed, dict) else {}
            info["account"] = core.get("account", "") or ""
            info["project"] = core.get("project", "") or ""
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        pass
    return info


def fetch_gcloud_access_token() -> str:
    """Retrieves an OAuth2 access token from local gcloud CLI."""
    commands = [
        ["gcloud", "auth", "print-access-token"],
        ["gcloud", "auth", "application-default", "print-access-token"],
    ]
    last_err = ""
    for cmd in commands:
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=10,
                shell=(os.name == "nt"),
            )
            token = proc.stdout.strip()
            if proc.returncode == 0 and token:
                return token
            last_err = proc.stderr.strip() or last_err
        except (OSError, subprocess.SubprocessError) as exc:
            last_err = str(exc)
    raise RuntimeError(f"Không lấy được OAuth token từ gcloud CLI: {sanitize_secret_text(last_err) or 'chưa đăng nhập gcloud'}")


def get_auth_status_summary() -> dict:
    """Returns masked credential status for the frontend."""
    auth = resolve_auth()
    gcloud_info = get_gcloud_info()
    has_api_key = bool(auth["api_key"])
    oauth_logged_in = bool(auth["access_token"] or auth["refresh_token"])
    has_oauth = oauth_logged_in or bool(auth["use_gcloud_cli"])
    connected = has_api_key or has_oauth
    raw_secret = auth["oauth_client_secret"]
    if raw_secret:
        secret_ok, secret_issue = inspect_oauth_client_secret(raw_secret)
    else:
        secret_ok, secret_issue = False, ""
    has_oauth_pair = bool(auth["oauth_client_id"] and raw_secret)
    return {
        "connected": connected,
        "auth_mode": auth["auth_mode"] or ("api_key" if has_api_key else ("gcloud_oauth" if has_oauth else "none")),
        "has_api_key": has_api_key,
        "api_key_masked": mask_secret(auth["api_key"]),
        "has_access_token": bool(auth["access_token"]),
        "access_token_masked": mask_secret(auth["access_token"]),
        "oauth_logged_in": oauth_logged_in,
        "oauth_client_configured": bool(has_oauth_pair and secret_ok),
        "oauth_has_client_id": bool(auth["oauth_client_id"]),
        "oauth_secret_valid": bool(secret_ok) if raw_secret else True,
        "oauth_secret_issue": secret_issue,
        "oauth_client_type": auth["oauth_client_type"],
        "oauth_client_id_masked": mask_secret(auth["oauth_client_id"]),
        "oauth_email": auth["oauth_email"],
        "oauth_name": auth["oauth_name"],
        "oauth_picture": auth["oauth_picture"],
        "has_refresh_token": bool(auth["refresh_token"]),
        "token_expires_at": auth["token_expires_at"],
        "use_gcloud_cli": auth["use_gcloud_cli"],
        "project_id": auth["project_id"] or gcloud_info["project"],
        "location": auth["location"],
        "use_vertex": auth["use_vertex"],
        "gcloud": gcloud_info,
        "persisted": CONFIG_FILE.exists(),
    }


def _strip_data_url_prefix(data_str: str) -> tuple[str | None, str]:
    s = (data_str or "").strip()
    if s.startswith("data:"):
        header, _, b64 = s.partition(",")
        mime = header[5:].split(";")[0].strip().lower() if ";" in header else header[5:].strip().lower()
        return mime or None, b64
    return None, s


def validate_image_payload(image_obj: dict | None, label: str, required: bool = False) -> dict | None:
    """Decodes and validates base64 image payload, MIME type, size limit, and magic header bytes."""
    if not image_obj:
        if required:
            raise ValueError(f"Thiếu {label}. Vui lòng tải lên ảnh định dạng JPG, PNG hoặc WebP.")
        return None

    if not isinstance(image_obj, dict):
        raise ValueError(f"Dữ liệu {label} không hợp lệ.")

    raw_data = image_obj.get("data") or image_obj.get("base64") or ""
    if not raw_data:
        if required:
            raise ValueError(f"Thiếu dữ liệu ảnh cho {label}.")
        return None

    _, b64_body = _strip_data_url_prefix(str(raw_data))

    try:
        raw_bytes = base64.b64decode(b64_body, validate=True)
    except Exception as exc:
        raise ValueError(f"{label} có dữ liệu base64 không hợp lệ: {exc}") from exc

    if not raw_bytes:
        raise ValueError(f"{label} rỗng.")
    if len(raw_bytes) > MAX_IMAGE_BYTES:
        raise ValueError(f"{label} vượt quá giới hạn 20MB ({len(raw_bytes) // (1024 * 1024)}MB).")

    # Sniff real file magic bytes regardless of filename extension or browser MIME guess.
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        detected_mime = "image/png"
    elif raw_bytes.startswith(b"\xff\xd8\xff"):
        detected_mime = "image/jpeg"
    elif len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        detected_mime = "image/webp"
    else:
        raise ValueError(
            f"{label} không phải tệp ảnh PNG/JPG/WebP hợp lệ (có thể là tệp AVIF chưa chuyển đổi hoặc trang HTML lưu nhầm đuôi). "
            "Hãy tải lại qua giao diện mới (F5) hoặc chuột phải chọn 'Sao chép hình ảnh' rồi nhấn Ctrl+V."
        )

    return {
        "mime_type": detected_mime,
        "bytes": raw_bytes,
        "base64": base64.b64encode(raw_bytes).decode("ascii"),
        "name": str(image_obj.get("name") or f"{label}.png")[:80],
    }


def validate_job_request(payload: dict) -> dict:
    """Validates model, aspect ratio, resolution, duration, batch count, and image attachments."""
    if not isinstance(payload, dict):
        raise ValueError("Payload JSON không hợp lệ.")

    model = str(payload.get("model") or "gemini-omni-1.2-flash").strip()
    custom_model_override = bool(payload.get("custom_model_override", False))
    spec = MODEL_REGISTRY.get(model)
    if spec is None and not custom_model_override:
        raise ValueError(f"Model '{model}' không nằm trong danh sách Google Flow được hỗ trợ.")

    extend_id = str(payload.get("extend_from_interaction_id") or "").strip() or None
    if extend_id:
        if spec and not spec.get("supports_extend"):
            raise ValueError(f"Model '{model}' không hỗ trợ nối dài video (Omni Extend).")

    aspect_ratio = str(payload.get("aspect_ratio") or "9:16").strip()
    if aspect_ratio not in ("9:16", "16:9"):
        raise ValueError(f"Tỷ lệ khung hình '{aspect_ratio}' không hợp lệ (chỉ hỗ trợ 9:16 hoặc 16:9).")

    allowed_res = spec["resolutions"] if spec else ["360p", "720p", "1080p", "4k"]
    resolution = str(payload.get("resolution") or ("1080p" if "1080p" in allowed_res else "720p")).strip().lower()
    if resolution not in allowed_res:
        raise ValueError(f"Model '{model}' không hỗ trợ độ phân giải '{resolution}' (hỗ trợ: {', '.join(allowed_res)}).")

    raw_dur = payload.get("duration")
    if raw_dur is None:
        duration = spec["default_duration"] if spec else 8
    else:
        try:
            dur_float = float(raw_dur)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Thời lượng '{raw_dur}' phải là số nguyên giây.") from exc
        if not dur_float.is_integer():
            raise ValueError(f"Thời lượng '{raw_dur}' phải là số nguyên giây.")
        duration = int(dur_float)

    if extend_id:
        if duration < 3 or duration > 10:
            raise ValueError(f"Nối dài Omni Extend chỉ hỗ trợ từ 3s đến 10s mỗi lượt (nhận được {duration}s).")
    elif spec:
        if spec["duration_mode"] == "range":
            if duration < spec["min_duration"] or duration > spec["max_duration"]:
                raise ValueError(
                    f"Model '{model}' chỉ hỗ trợ thời lượng {spec['min_duration']}–{spec['max_duration']} giây (nhận được {duration}s)."
                )
        else:
            allowed_durs = spec["allowed_durations"]
            if duration not in allowed_durs:
                raise ValueError(
                    f"Model '{model}' chỉ hỗ trợ thời lượng {allowed_durs} giây (nhận được {duration}s)."
                )
            if spec.get("high_res_requires_8s") and resolution in ("1080p", "4k") and duration != 8:
                raise ValueError(
                    f"Model '{model}' ở chất lượng {resolution.upper()} bắt buộc thời lượng 8 giây (nhận được {duration}s)."
                )

    raw_batch = payload.get("batch_count", 1)
    try:
        batch_count = int(raw_batch)
    except (TypeError, ValueError) as exc:
        raise ValueError("Số lượng video tạo cùng lúc phải là số nguyên.") from exc
    if batch_count < 1 or batch_count > 4:
        raise ValueError("Số lượng video tạo cùng lúc chỉ hỗ trợ từ 1 đến 4.")

    pipeline_mode = str(payload.get("pipeline_mode") or "ingredients_r2v").strip()
    if pipeline_mode not in ("ingredients_r2v", "tryon_i2v"):
        raise ValueError(f"Chế độ ghép '{pipeline_mode}' không hợp lệ.")

    face_img = validate_image_payload(payload.get("face_image"), "Ảnh khuôn mặt", required=False)
    garment_img = validate_image_payload(payload.get("garment_image"), "Ảnh mẫu áo", required=False)
    scene_img = validate_image_payload(payload.get("scene_image"), "Ảnh bối cảnh", required=False)

    ref_count = sum(1 for item in (face_img, garment_img, scene_img) if item is not None)
    if pipeline_mode == "tryon_i2v" and not extend_id:
        if not face_img or not garment_img:
            raise ValueError("Chế độ AI Try-On First Frame cần cả Ảnh khuôn mặt và Ảnh mẫu áo.")

    if not extend_id and ref_count == 0 and not str(payload.get("prompt") or "").strip():
        raise ValueError("Vui lòng nhập ít nhất Ảnh khuôn mặt / Ảnh mẫu áo hoặc mô tả Prompt.")

    max_refs = spec["max_reference_images"] if spec else 6
    if ref_count > max_refs:
        raise ValueError(f"Model '{model}' hỗ trợ tối đa {max_refs} ảnh tham chiếu (đang có {ref_count}).")

    seed_val = payload.get("seed")
    parsed_seed: int | None = None
    if seed_val not in (None, "", "random"):
        try:
            parsed_seed = int(seed_val)
            if parsed_seed < 0 or parsed_seed > 2147483647:
                raise ValueError("Seed phải nằm trong khoảng 0..2147483647.")
        except ValueError as exc:
            raise ValueError(f"Seed không hợp lệ: {exc}") from exc

    tryon_model = str(payload.get("tryon_model") or TRYON_MODEL).strip()
    if tryon_model not in ("gemini-nano-banana-2.1", "gemini-3-pro-image"):
        tryon_model = TRYON_MODEL

    return {
        "model": model,
        "family": spec["family"] if spec else ("omni" if "omni" in model else "veo"),
        "tryon_model": tryon_model,
        "aspect_ratio": aspect_ratio,
        "resolution": resolution,
        "duration": duration,
        "batch_count": batch_count,
        "pipeline_mode": pipeline_mode,
        "extend_from_interaction_id": extend_id,
        "face_image": face_img,
        "garment_image": garment_img,
        "scene_image": scene_img,
        "seed": parsed_seed,
        "prompt": str(payload.get("prompt") or "").strip(),
        "negative_prompt": str(payload.get("negative_prompt") or "").strip(),
        "preset_id": str(payload.get("preset_id") or "mirror_tryon").strip(),
        "preset_prompt": str(payload.get("preset_prompt") or "").strip(),
        "garment_category": str(payload.get("garment_category") or "tshirt").strip(),
        "garment_fit": str(payload.get("garment_fit") or "regular").strip(),
        "lock_garment_detail": bool(payload.get("lock_garment_detail", True)),
        "camera_move": str(payload.get("camera_move") or "mirror_full").strip(),
        "lighting": str(payload.get("lighting") or "apartment_daylight").strip(),
        "single_shot": bool(payload.get("single_shot", True)),
        "audio_mode": str(payload.get("audio_mode") or "upbeat_bgm").strip(),
    }


def compose_affiliate_prompt(validated: dict, tryon_first_frame: bool = False) -> str:
    """Builds a camera-mode-aware Google Flow prompt binding face, garment, scene, and prop continuity."""
    if validated.get("extend_from_interaction_id"):
        user_part = validated.get("prompt") or (
            "Continue the clip naturally with relaxed everyday body language, keeping identical face, outfit, props, and room lighting."
        )
        return f"Extend this video. {user_part}"

    garment_name = GARMENT_CATEGORIES.get(validated["garment_category"], "garment")
    fit_desc = GARMENT_FITS.get(validated["garment_fit"], "natural fit")
    camera_move = validated["camera_move"]
    style_mode = get_camera_style_mode(camera_move)
    camera_desc = CAMERA_MOVES.get(camera_move, CAMERA_MOVES["mirror_full"])
    lighting_desc = LIGHTING_STYLES.get(validated["lighting"], LIGHTING_STYLES["apartment_daylight"])
    audio_desc = AUDIO_MODES.get(validated["audio_mode"], AUDIO_MODES["upbeat_bgm"])

    has_face = validated.get("face_image") is not None
    has_garment = validated.get("garment_image") is not None
    has_scene = validated.get("scene_image") is not None
    has_preset_dir = bool(validated.get("preset_prompt"))

    parts: list[str] = [
        f"Raw unedited iPhone 15 Pro everyday UGC video in {validated['aspect_ratio']} format:"
    ]

    if tryon_first_frame:
        parts.append(
            "Use the first image as the exact starting frame, preserving the person's identity, face, and full-body outfit."
        )
        if has_garment:
            parts.append(
                f"Maintain the exact {garment_name} color, print, stitching, and {fit_desc} consistent with the second garment reference image throughout all movement."
            )
    elif style_mode == "flatlay":
        garment_ref_label = "second reference image" if (has_face and has_garment) else "reference image"
        if has_garment:
            parts.append(
                f"overhead 90-degree flat-lay product styling clip showing only the creator's hands presenting the exact {garment_name} ({fit_desc}) from the {garment_ref_label}, with no face and no standing body in frame."
            )
        else:
            parts.append(
                f"overhead 90-degree flat-lay product styling clip showing only the creator's hands neatly presenting a folded {garment_name} ({fit_desc}), with no face and no standing body in frame."
            )
    else:
        if style_mode == "seated":
            lead_prefix = "seated three-quarter everyday lifestyle clip (hands completely free with no phone in hand and no mirror)"
            bottom_suffix = ""
        elif style_mode == "mirror":
            lead_prefix = "head-to-toe full-body mirror try-on clip"
            bottom_suffix = ", paired with simple everyday casual bottoms and sneakers"
        else:
            lead_prefix = "direct third-person full-body everyday outfit clip (filmed directly by a camera, NOT through a mirror, subject NOT holding a phone)"
            bottom_suffix = ", paired with simple everyday casual bottoms and sneakers"

        default_env = "" if (has_scene or has_preset_dir) else " inside an ordinary everyday indoor setting"

        if has_face and has_garment and has_scene:
            parts.append(
                f"{lead_prefix} where the person with the exact facial identity, hair, and skin tone from the first reference image wears the exact {garment_name} ({fit_desc}) from the second reference image inside the real environment shown in the third reference image."
            )
        elif has_face and has_garment:
            parts.append(
                f"{lead_prefix} where the person with the exact facial identity, hair, and skin tone from the first reference image wears the exact {garment_name} ({fit_desc}) from the second reference image{bottom_suffix}{default_env}."
            )
        elif has_face and has_scene:
            parts.append(
                f"{lead_prefix} featuring the person with the exact facial identity from the first reference image inside the real environment from the second reference image."
            )
        elif has_garment and has_scene:
            parts.append(
                f"{lead_prefix} of a model wearing the exact {garment_name} ({fit_desc}) from the first reference image inside the real environment from the second reference image."
            )
        elif has_face:
            parts.append(
                f"{lead_prefix} featuring the person with the exact facial identity from the reference image wearing a casual {garment_name} ({fit_desc}){default_env}."
            )
        elif has_garment:
            parts.append(
                f"{lead_prefix} featuring a model wearing the exact {garment_name} ({fit_desc}) from the reference image{default_env}."
            )

    if has_garment and validated.get("lock_garment_detail", True):
        parts.append(
            "Strictly preserve the garment's exact color shade, collar cut, fabric texture, seams, bows or ruching, and any printed text or graphic without warping or inventing extra logos."
        )

    if has_preset_dir:
        parts.append(validated["preset_prompt"])

    if validated.get("prompt"):
        parts.append(f"Garment and styling details: {validated['prompt']}")

    if style_mode == "flatlay":
        parts.append(
            "Only natural hands visible moving calmly over the garment; realistic skin texture and natural fabric folds."
        )
    elif style_mode == "mirror":
        parts.append(
            "Natural unposed everyday expression: relaxed subtle closed-lip expression, eyes glancing naturally at her phone screen in the mirror instead of staring fixedly into the lens, natural blinking, realistic skin texture. "
            "Strict prop continuity: one hand maintains a continuous, unbroken grip on the exact same smartphone throughout the entire clip without ever dropping, disappearing, morphing, or switching hands, turning no more than a gentle 35-degree angle while keeping the phone clearly visible."
        )
    else:
        parts.append(
            "Natural unposed everyday expression: relaxed subtle closed-lip expression, eyes glancing casually near or slightly off the camera lens, natural blinking, realistic skin texture. "
            "Both hands remain completely free and empty (never holding a smartphone) to gesture or smooth the garment naturally."
        )

    parts.append(
        f"Camera: {camera_desc}. Lighting: {lighting_desc}. Shot on 24mm smartphone camera with deep depth of field keeping the background sharp and natural, realistic fabric folds and gravity physics."
    )

    if validated.get("single_shot", True):
        if camera_move in STATIONARY_CAMERA_MOVES:
            parts.append("In a single continuous unbroken stationary tripod shot, no scene cuts.")
        else:
            parts.append("In a single continuous unbroken smartphone shot, no scene cuts.")

    parts.append(audio_desc)

    neg = validated.get("negative_prompt") or (
        "No studio backdrop, no softbox lamps or lighting stands, no cinematic bokeh, no glossy CGI plastic skin, "
        "no frozen open-mouth smile staring into the lens, no commercial TV mannequin pose, no warped hands, "
        "no distorted logos or text, no watermarks."
    )
    if style_mode in ("direct", "seated"):
        neg = f"{neg.rstrip('. ')}, no mirror frame, no mirror reflection, no phone in hand, no smartphone appearing or disappearing."
    elif style_mode == "flatlay":
        neg = f"{neg.rstrip('. ')}, no mirror frame, no mirror reflection, no phone in hand, no face, no full body."
    elif style_mode == "mirror":
        neg = f"{neg.rstrip('. ')}, no disappearing or teleporting phone, no extra phone, no mutated fingers on phone."
    parts.append(f"Avoid: {neg}")

    return " ".join(p.strip() for p in parts if p and p.strip())


def _http_json_request(
    url: str,
    method: str = "GET",
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 90,
) -> tuple[int, dict, dict]:
    """Executes an HTTP JSON request using urllib and returns (status, resp_headers_lower, parsed_json)."""
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)

    body_bytes = None
    if payload is not None:
        body_bytes = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    req = urllib.request.Request(url, data=body_bytes, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            data = json.loads(raw) if raw.strip() else {}
            return resp.status, resp_headers, data
    except urllib.error.HTTPError as exc:
        err_raw = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        try:
            err_json = json.loads(err_raw)
            msg = err_json.get("error", {}).get("message") if isinstance(err_json, dict) else err_raw
        except json.JSONDecodeError:
            msg = err_raw
        raise RuntimeError(f"HTTP {exc.code}: {sanitize_secret_text(msg or str(exc))}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Lỗi kết nối mạng: {sanitize_secret_text(str(exc.reason))}") from exc


def _http_binary_request(
    url: str,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 180,
) -> tuple[int, dict, bytes]:
    """Executes a binary HTTP request (file upload or MP4 download) with redirect support."""
    req_headers = dict(headers or {})
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, resp_headers, resp.read()
    except urllib.error.HTTPError as exc:
        err_raw = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        raise RuntimeError(f"HTTP {exc.code}: {sanitize_secret_text(err_raw)}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Lỗi kết nối mạng: {sanitize_secret_text(str(exc.reason))}") from exc


def build_gemini_headers(auth: dict) -> dict[str, str]:
    """Builds authentication headers for generativelanguage.googleapis.com."""
    mode = auth.get("auth_mode")
    has_oauth_creds = bool(auth.get("access_token") or auth.get("refresh_token") or auth.get("use_gcloud_cli"))
    if mode == "gcloud_oauth" or (not auth.get("api_key") and has_oauth_creds):
        token = get_valid_oauth_access_token(auth)
        headers = {"Authorization": f"Bearer {token}"}
        if auth.get("project_id"):
            headers["x-goog-user-project"] = auth["project_id"]
        return headers
    if auth.get("api_key"):
        return {"x-goog-api-key": auth["api_key"]}
    raise RuntimeError("Chưa kết nối tài khoản Google Flow (thiếu Gemini API Key hoặc OAuth Token).")


def build_vertex_headers(auth: dict) -> dict[str, str]:
    """Builds OAuth2 headers for Vertex AI aiplatform.googleapis.com."""
    token = get_valid_oauth_access_token(auth)
    if not auth.get("project_id"):
        raise RuntimeError("Vertex AI yêu cầu Project ID (Google Cloud).")
    return {"Authorization": f"Bearer {token}"}


def upload_gemini_file(img_obj: dict, auth: dict, display_name: str) -> tuple[str, str]:
    """Uploads an image via Gemini Files API resumable upload and polls until ACTIVE."""
    auth_headers = build_gemini_headers(auth)
    raw_bytes = img_obj["bytes"]
    mime_type = img_obj["mime_type"]

    start_headers = {
        **auth_headers,
        "X-Goog-Upload-Protocol": "resumable",
        "X-Goog-Upload-Command": "start",
        "X-Goog-Upload-Header-Content-Length": str(len(raw_bytes)),
        "X-Goog-Upload-Header-Content-Type": mime_type,
        "Content-Type": "application/json",
    }
    _, resp_headers, _ = _http_json_request(
        "https://generativelanguage.googleapis.com/upload/v1beta/files",
        method="POST",
        payload={"file": {"display_name": display_name}},
        headers=start_headers,
        timeout=60,
    )
    upload_url = resp_headers.get("x-goog-upload-url")
    if not upload_url:
        raise RuntimeError("Gemini Files API không trả về x-goog-upload-url.")

    fin_headers = {
        "Content-Length": str(len(raw_bytes)),
        "X-Goog-Upload-Offset": "0",
        "X-Goog-Upload-Command": "upload, finalize",
    }
    _, _, fin_raw = _http_binary_request(upload_url, method="POST", data=raw_bytes, headers=fin_headers, timeout=120)
    file_resp = json.loads(fin_raw.decode("utf-8", errors="replace"))
    file_meta = file_resp.get("file", file_resp)
    file_name = file_meta.get("name")
    file_uri = file_meta.get("uri")
    state = file_meta.get("state")

    deadline = time.time() + 120
    while state != "ACTIVE" and time.time() < deadline:
        if state == "FAILED":
            raise RuntimeError(f"Xử lý tệp '{display_name}' thất bại trên Google Files API.")
        time.sleep(2)
        _, _, status_json = _http_json_request(
            f"https://generativelanguage.googleapis.com/v1beta/{file_name}",
            method="GET",
            headers=auth_headers,
            timeout=30,
        )
        file_meta = status_json.get("file", status_json)
        state = file_meta.get("state")
        file_uri = file_meta.get("uri") or file_uri

    if not file_uri:
        raise RuntimeError("Không nhận được URI tệp sau khi upload lên Google Files API.")
    match = re.search(r"files/([A-Za-z0-9_\-]+)", file_uri)
    if match:
        file_uri = f"https://generativelanguage.googleapis.com/files/{match.group(1)}"
    return file_uri, mime_type


def extract_interaction_media(interaction: dict, target_type: str) -> dict | None:
    """Extracts generated image or video object from Interactions API response."""
    if target_type == "video" and isinstance(interaction.get("output_video"), dict):
        return interaction["output_video"]
    if target_type == "image" and isinstance(interaction.get("output_image"), dict):
        return interaction["output_image"]

    steps = interaction.get("steps") or []
    for step in reversed(steps):
        if not isinstance(step, dict):
            continue
        if step.get("type") not in ("model_output", None):
            continue
        for item in reversed(step.get("content") or []):
            if isinstance(item, dict) and item.get("type") == target_type:
                return item
    outputs = interaction.get("outputs") or []
    for item in reversed(outputs):
        if isinstance(item, dict) and item.get("type") == target_type:
            return item
    return None


def extract_interaction_text(interaction: dict) -> str:
    """Extracts concatenated text output from an Interactions API response."""
    if isinstance(interaction.get("output_text"), str) and interaction["output_text"].strip():
        return interaction["output_text"].strip()

    chunks: list[str] = []
    for step in interaction.get("steps") or []:
        if not isinstance(step, dict):
            continue
        if step.get("type") not in ("model_output", None):
            continue
        for item in step.get("content") or []:
            if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                chunks.append(item["text"])
    return "\n".join(chunks).strip()


def run_garment_vision_analysis(payload: dict, auth: dict) -> dict:
    """Inspects uploaded face/garment/scene images with Free-Tier Gemini vision and builds a Flow prompt."""
    if not isinstance(payload, dict):
        raise ValueError("Payload JSON không hợp lệ.")

    face_img = validate_image_payload(payload.get("face_image"), "Ảnh khuôn mặt", required=False)
    garment_img = validate_image_payload(payload.get("garment_image"), "Ảnh mẫu áo", required=False)
    scene_img = validate_image_payload(payload.get("scene_image"), "Ảnh bối cảnh", required=False)

    if not face_img and not garment_img and not scene_img:
        raise ValueError("Vui lòng tải lên ít nhất Ảnh mẫu áo (hoặc Ảnh khuôn mặt) để AI phân tích.")

    if auth.get("api_key"):
        headers = {"x-goog-api-key": auth["api_key"], "Api-Revision": "2026-05-20"}
    else:
        headers = {**build_gemini_headers(auth), "Api-Revision": "2026-05-20"}

    input_parts: list[dict] = []
    image_roles: list[str] = []
    idx = 1
    if face_img:
        input_parts.append({"type": "image", "data": face_img["base64"], "mime_type": face_img["mime_type"]})
        image_roles.append(f"Image {idx} = Face / model identity reference")
        idx += 1
    if garment_img:
        input_parts.append({"type": "image", "data": garment_img["base64"], "mime_type": garment_img["mime_type"]})
        image_roles.append(f"Image {idx} = Apparel / shirt product reference")
        idx += 1
    if scene_img:
        input_parts.append({"type": "image", "data": scene_img["base64"], "mime_type": scene_img["mime_type"]})
        image_roles.append(f"Image {idx} = Background / environment reference")

    user_note = str(payload.get("prompt") or "").strip()

    analysis_prompt = (
        "You are a fashion e-commerce apparel analyst extracting pure garment details from product/model photos for Google Flow (Ingredients to Video).\n"
        f"Uploaded image mapping: {'; '.join(image_roles)}.\n"
        "Inspect ONLY the apparel and person styling carefully and return ONLY valid JSON matching the schema:\n"
        "1. `garment_category`: pick the closest from [tshirt, polo, shirt, hoodie, jacket, dress].\n"
        "2. `garment_fit`: pick the closest from [oversize, regular, slim, croptop].\n"
        "3. `garment_summary_vi`: 1-2 concise Vietnamese sentences summarizing what you actually see on the shirt/outfit "
        "(exact color, fabric texture, collar, sleeve length, bows/ruching, visible print/logo text or plain surface) and model.\n"
        "4. `action_and_garment_prompt_en`: a natural English garment-and-styling description (40-75 words) covering:\n"
        "   - Exact visible garment fabric texture (e.g., ribbed knit, soft cotton, fleece), exact color shade, neckline/collar, sleeve cut, ruching/bows/buttons, and exact visible print/text (never invent logos not present in the image; if plain, state solid unprinted fabric), plus suggested matching casual bottoms and footwear.\n"
        "   - Subtle garment-focused fit cues (how the collar sits, how the waist ruching drapes, cuff and hem line).\n"
        f"{f'   - Incorporate user styling note if relevant: ({user_note}).\n' if user_note else ''}"
        "STRICTLY FORBIDDEN in `action_and_garment_prompt_en`: DO NOT mention any mirror, apartment hallway, room, cafe, street, elevator, tripod, camera angle, or holding a phone/smartphone in hand (those filming parameters are controlled separately by the user's selected video preset). "
        "Also FORBIDDEN: 'studio backdrop', 'softbox', 'commercial showcase', 'cinematic bokeh', 'smiles warmly at the camera', 'glamorous TV pose', or deprecated tags like <IMAGE_REF_1>."
    )
    input_parts.append({"type": "text", "text": analysis_prompt})

    schema = {
        "type": "object",
        "properties": {
            "garment_category": {"type": "string", "enum": list(GARMENT_CATEGORIES.keys())},
            "garment_fit": {"type": "string", "enum": list(GARMENT_FITS.keys())},
            "garment_summary_vi": {"type": "string"},
            "action_and_garment_prompt_en": {"type": "string"},
        },
        "required": [
            "garment_category",
            "garment_fit",
            "garment_summary_vi",
            "action_and_garment_prompt_en",
        ],
    }

    last_err: Exception | None = None
    parsed: dict | None = None
    used_model = VISION_PROMPT_MODELS[0]

    for idx_model, candidate in enumerate(VISION_PROMPT_MODELS):
        max_attempts = 3 if idx_model == 0 else 2
        backoff_delays = (1.2, 2.5) if idx_model == 0 else (1.0,)
        req_payload: dict = {
            "model": candidate,
            "input": input_parts,
        }
        if not candidate.startswith("gemma-"):
            req_payload["response_format"] = {
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            }

        for attempt in range(max_attempts):
            try:
                _, _, resp = _http_json_request(
                    "https://generativelanguage.googleapis.com/v1beta/interactions",
                    method="POST",
                    payload=req_payload,
                    headers=headers,
                    timeout=60,
                )
                raw_text = extract_interaction_text(resp)
                if not raw_text:
                    raise RuntimeError(f"Model {candidate} trả về kết quả rỗng.")
                cleaned_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.IGNORECASE)
                try:
                    obj = json.loads(cleaned_json)
                except json.JSONDecodeError:
                    brace_match = re.search(r"\{[\s\S]*\}", cleaned_json)
                    if not brace_match:
                        raise
                    obj = json.loads(brace_match.group(0))
                if not isinstance(obj, dict) or not obj.get("action_and_garment_prompt_en"):
                    raise RuntimeError(f"Model {candidate} trả về JSON thiếu trường bắt buộc.")
                parsed = obj
                used_model = candidate
                break
            except Exception as exc:
                last_err = exc
                if _is_transient_overload_error(exc) and attempt + 1 < max_attempts:
                    delay = backoff_delays[min(attempt, len(backoff_delays) - 1)] * VISION_RETRY_BACKOFF_BASE
                    if delay > 0:
                        time.sleep(delay)
                    continue
                break
        if parsed is not None:
            break

    if parsed is None:
        if last_err is not None:
            raise last_err
        raise RuntimeError("Không thể phân tích ảnh bằng AI Vision.")

    cat = parsed.get("garment_category")
    if cat not in GARMENT_CATEGORIES:
        cat = str(payload.get("garment_category") or "tshirt")
    fit = parsed.get("garment_fit")
    if fit not in GARMENT_FITS:
        fit = str(payload.get("garment_fit") or "regular")

    action_prompt = str(parsed.get("action_and_garment_prompt_en") or "").strip()
    summary_vi = str(parsed.get("garment_summary_vi") or "").strip()

    merged_payload = {
        **payload,
        "garment_category": cat,
        "garment_fit": fit,
        "prompt": action_prompt,
    }
    validated = validate_job_request(merged_payload)
    full_flow_prompt = compose_affiliate_prompt(
        validated, tryon_first_frame=(validated["pipeline_mode"] == "tryon_i2v")
    )

    return {
        "ok": True,
        "used_model": used_model,
        "garment_category": cat,
        "garment_fit": fit,
        "garment_summary_vi": summary_vi,
        "action_prompt": action_prompt,
        "full_flow_prompt": full_flow_prompt,
    }


def run_tryon_first_frame(validated: dict, auth: dict, job_id: str, log_cb) -> dict:
    """Generates a composite Virtual Try-On first frame using Nano Banana 2.1."""
    log_cb("Đang tạo ảnh ghép mẫu mặc áo chuẩn form bằng Nano Banana 2.1...")
    headers = build_gemini_headers(auth)

    input_parts: list[dict] = []
    face_img = validated.get("face_image")
    garment_img = validated.get("garment_image")
    scene_img = validated.get("scene_image")

    if face_img:
        input_parts.append({"type": "image", "data": face_img["base64"], "mime_type": face_img["mime_type"]})
    if garment_img:
        input_parts.append({"type": "image", "data": garment_img["base64"], "mime_type": garment_img["mime_type"]})
    if scene_img:
        input_parts.append({"type": "image", "data": scene_img["base64"], "mime_type": scene_img["mime_type"]})

    garment_name = GARMENT_CATEGORIES.get(validated["garment_category"], "garment")
    fit_desc = GARMENT_FITS.get(validated["garment_fit"], "natural fit")
    lighting_desc = LIGHTING_STYLES.get(validated["lighting"], LIGHTING_STYLES["apartment_daylight"])

    tryon_prompt = (
        f"Raw unedited iPhone 15 Pro full-body mirror selfie photo in {validated['aspect_ratio']} aspect ratio. "
        f"Dress the exact person from the first image (preserving exact face, hair, skin tone, and body proportions, holding a white smartphone in one hand near her cheek and glancing naturally at her phone screen with a subtle closed-lip expression) "
        f"in the exact {garment_name} ({fit_desc}) from the second image, keeping exact fabric color, collar, seams, bows/ruching, and printed graphics/logo intact, paired with simple everyday casual trousers and sneakers. "
        f"{'Place the person naturally in the background environment from the third image.' if scene_img else 'Captured inside a bright everyday Vietnamese apartment hallway in a rounded brass-framed full-length standing mirror with beige wood doors and glossy grey floor tiles.'} "
        f"Lighting: {lighting_desc}. Deep depth of field 24mm smartphone lens, head-to-toe framing suitable as the opening frame of a realistic TikTok UGC clip."
    )
    input_parts.append({"type": "text", "text": tryon_prompt})

    _, _, resp = _http_json_request(
        "https://generativelanguage.googleapis.com/v1beta/interactions",
        method="POST",
        payload={
            "model": validated.get("tryon_model", TRYON_MODEL),
            "input": input_parts,
            "response_format": {"type": "image"},
        },
        headers={**headers, "Api-Revision": "2026-05-20"},
        timeout=180,
    )
    img_part = extract_interaction_media(resp, "image")
    if not img_part or not img_part.get("data"):
        raise RuntimeError("Nano Banana 2.1 không trả về ảnh ghép Try-On.")

    raw_bytes = base64.b64decode(img_part["data"])
    mime_type = img_part.get("mime_type") or "image/png"
    ext = ".jpg" if "jpeg" in mime_type else ".png"
    ensure_outputs_dir()
    out_name = f"tryon_{job_id}{ext}"
    (OUTPUTS_DIR / out_name).write_bytes(raw_bytes)
    log_cb(f"Đã tạo ảnh ghép Try-On: {out_name}")

    return {
        "mime_type": mime_type,
        "bytes": raw_bytes,
        "base64": img_part["data"],
        "name": out_name,
        "url": f"/outputs/{out_name}",
    }


def download_gemini_uri(uri: str, auth: dict) -> bytes:
    """Downloads generated video bytes from a Gemini File URI using auth headers."""
    headers = build_gemini_headers(auth)
    download_url = uri
    if "generativelanguage.googleapis.com" in uri and ":download" not in uri and "alt=media" not in uri:
        sep = "&" if "?" in uri else "?"
        download_url = f"{uri}{sep}alt=media"
    try:
        _, _, data = _http_binary_request(download_url, method="GET", headers=headers, timeout=300)
    except RuntimeError as exc:
        if auth.get("api_key") and any(code in str(exc) for code in ("HTTP 400", "HTTP 401", "HTTP 403")):
            sep = "&" if "?" in download_url else "?"
            key_url = f"{download_url}{sep}key={urllib.parse.quote(auth['api_key'])}"
            _, _, data = _http_binary_request(key_url, method="GET", timeout=300)
        else:
            raise
    if not data or len(data) < 1024:
        raise RuntimeError("Tệp video tải về từ Google quá nhỏ hoặc bị rỗng.")
    return data


def wait_for_gemini_file_active(
    file_id: str,
    auth: dict,
    cancel_evt: threading.Event,
    log_cb,
    max_wait_sec: int = 300,
) -> None:
    """Polls Google Files API until a generated video file transitions to ACTIVE."""
    headers = build_gemini_headers(auth)
    deadline = time.time() + max_wait_sec
    while time.time() < deadline:
        if cancel_evt.is_set():
            raise RuntimeError("Tác vụ đã bị hủy bởi người dùng.")
        _, _, status_json = _http_json_request(
            f"https://generativelanguage.googleapis.com/v1beta/files/{file_id}",
            method="GET",
            headers=headers,
            timeout=30,
        )
        file_meta = status_json.get("file", status_json)
        state = file_meta.get("state")
        if state == "ACTIVE":
            return
        if state == "FAILED":
            raise RuntimeError("Xử lý tệp video đầu ra trên Google Files API thất bại.")
        log_cb(f"Đang hoàn tất đóng gói file MP4 trên Google Files ({state or 'PROCESSING'})...")
        time.sleep(4)
    raise RuntimeError("Hết thời gian chờ Google Files API hoàn tất file video.")


def run_omni_video(
    validated: dict,
    auth: dict,
    prompt_text: str,
    tryon_img: dict | None,
    cancel_evt: threading.Event,
    log_cb,
) -> tuple[bytes, str | None]:
    """Executes video generation or extension using Gemini Omni 1.2 Flash Interactions API."""
    if auth.get("api_key"):
        headers = {"x-goog-api-key": auth["api_key"], "Api-Revision": "2026-05-20"}
    else:
        headers = {**build_gemini_headers(auth), "Api-Revision": "2026-05-20"}
    input_parts: list[dict] = []

    if validated.get("extend_from_interaction_id"):
        log_cb("Đang gửi lệnh nối dài video (+Omni Extend)...")
        input_parts.append({"type": "text", "text": prompt_text})
    else:
        images_to_pass: list[tuple[str, dict]] = []
        if tryon_img is not None:
            images_to_pass.append(("tryon_first_frame", tryon_img))
            if validated.get("garment_image"):
                images_to_pass.append(("garment_reference", validated["garment_image"]))
        else:
            if validated.get("face_image"):
                images_to_pass.append(("face_reference", validated["face_image"]))
            if validated.get("garment_image"):
                images_to_pass.append(("garment_reference", validated["garment_image"]))
            if validated.get("scene_image"):
                images_to_pass.append(("scene_reference", validated["scene_image"]))

        total_img_bytes = sum(len(img_obj["bytes"]) for _, img_obj in images_to_pass)
        if total_img_bytes <= 10 * 1024 * 1024:
            for _label, img_obj in images_to_pass:
                input_parts.append(
                    {"type": "image", "data": img_obj["base64"], "mime_type": img_obj["mime_type"]}
                )
        else:
            for idx, (label, img_obj) in enumerate(images_to_pass, start=1):
                if cancel_evt.is_set():
                    raise RuntimeError("Tác vụ đã bị hủy.")
                log_cb(f"Đang tải ảnh lớn lên Google Files API ({idx}/{len(images_to_pass)}: {label})...")
                uri, mime = upload_gemini_file(img_obj, auth, f"{label}_{uuid.uuid4().hex[:6]}")
                input_parts.append({"type": "image", "uri": uri, "mime_type": mime})

        input_parts.append({"type": "text", "text": prompt_text})

    response_format: dict = {
        "type": "video",
        "delivery": "uri",
        "duration": f"{validated['duration']}s",
        "resolution": validated["resolution"],
    }
    if not validated.get("extend_from_interaction_id"):
        response_format["aspect_ratio"] = validated["aspect_ratio"]

    body: dict = {
        "model": validated["model"],
        "input": input_parts,
        "response_format": response_format,
    }
    if validated.get("extend_from_interaction_id"):
        body["previous_interaction_id"] = validated["extend_from_interaction_id"]

    timeout_sec = 900 if validated["resolution"] == "4k" else 600
    log_cb(f"Đang gửi yêu cầu tới {validated['model']} ({validated['resolution']}, {validated['duration']}s)...")
    _, _, interaction = _http_json_request(
        "https://generativelanguage.googleapis.com/v1beta/interactions",
        method="POST",
        payload=body,
        headers=headers,
        timeout=timeout_sec,
    )

    interaction_id = interaction.get("id")
    status = interaction.get("status", "completed")
    deadline = time.time() + timeout_sec

    while status in ("in_progress", "queued") and interaction_id:
        if cancel_evt.is_set():
            raise RuntimeError("Tác vụ đã bị hủy bởi người dùng.")
        if time.time() > deadline:
            raise RuntimeError("Hết thời gian chờ Google Flow render video.")
        log_cb(f"Google Flow đang render ({status})...")
        time.sleep(5)
        _, _, interaction = _http_json_request(
            f"https://generativelanguage.googleapis.com/v1beta/interactions/{interaction_id}",
            method="GET",
            headers=headers,
            timeout=60,
        )
        status = interaction.get("status", "")

    if status in ("failed", "cancelled", "incomplete"):
        err_detail = interaction.get("error") or status
        raise RuntimeError(f"Render thất bại ({status}): {sanitize_secret_text(str(err_detail))}")

    video_part = extract_interaction_media(interaction, "video")
    if not video_part:
        raise RuntimeError("Google Flow hoàn tất nhưng không trả về video trong phản hồi.")

    if video_part.get("data"):
        return base64.b64decode(video_part["data"]), interaction_id

    raw_uri = video_part.get("uri") or ""
    if not raw_uri:
        raise RuntimeError("Google Flow hoàn tất nhưng không trả về video URI hoặc dữ liệu video.")

    match = re.search(r"files/([A-Za-z0-9_\-]+)", raw_uri)
    if match:
        file_id = match.group(1)
        wait_for_gemini_file_active(file_id, auth, cancel_evt, log_cb)
        download_url = f"https://generativelanguage.googleapis.com/v1beta/files/{file_id}:download?alt=media"
    else:
        download_url = raw_uri

    log_cb("Đang tải video MP4 hoàn chỉnh từ Google...")
    mp4_bytes = download_gemini_uri(download_url, auth)
    return mp4_bytes, interaction_id


def run_veo_video(
    validated: dict,
    auth: dict,
    prompt_text: str,
    tryon_img: dict | None,
    cancel_evt: threading.Event,
    log_cb,
) -> tuple[bytes, None]:
    """Executes video generation via Veo 3.1 predictLongRunning (Gemini API or Vertex AI)."""
    use_vertex = bool(auth.get("use_vertex") and auth.get("project_id"))
    model = validated["model"]

    instance: dict = {"prompt": prompt_text}
    if tryon_img is not None:
        instance["image"] = {
            "bytesBase64Encoded": tryon_img["base64"],
            "mimeType": tryon_img["mime_type"],
        }
    else:
        refs = []
        for img_obj in (validated.get("face_image"), validated.get("garment_image"), validated.get("scene_image")):
            if img_obj is not None:
                refs.append(
                    {
                        "referenceType": "asset",
                        "image": {
                            "bytesBase64Encoded": img_obj["base64"],
                            "mimeType": img_obj["mime_type"],
                        },
                    }
                )
        if refs:
            instance["referenceImages"] = refs[:3]

    params: dict = {
        "aspectRatio": validated["aspect_ratio"],
        "resolution": validated["resolution"],
        "durationSeconds": int(validated["duration"]),
        "sampleCount": 1,
    }
    if validated.get("seed") is not None:
        params["seed"] = validated["seed"]

    payload = {"instances": [instance], "parameters": params}

    if use_vertex:
        headers = build_vertex_headers(auth)
        project = auth["project_id"]
        loc = auth.get("location") or "us-central1"
        base_model_url = (
            f"https://{loc}-aiplatform.googleapis.com/v1/projects/{project}/locations/{loc}"
            f"/publishers/google/models/{model}"
        )
        start_url = f"{base_model_url}:predictLongRunning"
        poll_url = f"{base_model_url}:fetchPredictOperation"
    else:
        headers = build_gemini_headers(auth)
        start_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:predictLongRunning"
        poll_url = ""

    log_cb(f"Đang gửi lệnh Veo 3.1 ({model}, {validated['resolution']}, {validated['duration']}s)...")
    _, _, op_resp = _http_json_request(start_url, method="POST", payload=payload, headers=headers, timeout=120)
    op_name = op_resp.get("name")
    if not op_name:
        raise RuntimeError("Veo 3.1 không trả về operation name.")

    deadline = time.time() + (900 if validated["resolution"] == "4k" else 600)
    done = bool(op_resp.get("done"))
    current = op_resp

    while not done:
        if cancel_evt.is_set():
            raise RuntimeError("Tác vụ đã bị hủy bởi người dùng.")
        if time.time() > deadline:
            raise RuntimeError("Hết thời gian chờ Veo 3.1 render video.")
        log_cb("Veo 3.1 đang render khung hình & âm thanh...")
        time.sleep(8)
        if use_vertex:
            _, _, current = _http_json_request(
                poll_url,
                method="POST",
                payload={"operationName": op_name},
                headers=headers,
                timeout=60,
            )
        else:
            _, _, current = _http_json_request(
                f"https://generativelanguage.googleapis.com/v1beta/{op_name}",
                method="GET",
                headers=headers,
                timeout=60,
            )
        done = bool(current.get("done"))

    if current.get("error"):
        raise RuntimeError(f"Veo 3.1 báo lỗi: {sanitize_secret_text(json.dumps(current['error'], ensure_ascii=False))}")

    resp_block = current.get("response") or {}
    videos = resp_block.get("videos") or []
    if videos and isinstance(videos[0], dict) and videos[0].get("bytesBase64Encoded"):
        return base64.b64decode(videos[0]["bytesBase64Encoded"]), None

    samples = (resp_block.get("generateVideoResponse") or {}).get("generatedSamples") or []
    if samples and isinstance(samples[0], dict):
        vid_uri = (samples[0].get("video") or {}).get("uri")
        if vid_uri:
            log_cb("Đang tải video MP4 hoàn chỉnh từ Veo 3.1...")
            return download_gemini_uri(vid_uri, auth), None

    raise RuntimeError("Veo 3.1 hoàn tất nhưng không tìm thấy dữ liệu video đầu ra.")


def load_history() -> list[dict]:
    if HISTORY_FILE.exists():
        try:
            data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except (OSError, json.JSONDecodeError):
            return []
    return []


def append_history(entry: dict) -> None:
    ensure_outputs_dir()
    with _STATE_LOCK:
        items = load_history()
        items.insert(0, entry)
        items = items[:60]
        HISTORY_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def delete_history_item(item_id: str) -> bool:
    with _STATE_LOCK:
        items = load_history()
        kept = []
        removed = None
        for item in items:
            if item.get("id") == item_id:
                removed = item
            else:
                kept.append(item)
        if removed is None:
            return False
        ensure_outputs_dir()
        HISTORY_FILE.write_text(json.dumps(kept, ensure_ascii=False, indent=2), encoding="utf-8")

    for url_key in ("video_url", "tryon_url"):
        rel = (removed or {}).get(url_key) or ""
        if rel.startswith("/outputs/"):
            target = (OUTPUTS_DIR / Path(rel).name).resolve()
            if target.parent == OUTPUTS_DIR.resolve() and target.exists():
                try:
                    target.unlink()
                except OSError:
                    pass
    return True


def _update_job(job_id: str, **fields) -> None:
    with _STATE_LOCK:
        job = _JOBS.get(job_id)
        if job:
            job.update(fields)


def _append_job_log(job_id: str, msg: str) -> None:
    stamp = time.strftime("%H:%M:%S")
    with _STATE_LOCK:
        job = _JOBS.get(job_id)
        if job:
            job["logs"].append(f"[{stamp}] {msg}")
            job["logs"] = job["logs"][-40:]
            job["message"] = msg


def execute_video_job(job_id: str, validated: dict, auth: dict) -> None:
    """Background worker executing one or more video generations for a job."""
    cancel_evt = _JOB_CANCEL_FLAGS[job_id]
    try:
        ensure_outputs_dir()
        _update_job(job_id, status="running")

        tryon_img = None
        tryon_url = None
        if validated["pipeline_mode"] == "tryon_i2v" and not validated.get("extend_from_interaction_id"):
            tryon_img = run_tryon_first_frame(validated, auth, job_id, lambda m: _append_job_log(job_id, m))
            tryon_url = tryon_img["url"]
            _update_job(job_id, tryon_url=tryon_url)

        if validated["family"] == "veo" and not (auth.get("use_vertex") and auth.get("project_id")):
            _append_job_log(
                job_id,
                "API Key hiện tại chạy trên Gemini API (đã hợp nhất Veo sang Omni Flash 1.2) → tự động render bằng gemini-omni-1.2-flash giữ nguyên thông số.",
            )
            validated = {**validated, "model": "gemini-omni-1.2-flash", "family": "omni"}
            _update_job(job_id, model="gemini-omni-1.2-flash")

        prompt_text = compose_affiliate_prompt(validated, tryon_first_frame=(tryon_img is not None))
        _update_job(job_id, composed_prompt=prompt_text)

        outputs: list[dict] = []
        total = validated["batch_count"]
        for idx in range(1, total + 1):
            if cancel_evt.is_set():
                raise RuntimeError("Tác vụ đã bị hủy.")
            _append_job_log(job_id, f"Bắt đầu tạo video {idx}/{total}...")

            if validated["family"] == "omni":
                mp4_bytes, interaction_id = run_omni_video(
                    validated, auth, prompt_text, tryon_img, cancel_evt, lambda m: _append_job_log(job_id, m)
                )
            else:
                mp4_bytes, interaction_id = run_veo_video(
                    validated, auth, prompt_text, tryon_img, cancel_evt, lambda m: _append_job_log(job_id, m)
                )

            filename = f"flow_{job_id}_{idx}.mp4"
            out_path = OUTPUTS_DIR / filename
            out_path.write_bytes(mp4_bytes)
            video_url = f"/outputs/{filename}"

            record = {
                "id": f"{job_id}_{idx}",
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "model": validated["model"],
                "family": validated["family"],
                "aspect_ratio": validated["aspect_ratio"],
                "resolution": validated["resolution"],
                "duration": validated["duration"],
                "preset_id": validated["preset_id"],
                "pipeline_mode": validated["pipeline_mode"],
                "prompt": prompt_text,
                "video_url": video_url,
                "tryon_url": tryon_url,
                "interaction_id": interaction_id,
                "size_kb": max(1, len(mp4_bytes) // 1024),
            }
            outputs.append(record)
            append_history(record)
            _update_job(job_id, outputs=list(outputs))
            _append_job_log(job_id, f"Hoàn tất video {idx}/{total}: {filename}")

        _update_job(job_id, status="completed", message="Tạo video thành công!")
    except Exception as exc:
        err_msg = format_api_error(exc)
        _append_job_log(job_id, f"Lỗi: {err_msg}")
        _update_job(
            job_id,
            status="cancelled" if cancel_evt.is_set() else "failed",
            error=err_msg,
        )


def verify_google_connection(auth_override: dict | None = None) -> dict:
    """Performs a real non-destructive check against Google APIs with the supplied/configured auth."""
    auth = resolve_auth(auth_override)
    if auth.get("use_vertex") and auth.get("project_id"):
        headers = build_vertex_headers(auth)
        loc = auth.get("location") or "us-central1"
        proj = auth["project_id"]
        url = f"https://{loc}-aiplatform.googleapis.com/v1/projects/{proj}/locations/{loc}/endpoints"
        _http_json_request(url, method="GET", headers=headers, timeout=20)
        gcloud_info = get_gcloud_info()
        return {
            "ok": True,
            "provider": "Vertex AI OAuth",
            "account": auth.get("oauth_email") or gcloud_info.get("account") or "OAuth Token",
            "project_id": proj,
            "reachable_models": ["veo-3.1-fast-generate-001", "veo-3.1-generate-001", "veo-3.1-lite-generate-001"],
        }

    headers = build_gemini_headers(auth)
    _, _, models_resp = _http_json_request(
        "https://generativelanguage.googleapis.com/v1beta/models?pageSize=100",
        method="GET",
        headers=headers,
        timeout=20,
    )
    listed = {
        (m.get("name") or "").removeprefix("models/")
        for m in (models_resp.get("models") or [])
        if isinstance(m, dict)
    }
    supported = [mid for mid in MODEL_REGISTRY if mid in listed]
    gcloud_info = get_gcloud_info() if auth.get("auth_mode") == "gcloud_oauth" else {}
    return {
        "ok": True,
        "provider": "Google AI Studio / Gemini API",
        "account": auth.get("oauth_email") or gcloud_info.get("account") or ("API Key" if auth.get("api_key") else "OAuth Token"),
        "listed_count": len(listed),
        "reachable_models": supported,
    }


class FlowStudioHandler(BaseHTTPRequestHandler):
    server_version = "FlowAffiliateStudio/1.0"

    def log_message(self, format: str, *args) -> None:
        return

    def _allowed_origin(self) -> str | None:
        origin = self.headers.get("Origin")
        if not origin:
            return None
        parsed = urllib.parse.urlparse(origin)
        if parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost"):
            return origin
        return None

    def _check_mutating_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        if self._allowed_origin():
            return True
        self._send_json(403, {"error": "Blocked cross-origin request."})
        return False

    def _send_json(self, status: int, payload: dict | list, cors_any: bool = False) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if cors_any:
            self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, status: int, html_body: str) -> None:
        raw = html_body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _render_oauth_callback_page(self, ok: bool, message: str, email: str = "") -> str:
        safe_msg = html.escape(message)
        safe_email = html.escape(email)
        payload_js = json.dumps(
            {"type": "flow_oauth_done", "ok": bool(ok), "message": message, "email": email},
            ensure_ascii=False,
        )
        accent = "#10b981" if ok else "#ef4444"
        title = "Đăng nhập Google thành công" if ok else "Đăng nhập Google thất bại"
        return f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <title>{title} · FlowAffiliate Studio</title>
  <style>
    body {{ margin:0; min-height:100vh; display:grid; place-items:center; background:#0b0d10; color:#f3f5f8; font-family:system-ui,sans-serif; padding:20px; }}
    .card {{ max-width:440px; width:100%; background:#12161b; border:1px solid {accent}; border-radius:12px; padding:22px; text-align:center; }}
    h1 {{ margin:0 0 8px; font-size:18px; color:{accent}; }}
    p {{ margin:0 0 14px; font-size:14px; color:#a2adbc; }}
    .btn {{ display:inline-block; padding:9px 16px; border-radius:6px; background:#f59e0b; color:#111317; font-weight:700; text-decoration:none; border:none; cursor:pointer; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>{title}</h1>
    <p>{safe_msg}{f' ({safe_email})' if safe_email else ''}</p>
    <a class="btn" href="/">Quay lại FlowAffiliate Studio</a>
  </div>
  <script>
    (function () {{
      var data = {payload_js};
      try {{
        if (window.opener && !window.opener.closed) {{
          window.opener.postMessage(data, window.location.origin);
        }}
      }} catch (e) {{}}
      if (data.ok && window.opener) {{
        setTimeout(function () {{ window.close(); }}, 900);
      }}
    }})();
  </script>
</body>
</html>"""

    def _read_json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError as exc:
            raise ValueError("Content-Length không hợp lệ.") from exc
        if length <= 0:
            return {}
        if length > 70 * 1024 * 1024:
            raise ValueError("Request body vượt quá giới hạn 70MB.")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"JSON không hợp lệ: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("JSON body phải là object.")
        return data

    def _serve_file(self, file_path: Path, content_type: str) -> None:
        if not file_path.exists() or not file_path.is_file():
            self._send_json(404, {"error": "Không tìm thấy tệp."})
            return

        total_size = file_path.stat().st_size
        range_hdr = self.headers.get("Range")
        if range_hdr and range_hdr.startswith("bytes="):
            spec = range_hdr[6:].split(",")[0].strip()
            start_s, _, end_s = spec.partition("-")
            start = int(start_s) if start_s else 0
            end = int(end_s) if end_s else total_size - 1
            start = max(0, min(start, total_size - 1))
            end = max(start, min(end, total_size - 1))
            chunk_len = end - start + 1

            self.send_response(206)
            self.send_header("Content-Type", content_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{total_size}")
            self.send_header("Content-Length", str(chunk_len))
            self.end_headers()
            with file_path.open("rb") as fh:
                fh.seek(start)
                self.wfile.write(fh.read(chunk_len))
            return

        data = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            self._serve_file(INDEX_FILE, "text/html; charset=utf-8")
            return

        if path.startswith("/outputs/"):
            rel_name = urllib.parse.unquote(path.removeprefix("/outputs/"))
            if "/" in rel_name or "\\" in rel_name or ".." in rel_name or not rel_name:
                self._send_json(400, {"error": "Tên tệp không hợp lệ."})
                return
            target = (OUTPUTS_DIR / rel_name).resolve()
            if target.parent != OUTPUTS_DIR.resolve():
                self._send_json(403, {"error": "Truy cập bị từ chối."})
                return
            mime, _ = mimetypes.guess_type(str(target))
            self._serve_file(target, mime or "application/octet-stream")
            return

        if path == "/api/auth/oauth/callback":
            params = urllib.parse.parse_qs(parsed.query)
            err = (params.get("error") or [""])[0]
            if err:
                desc = (params.get("error_description") or [err])[0]
                self._send_html(400, self._render_oauth_callback_page(False, f"Google từ chối đăng nhập: {desc}"))
                return

            state_tok = (params.get("state") or [""])[0]
            code = (params.get("code") or [""])[0]
            if not state_tok or not code:
                self._send_html(400, self._render_oauth_callback_page(False, "Thiếu mã code hoặc state từ Google OAuth."))
                return

            with _STATE_LOCK:
                pending = _OAUTH_PENDING.pop(state_tok, None)

            if not pending or (time.time() - float(pending.get("created_at") or 0)) > 600:
                self._send_html(400, self._render_oauth_callback_page(False, "Phiên đăng nhập OAuth đã hết hạn hoặc state không hợp lệ. Vui lòng thử lại."))
                return

            try:
                tok = _http_form_request(
                    GOOGLE_OAUTH_TOKEN_URL,
                    {
                        "code": code,
                        "client_id": pending["client_id"],
                        "client_secret": pending["client_secret"],
                        "redirect_uri": pending["redirect_uri"],
                        "code_verifier": pending["code_verifier"],
                        "grant_type": "authorization_code",
                    },
                    timeout=30,
                )
                access_token = str(tok.get("access_token") or "").strip()
                if not access_token:
                    raise RuntimeError("Google OAuth không trả về access_token.")
                refresh_token = str(tok.get("refresh_token") or "").strip()
                expires_in = int(tok.get("expires_in") or 3600)
                expires_at = time.time() + max(60, expires_in)

                _, _, userinfo = _http_json_request(
                    GOOGLE_OAUTH_USERINFO_URL,
                    method="GET",
                    headers={"Authorization": f"Bearer {access_token}"},
                    timeout=20,
                )
                email = str(userinfo.get("email") or "").strip()
                name = str(userinfo.get("name") or "").strip()
                picture = str(userinfo.get("picture") or "").strip()

                updates = {
                    "auth_mode": "gcloud_oauth",
                    "access_token": access_token,
                    "token_expires_at": expires_at,
                    "oauth_email": email,
                    "oauth_name": name,
                    "oauth_picture": picture,
                    "oauth_client_id": pending["client_id"],
                    "oauth_client_secret": pending["client_secret"],
                    "project_id": pending.get("project_id", ""),
                    "location": pending.get("location") or "us-central1",
                    "use_vertex": bool(pending.get("use_vertex", False)),
                }
                if refresh_token:
                    updates["refresh_token"] = refresh_token

                save_auth_fields(updates, persist=bool(pending.get("persist", True)))
                self._send_html(
                    200,
                    self._render_oauth_callback_page(
                        True,
                        "Đã kết nối tài khoản Google của bạn với FlowAffiliate Studio. Cửa sổ này sẽ tự đóng.",
                        email=email,
                    ),
                )
            except Exception as exc:
                err_msg = sanitize_secret_text(str(exc))
                if "401" in err_msg or "invalid_client" in err_msg.lower() or "client secret is invalid" in err_msg.lower():
                    err_msg = (
                        f"{err_msg} — OAuth Client ID và Client Secret không khớp hoặc Client Secret đã cũ/bị điền nhầm. "
                        "Hãy quay lại cửa sổ thiết lập và bấm 'Tải tệp client_secret_*.json' mới nhất từ Google Cloud."
                    )
                self._send_html(
                    400,
                    self._render_oauth_callback_page(False, f"Đổi token Google thất bại: {err_msg}"),
                )
            return

        if path == "/api/health":
            self._send_json(
                200,
                {
                    "ok": True,
                    "service": "FlowAffiliateStudio",
                    "python": sys.version.split()[0],
                    "auth": get_auth_status_summary(),
                },
                cors_any=True,
            )
            return

        if path == "/api/config":
            self._send_json(
                200,
                {
                    "models": MODEL_REGISTRY,
                    "outputs_dir": str(OUTPUTS_DIR),
                    "auth": get_auth_status_summary(),
                },
            )
            return

        if path == "/api/jobs":
            with _STATE_LOCK:
                jobs = list(_JOBS.values())
            jobs.sort(key=lambda j: j.get("created_at", ""), reverse=True)
            self._send_json(200, {"jobs": jobs[:20]})
            return

        if path.startswith("/api/jobs/"):
            job_id = path.removeprefix("/api/jobs/").strip("/")
            with _STATE_LOCK:
                job = _JOBS.get(job_id)
            if not job:
                self._send_json(404, {"error": "Không tìm thấy tác vụ."})
                return
            self._send_json(200, job)
            return

        if path == "/api/history":
            self._send_json(200, {"items": load_history()})
            return

        self._send_json(404, {"error": "Endpoint không tồn tại."})

    def do_POST(self) -> None:
        if not self._check_mutating_origin():
            return
        path = urllib.parse.urlparse(self.path).path

        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
            return

        if path == "/api/auth/oauth/parse-json":
            try:
                parsed_client = parse_google_oauth_client_json(str(body.get("json_text") or ""))
                auth_summary = get_auth_status_summary()
                if body.get("save", True):
                    current = resolve_auth()
                    with _STATE_LOCK:
                        _OAUTH_PENDING.clear()
                    updates = {
                        "oauth_client_id": parsed_client["client_id"],
                        "oauth_client_secret": parsed_client["client_secret"],
                        "oauth_client_type": parsed_client["client_type"],
                    }
                    if parsed_client["project_id"]:
                        updates["project_id"] = parsed_client["project_id"]
                    clear_keys: set[str] | None = None
                    if current.get("oauth_client_id") and current.get("oauth_client_id") != parsed_client["client_id"]:
                        clear_keys = {
                            "access_token",
                            "refresh_token",
                            "token_expires_at",
                            "oauth_email",
                            "oauth_name",
                            "oauth_picture",
                        }
                    auth_summary = save_auth_fields(
                        updates,
                        persist=bool(body.get("persist", True)),
                        clear_keys=clear_keys,
                    )
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "client_id": parsed_client["client_id"],
                        "client_secret_masked": mask_secret(parsed_client["client_secret"]),
                        "project_id": parsed_client["project_id"],
                        "client_type": parsed_client["client_type"],
                        "redirect_uris": parsed_client["redirect_uris"],
                        "auth": auth_summary,
                    },
                )
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": sanitize_secret_text(str(exc))})
            return

        if path == "/api/auth/oauth/start":
            try:
                current = resolve_auth()
                json_text = str(body.get("client_secret_json") or "").strip()
                parsed_json = parse_google_oauth_client_json(json_text) if json_text else {}

                req_client_id = str(body.get("client_id") or parsed_json.get("client_id") or "").strip()
                req_client_secret = str(body.get("client_secret") or parsed_json.get("client_secret") or "").strip()
                saved_client_id = current.get("oauth_client_id") or ""
                saved_client_secret = current.get("oauth_client_secret") or ""

                if req_client_secret:
                    req_client_secret = validate_oauth_client_secret(req_client_secret)
                if req_client_id and saved_client_id and req_client_id != saved_client_id and not req_client_secret:
                    raise ValueError(
                        "Bạn đã thay đổi OAuth Client ID nhưng chưa cung cấp OAuth Client Secret tương ứng của cùng Client đó. "
                        "Hãy tải lại tệp client_secret_*.json hoặc nhập đủ cả Client ID và Client Secret mới."
                    )
                if req_client_secret and not (req_client_id or saved_client_id):
                    raise ValueError("Đã nhập OAuth Client Secret nhưng thiếu OAuth Client ID tương ứng.")

                client_id = req_client_id or saved_client_id
                client_secret = req_client_secret or saved_client_secret
                project_id = str(body.get("project_id") or parsed_json.get("project_id") or current.get("project_id") or "").strip()
                location = str(body.get("location") or current.get("location") or "us-central1").strip()
                use_vertex = bool(body.get("use_vertex", current.get("use_vertex", False)))
                persist = bool(body.get("persist", True))

                if not client_id or not client_secret:
                    raise ValueError(
                        "Chưa có OAuth Client ID & Client Secret. Hãy tải tệp client_secret_*.json (Desktop app hoặc Web application) từ Google Cloud Console Credentials rồi bấm 'Tải tệp JSON'."
                    )

                client_id = validate_oauth_client_id(client_id)
                client_secret = validate_oauth_client_secret(client_secret)

                switched_client = bool(saved_client_id and client_id != saved_client_id)
                clear_keys: set[str] | None = None
                if switched_client:
                    clear_keys = {
                        "access_token",
                        "refresh_token",
                        "token_expires_at",
                        "oauth_email",
                        "oauth_name",
                        "oauth_picture",
                    }
                updates = {
                    "oauth_client_id": client_id,
                    "oauth_client_secret": client_secret,
                    "project_id": project_id,
                    "location": location,
                    "use_vertex": use_vertex,
                }
                if parsed_json.get("client_type"):
                    updates["oauth_client_type"] = parsed_json["client_type"]
                save_auth_fields(updates, persist=persist, clear_keys=clear_keys)

                verifier, challenge = build_oauth_pkce_pair()
                state_tok = secrets.token_urlsafe(24)
                redirect_uri = f"http://127.0.0.1:{self.server.server_port}/api/auth/oauth/callback"

                now = time.time()
                with _STATE_LOCK:
                    if switched_client:
                        _OAUTH_PENDING.clear()
                    else:
                        stale = [k for k, v in _OAUTH_PENDING.items() if now - float(v.get("created_at") or 0) > 600]
                        for k in stale:
                            _OAUTH_PENDING.pop(k, None)
                    _OAUTH_PENDING[state_tok] = {
                        "client_id": client_id,
                        "client_secret": client_secret,
                        "project_id": project_id,
                        "location": location,
                        "use_vertex": use_vertex,
                        "persist": persist,
                        "redirect_uri": redirect_uri,
                        "code_verifier": verifier,
                        "created_at": now,
                    }

                query = urllib.parse.urlencode(
                    {
                        "client_id": client_id,
                        "redirect_uri": redirect_uri,
                        "response_type": "code",
                        "scope": GOOGLE_OAUTH_SCOPES,
                        "access_type": "offline",
                        "prompt": "consent select_account",
                        "include_granted_scopes": "true",
                        "state": state_tok,
                        "code_challenge": challenge,
                        "code_challenge_method": "S256",
                    }
                )
                auth_url = f"{GOOGLE_OAUTH_AUTH_URL}?{query}"
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "auth_url": auth_url,
                        "redirect_uri": redirect_uri,
                        "state": state_tok,
                    },
                )
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": sanitize_secret_text(str(exc))})
            return

        if path == "/api/auth/oauth/logout":
            current = resolve_auth()
            with _STATE_LOCK:
                _OAUTH_PENDING.clear()
            tok_to_revoke = current.get("refresh_token") or current.get("access_token") or ""
            if tok_to_revoke:
                try:
                    _http_form_request(GOOGLE_OAUTH_REVOKE_URL, {"token": tok_to_revoke}, timeout=10)
                except Exception:
                    pass
            next_mode = "api_key" if current.get("api_key") else "none"
            summary = save_auth_fields(
                {"auth_mode": next_mode, "use_gcloud_cli": False},
                clear_keys={
                    "access_token",
                    "refresh_token",
                    "token_expires_at",
                    "oauth_email",
                    "oauth_name",
                    "oauth_picture",
                },
            )
            self._send_json(200, {"ok": True, "auth": summary})
            return

        if path == "/api/auth/save":
            persist = bool(body.get("persist", True))
            clear = bool(body.get("clear", False))
            if clear:
                with _STATE_LOCK:
                    _SESSION_AUTH.clear()
                    _OAUTH_PENDING.clear()
                if CONFIG_FILE.exists():
                    CONFIG_FILE.unlink()
                self._send_json(200, {"ok": True, "auth": get_auth_status_summary()})
                return

            try:
                current = resolve_auth()
                req_cid = str(body.get("oauth_client_id") or "").strip()
                req_csec = str(body.get("oauth_client_secret") or "").strip()
                if req_csec:
                    req_csec = validate_oauth_client_secret(req_csec)
                if req_cid:
                    req_cid = validate_oauth_client_id(req_cid)
                    if current.get("oauth_client_id") and req_cid != current.get("oauth_client_id") and not req_csec:
                        raise ValueError(
                            "Bạn đã đổi OAuth Client ID nhưng chưa nhập OAuth Client Secret tương ứng. Hãy tải tệp client_secret_*.json hoặc nhập đủ cả hai."
                        )
                if req_csec and not (req_cid or current.get("oauth_client_id")):
                    raise ValueError("Đã nhập OAuth Client Secret nhưng thiếu OAuth Client ID tương ứng.")

                clear_keys: set[str] | None = None
                if req_cid and current.get("oauth_client_id") and req_cid != current.get("oauth_client_id"):
                    clear_keys = {
                        "access_token",
                        "refresh_token",
                        "token_expires_at",
                        "oauth_email",
                        "oauth_name",
                        "oauth_picture",
                    }
                    with _STATE_LOCK:
                        _OAUTH_PENDING.clear()

                clean = {
                    "auth_mode": str(body.get("auth_mode") or "api_key").strip(),
                    "api_key": str(body.get("api_key") or "").strip(),
                    "access_token": str(body.get("access_token") or "").strip(),
                    "oauth_client_id": req_cid,
                    "oauth_client_secret": req_csec,
                    "project_id": str(body.get("project_id") or "").strip(),
                    "location": str(body.get("location") or "us-central1").strip(),
                    "use_vertex": bool(body.get("use_vertex", False)),
                    "use_gcloud_cli": bool(body.get("use_gcloud_cli", False)),
                }
                summary = save_auth_fields(clean, persist=persist, clear_keys=clear_keys)
                self._send_json(200, {"ok": True, "auth": summary})
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": sanitize_secret_text(str(exc))})
            return

        if path == "/api/auth/verify":
            try:
                res = verify_google_connection(body or None)
                self._send_json(200, res)
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": sanitize_secret_text(str(exc))})
            return

        if path == "/api/compose-prompt":
            try:
                validated = validate_job_request(body)
                prompt = compose_affiliate_prompt(
                    validated, tryon_first_frame=(validated["pipeline_mode"] == "tryon_i2v")
                )
                self._send_json(200, {"ok": True, "prompt": prompt})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if path == "/api/analyze-garment":
            try:
                auth = resolve_auth(body.get("auth"))
                res = run_garment_vision_analysis(body, auth)
                self._send_json(200, res)
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": format_api_error(exc)})
            return

        if path == "/api/tryon-preview":
            try:
                validated = validate_job_request({**body, "pipeline_mode": "tryon_i2v"})
                auth = resolve_auth(body.get("auth"))
                preview_id = uuid.uuid4().hex[:8]
                img = run_tryon_first_frame(validated, auth, preview_id, lambda _m: None)
                self._send_json(200, {"ok": True, "tryon_url": img["url"], "mime_type": img["mime_type"]})
            except Exception as exc:
                self._send_json(400, {"error": format_api_error(exc)})
            return

        if path == "/api/jobs":
            try:
                validated = validate_job_request(body)
                auth = resolve_auth(body.get("auth"))
                if not (auth["api_key"] or auth["access_token"] or auth["use_gcloud_cli"]):
                    raise ValueError(
                        "Chưa kết nối tài khoản Google Flow. Vui lòng bấm 'Kết nối Google Flow' để nhập Gemini API Key hoặc kết nối Google Cloud OAuth."
                    )
                if auth.get("use_vertex") and validated["family"] == "omni":
                    raise ValueError(
                        "Model Omni Flash 1.2 chạy qua Google AI Studio API Key (hoặc tắt cờ Vertex AI trong cài đặt OAuth)."
                    )
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return

            job_id = uuid.uuid4().hex[:10]
            cancel_evt = threading.Event()
            job_record = {
                "id": job_id,
                "status": "queued",
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "model": validated["model"],
                "aspect_ratio": validated["aspect_ratio"],
                "resolution": validated["resolution"],
                "duration": validated["duration"],
                "batch_count": validated["batch_count"],
                "message": "Đã xếp hàng xử lý...",
                "logs": [f"[{time.strftime('%H:%M:%S')}] Khởi tạo tác vụ {job_id}"],
                "outputs": [],
                "tryon_url": None,
                "composed_prompt": "",
                "error": None,
            }
            with _STATE_LOCK:
                _JOB_CANCEL_FLAGS[job_id] = cancel_evt
                _JOBS[job_id] = job_record

            worker = threading.Thread(
                target=execute_video_job,
                args=(job_id, validated, auth),
                daemon=True,
            )
            worker.start()
            self._send_json(202, {"ok": True, "job": job_record})
            return

        if path.startswith("/api/jobs/") and path.endswith("/cancel"):
            job_id = path.removeprefix("/api/jobs/").removesuffix("/cancel").strip("/")
            with _STATE_LOCK:
                evt = _JOB_CANCEL_FLAGS.get(job_id)
                job = _JOBS.get(job_id)
            if not evt or not job:
                self._send_json(404, {"error": "Không tìm thấy tác vụ."})
                return
            evt.set()
            _append_job_log(job_id, "Đang dừng tác vụ theo yêu cầu...")
            self._send_json(200, {"ok": True})
            return

        if path == "/api/open-outputs":
            ensure_outputs_dir()
            try:
                if hasattr(os, "startfile"):
                    os.startfile(str(OUTPUTS_DIR))
                self._send_json(200, {"ok": True, "path": str(OUTPUTS_DIR)})
            except OSError as exc:
                self._send_json(500, {"error": str(exc)})
            return

        self._send_json(404, {"error": "Endpoint không tồn tại."})

    def do_DELETE(self) -> None:
        if not self._check_mutating_origin():
            return
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/api/history/"):
            item_id = path.removeprefix("/api/history/").strip("/")
            if delete_history_item(item_id):
                self._send_json(200, {"ok": True})
            else:
                self._send_json(404, {"error": "Không tìm thấy video trong lịch sử."})
            return
        self._send_json(404, {"error": "Endpoint không tồn tại."})


def create_server(host: str = "127.0.0.1", port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    ensure_outputs_dir()
    return ThreadingHTTPServer((host, port), FlowStudioHandler)


def main() -> None:
    port = int(os.environ.get("FLOW_PORT", str(DEFAULT_PORT)))
    server = create_server("127.0.0.1", port)
    print(f"[FlowStudio] Bridge running at http://127.0.0.1:{port}/", flush=True)
    print(f"[FlowStudio] Outputs folder: {OUTPUTS_DIR}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[FlowStudio] Shutting down...", flush=True)
        server.shutdown()


if __name__ == "__main__":
    main()

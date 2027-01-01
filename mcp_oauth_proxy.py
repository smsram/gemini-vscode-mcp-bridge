import asyncio
import atexit
import base64
from collections import deque
import copy
import gzip
import hashlib
import html
import json
import mimetypes
import os
import platform
import re
import secrets
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import zlib
from urllib.parse import urlencode

import httpx
import uvicorn
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)

try:
    from google import genai
    from google.genai import types as genai_types
except ImportError:
    genai = None
    genai_types = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(BASE_DIR, ".env")
TOKEN_STORE_FILE = os.path.join(BASE_DIR, ".mcp_oauth_tokens.json")


def load_env_file(path: str) -> None:
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8-sig") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            os.environ.setdefault(key, value)


load_env_file(ENV_FILE)

# --- Non-secret configuration ---
VSCODE_HOST = "127.0.0.1"
VSCODE_PORT = 9876
PROXY_PORT = 9877
VSCODE_MCP_URL = f"http://{VSCODE_HOST}:{VSCODE_PORT}/mcp"
VSCODE_WORKSPACE = ""  # Optional: path to open if VS Code isn't running
STOP_MCP_ON_EXIT = False  # Set True to terminate the local MCP port listener on Ctrl+C

# Long-running command checkpointing (stays safely under Gemini Web / Funnel HTTP timeouts)
TERMINAL_SOFT_TIMEOUT_SECS = 45.0  # Soft timeout for execute_in_terminal before HTTP timeout
JOB_POLL_DEFAULT_SECS = 45.0       # Default wait window per wait_for_job call
JOB_POLL_MAX_STEP_SECS = 50.0      # Hard cap per single tool call
JOB_MAX_TOTAL_WAIT_SECS = 600.0    # Maximum cumulative wait across multiple checks (10 minutes)

GEMINI_VISION_MODEL = "gemini-3.5-flash-lite"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}

# Auto-resolved from Tailscale at startup (optional PUBLIC_URL env override for custom tunnels)
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")

# --- Secrets (loaded from .env) ---
PASSPHRASE = os.environ.get("PASSPHRASE", "")
VSCODE_TOKEN = os.environ.get("VSCODE_TOKEN", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")

DEFAULT_VISION_RUBRIC = """You are a precise visual QA engineer inspecting a local project asset for another AI developer who cannot see the pixels directly.
Always structure your reply concisely with:
1. Direct answer to the specific prompt/question.
2. Concrete visual details (exact text, colors, alignment, clipping, transparency/background artifacts, or proportions).
3. For videos: include approximate timestamps (e.g., 0:02-0:04) for motion, transitions, or glitches.
4. Any unintended visual bugs you notice, even if not asked.
Be literal and objective—do not guess what isn't visible."""

FOCUS_HINTS = {
    "general": "Inspect overall composition, clarity, text, and defects.",
    "sprite_animation": "Focus on character silhouette, limb/prop alignment, ground contact, edge artifacts, transparency/chroma bleed, and frame-to-frame consistency.",
    "ui_layout": "Focus on spacing, text overlap, clipping, alignment, contrast, hierarchy, and responsive layout bugs.",
    "video_review": "Focus on pacing, motion smoothness, visual glitches, text readability, framing, and timestamped issues.",
}

WORKSPACE_PROP_SCHEMA = {
    "type": "string",
    "description": (
        "Optional target VS Code window when multiple windows are open. "
        "Pass the `id`, `instanceId`, or folder path from `list_workspaces`. "
        "Omit when only one VS Code window is open."
    ),
}

# Leader-only tools that must never receive a `workspace` routing parameter
WORKSPACE_INJECT_SKIP_TOOLS = {"list_workspaces"}

# Standard MCP tool annotations so clients (e.g. Gemini Web) recognize non-mutating
# tools as read-only rather than defaulting them to destructive/write actions.
READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

READ_ONLY_VSCODE_TOOLS = {
    "list_workspaces",
    "get_workspace_folders",
    "list_files",
    "read_file",
    "read_files",
    "get_file_info",
    "search_files",
    "get_open_editors",
    "get_configuration",
    "get_diagnostics",
    "get_document_symbols",
    "get_workspace_symbols",
    "get_code_actions",
    "get_hover",
    "find_references",
    "get_call_hierarchy",
    "get_completions",
    "list_breakpoints",
    "get_debug_variables",
    "get_stack_trace",
    "get_terminal_output",
    "list_logs",
    "read_log",
    "list_commands",
}

INSPECT_MEDIA_TOOL = {
    "name": "inspect_media",
    "description": (
        "Visually inspect a local image (.png, .jpg, .webp, .gif) or video "
        "(.mp4, .mov, .webm, .mkv) using Gemini multimodal vision. "
        "Always pass a specific, task-relevant `prompt` describing exactly what to check; "
        "it is automatically combined with a built-in QA rubric."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Absolute path to the image/video file (or relative to `workspace` / active VS Code workspace).",
            },
            "prompt": {
                "type": "string",
                "description": (
                    "Specific inspection prompt tailored to the current task "
                    "(e.g. 'Check if any header text overlaps or if the button alignment is off')."
                ),
            },
            "focus": {
                "type": "string",
                "enum": ["general", "sprite_animation", "ui_layout", "video_review"],
                "description": "Optional preset rubric emphasis (default: general).",
            },
            "workspace": WORKSPACE_PROP_SCHEMA,
        },
        "required": ["path", "prompt"],
    },
    "annotations": dict(READ_ONLY_ANNOTATIONS),
}

RUN_BG_COMMAND_TOOL = {
    "name": "run_background_command",
    "description": (
        "Start a shell command managed by the proxy for tasks that may take longer than 30 seconds "
        "(e.g., builds, video renders, installs, tests, or training). "
        "If the command finishes within 2 seconds, its full result is returned immediately; "
        "otherwise it returns a `job_id` that you can optionally poll with `wait_for_job` "
        "(up to 10 minutes across multiple safe ~45s checks) when you need to wait for completion."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "Shell command to execute (PowerShell on Windows, /bin/sh on macOS/Linux).",
            },
            "cwd": {
                "type": "string",
                "description": "Optional working directory path for the command (defaults to `workspace` folder if set).",
            },
            "workspace": WORKSPACE_PROP_SCHEMA,
        },
        "required": ["command"],
    },
}

WAIT_FOR_JOB_TOOL = {
    "name": "wait_for_job",
    "description": (
        "Poll a running background job started by `run_background_command`. "
        "Checks every 1.5s and returns immediately as soon as the job finishes, or returns "
        "`[STILL_RUNNING]` with the latest log tail after `max_wait_seconds` (default 45s, max 50s). "
        "You may call this repeatedly if waiting is needed, up to a 10-minute (600s) maximum per job."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "job_id": {
                "type": "string",
                "description": "Job ID returned by `run_background_command`.",
            },
            "max_wait_seconds": {
                "type": "number",
                "description": "Max seconds to wait in this check (1-50, default 45).",
            },
            "tail_lines": {
                "type": "integer",
                "description": "Number of recent output lines to return (default 40).",
            },
        },
        "required": ["job_id"],
    },
    "annotations": dict(READ_ONLY_ANNOTATIONS),
}

STOP_BG_JOB_TOOL = {
    "name": "stop_background_job",
    "description": (
        "Terminate a background job started by `run_background_command` and return its final output tail."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "job_id": {
                "type": "string",
                "description": "Job ID returned by `run_background_command`.",
            },
        },
        "required": ["job_id"],
    },
}

WAIT_SECONDS_TOOL = {
    "name": "wait_seconds",
    "description": (
        "Pause for a short duration (1-50 seconds) before the next tool call. "
        "Useful after `execute_in_terminal` returns `[STILL_RUNNING]` before calling `get_terminal_output`."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "seconds": {
                "type": "number",
                "description": "Seconds to wait (1-50, default 30).",
            },
        },
        "required": ["seconds"],
    },
    "annotations": dict(READ_ONLY_ANNOTATIONS),
}

INJECTED_TOOLS = [
    INSPECT_MEDIA_TOOL,
    RUN_BG_COMMAND_TOOL,
    WAIT_FOR_JOB_TOOL,
    STOP_BG_JOB_TOOL,
    WAIT_SECONDS_TOOL,
]

app = FastAPI()
clients: dict[str, dict] = {}
auth_codes: dict[str, dict] = {}
access_tokens: set[str] = set()
background_jobs: dict[str, dict] = {}
_cleaned_up = False


def load_tokens() -> None:
    if not os.path.exists(TOKEN_STORE_FILE):
        return
    try:
        with open(TOKEN_STORE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            access_tokens.update(data.get("access_tokens", []))
    except Exception:
        pass


def save_tokens() -> None:
    try:
        with open(TOKEN_STORE_FILE, "w", encoding="utf-8") as f:
            json.dump({"access_tokens": sorted(access_tokens)}, f)
    except Exception:
        pass


def is_port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def get_vscode_settings_path() -> str:
    system = platform.system()
    if system == "Windows":
        base = os.environ.get("APPDATA", "")
        return os.path.join(base, "Code", "User", "settings.json")
    if system == "Darwin":
        return os.path.expanduser(
            "~/Library/Application Support/Code/User/settings.json"
        )
    return os.path.expanduser("~/.config/Code/User/settings.json")


def sync_vscode_auth_token(token: str) -> bool:
    """Sync VSCODE_TOKEN from .env into VS Code's vscode-mcp-server.authToken setting.

    If VSCODE_TOKEN is set, writes it to settings.json so VS Code requires it.
    If VSCODE_TOKEN is empty, removes any stale authToken so VS Code runs without auth.
    Returns True if settings.json was modified, False otherwise.
    """
    settings_path = get_vscode_settings_path()
    setting_key = "vscode-mcp-server.authToken"

    if not os.path.isfile(settings_path):
        if not token:
            return False
        os.makedirs(os.path.dirname(settings_path), exist_ok=True)
        with open(settings_path, "w", encoding="utf-8") as f:
            json.dump({setting_key: token}, f, indent=4)
        print(f"[OK] Set {setting_key} in {settings_path}")
        return True

    try:
        with open(settings_path, "r", encoding="utf-8") as f:
            settings = json.load(f)
    except json.JSONDecodeError as exc:
        if token:
            print(
                f"[WARN] Could not parse '{settings_path}' (comments/trailing commas): {exc}. "
                f"Set '{setting_key}' manually in VS Code settings to match VSCODE_TOKEN."
            )
        return False

    if not isinstance(settings, dict):
        return False

    current = str(settings.get(setting_key) or "")
    if token:
        if current == token:
            print(f"[OK] VS Code {setting_key} matches .env")
            return False
        settings[setting_key] = token
        with open(settings_path, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=4)
        print(f"[OK] Updated {setting_key} in {settings_path}")
        return True

    if setting_key in settings and current:
        del settings[setting_key]
        with open(settings_path, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=4)
        print(f"[OK] Removed stale {setting_key} from {settings_path} (no-auth mode)")
        return True

    return False


def ensure_vscode_mcp(wait_seconds: int = 25) -> None:
    if is_port_open(VSCODE_HOST, VSCODE_PORT):
        print(f"[OK] VS Code MCP server already running on {VSCODE_HOST}:{VSCODE_PORT}")
        return

    print(f"[INFO] Port {VSCODE_PORT} is not open. Launching VS Code...")
    if platform.system() == "Windows":
        cmd = ["cmd", "/c", "code"]
    else:
        code_bin = shutil.which("code") or "code"
        cmd = [code_bin]
    if VSCODE_WORKSPACE:
        cmd.append(VSCODE_WORKSPACE)

    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except FileNotFoundError:
        print("[WARN] 'code' CLI not found in PATH. Open VS Code manually.")
        return

    for _ in range(wait_seconds):
        if is_port_open(VSCODE_HOST, VSCODE_PORT):
            print(f"[OK] VS Code MCP server is now listening on {VSCODE_HOST}:{VSCODE_PORT}")
            return
        time.sleep(1)

    print(
        f"[WARN] Timed out waiting for port {VSCODE_PORT}. "
        "Make sure the 'VSCode IDE MCP' extension (nabheet.vscode-ide-mcp) is installed and active."
    )


def detect_tailscale_dns_url() -> str:
    """Resolve https://<node>.<tailnet>.ts.net directly from `tailscale status --json`."""
    try:
        res = subprocess.run(
            ["tailscale", "status", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            data = json.loads(res.stdout)
            dns_name = (data.get("Self") or {}).get("DNSName", "").strip().rstrip(".")
            if dns_name:
                return f"https://{dns_name}"
    except Exception:
        pass
    return ""


def extract_tailscale_url(output: str) -> str:
    match = re.search(r"https://[a-zA-Z0-9.-]+\.ts\.net", output)
    return match.group(0) if match else ""


def ensure_tailscale_funnel() -> str:
    if PUBLIC_URL:
        print(f"[INFO] Using PUBLIC_URL override: {PUBLIC_URL}")
        return PUBLIC_URL

    detected_url = detect_tailscale_dns_url()

    try:
        status = subprocess.run(
            ["tailscale", "funnel", "status"],
            capture_output=True,
            text=True,
            check=False,
        )
        if f":{PROXY_PORT}" in status.stdout:
            host_url = extract_tailscale_url(status.stdout) or detected_url
            print(f"[OK] Tailscale Funnel already forwarding to port {PROXY_PORT}")
            return host_url

        print(f"[INFO] Starting Tailscale Funnel on port {PROXY_PORT}...")
        result = subprocess.run(
            ["tailscale", "funnel", "--bg", str(PROXY_PORT)],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0:
            host_url = extract_tailscale_url(result.stdout) or detected_url
            print(f"[OK] Tailscale Funnel started on port {PROXY_PORT}")
            return host_url
        else:
            print(f"[WARN] Tailscale Funnel failed:\n{result.stderr or result.stdout}")
    except FileNotFoundError:
        print("[WARN] 'tailscale' CLI not found in PATH. Run setup.ps1 / setup.sh first.")

    return detected_url


def stop_tailscale_funnel() -> None:
    try:
        print("[INFO] Stopping Tailscale Funnel...")
        result = subprocess.run(
            ["tailscale", "funnel", "--https=443", "off"],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            subprocess.run(
                ["tailscale", "funnel", "reset"],
                capture_output=True,
                text=True,
                check=False,
            )
        print("[OK] Tailscale Funnel stopped.")
    except FileNotFoundError:
        pass


def stop_mcp_port(port: int) -> None:
    if not is_port_open(VSCODE_HOST, port):
        return
    if platform.system() != "Windows":
        return
    print(f"[INFO] Stopping local MCP process on port {port}...")
    netstat = subprocess.run(
        ["netstat", "-ano", "-p", "TCP"],
        capture_output=True,
        text=True,
        check=False,
    )
    pids = set()
    for line in netstat.stdout.splitlines():
        if f":{port}" in line and "LISTENING" in line:
            parts = line.split()
            if parts and parts[-1].isdigit():
                pids.add(parts[-1])
    for pid in pids:
        subprocess.run(
            ["taskkill", "/PID", pid, "/F"],
            capture_output=True,
            text=True,
            check=False,
        )
    if pids:
        print(f"[OK] Stopped MCP process PID(s): {', '.join(pids)}")

# --- Multi-Window Workspace Routing Helpers ---


def _normalize_fs_path(path_str: str) -> str:
    s = path_str.strip().replace("\\", "/")
    if len(s) > 1:
        s = s.rstrip("/")
        if len(s) == 2 and s[1] == ":":
            s += "/"
    if platform.system() == "Windows" or re.match(r"^[a-zA-Z]:/", s) or s.startswith("//"):
        return s.lower()
    return s


def _strip_pid_suffix(ref: str) -> str:
    """Strip trailing ':<pid>' from a VS Code workspace id like 'd:\\Projects\\MCP:10196'."""
    match = re.match(r"^(.+):(\d+)$", ref.strip())
    if not match:
        return ""
    prefix = match.group(1)
    if "/" in prefix or "\\" in prefix or re.match(r"^[a-zA-Z]:", prefix):
        return prefix
    return ""


def _path_basename(path_str: str) -> str:
    norm = _normalize_fs_path(path_str).rstrip("/")
    if not norm:
        return ""
    return norm.rsplit("/", 1)[-1]


def match_workspace_entries(ref: str, workspaces: list[dict]) -> list[dict]:
    """Match a workspace reference against open VS Code windows from `list_workspaces`.

    Uses priority tiers so exact IDs always beat folder paths, which beat display names
    and basenames. Handles Windows drive-letter casing, slash normalization, leader
    displayName matching, and stale PID recovery (e.g. after reloading a VS Code window).
    """
    ref_clean = ref.strip()
    if not ref_clean or not workspaces:
        return []

    def _dedupe(items: list[dict]) -> list[dict]:
        seen: set[str] = set()
        out: list[dict] = []
        for item in items:
            key = str(item.get("id") or item.get("instanceId") or id(item))
            if key not in seen:
                seen.add(key)
                out.append(item)
        return out

    # Tier 1a: Exact case-sensitive id or instanceId
    exact_id = [
        w
        for w in workspaces
        if w.get("id") == ref_clean or w.get("instanceId") == ref_clean
    ]
    if exact_id:
        return _dedupe(exact_id)

    # Tier 1b: Normalized/case-insensitive id or instanceId (handles Windows D:\ vs d:\)
    ref_id_norm = ref_clean.replace("\\", "/").lower()
    norm_id = [
        w
        for w in workspaces
        if str(w.get("id") or "").replace("\\", "/").lower() == ref_id_norm
        or str(w.get("instanceId") or "").lower() == ref_id_norm
    ]
    if norm_id:
        return _dedupe(norm_id)

    # Tier 2: Exact normalized folder path (also checks PID-stripped path if a window reloaded)
    ref_path_candidates = [_normalize_fs_path(ref_clean)]
    pid_stripped = _strip_pid_suffix(ref_clean)
    if pid_stripped:
        ref_path_candidates.append(_normalize_fs_path(pid_stripped))

    folder_matches = [
        w
        for w in workspaces
        if any(
            _normalize_fs_path(p) in ref_path_candidates
            for p in (w.get("folders") or [])
            if isinstance(p, str) and p.strip()
        )
    ]
    if folder_matches:
        return _dedupe(folder_matches)

    # Tier 3: Exact displayName or instanceName (case-insensitive) — fixes leader displayName gap
    ref_lower = ref_clean.lower()
    name_matches = [
        w
        for w in workspaces
        if str(w.get("displayName") or "").strip().lower() == ref_lower
        or str(w.get("instanceName") or "").strip().lower() == ref_lower
    ]
    if name_matches:
        return _dedupe(name_matches)

    # Tier 4: Folder basename (case-insensitive)
    basename_matches = [
        w
        for w in workspaces
        if any(
            _path_basename(p).lower() == ref_lower
            for p in (w.get("folders") or [])
            if isinstance(p, str) and p.strip()
        )
    ]
    if basename_matches:
        return _dedupe(basename_matches)

    return []


def format_workspaces_list(workspaces: list[dict]) -> str:
    if not workspaces:
        return "(none detected)"
    lines = []
    for w in workspaces:
        wid = w.get("id", "unknown")
        name = w.get("displayName") or w.get("instanceName") or wid
        role = w.get("role", "window")
        folders = ", ".join(w.get("folders") or []) or "(no folder)"
        lines.append(f"- `{wid}` ({name}, {role}): {folders}")
    return "\n".join(lines)


async def fetch_vscode_workspaces() -> list[dict]:
    """Query the leader VS Code MCP server's `list_workspaces` tool over loopback."""
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if VSCODE_TOKEN:
        headers["Authorization"] = f"Bearer {VSCODE_TOKEN}"

    rpc_req = {
        "jsonrpc": "2.0",
        "id": f"proxy_ws_{secrets.token_hex(4)}",
        "method": "tools/call",
        "params": {"name": "list_workspaces", "arguments": {}},
    }
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(VSCODE_MCP_URL, headers=headers, json=rpc_req)
        if resp.status_code != 200:
            return []
        data = resp.json()
        content_items = (data.get("result") or {}).get("content") or []
        for item in content_items:
            if isinstance(item, dict) and item.get("type") == "text":
                parsed = json.loads(item.get("text", "[]"))
                if isinstance(parsed, list):
                    return [w for w in parsed if isinstance(w, dict)]
    except Exception:
        pass
    return []


def hoist_workspace_param(rpc_payload: dict) -> tuple[str, bool]:
    """Hoist `params.arguments.workspace` -> `params.workspace` and strip it from `arguments`.

    Why: `nabheet.vscode-ide-mcp`'s cluster router (`leader.js`) enforces strict workspace
    matching (returning -32602 instead of silently falling back to the leader window) ONLY
    when `workspace` is at top-level `params.workspace`, and only strips top-level
    `params.workspace` before dispatching to the target tool.

    Returns (active_workspace_ref, payload_modified).
    """
    if not isinstance(rpc_payload, dict) or rpc_payload.get("method") != "tools/call":
        return "", False

    params = rpc_payload.get("params")
    if not isinstance(params, dict):
        return "", False

    tool_name = params.get("name")
    args = params.get("arguments")
    modified = False
    ws_ref = ""

    if isinstance(args, dict) and "workspace" in args:
        raw_arg_ws = args.pop("workspace")
        modified = True
        if isinstance(raw_arg_ws, str):
            ws_ref = raw_arg_ws.strip()

    raw_top_ws = params.get("workspace")
    if not ws_ref and isinstance(raw_top_ws, str):
        ws_ref = raw_top_ws.strip()

    # Leader-only tools must never carry a workspace routing key
    if tool_name in WORKSPACE_INJECT_SKIP_TOOLS:
        if "workspace" in params:
            params.pop("workspace", None)
            modified = True
        return "", modified

    if ws_ref:
        if params.get("workspace") != ws_ref:
            params["workspace"] = ws_ref
            modified = True
        return ws_ref, modified

    # Strip blank/non-string workspace values so single-window default works cleanly
    if "workspace" in params:
        params.pop("workspace", None)
        modified = True
    return "", modified


def _is_workspace_not_found_error(content: bytes, content_type: str) -> bool:
    """Detect leader.js's exact `-32602 Workspace '...' not found` JSON-RPC error."""
    if not content:
        return False
    ct = content_type.lower()
    candidates: list[dict] = []
    try:
        if "application/json" in ct or not ct:
            parsed = json.loads(content.decode("utf-8"))
            if isinstance(parsed, dict):
                candidates.append(parsed)
        elif "text/event-stream" in ct:
            for line in content.decode("utf-8", errors="replace").splitlines():
                if line.startswith("data:"):
                    raw = line[5:].strip()
                    if raw.startswith("{"):
                        try:
                            parsed = json.loads(raw)
                            if isinstance(parsed, dict):
                                candidates.append(parsed)
                        except Exception:
                            pass
    except Exception:
        return False

    for item in candidates:
        err = item.get("error")
        if isinstance(err, dict) and err.get("code") == -32602:
            msg = str(err.get("message") or "").lower()
            if "workspace" in msg and "not found" in msg:
                return True
    return False


async def resolve_workspace_folder(workspace_ref: str = "") -> tuple[str | None, str | None]:
    """Resolve a workspace reference to its primary folder path for proxy-local tools.

    Returns (folder_path_or_None, error_message_or_None).
    - If `workspace_ref` is provided: strictly matches it (never silently falls back to another project).
    - If `workspace_ref` is empty: returns the leader window's primary folder if available, else None.
    """
    workspaces = await fetch_vscode_workspaces()
    if not workspace_ref:
        for w in workspaces:
            if w.get("role") == "leader":
                folders = [p for p in (w.get("folders") or []) if isinstance(p, str) and p.strip()]
                if folders:
                    return folders[0], None
        for w in workspaces:
            folders = [p for p in (w.get("folders") or []) if isinstance(p, str) and p.strip()]
            if folders:
                return folders[0], None
        return None, None

    matches = match_workspace_entries(workspace_ref, workspaces)
    if len(matches) == 1:
        folders = [p for p in (matches[0].get("folders") or []) if isinstance(p, str) and p.strip()]
        if folders:
            return folders[0], None
        return None, (
            f"Error: Workspace '{matches[0].get('id', workspace_ref)}' has no open folder. "
            "Pass an explicit absolute path instead."
        )
    if len(matches) > 1:
        return None, (
            f"Error: Workspace '{workspace_ref}' is ambiguous and matches multiple open VS Code windows:\n"
            f"{format_workspaces_list(matches)}\n"
            "Pass the exact `id` or `instanceId` to target one window."
        )
    return None, (
        f"Error: Workspace '{workspace_ref}' is not open.\n"
        f"Currently open VS Code windows:\n{format_workspaces_list(workspaces)}"
    )



def _read_log_tail(log_path: str, tail_lines: int = 40, max_chars: int = 6000) -> str:
    if not os.path.isfile(log_path):
        return "(no output yet)"
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            lines = deque(f, maxlen=max(1, min(tail_lines, 200)))
        text = "".join(lines).strip()
        if not text:
            return "(no output yet)"
        if len(text) > max_chars:
            text = "...[truncated]...\n" + text[-max_chars:]
        return text
    except Exception as exc:
        return f"(could not read log: {exc})"


def _terminate_job(job: dict) -> None:
    proc = job.get("proc")
    if proc is not None and proc.poll() is None:
        try:
            if platform.system() == "Windows":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            else:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    log_handle = job.get("log_handle")
    if log_handle is not None:
        try:
            log_handle.close()
        except Exception:
            pass
        job["log_handle"] = None


def cleanup_all_jobs() -> None:
    for job in list(background_jobs.values()):
        _terminate_job(job)
        log_path = job.get("log_path")
        if log_path and os.path.isfile(log_path):
            try:
                os.remove(log_path)
            except OSError:
                pass
    background_jobs.clear()


async def handle_run_background_command(args: dict) -> tuple[str, bool]:
    command = str(args.get("command", "")).strip()
    if not command:
        return "Error: 'command' is required.", True

    ws_ref = str(args.get("workspace", "")).strip()
    raw_cwd = str(args.get("cwd", "")).strip()
    cwd: str | None = None

    if raw_cwd:
        if os.path.isabs(raw_cwd):
            cwd = os.path.abspath(raw_cwd)
        else:
            ws_folder, ws_err = await resolve_workspace_folder(ws_ref)
            if ws_err:
                return ws_err, True
            cwd = os.path.abspath(os.path.join(ws_folder, raw_cwd)) if ws_folder else os.path.abspath(raw_cwd)
        if not os.path.isdir(cwd):
            return f"Error: Working directory not found: '{cwd}'.", True
    else:
        ws_folder, ws_err = await resolve_workspace_folder(ws_ref)
        if ws_err:
            return ws_err, True
        if ws_folder and os.path.isdir(ws_folder):
            cwd = ws_folder
    job_id = f"job_{secrets.token_hex(4)}"
    log_path = os.path.join(tempfile.gettempdir(), f"mcp_{job_id}.log")
    log_handle = open(log_path, "w", encoding="utf-8", errors="replace")

    if platform.system() == "Windows":
        shell_bin = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        cmd = [shell_bin, "-NoProfile", "-Command", command]
        popen_kwargs = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        cmd = ["/bin/sh", "-c", command]
        popen_kwargs = {"start_new_session": True}

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            **popen_kwargs,
        )
    except Exception as exc:
        log_handle.close()
        return f"Error starting command: {exc}", True

    started_at = time.monotonic()
    job = {
        "id": job_id,
        "command": command,
        "cwd": cwd or os.getcwd(),
        "proc": proc,
        "log_path": log_path,
        "log_handle": log_handle,
        "started_at": started_at,
        "poll_count": 0,
    }
    background_jobs[job_id] = job
    print(f"[JOB] Started {job_id} (PID {proc.pid}, cwd={job['cwd']}): {command[:120]}")

    # If the command finishes quickly (<= 2s), return immediately without forcing a poll.
    quick_deadline = time.monotonic() + 2.0
    while time.monotonic() < quick_deadline:
        if proc.poll() is not None:
            break
        await asyncio.sleep(0.2)

    if proc.poll() is not None:
        log_handle.flush()
        log_handle.close()
        job["log_handle"] = None
        elapsed = round(time.monotonic() - started_at, 1)
        output = _read_log_tail(log_path, tail_lines=60)
        print(f"[JOB] {job_id} finished in {elapsed}s (exit={proc.returncode})")
        return (
            f"[FINISHED] Job {job_id} completed in {elapsed}s (exit code {proc.returncode}).\n\n"
            f"Output:\n{output}"
        ), False

    return (
        f"[STARTED] Job {job_id} is running in background (PID {proc.pid}).\n"
        f"Command: {command}\n"
        f"CWD: {job['cwd']}\n"
        f"NEXT STEP (if you need to wait for completion): Call `wait_for_job(job_id=\"{job_id}\")`. "
        f"Each check waits up to {int(JOB_POLL_DEFAULT_SECS)}s and returns early the moment it finishes "
        f"(maximum cumulative wait: {int(JOB_MAX_TOTAL_WAIT_SECS // 60)} minutes)."
    ), False


async def handle_wait_for_job(args: dict) -> tuple[str, bool]:
    job_id = str(args.get("job_id", "")).strip()
    job = background_jobs.get(job_id)
    if not job:
        return f"Error: Unknown job_id '{job_id}'.", True

    try:
        max_wait = float(args.get("max_wait_seconds", JOB_POLL_DEFAULT_SECS))
    except (TypeError, ValueError):
        max_wait = JOB_POLL_DEFAULT_SECS
    max_wait = max(1.0, min(max_wait, JOB_POLL_MAX_STEP_SECS))

    try:
        tail_lines = int(args.get("tail_lines", 40))
    except (TypeError, ValueError):
        tail_lines = 40

    proc = job["proc"]
    started_at = job["started_at"]
    job["poll_count"] += 1

    elapsed_now = time.monotonic() - started_at
    remaining_budget = JOB_MAX_TOTAL_WAIT_SECS - elapsed_now
    if proc.poll() is None and remaining_budget <= 0:
        if job.get("log_handle"):
            job["log_handle"].flush()
        output = _read_log_tail(job["log_path"], tail_lines=tail_lines)
        return (
            f"[MAX_WAIT_REACHED] Job {job_id} is still running after {int(elapsed_now)}s "
            f"(10-minute automatic polling limit reached).\n"
            f"Do NOT poll again automatically. Report the latest output below to the user, "
            f"or call `stop_background_job(job_id=\"{job_id}\")` if it appears stuck.\n\n"
            f"Latest output:\n{output}"
        ), False

    step_wait = min(max_wait, max(1.0, remaining_budget))
    deadline = time.monotonic() + step_wait
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        await asyncio.sleep(1.5)

    if job.get("log_handle"):
        job["log_handle"].flush()

    elapsed = round(time.monotonic() - started_at, 1)
    output = _read_log_tail(job["log_path"], tail_lines=tail_lines)

    if proc.poll() is not None:
        if job.get("log_handle"):
            job["log_handle"].close()
            job["log_handle"] = None
        print(f"[JOB] {job_id} finished in {elapsed}s (exit={proc.returncode})")
        return (
            f"[FINISHED] Job {job_id} completed in {elapsed}s (exit code {proc.returncode}).\n\n"
            f"Output:\n{output}"
        ), False

    remaining = max(0, int(JOB_MAX_TOTAL_WAIT_SECS - elapsed))
    if remaining <= 0:
        return (
            f"[MAX_WAIT_REACHED] Job {job_id} is still running after {int(elapsed)}s "
            f"(10-minute automatic polling limit reached).\n"
            f"Do NOT poll again automatically. Report the latest output below to the user, "
            f"or call `stop_background_job(job_id=\"{job_id}\")` if it appears stuck.\n\n"
            f"Latest output:\n{output}"
        ), False

    print(f"[JOB] {job_id} still running ({elapsed}s elapsed, {remaining}s wait budget left)")
    return (
        f"[STILL_RUNNING] Job {job_id} is still running ({elapsed}s elapsed; "
        f"{remaining}s remaining in the 10-minute wait budget; check #{job['poll_count']}).\n"
        f"NEXT STEP: If you still need to wait for completion, call `wait_for_job(job_id=\"{job_id}\")` again.\n\n"
        f"Latest output:\n{output}"
    ), False


async def handle_stop_background_job(args: dict) -> tuple[str, bool]:
    job_id = str(args.get("job_id", "")).strip()
    job = background_jobs.get(job_id)
    if not job:
        return f"Error: Unknown job_id '{job_id}'.", True

    _terminate_job(job)
    elapsed = round(time.monotonic() - job["started_at"], 1)
    output = _read_log_tail(job["log_path"], tail_lines=40)
    print(f"[JOB] Stopped {job_id} after {elapsed}s")
    return (
        f"[STOPPED] Job {job_id} terminated after {elapsed}s.\n\n"
        f"Final output:\n{output}"
    ), False


async def handle_wait_seconds(args: dict) -> tuple[str, bool]:
    try:
        secs = float(args.get("seconds", 30))
    except (TypeError, ValueError):
        secs = 30.0
    secs = max(1.0, min(secs, JOB_POLL_MAX_STEP_SECS))
    await asyncio.sleep(secs)
    return f"Waited {secs:g} seconds.", False


def cleanup() -> None:
    global _cleaned_up
    if _cleaned_up:
        return
    _cleaned_up = True
    print("\n[INFO] Shutting down services...")
    cleanup_all_jobs()
    stop_tailscale_funnel()
    if STOP_MCP_ON_EXIT:
        stop_mcp_port(VSCODE_PORT)
    print("[OK] All services stopped.")


def run_inspect_media_sync(
    file_path: str, prompt: str, focus: str = "general"
) -> str:
    if genai is None:
        return "Error: 'google-genai' is not installed. Run: pip install google-genai"
    if not GEMINI_API_KEY:
        return "Error: GEMINI_API_KEY is not set in .env."

    resolved = os.path.abspath(file_path)
    if not os.path.isfile(resolved):
        return f"Error: File not found at '{resolved}'."

    ext = os.path.splitext(resolved)[1].lower()
    if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
        return f"Error: Unsupported media extension '{ext}'. Supported: images and videos."

    mime_type, _ = mimetypes.guess_type(resolved)
    if not mime_type:
        mime_type = "image/png" if ext in IMAGE_EXTS else "video/mp4"

    focus_hint = FOCUS_HINTS.get(focus, FOCUS_HINTS["general"])
    combined_prompt = (
        f"Focus mode ({focus}): {focus_hint}\n\n"
        f"Specific inspection request:\n{prompt}"
    )
    config = genai_types.GenerateContentConfig(
        system_instruction=DEFAULT_VISION_RUBRIC,
        temperature=0.2,
    )

    client = genai.Client(api_key=GEMINI_API_KEY)
    file_size = os.path.getsize(resolved)

    if ext in IMAGE_EXTS and file_size < 15 * 1024 * 1024:
        with open(resolved, "rb") as f:
            raw = f.read()
        resp = client.models.generate_content(
            model=GEMINI_VISION_MODEL,
            contents=[
                genai_types.Part.from_bytes(data=raw, mime_type=mime_type),
                combined_prompt,
            ],
            config=config,
        )
        return resp.text or "(No visual description returned)"

    uploaded = client.files.upload(file=resolved)
    try:
        while getattr(uploaded.state, "name", "") == "PROCESSING":
            time.sleep(2)
            uploaded = client.files.get(name=uploaded.name)
        if getattr(uploaded.state, "name", "") == "FAILED":
            return f"Error: Gemini Files API failed to process '{resolved}'."
        resp = client.models.generate_content(
            model=GEMINI_VISION_MODEL,
            contents=[uploaded, combined_prompt],
            config=config,
        )
        return resp.text or "(No visual description returned)"
    finally:
        try:
            client.files.delete(name=uploaded.name)
        except Exception:
            pass


def inject_tool_into_json_payload(payload: dict) -> dict:
    result = payload.get("result")
    if isinstance(result, dict) and isinstance(result.get("tools"), list):
        # 1. Inject optional `workspace` parameter into every upstream VS Code tool
        #    (excluding leader-only discovery tools like `list_workspaces`)
        for tool in result["tools"]:
            if not isinstance(tool, dict):
                continue
            tname = tool.get("name")
            if tname in READ_ONLY_VSCODE_TOOLS:
                ann = tool.get("annotations")
                if not isinstance(ann, dict):
                    tool["annotations"] = dict(READ_ONLY_ANNOTATIONS)
                else:
                    for k, v in READ_ONLY_ANNOTATIONS.items():
                        ann.setdefault(k, v)
            if tname in WORKSPACE_INJECT_SKIP_TOOLS:
                continue
            schema = tool.get("inputSchema")
            if not isinstance(schema, dict):
                schema = {"type": "object", "properties": {}}
                tool["inputSchema"] = schema
            props = schema.get("properties")
            if not isinstance(props, dict):
                props = {}
                schema["properties"] = props
            if "workspace" not in props:
                props["workspace"] = dict(WORKSPACE_PROP_SCHEMA)

        # 2. Append proxy-managed tools (copy to avoid mutating module constants)
        names = {t.get("name") for t in result["tools"] if isinstance(t, dict)}
        for tool in INJECTED_TOOLS:
            if tool["name"] not in names:
                result["tools"].append(copy.deepcopy(tool))
                names.add(tool["name"])
    return payload


def inject_tool_into_tools_list_response(content: bytes, content_type: str) -> bytes:
    ct = content_type.lower()
    if "application/json" in ct:
        try:
            data = json.loads(content.decode("utf-8"))
            if isinstance(data, dict):
                inject_tool_into_json_payload(data)
            elif isinstance(data, list):
                for item in data:
                    if isinstance(item, dict):
                        inject_tool_into_json_payload(item)
            return json.dumps(data).encode("utf-8")
        except Exception:
            return content

    if "text/event-stream" in ct:
        try:
            text = content.decode("utf-8")
            out_lines = []
            for line in text.splitlines(keepends=True):
                if line.startswith("data:"):
                    raw_json = line[5:].strip()
                    if raw_json.startswith("{"):
                        try:
                            data = json.loads(raw_json)
                            inject_tool_into_json_payload(data)
                            ending = "\r\n" if line.endswith("\r\n") else "\n"
                            line = f"data: {json.dumps(data)}{ending}"
                        except Exception:
                            pass
                out_lines.append(line)
            return "".join(out_lines).encode("utf-8")
        except Exception:
            return content

    return content


load_tokens()


def get_base_url(request: Request) -> str:
    if PUBLIC_URL:
        return PUBLIC_URL
    return str(request.base_url).rstrip("/")


@app.get("/.well-known/oauth-protected-resource")
@app.get("/.well-known/oauth-protected-resource/mcp")
def protected_resource(request: Request):
    base = get_base_url(request)
    return {
        "resource": f"{base}/mcp",
        "authorization_servers": [base],
        "bearer_methods_supported": ["header"],
        "scopes_supported": ["mcp"],
    }


@app.get("/.well-known/oauth-authorization-server")
@app.get("/.well-known/openid-configuration")
def auth_server_metadata(request: Request):
    base = get_base_url(request)
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/authorize",
        "token_endpoint": f"{base}/token",
        "registration_endpoint": f"{base}/register",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none", "client_secret_post"],
        "scopes_supported": ["mcp"],
    }


@app.post("/register")
async def register(request: Request):
    body = await request.json()
    client_id = f"client_{secrets.token_urlsafe(12)}"
    clients[client_id] = body
    return JSONResponse(
        status_code=201,
        content={
            "client_id": client_id,
            "client_name": body.get("client_name", "Gemini"),
            "redirect_uris": body.get("redirect_uris", []),
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )


def _render_authorize_form(
    client_id: str,
    redirect_uri: str,
    state: str = "",
    code_challenge: str = "",
    error_msg: str = "",
) -> str:
    esc = lambda v: html.escape(v, quote=True)
    error_html = f'<p style="color:red;">{esc(error_msg)}</p>' if error_msg else ""
    return f"""
    <html><body style="font-family:sans-serif;max-width:420px;margin:60px auto;">
      <h2>Authorize VS Code MCP</h2>
      {error_html}
      <form method="post" action="/authorize">
        <input type="hidden" name="client_id" value="{esc(client_id)}" />
        <input type="hidden" name="redirect_uri" value="{esc(redirect_uri)}" />
        <input type="hidden" name="state" value="{esc(state)}" />
        <input type="hidden" name="code_challenge" value="{esc(code_challenge)}" />
        <label>Passphrase:</label><br/>
        <input type="password" name="passphrase" style="width:100%;padding:8px;margin:8px 0;" required />
        <button type="submit" style="padding:10px 18px;">Authorize</button>
      </form>
    </body></html>
    """


@app.get("/authorize", response_class=HTMLResponse)
def authorize_page(
    client_id: str,
    redirect_uri: str,
    state: str = "",
    code_challenge: str = "",
    code_challenge_method: str = "S256",
):
    return _render_authorize_form(client_id, redirect_uri, state, code_challenge)


@app.post("/authorize")
def authorize_submit(
    client_id: str = Form(...),
    redirect_uri: str = Form(...),
    state: str = Form(""),
    code_challenge: str = Form(""),
    passphrase: str = Form(...),
):
    if not PASSPHRASE or not secrets.compare_digest(passphrase, PASSPHRASE):
        error_msg = (
            "PASSPHRASE is not configured in .env."
            if not PASSPHRASE
            else "Invalid passphrase. Try again."
        )
        return HTMLResponse(
            _render_authorize_form(client_id, redirect_uri, state, code_challenge, error_msg),
            status_code=200,
        )

    code = secrets.token_urlsafe(24)
    auth_codes[code] = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": code_challenge,
    }
    params = {"code": code}
    if state:
        params["state"] = state
    sep = "&" if "?" in redirect_uri else "?"
    return RedirectResponse(f"{redirect_uri}{sep}{urlencode(params)}", status_code=302)

@app.post("/token")
async def token(request: Request):
    form = await request.form()
    grant_type = form.get("grant_type")

    if grant_type == "refresh_token":
        new_token = secrets.token_urlsafe(32)
        access_tokens.add(new_token)
        save_tokens()
        return {"access_token": new_token, "token_type": "Bearer", "expires_in": 86400}

    code = form.get("code")
    code_verifier = form.get("code_verifier", "")
    record = auth_codes.pop(code, None)
    if not record:
        raise HTTPException(status_code=400, detail="Invalid or expired code")

    if record["code_challenge"]:
        digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
        computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        if computed != record["code_challenge"]:
            raise HTTPException(status_code=400, detail="PKCE verification failed")

    access_token = secrets.token_urlsafe(32)
    refresh_token = secrets.token_urlsafe(32)
    access_tokens.add(access_token)
    save_tokens()
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "Bearer",
        "expires_in": 86400,
    }


def _mcp_text_result(rpc_id, text: str, is_error: bool = False) -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content={
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": {
                "content": [{"type": "text", "text": text}],
                "isError": is_error,
            },
        },
    )

async def _recover_workspace_not_found(
    method: str,
    target_url: str,
    headers: dict,
    rpc_payload: dict,
    ws_ref: str,
    timeout: float | None = None,
) -> tuple[Response | None, str]:
    """Attempt canonical workspace resolution after leader.js returns -32602 not found.

    Handles:
    - Windows drive-letter casing mismatch on id (e.g. D:\\... vs d:\\...)
    - Leader window targeted by displayName / instanceName
    - Stale PID suffix after reloading a VS Code window
    - Ambiguous matches or closed windows (returns an actionable error with live window list)
    """
    workspaces = await fetch_vscode_workspaces()
    if not workspaces:
        return None, ws_ref

    matches = match_workspace_entries(ws_ref, workspaces)
    rpc_id = rpc_payload.get("id")

    if len(matches) == 1:
        canonical_id = str(matches[0].get("id") or "").strip()
        if canonical_id and canonical_id != ws_ref:
            print(f"[WORKSPACE] Resolved '{ws_ref}' -> '{canonical_id}'")
            retry_payload = copy.deepcopy(rpc_payload)
            retry_payload.setdefault("params", {})["workspace"] = canonical_id
            retry_body = json.dumps(retry_payload).encode("utf-8")

            client = httpx.AsyncClient(timeout=None)
            resp = None
            try:
                async def _do_retry():
                    nonlocal resp
                    req = client.build_request(method, target_url, headers=headers, content=retry_body)
                    resp = await client.send(req, stream=True)
                    data = await resp.aread()
                    return resp.status_code, resp.headers, data

                if timeout is not None:
                    status_code, raw_headers, data = await asyncio.wait_for(_do_retry(), timeout=timeout)
                else:
                    status_code, raw_headers, data = await _do_retry()

                resp_headers = {
                    k: v
                    for k, v in raw_headers.items()
                    if k.lower() not in ("content-length", "transfer-encoding", "connection", "content-encoding")
                }
                return Response(content=data, status_code=status_code, headers=resp_headers), canonical_id
            finally:
                if resp is not None:
                    await resp.aclose()
                await client.aclose()

    if len(matches) > 1:
        msg = (
            f"Workspace '{ws_ref}' is ambiguous and matches multiple open VS Code windows:\n"
            f"{format_workspaces_list(matches)}\n"
            "Pass the exact `id` or `instanceId` from the list above."
        )
        return _mcp_text_result(rpc_id, msg, is_error=True), ws_ref

    msg = (
        f"Workspace '{ws_ref}' is not open (it may have been closed or renamed).\n"
        f"Currently open VS Code windows:\n{format_workspaces_list(workspaces)}\n"
        "Pass one of the exact `id` values above as `workspace`."
    )
    return _mcp_text_result(rpc_id, msg, is_error=True), ws_ref



@app.api_route("/mcp", methods=["HEAD", "GET", "POST", "DELETE", "OPTIONS"])
@app.api_route("/mcp/{subpath:path}", methods=["HEAD", "GET", "POST", "DELETE", "OPTIONS"])
async def proxy_mcp(request: Request, subpath: str = ""):
    if request.method == "HEAD":
        return Response(status_code=200)
    if request.method == "OPTIONS":
        return Response(status_code=204)

    base = get_base_url(request)
    auth = request.headers.get("authorization", "")
    token_val = auth.removeprefix("Bearer ").strip() if auth.startswith("Bearer ") else ""
    if token_val not in access_tokens:
        return JSONResponse(
            status_code=401,
            content={"error": "unauthorized"},
            headers={
                "WWW-Authenticate": f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource/mcp"'
            },
        )

    body = await request.body()
    content_encoding = request.headers.get("content-encoding", "").lower()
    if body and "gzip" in content_encoding:
        body = gzip.decompress(body)
    elif body and "deflate" in content_encoding:
        body = zlib.decompress(body)

    rpc_method = None
    rpc_payload = None
    batch_payload = None
    if request.method == "POST" and body:
        try:
            parsed = json.loads(body.decode("utf-8"))
            if isinstance(parsed, dict):
                rpc_payload = parsed
                rpc_method = parsed.get("method")
            elif isinstance(parsed, list):
                batch_payload = parsed
        except Exception:
            pass

    called_tool_name = None
    called_tool_args = {}
    if rpc_method == "tools/call" and isinstance(rpc_payload, dict):
        params = rpc_payload.get("params") or {}
        called_tool_name = params.get("name")
        called_tool_args = params.get("arguments") or {}
        rpc_id = rpc_payload.get("id")

        if called_tool_name == INSPECT_MEDIA_TOOL["name"]:
            media_path = str(called_tool_args.get("path", "")).strip()
            ws_ref = str(called_tool_args.get("workspace", "")).strip()
            if media_path and not os.path.isabs(media_path):
                ws_folder, ws_err = await resolve_workspace_folder(ws_ref)
                if ws_err:
                    return _mcp_text_result(rpc_id, ws_err, is_error=True)
                if ws_folder:
                    media_path = os.path.join(ws_folder, media_path)

            prompt = str(
                called_tool_args.get("prompt")
                or called_tool_args.get("question")
                or "Inspect this asset for layout, visual quality, and any defects."
            )
            focus = str(called_tool_args.get("focus", "general"))
            print(f"[MEDIA] Inspecting ({focus}): {media_path}")
            try:
                result_text = await asyncio.to_thread(
                    run_inspect_media_sync, media_path, prompt, focus
                )
                is_error = result_text.startswith("Error:")
            except Exception as exc:
                result_text = f"Error inspecting media: {exc}"
                is_error = True
            return _mcp_text_result(rpc_id, result_text, is_error=is_error)
        if called_tool_name == RUN_BG_COMMAND_TOOL["name"]:
            text, is_err = await handle_run_background_command(called_tool_args)
            return _mcp_text_result(rpc_id, text, is_error=is_err)

        if called_tool_name == WAIT_FOR_JOB_TOOL["name"]:
            text, is_err = await handle_wait_for_job(called_tool_args)
            return _mcp_text_result(rpc_id, text, is_error=is_err)

        if called_tool_name == STOP_BG_JOB_TOOL["name"]:
            text, is_err = await handle_stop_background_job(called_tool_args)
            return _mcp_text_result(rpc_id, text, is_error=is_err)

        if called_tool_name == WAIT_SECONDS_TOOL["name"]:
            text, is_err = await handle_wait_seconds(called_tool_args)
            return _mcp_text_result(rpc_id, text, is_error=is_err)
    # Hoist `arguments.workspace` -> `params.workspace` for upstream VS Code cluster routing
    active_workspace = ""
    if isinstance(rpc_payload, dict) and rpc_method == "tools/call":
        active_workspace, modified = hoist_workspace_param(rpc_payload)
        if modified:
            body = json.dumps(rpc_payload).encode("utf-8")
    elif isinstance(batch_payload, list):
        batch_modified = False
        for item in batch_payload:
            if isinstance(item, dict) and item.get("method") == "tools/call":
                _, mod = hoist_workspace_param(item)
                batch_modified = batch_modified or mod
        if batch_modified:
            body = json.dumps(batch_payload).encode("utf-8")


    allowed_headers = {
        "content-type",
        "accept",
        "mcp-protocol-version",
        "mcp-session-id",
        "last-event-id",
    }
    headers = {k: v for k, v in request.headers.items() if k.lower() in allowed_headers}
    if request.method == "POST" and "content-type" not in {k.lower() for k in headers}:
        headers["Content-Type"] = "application/json"
    if VSCODE_TOKEN:
        headers["Authorization"] = f"Bearer {VSCODE_TOKEN}"

    target_url = f"{VSCODE_MCP_URL}/{subpath}" if subpath else VSCODE_MCP_URL
    if request.url.query:
        target_url = f"{target_url}?{request.url.query}"

    # Soft-timeout guard for execute_in_terminal so long commands don't trigger Gemini Web HTTP timeouts
    if rpc_method == "tools/call" and called_tool_name == "execute_in_terminal":
        client = httpx.AsyncClient(timeout=None)
        resp = None
        resolved_ws = active_workspace
        try:
            async def _send_and_read():
                nonlocal resp
                req = client.build_request(request.method, target_url, headers=headers, content=body)
                resp = await client.send(req, stream=True)
                data = await resp.aread()
                return resp.status_code, resp.headers, data

            status_code, raw_headers, content = await asyncio.wait_for(
                _send_and_read(),
                timeout=TERMINAL_SOFT_TIMEOUT_SECS,
            )
            resp_ct = raw_headers.get("content-type", "").lower()

            if active_workspace and _is_workspace_not_found_error(content, resp_ct):
                recovered, resolved_ws = await _recover_workspace_not_found(
                    request.method,
                    target_url,
                    headers,
                    rpc_payload,
                    active_workspace,
                    timeout=TERMINAL_SOFT_TIMEOUT_SECS,
                )
                if recovered is not None:
                    return recovered

            resp_headers = {
                k: v
                for k, v in raw_headers.items()
                if k.lower() not in ("content-length", "transfer-encoding", "connection", "content-encoding")
            }
            return Response(content=content, status_code=status_code, headers=resp_headers)
        except asyncio.TimeoutError:
            term_name = str(called_tool_args.get("name") or "default")
            ws_arg_hint = f', workspace="{resolved_ws}"' if resolved_ws else ""
            ws_log_hint = f", workspace='{resolved_ws}'" if resolved_ws else ""
            print(
                f"[TERM] Soft timeout ({int(TERMINAL_SOFT_TIMEOUT_SECS)}s) on execute_in_terminal "
                f"(terminal='{term_name}'{ws_log_hint}) — returning STILL_RUNNING checkpoint"
            )
            msg = (
                f"[STILL_RUNNING] `execute_in_terminal` is still running in terminal '{term_name}' "
                f"after {int(TERMINAL_SOFT_TIMEOUT_SECS)}s. The proxy returned early to avoid an HTTP timeout.\n"
                f"NEXT STEP (if you need to wait for completion): Call `wait_seconds(seconds=35)` "
                f"and then `get_terminal_output(name=\"{term_name}\"{ws_arg_hint})` to check progress "
                f"(repeat up to {int(JOB_MAX_TOTAL_WAIT_SECS // 60)} minutes max). "
                f"For known long-running commands, prefer `run_background_command` + `wait_for_job`."
            )
            return _mcp_text_result(rpc_payload.get("id"), msg, is_error=False)
        except httpx.RequestError as exc:
            msg = f"Upstream request to VS Code MCP failed: {exc}"
            print(f"[WARN] {request.method} {target_url} failed: {exc}")
            return JSONResponse(
                status_code=502,
                content={
                    "jsonrpc": "2.0",
                    "id": rpc_payload.get("id"),
                    "error": {"code": -32000, "message": msg},
                },
            )
        finally:
            if resp is not None:
                await resp.aclose()
            await client.aclose()

    client = httpx.AsyncClient(timeout=None)
    resp = None
    last_connect_err = None
    for attempt in range(3):
        try:
            req = client.build_request(request.method, target_url, headers=headers, content=body)
            resp = await client.send(req, stream=True)
            break
        except httpx.ConnectError as exc:
            last_connect_err = exc
            if attempt < 2:
                await asyncio.sleep(0.5 * (attempt + 1))
                continue
            await client.aclose()
            msg = (
                f"Cannot connect to VS Code MCP server at {VSCODE_HOST}:{VSCODE_PORT}. "
                "Make sure VS Code is open and the VSCode IDE MCP extension is running."
            )
            print(f"[WARN] {request.method} {target_url} failed: {msg}")
            if isinstance(rpc_payload, dict) and "id" in rpc_payload:
                return JSONResponse(
                    status_code=503,
                    content={
                        "jsonrpc": "2.0",
                        "id": rpc_payload.get("id"),
                        "error": {"code": -32000, "message": msg},
                    },
                )
            return JSONResponse(
                status_code=503,
                content={"error": "vscode_mcp_unavailable", "detail": msg},
            )
        except httpx.RequestError as exc:
            await client.aclose()
            msg = f"Upstream request to VS Code MCP failed: {exc}"
            print(f"[WARN] {request.method} {target_url} failed: {exc}")
            if isinstance(rpc_payload, dict) and "id" in rpc_payload:
                return JSONResponse(
                    status_code=502,
                    content={
                        "jsonrpc": "2.0",
                        "id": rpc_payload.get("id"),
                        "error": {"code": -32000, "message": msg},
                    },
                )
            return JSONResponse(
                status_code=502,
                content={"error": "upstream_error", "detail": msg},
            )

    if resp is None:
        await client.aclose()
        return JSONResponse(
            status_code=503,
            content={"error": "vscode_mcp_unavailable", "detail": str(last_connect_err or "No response")},
        )

    resp_headers = {
        k: v
        for k, v in resp.headers.items()
        if k.lower() not in ("content-length", "transfer-encoding", "connection", "content-encoding")
    }
    resp_ct = resp.headers.get("content-type", "").lower()

    if rpc_method == "tools/list":
        content = await resp.aread()
        await resp.aclose()
        await client.aclose()
        content = inject_tool_into_tools_list_response(content, resp_ct)
        return Response(content=content, status_code=resp.status_code, headers=resp_headers)

    if "text/event-stream" in resp_ct:
        async def stream():
            try:
                async for chunk in resp.aiter_bytes():
                    yield chunk
            except (httpx.ReadError, httpx.RemoteProtocolError, asyncio.CancelledError):
                pass
            finally:
                await resp.aclose()
                await client.aclose()

        return StreamingResponse(stream(), status_code=resp.status_code, headers=resp_headers)

    content = await resp.aread()
    await resp.aclose()
    await client.aclose()
    if (
        active_workspace
        and isinstance(rpc_payload, dict)
        and _is_workspace_not_found_error(content, resp_ct)
    ):
        recovered, _ = await _recover_workspace_not_found(
            request.method,
            target_url,
            headers,
            rpc_payload,
            active_workspace,
        )
        if recovered is not None:
            return recovered


    if resp.status_code >= 400:
        print(
            f"[DEBUG] Upstream {request.method} {target_url} -> {resp.status_code}\n"
            f"  Incoming Content-Encoding: {content_encoding or 'none'}\n"
            f"  Sent Body: {body[:300]!r}\n"
            f"  VS Code Reply: {content[:500]!r}"
        )

    return Response(content=content, status_code=resp.status_code, headers=resp_headers)


def handle_sigint(signum, frame):
    cleanup()
    os._exit(0)


if __name__ == "__main__":
    atexit.register(cleanup)
    signal.signal(signal.SIGINT, handle_sigint)
    if not PASSPHRASE:
        print("[WARN] PASSPHRASE is not set in .env — OAuth login will be rejected.")
    was_vscode_running = is_port_open(VSCODE_HOST, VSCODE_PORT)
    token_changed = sync_vscode_auth_token(VSCODE_TOKEN)
    if token_changed and was_vscode_running:
        print(
            "[INFO] VS Code was already running when authToken changed. "
            "Reload VS Code (Ctrl+Shift+P -> Developer: Reload Window) if requests return 401."
        )
    ensure_vscode_mcp()
    PUBLIC_URL = ensure_tailscale_funnel()

    vision_status = (
        f"ENABLED ({GEMINI_VISION_MODEL})"
        if (genai is not None and GEMINI_API_KEY)
        else "DISABLED (optional — set GEMINI_API_KEY in .env to enable)"
    )

    display_url = PUBLIC_URL or "(not detected — check `tailscale status`)"
    mcp_url = f"{PUBLIC_URL}/mcp" if PUBLIC_URL else "(start Tailscale Funnel first)"

    vscode_auth_status = (
        "ENABLED (synced from .env)"
        if VSCODE_TOKEN
        else "DISABLED (no auth — VSCODE_TOKEN not set)"
    )

    print("\n" + "=" * 64)
    print(f"  Tailscale Host URL : {display_url}")
    print(f"  Gemini MCP URL     : {mcp_url}")
    print(f"  Local Proxy        : http://127.0.0.1:{PROXY_PORT}")
    print(f"  VS Code Auth       : {vscode_auth_status}")
    print(f"  Media Vision Tool  : {vision_status}")
    print("  Multi-Window Route : ENABLED (workspace schema injection)")
    print(
        f"  Long-Run Polling   : ENABLED ({int(JOB_POLL_DEFAULT_SECS)}s checks, "
        f"max {int(JOB_MAX_TOTAL_WAIT_SECS // 60)} min)"
    )
    print("  Press CTRL+C to stop proxy and Tailscale Funnel.")
    print("=" * 64 + "\n")

    try:
        uvicorn.run(
            app,
            host="127.0.0.1",
            port=PROXY_PORT,
            timeout_keep_alive=120,
            timeout_graceful_shutdown=1,
        )
    except KeyboardInterrupt:
        pass
    finally:
        cleanup()

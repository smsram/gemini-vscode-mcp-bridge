import asyncio
import atexit
import base64
import gzip
import hashlib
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
    with open(path, "r", encoding="utf-8") as f:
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
                "description": "Full absolute path to the image or video file.",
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
        },
        "required": ["path", "prompt"],
    },
}

app = FastAPI()
clients: dict[str, dict] = {}
auth_codes: dict[str, dict] = {}
access_tokens: set[str] = set()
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


def cleanup() -> None:
    global _cleaned_up
    if _cleaned_up:
        return
    _cleaned_up = True
    print("\n[INFO] Shutting down services...")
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
        names = {t.get("name") for t in result["tools"] if isinstance(t, dict)}
        if INSPECT_MEDIA_TOOL["name"] not in names:
            result["tools"].append(INSPECT_MEDIA_TOOL)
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


atexit.register(cleanup)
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


@app.get("/authorize", response_class=HTMLResponse)
def authorize_page(
    client_id: str,
    redirect_uri: str,
    state: str = "",
    code_challenge: str = "",
    code_challenge_method: str = "S256",
):
    return f"""
    <html><body style="font-family:sans-serif;max-width:420px;margin:60px auto;">
      <h2>Authorize VS Code MCP</h2>
      <form method="post" action="/authorize">
        <input type="hidden" name="client_id" value="{client_id}" />
        <input type="hidden" name="redirect_uri" value="{redirect_uri}" />
        <input type="hidden" name="state" value="{state}" />
        <input type="hidden" name="code_challenge" value="{code_challenge}" />
        <label>Passphrase:</label><br/>
        <input type="password" name="passphrase" style="width:100%;padding:8px;margin:8px 0;" required />
        <button type="submit" style="padding:10px 18px;">Authorize</button>
      </form>
    </body></html>
    """


@app.post("/authorize")
def authorize_submit(
    client_id: str = Form(...),
    redirect_uri: str = Form(...),
    state: str = Form(""),
    code_challenge: str = Form(""),
    passphrase: str = Form(...),
):
    if not PASSPHRASE or passphrase != PASSPHRASE:
        error_msg = (
            "PASSPHRASE is not configured in .env."
            if not PASSPHRASE
            else "Invalid passphrase. Try again."
        )
        return HTMLResponse(
            f"""
            <html><body style="font-family:sans-serif;max-width:420px;margin:60px auto;">
              <h2>Authorize VS Code MCP</h2>
              <p style="color:red;">{error_msg}</p>
              <form method="post" action="/authorize">
                <input type="hidden" name="client_id" value="{client_id}" />
                <input type="hidden" name="redirect_uri" value="{redirect_uri}" />
                <input type="hidden" name="state" value="{state}" />
                <input type="hidden" name="code_challenge" value="{code_challenge}" />
                <label>Passphrase:</label><br/>
                <input type="password" name="passphrase" style="width:100%;padding:8px;margin:8px 0;" required />
                <button type="submit" style="padding:10px 18px;">Authorize</button>
              </form>
            </body></html>
            """,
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
    return RedirectResponse(f"{redirect_uri}?{urlencode(params)}", status_code=302)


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
    if request.method == "POST" and body:
        try:
            parsed = json.loads(body.decode("utf-8"))
            if isinstance(parsed, dict):
                rpc_payload = parsed
                rpc_method = parsed.get("method")
        except Exception:
            pass

    if rpc_method == "tools/call" and isinstance(rpc_payload, dict):
        params = rpc_payload.get("params") or {}
        if params.get("name") == INSPECT_MEDIA_TOOL["name"]:
            args = params.get("arguments") or {}
            media_path = str(args.get("path", "")).strip()
            prompt = str(
                args.get("prompt")
                or args.get("question")
                or "Inspect this asset for layout, visual quality, and any defects."
            )
            focus = str(args.get("focus", "general"))
            print(f"[MEDIA] Inspecting ({focus}): {media_path}")
            try:
                result_text = await asyncio.to_thread(
                    run_inspect_media_sync, media_path, prompt, focus
                )
                is_error = result_text.startswith("Error:")
            except Exception as exc:
                result_text = f"Error inspecting media: {exc}"
                is_error = True

            return JSONResponse(
                status_code=200,
                content={
                    "jsonrpc": "2.0",
                    "id": rpc_payload.get("id"),
                    "result": {
                        "content": [{"type": "text", "text": result_text}],
                        "isError": is_error,
                    },
                },
            )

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
    print("  Press CTRL+C to stop proxy and Tailscale Funnel.")
    print("=" * 64 + "\n")

    try:
        uvicorn.run(
            app,
            host="127.0.0.1",
            port=PROXY_PORT,
            timeout_graceful_shutdown=1,
        )
    except KeyboardInterrupt:
        pass
    finally:
        cleanup()

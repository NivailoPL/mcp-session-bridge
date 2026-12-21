from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import html
import json
import logging
import re
import time
import urllib.error
import urllib.request
import urllib.parse
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from bridge_cli.version import BRIDGE_VERSION, BRIDGE_VERSION_LABEL

from app.codex_app_server import (
    CodexAppServerClient,
    CodexPolicyViolationError,
    CodexProtocolError,
    CodexTimeoutError,
    CodexUnavailableError,
)

from app.search import (
    COHERE_KEY_SETTING,
    OPENAI_KEY_SETTING,
    RENAME_MODEL_SETTING,
    SearchConfig,
    SearchService,
)
from app.session_states import DAY_SECONDS as STATE_DAY_SECONDS
from app.session_states import DONE, EXPIRED, PAUSED, SessionStates, StateError
from app.session_titles import (
    AI_RENAME_DEFAULT_MAX_WORDS,
    AI_RENAME_MAX_MAX_WORDS,
    AI_RENAME_MAX_WORDS_SETTING,
    AI_RENAME_MIN_MAX_WORDS,
    CODEX_MODELS_SETTING_KEY,
    SESSION_TITLE_MAX_CHARS,
    TITLE_DANGLING_WORDS,  # noqa: F401  (kept importable from here)
    SessionTitleRuntime,
    TitleError,
)
from app.session_titles import fit_title as _fit_title
from app.session_titles import parse_ai_title as _parse_ai_title
from app.session_titles import rename_prompt as _rename_prompt
from app.session_titles import title_fits as _title_fits
from app.pdf_files import (
    MAX_ADMIN_PDF_BYTES,
    PdfWorkerBusyError,
    decode_pdf_base64,
    extract_pdf_text_isolated,
    run_pdf_worker,
)
from app.image_files import (
    IMAGE_EXTENSIONS,
    ImageWorkerBusyError,
    decode_image_base64,
    run_image_worker,
    icon_image_isolated,
    thumbnail_image_isolated,
    validate_image_isolated,
)
from app.output_probe import (
    CHARS_PER_TOKEN,
    ESTIMATED_CHARS_PER_LINE,
    MAX_PROBE_TARGET_CHARS,
    MAX_TRANSCRIPT_CHUNK_CHARS,
    MAX_TRANSCRIPT_CHUNK_LINES,
    MIN_PROBE_TARGET_CHARS,
    MIN_TRANSCRIPT_CHUNK_CHARS,
    MIN_TRANSCRIPT_CHUNK_LINES,
    PROBE_PROFILES,
    PROBE_SAFETY_MARGIN,
    SUITE_START_CHARS,
    TRANSCRIPT_CHUNK_MAX_CHARS_SETTING,
    TRANSCRIPT_CHUNK_MAX_LINES_SETTING,
    harness_test_prompt,
    probe_recommendations,
    public_harness_suite,
    public_probe_run,
    recommended_chunk_lines,
    safe_chunk_recommendation,
    transcript_chunk_limits,
    validate_transcript_chunk_limits,
)
from app.consent_session import ConsentSessions
from app.login_page import ARROW_ICON, LOCK_ICON, alert_html, render_login_page
from app.rate_limits import LoginGuard, client_ip, retry_message
from app.security import token_urlsafe
from app.settings import ROOT, Settings
from app.conversation_export import ExportInProgressError, export_database_to_markdown
from app.model_icons import load_config as load_model_icons
from app.model_icons import normalize_name as normalize_model_name
from app.model_icons import save_config as save_model_icons
from app.model_icons import load_icon_image, store_icon_image
from app.storage import (
    MAX_SESSION_FILE_BYTES,
    ExchangeRecord,
    ImageStorageQuotaError,
    PdfStorageQuotaError,
    SessionFileConflictError,
    SessionFileRecord,
    SessionGroupRecord,
    SessionRecord,
    Store,
    session_file_payload,
)
from app.time_format import (
    DEFAULT_DISPLAY_TIMEZONE_NAME,
    DISPLAY_TIMEZONE_SETTING_KEY,
    format_response_timestamp,
    format_timestamp_iso,
    resolve_timezone_name,
)
from app.tool_output import (
    DEFAULT_TOOL_OUTPUT_MODE,
    TOOL_OUTPUT_RESTART_PENDING_SETTING,
    configured_tool_output_mode,
    validate_tool_output_mode,
)

ADMIN_COOKIE = "mcp_bridge_admin"
ADMIN_SESSION_SECONDS = 12 * 60 * 60
TOKEN_PATTERN = re.compile(r"\w+|[^\w\s]", re.UNICODE)
AI_RENAME_API_KEY_SETTING = "ai_rename.api_key"
AI_RENAME_MODEL_SETTING = "ai_rename.model"
AI_RENAME_DEFAULT_MODEL = "gpt-5.4-nano"
AI_RENAME_ENDPOINT = "https://api.openai.com/v1/chat/completions"
ADMIN_FILE_UPLOAD_MAX_BODY_BYTES = ((MAX_ADMIN_PDF_BYTES + 2) // 3 * 4) + 16_384
ADMIN_FILE_EDIT_MAX_BODY_BYTES = (MAX_SESSION_FILE_BYTES * 6) + 16_384
THUMBNAIL_CACHE_ENTRIES = 64
CodexAppServerErrorTypes = (
    CodexUnavailableError,
    CodexProtocolError,
    CodexTimeoutError,
    CodexPolicyViolationError,
)
ADMIN_FILE_EXTENSIONS = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".json": "application/json",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".pdf": "application/pdf",
    **IMAGE_EXTENSIONS,
}
BRAND_ASSET_MEDIA_TYPES = {
    ".json": "application/json",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".webmanifest": "application/manifest+json",
}
logger = logging.getLogger(__name__)


class AdminHandlers:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        html_path: Path,
        *,
        active_tool_output_mode: str = DEFAULT_TOOL_OUTPUT_MODE,
        restart_requester: Callable[[], Awaitable[None]] | None = None,
        codex_client: CodexAppServerClient | None = None,
        login_guard: LoginGuard | None = None,
    ):
        self.settings = settings
        self.store = store
        self.login_guard = login_guard or LoginGuard()
        # Signing in here also lets this browser approve a connector with one click.
        self.consent_sessions = ConsentSessions(settings.secret_key)
        self.html_path = html_path
        self.contexts_html_path = html_path.parent / "contexts-viewer.html"
        self.web_asset_dir = html_path.parent
        self.brand_dir = ROOT / "brand"
        self.pdfjs_dir = ROOT / "vendor" / "pdfjs"
        self.search = SearchService(store)
        self.active_tool_output_mode = active_tool_output_mode
        self.restart_requester = restart_requester
        self.codex = codex_client
        self._thumbnail_cache: dict[tuple[int, str], bytes] = {}
        self.titles = SessionTitleRuntime(
            store,
            codex_client,
            api_configured=lambda: bool(self._read_ai_api_key()),
            api_suggest=self._api_title,
            fallback_model=lambda: self.store.get_strand_settings()["model"],
        )
        # Session states (Active, Paused, Done, Expired), their notes for models; app.main drives the queue.
        self.states = SessionStates(
            store,
            codex_client,
            fallback_model=lambda: self.store.get_strand_settings()["model"],
        )

    async def index(self, request: Request) -> Response:
        return RedirectResponse("/admin/sessions", status_code=303)

    async def sessions_page(self, request: Request) -> Response:
        session, error = self._require_admin(request)
        if error:
            return error
        try:
            body = self.html_path.read_text(encoding="utf-8")
        except OSError:
            return HTMLResponse("Admin viewer is not installed.", status_code=500, headers=self._no_store_headers())
        headers = self._admin_headers()
        if request.query_params.get("embed") == "settings":
            # Other workspaces show the Settings overlay by framing this page; only same-origin framing.
            headers["X-Frame-Options"] = "SAMEORIGIN"
            headers["Content-Security-Policy"] = "frame-ancestors 'self'"
        return HTMLResponse(body, headers=headers)

    async def contexts_page(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        try:
            body = self.contexts_html_path.read_text(encoding="utf-8")
        except OSError:
            return HTMLResponse("Contexts workspace is not installed.", status_code=500, headers=self._no_store_headers())
        return HTMLResponse(body, headers=self._admin_headers())

    async def web_asset(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        asset_name = str(request.path_params.get("asset_name", ""))
        media_types = {
            "admin-confirmation.css": "text/css",
            "admin-confirmation.js": "text/javascript",
            "pearl-gradient-nav.js": "text/javascript",
            "pearl-gradient-nav.css": "text/css",
            "contexts-viewer.css": "text/css",
            "contexts-viewer.js": "text/javascript",
            "topics-viewer.css": "text/css",
            "topics-viewer.js": "text/javascript",
            "bridge-identity.js": "text/javascript",
            "admin-header.js": "text/javascript",
        }
        media_type = media_types.get(asset_name)
        if media_type is None:
            return Response(status_code=404)
        asset_path = self.web_asset_dir / asset_name
        if not asset_path.is_file():
            return Response(status_code=404)
        return FileResponse(
            asset_path,
            media_type=media_type,
            headers={**self._no_store_headers(), "X-Content-Type-Options": "nosniff"},
        )

    async def login_get(self, request: Request) -> Response:
        next_path = _safe_next(request.query_params.get("next"))
        return self._login_form(next_path)

    async def login_post(self, request: Request) -> Response:
        form = await request.form()
        username = str(form.get("username", ""))
        password = str(form.get("password", ""))
        next_path = _safe_next(str(form.get("next", "")))

        ip = client_ip(request)
        wait = self.login_guard.retry_after(ip)
        if wait:
            return self._login_form(next_path, retry_message(wait), status_code=429, headers={"Retry-After": str(wait)})
        if not await self.login_guard.check(
            ip, username, password, self.settings.owner_username, self.settings.owner_password_hash
        ):
            return self._login_form(next_path, "Invalid username or password.", status_code=401)

        cookie = self._make_cookie(username)
        response = RedirectResponse(next_path, status_code=303)
        response.set_cookie(
            ADMIN_COOKIE,
            cookie,
            max_age=ADMIN_SESSION_SECONDS,
            httponly=True,
            secure=_request_is_secure(request),
            samesite="strict",
            path="/admin",
        )
        self.consent_sessions.set_cookie(response, request)
        return response

    async def logout(self, request: Request) -> Response:
        response = RedirectResponse("/admin/login", status_code=303)
        response.delete_cookie(ADMIN_COOKIE, path="/admin")
        self.consent_sessions.clear_cookie(response)
        return response

    async def api_me(self, request: Request) -> Response:
        session, error = self._require_admin(request)
        if error:
            return error
        display_timezone = self._display_timezone_name()
        return JSONResponse(
            {
                "ok": True,
                "username": session["username"],
                "csrf_token": session["csrf"],
                "expires_at": session["exp"],
                "display_timezone": display_timezone,
                "model_icons": load_model_icons(self.store),
            },
            headers=self._no_store_headers(),
        )

    async def api_update_timezone(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error

        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        timezone_value = payload.get("timezone")
        if not isinstance(timezone_value, str):
            return self._json_error("timezone must be a string.", status_code=400)

        try:
            display_timezone = resolve_timezone_name(timezone_value)
        except ValueError as exc:
            return self._json_error(str(exc), status_code=400)

        self.store.set_app_setting(DISPLAY_TIMEZONE_SETTING_KEY, display_timezone)
        return JSONResponse(
            {"ok": True, "display_timezone": display_timezone},
            headers=self._no_store_headers(),
        )

    async def api_model_icons(self, request: Request) -> Response:
        if request.method == "GET":
            _, error = self._require_admin(request)
            if error:
                return error
            names = [row for row in self.store.list_model_names() if normalize_model_name(row["name"]) not in ("", "unknown model")]
            return JSONResponse(
                {"ok": True, "config": load_model_icons(self.store), "names": names},
                headers=self._no_store_headers(),
            )

        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        try:
            config = save_model_icons(self.store, payload.get("config"))
        except ValueError as exc:
            return self._json_error(str(exc), status_code=400)
        return JSONResponse({"ok": True, "config": config}, headers=self._no_store_headers())

    async def api_upload_model_icon_image(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        try:
            raw = decode_image_base64(payload.get("content_base64"))
            png = await run_image_worker(icon_image_isolated, raw)
        except ImageWorkerBusyError as exc:
            return JSONResponse(
                {"ok": False, "error": str(exc)},
                status_code=503,
                headers={**self._no_store_headers(), "Retry-After": "2"},
            )
        except ValueError as exc:
            return self._json_error(str(exc), status_code=422)
        image_id = await asyncio.to_thread(store_icon_image, self.store, png)
        return JSONResponse({"ok": True, "image": image_id}, headers=self._no_store_headers())

    async def api_model_icon_image(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        image_id = str(request.path_params.get("image_id", ""))
        png = await asyncio.to_thread(load_icon_image, self.store, image_id)
        if png is None:
            return self._json_error("Unknown icon image.", status_code=404)
        return Response(
            png,
            media_type="image/png",
            headers={
                # the id is the SHA-256 of these bytes, so they never change
                "Cache-Control": "private, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def api_ai_settings(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        return JSONResponse(
            {"ok": True, "settings": self._ai_settings_payload()},
            headers=self._no_store_headers(),
        )

    async def api_operational_status(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        return JSONResponse(
            {"ok": True, "status": self._operational_status_payload()},
            headers=self._no_store_headers(),
        )

    async def api_codex_status(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        if self.codex is None:
            return self._codex_unavailable()
        try:
            status = await self.codex.status()
        except CodexAppServerErrorTypes as exc:
            return self._codex_error(exc)
        return JSONResponse({"ok": True, "codex": status}, headers=self._no_store_headers())

    async def api_codex_models(self, request: Request) -> Response:
        """The last scanned model list; the picker shows it at once and refreshes in the background."""
        _, error = self._require_admin(request)
        if error:
            return error
        raw = self.store.get_app_setting(CODEX_MODELS_SETTING_KEY)
        try:
            catalog = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            catalog = None
        return JSONResponse(
            {"ok": True, "catalog": catalog or {"models": [], "scanned_at": None}}, headers=self._no_store_headers()
        )

    async def api_codex_models_refresh(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        if self.codex is None:
            return self._codex_unavailable()
        try:
            models = await self.codex.list_models()
        except CodexAppServerErrorTypes as exc:
            return self._codex_error(exc)
        catalog = {"models": models, "scanned_at": int(time.time())}
        self.store.set_app_setting(CODEX_MODELS_SETTING_KEY, json.dumps(catalog))
        return JSONResponse({"ok": True, "catalog": catalog}, headers=self._no_store_headers())

    async def api_codex_device_login_start(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        if self.codex is None:
            return self._codex_unavailable()
        try:
            login = await self.codex.start_device_login()
        except CodexAppServerErrorTypes as exc:
            return self._codex_error(exc)
        return JSONResponse({"ok": True, "login": login}, headers=self._no_store_headers())

    async def api_codex_device_login_status(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        if self.codex is None:
            return self._codex_unavailable()
        try:
            status = await self.codex.device_login_status()
        except CodexAppServerErrorTypes as exc:
            return self._codex_error(exc)
        return JSONResponse({"ok": True, "codex": status}, headers=self._no_store_headers())

    async def api_codex_device_login_cancel(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        if self.codex is None:
            return self._codex_unavailable()
        try:
            await self.codex.cancel_device_login()
        except CodexAppServerErrorTypes as exc:
            return self._codex_error(exc)
        return JSONResponse({"ok": True}, headers=self._no_store_headers())

    async def api_codex_logout(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        if self.codex is None:
            return self._codex_unavailable()
        try:
            await self.codex.logout()
        except CodexAppServerErrorTypes as exc:
            return self._codex_error(exc)
        return JSONResponse({"ok": True}, headers=self._no_store_headers())

    async def api_settings(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        return JSONResponse(
            {"ok": True, "settings": await asyncio.to_thread(self._settings_payload)},
            headers=self._no_store_headers(),
        )

    async def api_export_database(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        try:
            result = await asyncio.to_thread(
                export_database_to_markdown,
                self.settings.db_path,
                export_root=self.settings.markdown_export_root,
            )
        except ExportInProgressError:
            return self._json_error(
                "A database export is already in progress.", status_code=409
            )
        except (OSError, RuntimeError, ValueError):
            logger.exception("Admin Markdown database export failed")
            return self._json_error(
                "Database export failed. Check the Bridge service logs.",
                status_code=500,
            )
        return JSONResponse(
            {"ok": True, "export": result},
            headers=self._no_store_headers(),
        )

    async def api_update_general_settings(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        model = str(payload.get("rename_model", "")).strip() or AI_RENAME_DEFAULT_MODEL
        if len(model) > 96:
            return self._json_error("rename_model must be 96 characters or fewer.", status_code=400)
        max_words = payload.get("rename_max_words", self._rename_max_words())
        if (
            isinstance(max_words, bool)
            or not isinstance(max_words, int)
            or not AI_RENAME_MIN_MAX_WORDS <= max_words <= AI_RENAME_MAX_MAX_WORDS
        ):
            return self._json_error(
                f"rename_max_words must be a whole number from {AI_RENAME_MIN_MAX_WORDS} to {AI_RENAME_MAX_MAX_WORDS}.",
                status_code=400,
            )
        self.store.set_app_setting(RENAME_MODEL_SETTING, model)
        self.store.set_app_setting(AI_RENAME_MODEL_SETTING, model)
        self.store.set_app_setting(AI_RENAME_MAX_WORDS_SETTING, str(max_words))
        return JSONResponse({"ok": True, "settings": await asyncio.to_thread(self._settings_payload)},
                            headers=self._no_store_headers())

    async def api_update_transcript_settings(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        try:
            chunk_max_chars, chunk_max_lines = validate_transcript_chunk_limits(
                payload.get("chunk_max_chars"),
                payload.get("chunk_max_lines"),
            )
        except ValueError as exc:
            return self._json_error(str(exc), status_code=400)
        self.store.set_app_setting(TRANSCRIPT_CHUNK_MAX_CHARS_SETTING, str(chunk_max_chars))
        self.store.set_app_setting(TRANSCRIPT_CHUNK_MAX_LINES_SETTING, str(chunk_max_lines))
        return JSONResponse(
            {"ok": True, "settings": await asyncio.to_thread(self._settings_payload)},
            headers=self._no_store_headers(),
        )

    async def api_harness_tests(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        return JSONResponse(
            {"ok": True, "harness_tests": await asyncio.to_thread(self._harness_tests_payload)},
            headers=self._no_store_headers(),
        )

    async def api_harness_test(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        suite = await asyncio.to_thread(
            self.store.get_harness_probe_suite, str(request.path_params.get("suite_id", ""))
        )
        if suite is None:
            return self._json_error("Harness test not found.", status_code=404)
        return JSONResponse(
            {"ok": True, "suite": public_harness_suite(suite, now=int(time.time()))},
            headers=self._no_store_headers(),
        )

    async def api_start_harness_test(self, request: Request) -> Response:
        session, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        try:
            suite_spec = _harness_suite_spec(payload)
        except ValueError as exc:
            return self._json_error(str(exc), status_code=400)
        username = str(session.get("username") or "owner")
        test_session_id = suite_spec.get("test_session_id")
        new_session_name = _normalize_harness_label(payload.get("new_session_name"))
        if new_session_name:
            if len(new_session_name) > 80:
                return self._json_error("Session name must be 80 characters or fewer", status_code=400)
            test_session_id = f"tsess-{int(time.time())}-{token_urlsafe(5).replace('-', 'x').replace('_', 'y').lower()}"
            await asyncio.to_thread(
                self.store.create_harness_probe_session,
                test_session_id=test_session_id,
                name=new_session_name,
                created_by=username,
            )
            suite_spec["test_session_id"] = test_session_id
        elif test_session_id:
            existing_session = await asyncio.to_thread(self.store.get_harness_probe_session, test_session_id)
            if existing_session is None:
                return self._json_error("Test session not found.", status_code=404)

        suite_id = f"suite-{int(time.time())}-{token_urlsafe(6).replace('-', 'x').replace('_', 'y').lower()}"
        suite = await asyncio.to_thread(
            self.store.create_harness_probe_suite,
            {**suite_spec, "suite_id": suite_id, "created_by": username},
        )
        return JSONResponse(
            {
                "ok": True,
                "suite": public_harness_suite(suite, now=int(time.time())),
                "prompt": harness_test_prompt(suite_id),
                "harness_tests": await asyncio.to_thread(self._harness_tests_payload),
                "transcript": await asyncio.to_thread(self._transcript_settings_payload),
            },
            headers=self._no_store_headers(),
        )

    async def api_create_harness_test_session(self, request: Request) -> Response:
        session, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        name = _normalize_harness_label(payload.get("name"))
        if not name:
            return self._json_error("Enter a test session name, for example December 2026.", status_code=400)
        if len(name) > 80:
            return self._json_error("Session name must be 80 characters or fewer.", status_code=400)
        test_session_id = f"tsess-{int(time.time())}-{token_urlsafe(5).replace('-', 'x').replace('_', 'y').lower()}"
        created = await asyncio.to_thread(
            self.store.create_harness_probe_session,
            test_session_id=test_session_id,
            name=name,
            created_by=str(session.get("username") or "owner"),
        )
        return JSONResponse(
            {
                "ok": True,
                "session": created,
                "harness_tests": await asyncio.to_thread(self._harness_tests_payload),
            },
            headers=self._no_store_headers(),
        )

    async def api_rename_harness_test_session(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        name = _normalize_harness_label(payload.get("name"))
        if not name or len(name) > 80:
            return self._json_error("Session name must be between 1 and 80 characters.", status_code=400)
        test_session_id = str(request.path_params.get("test_session_id", "")).strip()
        updated = await asyncio.to_thread(self.store.rename_harness_probe_session, test_session_id, name)
        if updated is None:
            return self._json_error("Test session not found.", status_code=404)
        return JSONResponse(
            {
                "ok": True,
                "session": updated,
                "harness_tests": await asyncio.to_thread(self._harness_tests_payload),
            },
            headers=self._no_store_headers(),
        )

    async def api_delete_harness_test_session(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        raw_id = str(request.path_params.get("test_session_id", "")).strip()
        target_id = "" if raw_id == "ungrouped" else raw_id
        deleted = await asyncio.to_thread(self.store.delete_harness_probe_session, target_id)
        return JSONResponse(
            {
                "ok": True,
                "deleted": deleted,
                "harness_tests": await asyncio.to_thread(self._harness_tests_payload),
                "transcript": await asyncio.to_thread(self._transcript_settings_payload),
            },
            headers=self._no_store_headers(),
        )

    async def api_update_harness_test(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        suite_id = str(request.path_params.get("suite_id", "")).strip()
        include = payload.get("include_in_safe_chunk")
        if not isinstance(include, bool):
            return self._json_error("include_in_safe_chunk must be a boolean.", status_code=400)
        updated = await asyncio.to_thread(self.store.set_harness_safe_chunk_inclusion, suite_id, include)
        if updated is None:
            return self._json_error("Harness test not found.", status_code=404)
        return JSONResponse(
            {
                "ok": True,
                "suite": public_harness_suite(updated, now=int(time.time())),
                "harness_tests": await asyncio.to_thread(self._harness_tests_payload),
                "transcript": await asyncio.to_thread(self._transcript_settings_payload),
            },
            headers=self._no_store_headers(),
        )

    async def api_delete_single_harness_test(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        suite_id = str(request.path_params.get("suite_id", "")).strip()
        deleted = await asyncio.to_thread(self.store.delete_single_harness_probe_suite, suite_id)
        if not deleted:
            return self._json_error("Harness test not found.", status_code=404)
        return JSONResponse(
            {
                "ok": True,
                "deleted": {"suites": deleted},
                "harness_tests": await asyncio.to_thread(self._harness_tests_payload),
                "transcript": await asyncio.to_thread(self._transcript_settings_payload),
            },
            headers=self._no_store_headers(),
        )

    async def api_cleanup_harness_tests(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        mode = payload.get("mode")
        if mode not in ("keep_latest", "all"):
            return self._json_error('mode must be "keep_latest" or "all"', status_code=400)
        deleted = await asyncio.to_thread(
            self.store.delete_harness_probe_data, keep_latest=mode == "keep_latest"
        )
        return JSONResponse(
            {
                "ok": True,
                "deleted": deleted,
                "harness_tests": await asyncio.to_thread(self._harness_tests_payload),
                "transcript": await asyncio.to_thread(self._transcript_settings_payload),
            },
            headers=self._no_store_headers(),
        )

    async def api_delete_harness_tests(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        label = _normalize_harness_label(request.query_params.get("harness", ""))
        if not label:
            return self._json_error("harness is required", status_code=400)
        deleted = await asyncio.to_thread(self.store.delete_harness_probe_data, harness_label=label)
        return JSONResponse(
            {
                "ok": True,
                "deleted": deleted,
                "harness_tests": await asyncio.to_thread(self._harness_tests_payload),
                "transcript": await asyncio.to_thread(self._transcript_settings_payload),
            },
            headers=self._no_store_headers(),
        )

    def _harness_tests_payload(self) -> dict[str, Any]:
        now = int(time.time())
        return {
            "suites": [
                public_harness_suite(suite, now=now)
                for suite in self.store.list_latest_harness_probe_suites()
            ],
            "all_suites": [
                public_harness_suite(suite, now=now)
                for suite in self.store.list_all_harness_probe_suites()
            ],
            "sessions": self.store.list_harness_probe_sessions(),
            "cleanup": self.store.count_harness_probe_cleanup(),
            "start_chars": SUITE_START_CHARS,
            "content_profiles": sorted(PROBE_PROFILES),
            "chars_per_token": CHARS_PER_TOKEN,
            "estimated_chars_per_line": ESTIMATED_CHARS_PER_LINE,
        }

    async def api_update_tool_output_settings(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        try:
            mode = validate_tool_output_mode(payload.get("mode"))
        except ValueError as exc:
            return self._json_error(str(exc), status_code=400)
        if not self.store.set_tool_output_mode_if_restart_not_pending(mode):
            return self._json_error(
                "A Bridge restart is already in progress. Wait for it to finish before changing the mode.",
                status_code=409,
            )
        return JSONResponse(
            {"ok": True, "tool_output": self._tool_output_settings_payload()},
            headers=self._no_store_headers(),
        )

    async def api_service_status(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        return JSONResponse(
            {"ok": True, "tool_output": self._tool_output_settings_payload()},
            headers=self._no_store_headers(),
        )

    async def api_restart_service(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        reservation, _ = self.store.reserve_tool_output_restart(self.active_tool_output_mode)
        if reservation == "pending":
            return self._json_error("A Bridge restart is already in progress.", status_code=409)
        if reservation == "not_required":
            return self._json_error("No pending tool output change requires a restart.", status_code=409)
        if self.restart_requester is None:
            self.store.clear_tool_output_restart_pending()
            return self._json_error("Service restart is unavailable on this deployment.", status_code=503)
        try:
            await self.restart_requester()
        except (OSError, RuntimeError) as exc:
            self.store.clear_tool_output_restart_pending()
            return self._json_error(f"Could not request service restart: {exc}", status_code=503)
        return JSONResponse(
            {
                "ok": True,
                "restart_requested": True,
                "tool_output": self._tool_output_settings_payload(),
                "message": (
                    "Bridge restart requested. After it returns, refresh the tool list or reconnect "
                    "the connector in every harness."
                ),
            },
            status_code=202,
            headers=self._no_store_headers(),
        )

    async def api_update_search_settings(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        try:
            config = self._validated_search_config(payload)
            previous = self.search.get_config()
            index = self.search.index_status(sync=False)
            build_sensitive_change = (
                config.enabled != previous.enabled
                or config.index_signature() != previous.index_signature()
            )
            if index["status"] in {"queued", "building"} and build_sensitive_change:
                return self._json_error(
                    "Stop the active vector build before changing RAG sources or group consent.",
                    status_code=409,
                )
            self.search.set_config(config)
            index = await asyncio.to_thread(self.maybe_schedule_search_rebuild)
        except (TypeError, ValueError) as exc:
            return self._json_error(str(exc), status_code=400)
        return JSONResponse(
            {
                "ok": True,
                "settings": await asyncio.to_thread(self._settings_payload),
                "index": index,
            },
            headers=self._no_store_headers(),
        )

    async def api_update_provider_settings(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        for provider, setting_key in (("openai", OPENAI_KEY_SETTING), ("cohere", COHERE_KEY_SETTING)):
            if provider not in payload:
                continue
            value = str(payload.get(provider, "")).strip()
            if not value:
                return self._json_error(f"{provider} key must not be empty.", status_code=400)
            self.store.set_app_setting(setting_key, self._encrypt_secret(value))
            if provider == "openai":
                self.store.set_app_setting(AI_RENAME_API_KEY_SETTING, self._encrypt_secret(value))
        return JSONResponse({"ok": True, "settings": await asyncio.to_thread(self._settings_payload)},
                            headers=self._no_store_headers())

    async def api_delete_provider_key(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        provider = request.path_params.get("provider", "")
        keys = {"openai": OPENAI_KEY_SETTING, "cohere": COHERE_KEY_SETTING}
        if provider not in keys:
            return self._json_error("Unknown provider.", status_code=404)
        self.store.delete_app_setting(keys[provider])
        if provider == "openai":
            self.store.delete_app_setting(AI_RENAME_API_KEY_SETTING)
            self.search.cancel_rebuild()
        return JSONResponse({"ok": True, "settings": await asyncio.to_thread(self._settings_payload)},
                            headers=self._no_store_headers())

    async def api_search(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        query = str(payload.get("query", "")).strip()
        mode = str(payload.get("mode", "auto")).strip().lower()
        if not query:
            return self._json_error("query must not be empty.", status_code=400)
        if len(query) > 1000:
            return self._json_error("query must be 1000 characters or fewer.", status_code=400)
        config = self.search.get_config()
        started = time.monotonic()
        try:
            if mode == "basic":
                results, match = await asyncio.to_thread(
                    self.search.bm25_search, query, limit=config.result_limit,
                    source_kinds=config.source_kinds(),
                )
                await asyncio.to_thread(self.search.attach_passages, results, query, config)
                data = {
                    "results": results, "local_only_results": [], "warning": None,
                    "engine": {"semantic": False, "rerank": False, "match": match,
                               "semantic_note": "BM25 only"},
                }
            elif mode in {"auto", "hybrid"}:
                data = await asyncio.to_thread(
                    self.search.search, query,
                    openai_api_key=self._read_provider_key("openai"),
                    cohere_api_key=self._read_provider_key("cohere"),
                    config=config,
                )
            else:
                return self._json_error("mode must be auto or basic.", status_code=400)
        except ValueError as exc:
            return self._json_error(str(exc), status_code=400)
        except Exception as exc:
            return self._json_error(f"Search failed: {exc}", status_code=502)
        group_map = {item["group_id"]: item for item in self.store.list_session_groups()}
        for lane in ("results", "local_only_results"):
            for result in data[lane]:
                result["group"] = group_map.get(result["group_id"])
        data["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        return JSONResponse({"ok": True, "mode": mode, **data}, headers=self._no_store_headers())

    async def api_search_index(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        index = await asyncio.to_thread(self.maybe_schedule_search_rebuild)
        return JSONResponse({"ok": True, "index": index}, headers=self._no_store_headers())

    async def api_search_index_estimate(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        try:
            config = self._validated_search_config(payload)
            estimate = await asyncio.to_thread(self.search.estimate_index, config)
        except (TypeError, ValueError) as exc:
            return self._json_error(str(exc), status_code=400)
        return JSONResponse(
            {"ok": True, "estimate": estimate},
            headers=self._no_store_headers(),
        )

    async def api_rebuild_search_index(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        try:
            index = self.search.start_rebuild(
                self._read_provider_key("openai"), self.search.get_config()
            )
        except (ValueError, RuntimeError) as exc:
            return self._json_error(str(exc), status_code=400)
        return JSONResponse({"ok": True, "index": index}, status_code=202,
                            headers=self._no_store_headers())

    async def api_cancel_search_index(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        return JSONResponse({"ok": True, "index": self.search.cancel_rebuild()},
                            headers=self._no_store_headers())

    async def api_delete_search_index(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        status = self.search.index_status(sync=False)
        if status["status"] in {"queued", "building"}:
            return self._json_error("Stop the active build before deleting the index.", status_code=409)
        return JSONResponse({"ok": True, "index": self.search.delete_vector_index()},
                            headers=self._no_store_headers())

    async def api_update_ai_settings(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error

        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error

        if "api_key" in payload:
            api_key = str(payload.get("api_key", "")).strip()
            if not api_key:
                return self._json_error("api_key must not be empty.", status_code=400)
            encrypted = self._encrypt_secret(api_key)
            self.store.set_app_setting(AI_RENAME_API_KEY_SETTING, encrypted)
            self.store.set_app_setting(OPENAI_KEY_SETTING, encrypted)

        if "model" in payload:
            model = str(payload.get("model", "")).strip() or AI_RENAME_DEFAULT_MODEL
            if len(model) > 96:
                return self._json_error("model must be 96 characters or fewer.", status_code=400)
            self.store.set_app_setting(AI_RENAME_MODEL_SETTING, model)
            self.store.set_app_setting(RENAME_MODEL_SETTING, model)

        return JSONResponse(
            {"ok": True, "settings": self._ai_settings_payload()},
            headers=self._no_store_headers(),
        )

    async def api_delete_ai_key(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        self.store.delete_app_setting(AI_RENAME_API_KEY_SETTING)
        self.store.delete_app_setting(OPENAI_KEY_SETTING)
        self.search.cancel_rebuild()
        return JSONResponse(
            {"ok": True, "settings": self._ai_settings_payload()},
            headers=self._no_store_headers(),
        )

    async def api_sessions(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        sessions = self.store.list_sessions()
        chapter_states = self.store.chapter_states()
        states = self.states.states()
        for item in sessions:
            item["chapters"] = chapter_states.get(item["session_id"])
            item["state"] = _state_list_payload(states.get(item["session_id"]))
        return JSONResponse(
            {
                "ok": True,
                "sessions": sessions,
            },
            headers=self._no_store_headers(),
        )

    async def api_session_groups(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        return JSONResponse(
            {"ok": True, "groups": self.store.list_session_groups()},
            headers=self._no_store_headers(),
        )

    async def api_create_session_group(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        try:
            group = self.store.create_session_group(
                name=str(payload.get("name", "")),
                color=str(payload.get("color", "")),
                icon_key=str(payload.get("icon_key", "")),
                group_id=str(payload.get("group_id", "")),
                description=str(payload.get("description", "")),
            )
        except ValueError as exc:
            return self._value_error(exc)
        return JSONResponse(
            {"ok": True, "group": _session_group_payload(group)},
            headers=self._no_store_headers(),
        )

    async def api_update_session_group(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        fields: dict[str, Any] = {}
        for key in ("name", "color", "icon_key", "description"):
            if key in payload:
                fields[key] = str(payload[key])
        if "is_sensitive" in payload:
            if not isinstance(payload["is_sensitive"], bool):
                return self._json_error("is_sensitive must be a boolean.", status_code=400)
            fields["is_sensitive"] = payload["is_sensitive"]
        if not fields:
            return self._json_error("No editable session group fields provided.", status_code=400)
        try:
            group_id = request.path_params["group_id"]
            with self.search.external_scope_mutation():
                current = self.store.get_session_group(group_id)
                if current is None:
                    raise ValueError(f"Unknown session group: {group_id}")
                if current.is_system:
                    raise ValueError("System session groups cannot be edited")
                enabling_sensitive = fields.get("is_sensitive") is True and not current.is_sensitive
                config = self.search.get_config()
                if enabling_sensitive and group_id in config.included_group_ids:
                    index = self.search.index_status(sync=False)
                    if index["status"] in {"queued", "building"}:
                        return self._json_error(
                            "Stop the active vector build before marking this group sensitive.",
                            status_code=409,
                        )
                    config_payload = config.to_dict()
                    config_payload["included_group_ids"] = [
                        item for item in config.included_group_ids if item != group_id
                    ]
                    self.search.set_config(SearchConfig.from_dict(config_payload))
                group = self.store.update_session_group(group_id, **fields)
                external_config = self.search.effective_external_config(self.search.get_config())
            if enabling_sensitive and external_config.included_group_ids and external_config.enabled:
                # Drop the group's vectors now, whatever the update schedule says.
                api_key = self._read_provider_key("openai")
                if api_key:
                    await asyncio.to_thread(self.search.start_rebuild, api_key)
        except ValueError as exc:
            return self._value_error(exc)
        return JSONResponse(
            {"ok": True, "group": _session_group_payload(group)},
            headers=self._no_store_headers(),
        )

    async def api_delete_session_group(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request, allow_empty=True)
        if parse_error:
            return parse_error
        destination_group_id = str(payload.get("destination_group_id", "")) if payload else ""
        try:
            group = self.store.delete_session_group(
                request.path_params["group_id"],
                destination_group_id=destination_group_id,
            )
        except ValueError as exc:
            return self._value_error(exc)
        return JSONResponse(
            {"ok": True, "group": _session_group_payload(group)},
            headers=self._no_store_headers(),
        )

    async def api_session(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error

        session_id = request.path_params["session_id"]
        session = self.store.get_session(session_id)
        if session is None:
            return self._json_error(f"Unknown session_id: {session_id}", status_code=404)

        exchanges = self.store.list_exchanges(session.session_id, include_deleted=True)
        display_timezone = self._display_timezone_name()
        exchange_payloads = [
            _exchange_payload(exchange, timezone_name=display_timezone)
            for exchange in exchanges
        ]
        session_payload = _session_payload(session)
        session_payload["token_count"] = sum(exchange["total_token_count"] for exchange in exchange_payloads)
        files = self.store.list_admin_session_files(
            session_id=session.session_id,
            group_id=session.group_id,
        )
        return JSONResponse(
            {
                "ok": True,
                "display_timezone": display_timezone,
                "session": session_payload,
                "files": {
                    "session": [file for file in files if file["scope_type"] == "session"],
                    "group": [file for file in files if file["scope_type"] == "group"],
                },
                "file_labels": self.store.list_file_labels(session.group_id),
                "exchanges": exchange_payloads,
                "state": self._state_detail(session.session_id),
            },
            headers=self._no_store_headers(),
        )

    async def api_update_session(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        if not {"group_id", "title", "pinned"} & payload.keys():
            return self._json_error("group_id, title or pinned is required.", status_code=400)
        if "pinned" in payload and not isinstance(payload["pinned"], bool):
            return self._json_error("pinned must be a boolean.", status_code=400)
        try:
            session_id = request.path_params["session_id"]
            session = self.store.get_session(session_id)
            if session is None:
                raise ValueError(f"Unknown session_id: {session_id}")
            if "group_id" in payload:
                session = self.store.set_session_group(session.session_id, str(payload.get("group_id", "")))
            if "title" in payload:
                session = self.store.set_session_title(session.session_id, str(payload.get("title", "")))
            if "pinned" in payload:
                session = self.store.set_session_pinned(session.session_id, payload["pinned"])
        except ValueError as exc:
            return self._value_error(exc)
        return JSONResponse(
            {"ok": True, "session": _session_payload(session)},
            headers=self._no_store_headers(),
        )

    async def api_ai_rename_session(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error

        session_id = request.path_params["session_id"]
        try:
            session, provider = await self.titles.rename_now(session_id)
        except TitleError as exc:
            status_code = {"session_unknown": 404, "codex_failed": 502, "codex_busy": 409}.get(exc.code, 400)
            return self._json_error(str(exc), status_code=status_code)
        except ValueError as exc:
            return self._value_error(exc)
        except RuntimeError as exc:
            return self._json_error(str(exc), status_code=502)

        return JSONResponse(
            {"ok": True, "session": _session_payload(session), "title": session.title, "provider": provider},
            headers=self._no_store_headers(),
        )

    def _state_detail(self, session_id: str) -> dict[str, Any] | None:
        detail = _state_detail_payload(self.states.state_for(session_id), self.states.settings())
        if detail is not None:
            # the session view shows "Queued" while the note is due but not started yet
            detail["note_waiting"] = detail["state"] in (PAUSED, DONE, EXPIRED) and self.states.note_waiting(session_id)
        return detail

    def _state_error(self, exc: StateError) -> Response:
        status_code = {"session_unknown": 404, "codex_unavailable": 503, "settings_invalid": 400, "note_invalid": 400}.get(exc.code, 409)
        return self._json_error(str(exc), status_code=status_code)

    async def api_set_session_state(self, request: Request) -> Response:
        """The owner's choice for a session: active (Keep active), paused or done."""
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        session_id = request.path_params["session_id"]
        choice = payload.get("state") if isinstance(payload, dict) else None
        if choice not in ("active", PAUSED, DONE):
            return self._json_error("state must be active, paused or done.", status_code=400)

        def apply() -> dict[str, Any] | None:
            if self.store.get_session(session_id) is None:
                return None
            if choice == "active":
                # Keep active: no decision, and another full stretch counted from now.
                days = self.states.settings()["expire_after_days"]
                self.store.set_session_state(session_id, None)
                self.store.set_session_reopened_until(session_id, int(time.time()) + days * STATE_DAY_SECONDS)
            else:
                self.store.set_session_state(session_id, choice)
            return self._state_detail(session_id)

        state = await asyncio.to_thread(apply)
        if state is None:
            return self._json_error(f"Unknown session_id: {session_id}", status_code=404)
        if choice != "active":
            # write the note now instead of at the next scheduler check
            await self.states.tick()
        return JSONResponse({"ok": True, "state": state}, headers=self._no_store_headers())

    async def api_edit_note(self, request: Request) -> Response:
        """The owner's own wording for a session's note."""
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        session_id = request.path_params["session_id"]
        try:
            await asyncio.to_thread(self.states.edit, session_id, (payload or {}).get("content") if isinstance(payload, dict) else None)
        except StateError as exc:
            return self._state_error(exc)
        return JSONResponse({"ok": True, "state": await asyncio.to_thread(self._state_detail, session_id)}, headers=self._no_store_headers())

    async def api_rewrite_note(self, request: Request) -> Response:
        """Write a session's note again now, with the prompt for its state."""
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        session_id = request.path_params["session_id"]
        try:
            self.states.rewrite(session_id)
        except StateError as exc:
            return self._state_error(exc)
        return JSONResponse({"ok": True, "state": await asyncio.to_thread(self._state_detail, session_id)}, headers=self._no_store_headers())

    async def api_update_session_states_settings(self, request: Request) -> Response:
        """Settings › Session states."""
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        try:
            await asyncio.to_thread(self.states.save_settings, payload)
        except StateError as exc:
            return self._state_error(exc)
        return JSONResponse({"ok": True, "settings": await asyncio.to_thread(self._settings_payload)},
                            headers=self._no_store_headers())

    async def api_fill_notes(self, request: Request) -> Response:
        """Fill notes: what it would write, and how a run is going."""
        _, error = self._require_admin(request)
        if error:
            return error
        estimate = await asyncio.to_thread(self.states.fill_estimate)
        return JSONResponse({"ok": True, "estimate": estimate, "fill": self.states.payload()["fill"]}, headers=self._no_store_headers())

    async def api_fill_notes_start(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        try:
            fill = self.states.start_fill()
        except StateError as exc:
            return self._state_error(exc)
        return JSONResponse({"ok": True, "fill": fill}, headers=self._no_store_headers())

    async def api_fill_notes_pause(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        return JSONResponse({"ok": True, "fill": self.states.pause_fill()}, headers=self._no_store_headers())

    def _api_title(self, first_user_message: str, max_words: int) -> str:
        api_key = self._read_ai_api_key()
        if not api_key:
            raise RuntimeError("AI rename API key is not configured.")
        model = self.store.get_app_setting(AI_RENAME_MODEL_SETTING) or AI_RENAME_DEFAULT_MODEL
        return _suggest_session_title(api_key, model, first_user_message, max_words)

    async def api_update_title_settings(self, request: Request) -> Response:
        """Settings › Titles: automatic naming, both rename models, max words and the list button."""
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        payload = dict(payload)
        general: dict[str, Any] = {}
        for key in ("rename_model", "rename_max_words"):
            if key in payload:
                general[key] = payload.pop(key)
        if "rename_model" in general:
            model = str(general["rename_model"]).strip() or AI_RENAME_DEFAULT_MODEL
            if len(model) > 96:
                return self._json_error("rename_model must be 96 characters or fewer.", status_code=400)
            general["rename_model"] = model
        if "rename_max_words" in general:
            max_words = general["rename_max_words"]
            if (
                isinstance(max_words, bool)
                or not isinstance(max_words, int)
                or not AI_RENAME_MIN_MAX_WORDS <= max_words <= AI_RENAME_MAX_MAX_WORDS
            ):
                return self._json_error(
                    f"rename_max_words must be a whole number from {AI_RENAME_MIN_MAX_WORDS} "
                    f"to {AI_RENAME_MAX_MAX_WORDS}.",
                    status_code=400,
                )
        if payload:
            try:
                self.titles.save_settings(payload)
            except TitleError as exc:
                return self._json_error(str(exc), status_code=400)
        if "rename_model" in general:
            self.store.set_app_setting(RENAME_MODEL_SETTING, general["rename_model"])
            self.store.set_app_setting(AI_RENAME_MODEL_SETTING, general["rename_model"])
        if "rename_max_words" in general:
            self.store.set_app_setting(AI_RENAME_MAX_WORDS_SETTING, str(general["rename_max_words"]))
        return JSONResponse({"ok": True, "settings": await asyncio.to_thread(self._settings_payload)},
                            headers=self._no_store_headers())

    async def api_file(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        file_id, path_error = _path_file_id(request)
        if path_error:
            return path_error
        saved = self.store.get_session_file(file_id)
        if saved is None:
            return self._json_error(f"Unknown file_id: {file_id}", status_code=404)
        return JSONResponse(
            {"ok": True, "file": session_file_payload(saved, include_content=True)},
            headers=self._no_store_headers(),
        )

    async def api_file_raw(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        file_id, path_error = _path_file_id(request)
        if path_error:
            return path_error
        binary_record = await asyncio.to_thread(self.store.get_session_file_binary, file_id)
        if binary_record is None:
            return self._json_error(f"Unknown file_id: {file_id}", status_code=404)
        filename, content_kind, mime_type, binary_content = binary_record
        if content_kind not in {"pdf", "image"} or binary_content is None:
            return self._json_error("Raw binary content is available only for PDF and image files.", status_code=400)
        disposition = "attachment" if request.query_params.get("download") == "1" else "inline"
        encoded_filename = urllib.parse.quote(filename, safe="")
        return Response(
            binary_content,
            media_type=mime_type,
            headers={
                **self._no_store_headers(),
                "Content-Disposition": f"{disposition}; filename*=UTF-8''{encoded_filename}",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def api_file_thumbnail(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        file_id, path_error = _path_file_id(request)
        if path_error:
            return path_error
        binary_record = await asyncio.to_thread(self.store.get_session_file_binary, file_id)
        if binary_record is None:
            return self._json_error(f"Unknown file_id: {file_id}", status_code=404)
        _, content_kind, _, binary_content = binary_record
        if content_kind != "image" or binary_content is None:
            return self._json_error("Thumbnails are available only for images.", status_code=400)
        cache_key = (file_id, hashlib.sha256(binary_content).hexdigest())
        thumbnail = self._thumbnail_cache.get(cache_key)
        if thumbnail is None:
            try:
                thumbnail = await run_image_worker(thumbnail_image_isolated, binary_content)
            except ImageWorkerBusyError as exc:
                return JSONResponse(
                    {"ok": False, "error": str(exc)},
                    status_code=503,
                    headers={**self._no_store_headers(), "Retry-After": "2"},
                )
            except ValueError as exc:
                return self._json_error(str(exc), status_code=422)
            self._thumbnail_cache[cache_key] = thumbnail
            while len(self._thumbnail_cache) > THUMBNAIL_CACHE_ENTRIES:
                self._thumbnail_cache.pop(next(iter(self._thumbnail_cache)))
        return Response(
            thumbnail,
            media_type="image/jpeg",
            headers={
                # Image files cannot be edited and file ids are never reused.
                "Cache-Control": "private, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def api_create_file_label(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        selected, selection_error = self._selected_session(request)
        if selection_error:
            return selection_error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        if set(payload) != {"name", "color"}:
            return self._json_error("A label needs exactly name and color.", status_code=400)
        try:
            label = self.store.create_file_label(selected.group_id, payload["name"], payload["color"])
        except ValueError as exc:
            return self._value_error(exc)
        return JSONResponse({"ok": True, "label": label}, headers=self._no_store_headers())

    async def api_update_file_label(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        selected, selection_error = self._selected_session(request)
        if selection_error:
            return selection_error
        label_id, path_error = _path_label_id(request)
        if path_error:
            return path_error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        if not payload or not set(payload) <= {"name", "color"}:
            return self._json_error("Change the label's name, color, or both.", status_code=400)
        try:
            label = self.store.update_file_label(
                label_id,
                group_id=selected.group_id,
                name=payload.get("name"),
                color=payload.get("color"),
            )
        except ValueError as exc:
            return self._value_error(exc)
        return JSONResponse({"ok": True, "label": label}, headers=self._no_store_headers())

    async def api_delete_file_label(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        selected, selection_error = self._selected_session(request)
        if selection_error:
            return selection_error
        label_id, path_error = _path_label_id(request)
        if path_error:
            return path_error
        try:
            label = self.store.delete_file_label(label_id, group_id=selected.group_id)
        except ValueError as exc:
            return self._value_error(exc)
        return JSONResponse({"ok": True, "label": label}, headers=self._no_store_headers())

    async def api_assign_file_label(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        selected, selection_error = self._selected_session(request)
        if selection_error:
            return selection_error
        label_id, path_error = _path_label_id(request)
        if path_error:
            return path_error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        file_ids = payload.get("file_ids")
        assigned = payload.get("assigned")
        if (
            set(payload) != {"file_ids", "assigned"}
            or not isinstance(assigned, bool)
            or not isinstance(file_ids, list)
            or not all(isinstance(item, int) and not isinstance(item, bool) for item in file_ids)
        ):
            return self._json_error(
                "Send file_ids as a list of integers and assigned as true or false.",
                status_code=400,
            )
        try:
            labels = self.store.set_file_label_assignment(
                label_id,
                file_ids,
                assigned=assigned,
                session_id=selected.session_id,
            )
        except SessionFileConflictError as exc:
            return self._json_error(str(exc), status_code=409)
        except ValueError as exc:
            return self._value_error(exc)
        return JSONResponse(
            {
                "ok": True,
                "files": [
                    {"file_id": file_id, "label_ids": label_ids}
                    for file_id, label_ids in labels.items()
                ],
            },
            headers=self._no_store_headers(),
        )

    async def pdfjs_asset(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        asset_name = request.path_params.get("asset_name", "")
        if asset_name not in {"pdf.min.mjs", "pdf.worker.min.mjs"}:
            return Response(status_code=404)
        asset_path = self.pdfjs_dir / asset_name
        return FileResponse(
            asset_path,
            media_type="text/javascript",
            headers={
                "Cache-Control": "private, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def d3_asset(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        return FileResponse(
            ROOT / "vendor" / "d3" / "d3.min.js",
            media_type="text/javascript",
            headers={
                "Cache-Control": "private, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def brand_asset(self, request: Request) -> Response:
        _, error = self._require_admin(request)
        if error:
            return error
        asset_name = str(request.path_params.get("asset_path", "")).strip("/")
        relative_path = Path(asset_name)
        if (
            not asset_name
            or relative_path.is_absolute()
            or any(part in {"", ".", ".."} for part in relative_path.parts)
        ):
            return Response(status_code=404)
        media_type = BRAND_ASSET_MEDIA_TYPES.get(relative_path.suffix.lower())
        if media_type is None:
            return Response(status_code=404)
        try:
            brand_root = self.brand_dir.resolve()
            asset_path = (self.brand_dir / relative_path).resolve()
            if not asset_path.is_relative_to(brand_root) or not asset_path.is_file():
                return Response(status_code=404)
        except OSError:
            return Response(status_code=404)
        return FileResponse(
            asset_path,
            media_type=media_type,
            headers={
                "Cache-Control": "private, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def api_upload_file(self, request: Request) -> Response:
        admin_session, error = self._require_admin_mutation(request)
        if error:
            return error
        selected, selection_error = self._selected_session(request)
        if selection_error:
            return selection_error

        payload, parse_error = await _bounded_json_body(
            request,
            max_bytes=ADMIN_FILE_UPLOAD_MAX_BODY_BYTES,
        )
        if parse_error:
            return parse_error
        allowed_keys = {"scope_type", "filename", "content_base64"}
        if set(payload) != allowed_keys:
            return self._json_error(
                "Upload requires exactly scope_type, filename, and content_base64.",
                status_code=400,
            )

        scope_type = payload.get("scope_type")
        filename = payload.get("filename")
        encoded = payload.get("content_base64")
        if scope_type not in {"session", "group"}:
            return self._json_error("scope_type must be session or group.", status_code=400)
        if not isinstance(filename, str):
            return self._json_error("filename must be a string.", status_code=400)
        mime_type = _admin_upload_mime_type(filename)
        if mime_type is None:
            return self._json_error("Unsupported file extension.", status_code=400)
        if not isinstance(encoded, str):
            return self._json_error("content_base64 must be a string.", status_code=400)
        try:
            if mime_type in IMAGE_EXTENSIONS.values():
                saved = await run_image_worker(
                    self._ingest_admin_image, selected.session_id, scope_type,
                    filename, encoded, admin_session["username"],
                )
            elif mime_type == "application/pdf":
                saved = await run_pdf_worker(
                    self._ingest_admin_pdf,
                    selected.session_id,
                    scope_type,
                    filename,
                    encoded,
                    admin_session["username"],
                )
            else:
                try:
                    raw = base64.b64decode(encoded, validate=True)
                except (ValueError, binascii.Error):
                    return self._json_error("content_base64 must be valid base64.", status_code=400)
                if len(raw) > MAX_SESSION_FILE_BYTES:
                    return self._json_error(
                        f"File content must be at most {MAX_SESSION_FILE_BYTES} UTF-8 bytes.",
                        status_code=400,
                    )
                try:
                    content = raw.decode("utf-8-sig")
                except UnicodeDecodeError:
                    return self._json_error("File content must be valid UTF-8.", status_code=400)
                if scope_type == "session":
                    saved = self.store.save_session_file(
                        selected.session_id,
                        filename,
                        content,
                        mime_type=mime_type,
                        created_by=admin_session["username"],
                    )
                else:
                    saved = self.store.save_group_file_for_session(
                        selected.session_id,
                        filename,
                        content,
                        mime_type=mime_type,
                        created_by=admin_session["username"],
                    )
        except (PdfWorkerBusyError, ImageWorkerBusyError) as exc:
            return JSONResponse(
                {"ok": False, "error": str(exc)},
                status_code=503,
                headers={**self._no_store_headers(), "Retry-After": "2"},
            )
        except (PdfStorageQuotaError, ImageStorageQuotaError) as exc:
            return self._json_error(str(exc), status_code=507)
        except ValueError as exc:
            return self._value_error(exc)
        return JSONResponse(
            {"ok": True, "file": session_file_payload(saved)},
            headers=self._no_store_headers(),
        )

    def _ingest_admin_image(
        self, session_id: str, scope_type: str, filename: str, encoded: str, created_by: str,
    ) -> SessionFileRecord:
        image = validate_image_isolated(filename, decode_image_base64(encoded))
        return self.store.save_image(
            filename, image, session_id=session_id,
            for_session_group=scope_type == "group", created_by=created_by,
        )

    def _ingest_admin_pdf(
        self,
        session_id: str,
        scope_type: str,
        filename: str,
        encoded: str,
        created_by: str,
    ) -> SessionFileRecord:
        raw = decode_pdf_base64(encoded, max_bytes=MAX_ADMIN_PDF_BYTES)
        extraction = extract_pdf_text_isolated(raw)
        pdf_kwargs = {
            "extracted_text": extraction.content,
            "page_count": extraction.page_count,
            "extraction_status": extraction.extraction_status,
            "extracted_text_bytes": extraction.extracted_text_bytes,
            "created_by": created_by,
        }
        if scope_type == "session":
            return self.store.save_session_pdf(
                session_id,
                filename,
                raw,
                **pdf_kwargs,
            )
        return self.store.save_group_pdf_for_session(
            session_id,
            filename,
            raw,
            **pdf_kwargs,
        )

    async def api_mutate_file(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        selected, selection_error = self._selected_session(request)
        if selection_error:
            return selection_error
        file_id, path_error = _path_file_id(request)
        if path_error:
            return path_error
        saved = self.store.get_session_file(file_id)
        if saved is None or not _file_visible_to_session(saved, selected):
            return self._json_error(f"Unknown file_id: {file_id}", status_code=404)

        payload, parse_error = await _bounded_json_body(
            request,
            max_bytes=ADMIN_FILE_EDIT_MAX_BODY_BYTES,
        )
        if parse_error:
            return parse_error

        edit_keys = {"content", "expected_sha256"}
        move_keys = {"scope_type"}
        try:
            if set(payload) == edit_keys:
                if not isinstance(payload["content"], str):
                    return self._json_error("content must be a string.", status_code=400)
                if not isinstance(payload["expected_sha256"], str):
                    return self._json_error("expected_sha256 must be a string.", status_code=400)
                updated = self.store.update_session_file(
                    file_id,
                    payload["content"],
                    expected_sha256=payload["expected_sha256"],
                    visible_session_id=selected.session_id,
                    visible_group_id=selected.group_id,
                )
            elif set(payload) == move_keys:
                scope_type = payload["scope_type"]
                if scope_type == "session":
                    updated = self.store.move_session_file(
                        file_id,
                        scope_type="session",
                        session_id=selected.session_id,
                        visible_session_id=selected.session_id,
                        visible_group_id=selected.group_id,
                    )
                elif scope_type == "group":
                    updated = self.store.move_session_file(
                        file_id,
                        scope_type="group",
                        group_id=selected.group_id,
                        visible_session_id=selected.session_id,
                        visible_group_id=selected.group_id,
                    )
                else:
                    return self._json_error("scope_type must be session or group.", status_code=400)
            else:
                return self._json_error(
                    "Provide exactly one edit (content and expected_sha256) or one move (scope_type).",
                    status_code=400,
                )
        except SessionFileConflictError as exc:
            return self._json_error(str(exc), status_code=409)
        except ValueError as exc:
            return self._value_error(exc)
        return JSONResponse(
            {"ok": True, "file": session_file_payload(updated)},
            headers=self._no_store_headers(),
        )

    async def api_delete_file(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        selected, selection_error = self._selected_session(request)
        if selection_error:
            return selection_error
        file_id, path_error = _path_file_id(request)
        if path_error:
            return path_error
        saved = self.store.get_session_file(file_id)
        if saved is None or not _file_visible_to_session(saved, selected):
            return self._json_error(f"Unknown file_id: {file_id}", status_code=404)
        try:
            deleted = self.store.delete_session_file(
                file_id,
                visible_session_id=selected.session_id,
                visible_group_id=selected.group_id,
            )
        except SessionFileConflictError as exc:
            return self._json_error(str(exc), status_code=409)
        except ValueError as exc:
            return self._value_error(exc)
        return JSONResponse(
            {"ok": True, "file": session_file_payload(deleted)},
            headers=self._no_store_headers(),
        )

    def _selected_session(
        self,
        request: Request,
    ) -> tuple[SessionRecord | None, JSONResponse | None]:
        session_id = request.path_params.get("session_id", "")
        selected = self.store.get_session(session_id)
        if selected is None:
            return None, self._json_error(f"Unknown session_id: {session_id}", status_code=404)
        return selected, None

    async def api_update_exchange(self, request: Request) -> Response:
        session, error = self._require_admin_mutation(request)
        if error:
            return error
        exchange_id, error_response = _path_exchange_id(request)
        if error_response:
            return error_response

        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error

        fields = {
            key: payload[key]
            for key in ("model_name", "user_message", "assistant_response")
            if key in payload
        }
        if not fields:
            return self._json_error("No editable fields provided.", status_code=400)

        try:
            exchange = self.store.update_exchange(exchange_id, actor=session["username"], **fields)
        except ValueError as exc:
            return self._value_error(exc)
        return JSONResponse(
            {"ok": True, "exchange": _exchange_payload(exchange, timezone_name=self._display_timezone_name())},
            headers=self._no_store_headers(),
        )

    async def api_delete_exchange(self, request: Request) -> Response:
        session, error = self._require_admin_mutation(request)
        if error:
            return error
        exchange_id, error_response = _path_exchange_id(request)
        if error_response:
            return error_response

        payload, parse_error = await _json_body(request, allow_empty=True)
        if parse_error:
            return parse_error
        reason = str(payload.get("reason", "")) if payload else ""

        try:
            exchange = self.store.delete_exchange(exchange_id, reason=reason, actor=session["username"])
        except ValueError as exc:
            return self._value_error(exc)
        return JSONResponse(
            {"ok": True, "exchange": _exchange_payload(exchange, timezone_name=self._display_timezone_name())},
            headers=self._no_store_headers(),
        )

    async def api_restore_exchange(self, request: Request) -> Response:
        session, error = self._require_admin_mutation(request)
        if error:
            return error
        exchange_id, error_response = _path_exchange_id(request)
        if error_response:
            return error_response

        try:
            exchange = self.store.restore_exchange(exchange_id, actor=session["username"])
        except ValueError as exc:
            return self._value_error(exc)
        return JSONResponse(
            {"ok": True, "exchange": _exchange_payload(exchange, timezone_name=self._display_timezone_name())},
            headers=self._no_store_headers(),
        )

    async def api_mask_exchange_response(self, request: Request) -> Response:
        return await self._api_set_exchange_response_masked(request, masked=True)

    async def api_unmask_exchange_response(self, request: Request) -> Response:
        return await self._api_set_exchange_response_masked(request, masked=False)

    async def _api_set_exchange_response_masked(self, request: Request, *, masked: bool) -> Response:
        session, error = self._require_admin_mutation(request)
        if error:
            return error
        exchange_id, error_response = _path_exchange_id(request)
        if error_response:
            return error_response

        try:
            if masked:
                exchange = self.store.mask_exchange_response(exchange_id, actor=session["username"])
            else:
                exchange = self.store.unmask_exchange_response(exchange_id, actor=session["username"])
        except ValueError as exc:
            return self._value_error(exc)
        return JSONResponse(
            {
                "ok": True,
                "exchange": _exchange_payload(
                    exchange,
                    timezone_name=self._display_timezone_name(),
                ),
            },
            headers=self._no_store_headers(),
        )

    def _require_admin(self, request: Request) -> tuple[dict[str, Any], Response | None]:
        session = self._read_cookie(request)
        if session:
            return session, None
        if request.url.path.startswith("/admin/api/"):
            return {}, self._json_error("Admin login required.", status_code=401)
        next_path = _safe_next(request.url.path)
        return {}, RedirectResponse(f"/admin/login?next={next_path}", status_code=303)

    def _require_admin_mutation(self, request: Request) -> tuple[dict[str, Any], Response | None]:
        session, error = self._require_admin(request)
        if error:
            return session, error
        if request.headers.get("x-csrf-token") != session["csrf"]:
            return session, self._json_error("Invalid CSRF token.", status_code=403)
        return session, None

    def _make_cookie(self, username: str) -> str:
        payload = {
            "username": username,
            "csrf": token_urlsafe(24),
            "exp": int(time.time()) + ADMIN_SESSION_SECONDS,
        }
        data = base64.urlsafe_b64encode(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).decode("ascii").rstrip("=")
        signature = self._signature(data)
        return f"{data}.{signature}"

    def _read_cookie(self, request: Request) -> dict[str, Any] | None:
        cookie = request.cookies.get(ADMIN_COOKIE)
        if not cookie or "." not in cookie:
            return None
        data, signature = cookie.rsplit(".", 1)
        if not hmac.compare_digest(signature, self._signature(data)):
            return None
        try:
            payload = json.loads(_b64decode(data).decode("utf-8"))
        except (ValueError, json.JSONDecodeError):
            return None
        if not isinstance(payload, dict) or int(payload.get("exp", 0)) < time.time():
            return None
        if not isinstance(payload.get("username"), str) or not isinstance(payload.get("csrf"), str):
            return None
        return payload

    def _signature(self, data: str) -> str:
        return hmac.new(self.settings.secret_key.encode("utf-8"), data.encode("utf-8"), hashlib.sha256).hexdigest()

    def _display_timezone_name(self) -> str:
        try:
            return resolve_timezone_name(self.store.get_app_setting(DISPLAY_TIMEZONE_SETTING_KEY))
        except ValueError:
            self.store.set_app_setting(DISPLAY_TIMEZONE_SETTING_KEY, DEFAULT_DISPLAY_TIMEZONE_NAME)
            return DEFAULT_DISPLAY_TIMEZONE_NAME

    def _rename_max_words(self) -> int:
        try:
            value = int(self.store.get_app_setting(AI_RENAME_MAX_WORDS_SETTING) or AI_RENAME_DEFAULT_MAX_WORDS)
        except ValueError:
            return AI_RENAME_DEFAULT_MAX_WORDS
        return min(max(value, AI_RENAME_MIN_MAX_WORDS), AI_RENAME_MAX_MAX_WORDS)

    def _ai_settings_payload(self) -> dict[str, Any]:
        api_key = self._read_ai_api_key()
        model = self.store.get_app_setting(AI_RENAME_MODEL_SETTING) or AI_RENAME_DEFAULT_MODEL
        return {
            "configured": bool(api_key),
            "api_key_preview": _secret_preview(api_key) if api_key else "",
            "model": model,
            "title_max_chars": SESSION_TITLE_MAX_CHARS,
        }
    def _read_provider_key(self, provider: str) -> str:
        setting_key = OPENAI_KEY_SETTING if provider == "openai" else COHERE_KEY_SETTING
        encrypted = self.store.get_app_setting(setting_key)
        if not encrypted and provider == "openai":
            encrypted = self.store.get_app_setting(AI_RENAME_API_KEY_SETTING)
        if not encrypted:
            return ""
        try:
            return self._decrypt_secret(encrypted)
        except (InvalidToken, ValueError):
            return ""

    def _display_timezone(self) -> str:
        try:
            return resolve_timezone_name(self.store.get_app_setting(DISPLAY_TIMEZONE_SETTING_KEY))
        except ValueError:
            return "UTC"

    def maybe_schedule_search_rebuild(self) -> dict[str, Any]:
        """Refresh source state and queue a due index update without blocking callers.

        Automatic updates follow the Semantic schedule and stop while the
        "Runs models" master switch is off.
        """
        return self.search.maybe_start_rebuild(
            self._read_provider_key("openai"),
            timezone_name=self._display_timezone(),
            paused=not self.store.get_token_features()["enabled"],
        )

    def _search_schedule_payload(self) -> dict[str, Any]:
        return {
            **self.search.get_schedule(),
            "next_run_at": self.search.next_update_at(self._display_timezone()),
            "paused": not self.store.get_token_features()["enabled"],
        }

    async def api_update_search_schedule(self, request: Request) -> Response:
        _, error = self._require_admin_mutation(request)
        if error:
            return error
        payload, parse_error = await _json_body(request)
        if parse_error:
            return parse_error
        try:
            await asyncio.to_thread(self.search.set_schedule, payload)
        except (TypeError, ValueError) as exc:
            return self._json_error(str(exc), status_code=400)
        return JSONResponse(
            {"ok": True, "schedule": await asyncio.to_thread(self._search_schedule_payload)},
            headers=self._no_store_headers(),
        )

    def _operational_status_payload(self) -> dict[str, Any]:
        cached: dict[str, Any] = {}
        path = self.settings.operational_status_file
        if path is not None:
            try:
                candidate = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(candidate, dict):
                    cached = candidate
            except (OSError, json.JSONDecodeError):
                cached = {}

        update = _public_keys(
            cached.get("update"),
            {"state", "current", "latest", "last_checked", "release_url", "error"},
        )
        if update.get("state") not in {"current", "available", "unknown"}:
            update["state"] = "unknown"
        update.setdefault("current", BRIDGE_VERSION)

        checks = []
        raw_checks = cached.get("checks")
        if isinstance(raw_checks, list):
            for check in raw_checks:
                public = _public_keys(
                    check,
                    {"id", "label", "state", "message", "remediation"},
                )
                if public:
                    checks.append(public)

        version = _public_keys(cached.get("version"), {"current", "database_schema"})
        version.setdefault("current", BRIDGE_VERSION)
        if BRIDGE_VERSION_LABEL is not None:
            version["label"] = BRIDGE_VERSION_LABEL
        version["database_schema"] = self.store.schema_version()
        installation = _public_keys(
            cached.get("installation"),
            {"mode", "public_base_url", "resource_path", "installed_at"},
        )
        installation.setdefault("mode", "managed" if path is not None else "unmanaged")
        installation.setdefault("public_base_url", self.settings.public_base_url)
        installation.setdefault("resource_path", self.settings.resource_path)

        refreshed_at = None
        if path is not None:
            try:
                refreshed_at = int(path.stat().st_mtime)
            except OSError:
                pass
        overall = cached.get("overall", "unknown")
        if overall not in {"healthy", "attention", "failed", "incomplete", "unknown"}:
            overall = "unknown"
        return {
            "format_version": 1,
            "overall": overall,
            "version": version,
            "update": update,
            "checks": checks,
            "installation": installation,
            "last_operation": _public_keys(
                cached.get("last_operation"),
                {"operation", "state", "previous_version", "version", "finished_at"},
            ) or None,
            "refreshed_at": refreshed_at,
            "live": {"application": "pass", "database": "pass"},
        }

    def _settings_payload(self) -> dict[str, Any]:
        openai_key = self._read_provider_key("openai")
        cohere_key = self._read_provider_key("cohere")
        rename_model = (
            self.store.get_app_setting(RENAME_MODEL_SETTING)
            or self.store.get_app_setting(AI_RENAME_MODEL_SETTING)
            or AI_RENAME_DEFAULT_MODEL
        )
        tool_output = self._tool_output_settings_payload()
        return {
            "general": {
                "rename_model": rename_model,
                "rename_max_words": self._rename_max_words(),
                "rename_max_words_range": [AI_RENAME_MIN_MAX_WORDS, AI_RENAME_MAX_MAX_WORDS],
            },
            "titles": self.titles.payload(),
            "session_states": self.states.payload(),
            "api": {
                "openai": {"configured": bool(openai_key), "preview": _secret_preview(openai_key) if openai_key else ""},
                "cohere": {"configured": bool(cohere_key), "preview": _secret_preview(cohere_key) if cohere_key else ""},
            },
            "search": self.search.get_config().to_dict(),
            "groups": self.store.list_session_groups(),
            "index": self.search.index_status(),
            "search_schedule": self._search_schedule_payload(),
            "tool_output": tool_output,
            "transcript": self._transcript_settings_payload(),
            "harness_tests": self._harness_tests_payload(),
        }

    def _transcript_settings_payload(self) -> dict[str, Any]:
        chunk_max_chars, chunk_max_lines = transcript_chunk_limits(
            self.store,
            self.settings.transcript_chunk_max_chars,
            self.settings.transcript_chunk_max_lines,
        )
        output_probe_runs = self.store.list_output_probe_runs(limit=100)
        all_suites = self.store.list_all_harness_probe_suites()
        recommendations = probe_recommendations(
            output_probe_runs,
            tool_output_mode=self.active_tool_output_mode,
            suites=all_suites,
        )
        safe = safe_chunk_recommendation(recommendations)
        if safe is not None:
            safe = {
                **safe,
                "recommended_chunk_lines": recommended_chunk_lines(
                    int(safe["recommended_chunk_chars"]), chunk_max_lines
                ),
            }
        return {
            "chunk_max_chars": chunk_max_chars,
            "chunk_max_lines": chunk_max_lines,
            "default_chunk_max_chars": self.settings.transcript_chunk_max_chars,
            "default_chunk_max_lines": self.settings.transcript_chunk_max_lines,
            "min_chunk_max_chars": MIN_TRANSCRIPT_CHUNK_CHARS,
            "max_chunk_max_chars": MAX_TRANSCRIPT_CHUNK_CHARS,
            "min_chunk_max_lines": MIN_TRANSCRIPT_CHUNK_LINES,
            "max_chunk_max_lines": MAX_TRANSCRIPT_CHUNK_LINES,
            "min_probe_target_chars": MIN_PROBE_TARGET_CHARS,
            "max_probe_target_chars": MAX_PROBE_TARGET_CHARS,
            "safety_margin_percent": round(PROBE_SAFETY_MARGIN * 100),
            "runs": [public_probe_run(run) for run in output_probe_runs],
            "recommendations": recommendations,
            "safe_chunk": safe,
        }

    def _tool_output_settings_payload(self) -> dict[str, Any]:
        configured_mode = configured_tool_output_mode(self.store)
        pending_mode = self.store.get_app_setting(TOOL_OUTPUT_RESTART_PENDING_SETTING)
        return {
            "active_mode": self.active_tool_output_mode,
            "configured_mode": configured_mode,
            "restart_required": configured_mode != self.active_tool_output_mode,
            "restart_pending": pending_mode is not None,
            "pending_mode": pending_mode,
        }

    def _read_ai_api_key(self) -> str:
        return self._read_provider_key("openai")

    def _encrypt_secret(self, value: str) -> str:
        return self._fernet().encrypt(value.encode("utf-8")).decode("ascii")

    def _decrypt_secret(self, value: str) -> str:
        return self._fernet().decrypt(value.encode("ascii")).decode("utf-8")

    def _fernet(self) -> Fernet:
        key = base64.urlsafe_b64encode(hashlib.sha256(self.settings.secret_key.encode("utf-8")).digest())
        return Fernet(key)

    def _login_form(
        self,
        next_path: str,
        error: str | None = None,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> HTMLResponse:
        escaped_next = html.escape(next_path, quote=True)
        panel = f"""        <div class="form-header">
          <p class="eyebrow">Owner sign-in</p>
          <h2 id="login-title">Welcome back</h2>
          <p>Sign in to continue to your Bridge workspace.</p>
        </div>
        {alert_html(error)}
        <form class="login-form" method="post" action="/admin/login">
          <input type="hidden" name="next" value="{escaped_next}">
          <div class="field">
            <label for="username">Username</label>
            <input id="username" name="username" autocomplete="username" placeholder="Enter your username" required>
          </div>
          <div class="field">
            <label for="password">Password</label>
            <input id="password" name="password" type="password" autocomplete="current-password" placeholder="Enter your password" required>
          </div>
          <button class="login-submit" type="submit"><span>Sign in</span>{ARROW_ICON}</button>
        </form>
        <p class="login-footer">{LOCK_ICON}<span>Single-user server · Your session is private and protected.</span></p>"""
        return render_login_page(
            page_title="MCP Session Bridge Admin",
            visual_eyebrow="Private workspace",
            visual_title="The conversation",
            visual_title_accent="continues.",
            visual_copy="A shared notebook between models. Keep every exchange whole, durable, and on your own server.",
            meta_label="SELF-HOSTED · SQLITE",
            meta_text="Whole threads, never distilled",
            panel_html=panel,
            status_code=status_code,
            headers={**self._admin_headers(), **(headers or {})},
        )

    def _value_error(self, exc: ValueError) -> JSONResponse:
        message = str(exc)
        status_code = 404 if message.startswith("Unknown ") else 400
        return self._json_error(message, status_code=status_code)

    def _validated_search_config(self, payload: dict[str, Any]) -> SearchConfig:
        config = SearchConfig.from_dict(payload)
        groups = self.store.list_session_groups()
        known_groups = {item["group_id"] for item in groups}
        unknown = set(config.included_group_ids) - known_groups
        if unknown:
            raise ValueError(f"Unknown group ids: {', '.join(sorted(unknown))}")
        sensitive = {
            item["group_id"] for item in groups if item.get("is_sensitive")
        } & set(config.included_group_ids)
        if sensitive:
            raise ValueError(
                f"Sensitive groups cannot be enabled for external processing: {', '.join(sorted(sensitive))}"
            )
        return config

    @staticmethod
    def _json_error(message: str, status_code: int) -> JSONResponse:
        return JSONResponse({"ok": False, "error": message}, status_code=status_code, headers=AdminHandlers._no_store_headers())

    @classmethod
    def _codex_unavailable(cls) -> JSONResponse:
        return JSONResponse(
            {"ok": False, "error": "Codex App Server is unavailable."},
            status_code=503,
            headers={**cls._no_store_headers(), "Retry-After": "2"},
        )

    @classmethod
    def _codex_error(cls, error: Exception) -> JSONResponse:
        if isinstance(error, CodexUnavailableError):
            return cls._codex_unavailable()
        if isinstance(error, CodexTimeoutError):
            return cls._json_error("Codex App Server request timed out.", status_code=504)
        return cls._json_error("Codex App Server request failed.", status_code=502)

    @staticmethod
    def _admin_headers() -> dict[str, str]:
        return {
            **AdminHandlers._no_store_headers(),
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "same-origin",
        }

    @staticmethod
    def _no_store_headers() -> dict[str, str]:
        return {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _session_payload(session: SessionRecord) -> dict[str, Any]:
    return {
        "session_id": session.session_id,
        "title": session.title,
        "group_id": session.group_id,
        "title_is_auto": session.title_is_auto,
        "title_source": session.title_source,
        "pinned": session.pinned_at is not None,
        "pinned_at": session.pinned_at,
        "created_at": session.created_at,
        "created_at_iso": format_timestamp_iso(session.created_at),
        "updated_at": session.updated_at,
        "updated_at_iso": format_timestamp_iso(session.updated_at),
    }


def _state_list_payload(state: dict[str, Any] | None) -> dict[str, Any] | None:
    """The session list needs the state, its times, and how far the note got."""
    if state is None:
        return None
    note = state.get("note")
    return {
        "state": state["state"],
        "since": state["since"],
        "changes_at": state["changes_at"],
        "read_only": state["read_only"],
        "note_status": note["status"] if note else None,
    }


def _state_detail_payload(state: dict[str, Any] | None, settings: dict[str, Any]) -> dict[str, Any] | None:
    """The session view: the state, its note, and until when models see it in get_bridge_state."""
    if state is None:
        return None
    note = state.get("note")
    if note is not None:
        note = {**note, "content_tokens": _estimate_token_count(note.get("content") or "")}
    name = state["state"]
    window = {PAUSED: settings["map_paused_window"], DONE: settings["map_done_window"], EXPIRED: settings["map_expired_window"]}.get(name)
    models_see_until = None
    if name in (DONE, EXPIRED) or (name == PAUSED and window is not None):
        models_see_until = (state["since"] or 0) + window * STATE_DAY_SECONDS
    return {
        **_state_list_payload(state),
        "note": note,
        "models_see_until": models_see_until,
        "expire_after_days": settings["expire_after_days"],
        "paused_ask_again_days": settings["paused_ask_again_days"],
        "enabled": settings["enabled"],
    }


def _public_keys(value: Any, allowed: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {key: value[key] for key in allowed if key in value}


def _session_group_payload(group: SessionGroupRecord) -> dict[str, Any]:
    return {
        "group_id": group.group_id,
        "name": group.name,
        "color": group.color,
        "icon_key": group.icon_key,
        "sort_order": group.sort_order,
        "is_system": group.is_system,
        "is_sensitive": group.is_sensitive,
        "description": group.description,
        "created_at": group.created_at,
        "updated_at": group.updated_at,
        "deleted_at": group.deleted_at,
    }


def _secret_preview(value: str) -> str:
    if len(value) <= 8:
        return "configured"
    return f"{value[:3]}...{value[-4:]}"


def _suggest_session_title(
    api_key: str, model: str, first_user_message: str, max_words: int = AI_RENAME_DEFAULT_MAX_WORDS
) -> str:
    messages = [
        {"role": "system", "content": _rename_prompt(max_words)},
        {"role": "user", "content": first_user_message[:4000]},
    ]
    content = _request_ai_title(api_key, model, messages)
    title = _parse_ai_title(content)
    if title and not _title_fits(title, max_words):
        # One corrective round: a model asked to condense its own answer keeps the
        # meaning, where cutting words off the end does not.
        messages += [
            {"role": "assistant", "content": content},
            {
                "role": "user",
                "content": (
                    f"That title has {len(title.split())} words and {len(title)} characters. "
                    f"Rewrite it in at most {max_words} words and {SESSION_TITLE_MAX_CHARS} characters, "
                    "keeping the meaning. Return JSON only with one key: title."
                ),
            },
        ]
        retried = _parse_ai_title(_request_ai_title(api_key, model, messages))
        if retried:
            title = retried
    title = _fit_title(title, max_words)
    if not title:
        raise RuntimeError("AI rename response did not include a title.")
    return title


def _request_ai_title(api_key: str, model: str, messages: list[dict[str, str]]) -> str:
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.2,
        # reasoning models spend part of this budget before answering
        "max_completion_tokens": 400,
        "response_format": {"type": "json_object"},
    }
    request = urllib.request.Request(
        AI_RENAME_ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"AI rename request failed: HTTP {exc.code} {body[:240]}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"AI rename request failed: {exc}") from exc

    try:
        return str(data["choices"][0]["message"]["content"] or "")
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("AI rename response did not include message content.") from exc


def _title_from_ai_content(content: str, max_words: int = AI_RENAME_DEFAULT_MAX_WORDS) -> str:
    return _fit_title(_parse_ai_title(content), max_words)


def _exchange_payload(exchange: ExchangeRecord, timezone_name: str | None = None) -> dict[str, Any]:
    user_token_count = _estimate_token_count(exchange.user_message)
    assistant_token_count = _estimate_token_count(exchange.assistant_response)
    return {
        "exchange_id": exchange.exchange_id,
        "session_id": exchange.session_id,
        "model_name": exchange.model_name,
        "user_message": exchange.user_message,
        "assistant_response": exchange.assistant_response,
        "user_message_token_count": user_token_count,
        "assistant_response_token_count": assistant_token_count,
        "total_token_count": user_token_count + assistant_token_count,
        "assistant_created_at": exchange.assistant_created_at,
        "assistant_created_at_iso": format_timestamp_iso(exchange.assistant_created_at),
        "assistant_created_at_display": format_response_timestamp(
            exchange.assistant_created_at,
            timezone_name=timezone_name,
        ),
        "assistant_created_at_timezone": resolve_timezone_name(timezone_name),
        "created_at": exchange.created_at,
        "assistant_masked_at": exchange.assistant_masked_at,
        "assistant_masked_at_iso": format_timestamp_iso(exchange.assistant_masked_at) if exchange.assistant_masked_at else None,
        "is_masked": exchange.assistant_masked_at is not None,
        "created_at_iso": format_timestamp_iso(exchange.created_at),
        "deleted_at": exchange.deleted_at,
        "deleted_at_iso": format_timestamp_iso(exchange.deleted_at) if exchange.deleted_at else None,
        "deleted_reason": exchange.deleted_reason,
        "edited_at": exchange.edited_at,
        "edited_at_iso": format_timestamp_iso(exchange.edited_at) if exchange.edited_at else None,
        "is_deleted": exchange.deleted_at is not None,
        "is_excluded": exchange.deleted_at is not None,
    }


def _estimate_token_count(text: str) -> int:
    if not text:
        return 0
    lexical_count = len(TOKEN_PATTERN.findall(text))
    char_estimate = (len(text) + 3) // 4
    return max(lexical_count, char_estimate)


async def _bounded_json_body(
    request: Request,
    *,
    max_bytes: int,
) -> tuple[dict[str, Any], JSONResponse | None]:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > max_bytes:
                return {}, AdminHandlers._json_error("Request body is too large.", status_code=413)
        except ValueError:
            return {}, AdminHandlers._json_error("Invalid Content-Length.", status_code=400)

    body = bytearray()
    try:
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > max_bytes:
                return {}, AdminHandlers._json_error("Request body is too large.", status_code=413)
    except Exception:
        return {}, AdminHandlers._json_error("Request body must be JSON.", status_code=400)

    try:
        payload = await asyncio.to_thread(json.loads, body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}, AdminHandlers._json_error("Request body must be JSON.", status_code=400)
    if not isinstance(payload, dict):
        return {}, AdminHandlers._json_error("Request body must be a JSON object.", status_code=400)
    return payload, None


def _normalize_harness_label(value: Any) -> str:
    return " ".join(str(value or "").strip().split()) if isinstance(value, str) else ""


def _harness_suite_spec(payload: dict[str, Any]) -> dict[str, Any]:
    label = _normalize_harness_label(payload.get("harness_label"))
    if not label:
        raise ValueError("Enter the harness name, for example chatgpt.com")
    if len(label) > 80:
        raise ValueError("harness_label must be 80 characters or fewer")
    mode = payload.get("mode", "simple")
    if mode not in ("simple", "advanced"):
        raise ValueError('mode must be "simple" or "advanced"')
    raw_session_id = payload.get("test_session_id")
    test_session_id = str(raw_session_id).strip() if isinstance(raw_session_id, str) and raw_session_id.strip() else None
    include = payload.get("include_in_safe_chunk")
    if include is not None and not isinstance(include, bool):
        raise ValueError("include_in_safe_chunk must be a boolean")
    extra: dict[str, Any] = {"test_session_id": test_session_id}
    if include is not None:
        extra["include_in_safe_chunk"] = include
    if mode == "simple":
        return {
            "harness_label": label,
            "mode": mode,
            "content_profile": "transcript_markdown",
            "start_chars": SUITE_START_CHARS,
            **extra,
        }
    profile = payload.get("content_profile", "transcript_markdown")
    if profile not in PROBE_PROFILES:
        raise ValueError(f"content_profile must be one of: {', '.join(sorted(PROBE_PROFILES))}")
    start = payload.get("start_chars", SUITE_START_CHARS)
    if isinstance(start, bool) or not isinstance(start, int) or not (
        MIN_PROBE_TARGET_CHARS <= start <= MAX_PROBE_TARGET_CHARS
    ):
        raise ValueError(
            f"start_chars must be an integer between {MIN_PROBE_TARGET_CHARS} and {MAX_PROBE_TARGET_CHARS}"
        )
    return {"harness_label": label, "mode": mode, "content_profile": profile, "start_chars": start, **extra}


async def _json_body(request: Request, allow_empty: bool = False) -> tuple[dict[str, Any], JSONResponse | None]:
    try:
        payload = await request.json()
    except Exception:
        if allow_empty:
            return {}, None
        return {}, AdminHandlers._json_error("Request body must be JSON.", status_code=400)
    if not isinstance(payload, dict):
        return {}, AdminHandlers._json_error("Request body must be a JSON object.", status_code=400)
    return payload, None


def _path_file_id(request: Request) -> tuple[int, JSONResponse | None]:
    try:
        return int(request.path_params["file_id"]), None
    except (KeyError, TypeError, ValueError):
        return 0, AdminHandlers._json_error("Invalid file_id.", status_code=400)


def _path_label_id(request: Request) -> tuple[int, JSONResponse | None]:
    try:
        return int(request.path_params["label_id"]), None
    except (KeyError, TypeError, ValueError):
        return 0, AdminHandlers._json_error("Invalid label_id.", status_code=400)


def _admin_upload_mime_type(filename: str) -> str | None:
    return ADMIN_FILE_EXTENSIONS.get(Path(filename).suffix.lower())


def _file_visible_to_session(file: SessionFileRecord, session: SessionRecord) -> bool:
    if file.scope_type == "session":
        return file.session_id == session.session_id
    return file.scope_type == "group" and file.group_id == session.group_id


def _path_exchange_id(request: Request) -> tuple[int, JSONResponse | None]:
    try:
        return int(request.path_params["exchange_id"]), None
    except (KeyError, TypeError, ValueError):
        return 0, AdminHandlers._json_error("Invalid exchange_id.", status_code=400)


def _safe_next(value: str | None) -> str:
    if value and value.startswith("/admin/") and not value.startswith("//"):
        return value
    return "/admin/sessions"


def _request_is_secure(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)

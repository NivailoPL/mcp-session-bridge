"""Model icon families: which icon each model name gets in the admin.

Models sign each reply with a name of their own choosing, so the same model
shows up as "Claude Opus 5.5", "claude-opus-5-5" or "Claude". A family groups
those names under one icon: a voiceprint seed and a colour. A name joins a
family by keyword ("names containing claude") or by a manual move, which wins
over the keywords. Names nothing matches stay Unsorted and are drawn from a
hash of the name, as before.

The whole config is one small JSON value in ``app_settings``. Resolving a name
to its family happens in the browser (``web/bridge-identity.js``); the server
only keeps the config valid.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import re
import time
from typing import Any

MODEL_ICONS_SETTING_KEY = "model_icons"
CONFIG_VERSION = 1

MAX_FAMILIES = 50
MAX_FAMILY_NAME_CHARS = 40
MAX_KEYWORDS = 20
MAX_KEYWORD_CHARS = 40
MAX_ASSIGNED_NAMES = 2000
MAX_ASSIGNED_NAME_CHARS = 120
MAX_SEED = 2**32 - 1

_FAMILY_ID = re.compile(r"[a-z0-9_-]{1,40}")
_COLOR = re.compile(r"#[0-9a-f]{6}")
_IMAGE_ID = re.compile(r"[0-9a-f]{64}")

# Uploaded icons: 128 px PNGs from app.image_files.icon_image_isolated, one
# app_settings row each, keyed by the SHA-256 of the PNG.
ICON_IMAGE_PREFIX = "model_icons.image."
# An upload is saved before the config that points at it; keep unreferenced
# images this long so a config save still on its way never loses its image.
UNUSED_IMAGE_GRACE_SECONDS = 3600

USER_COLOR = "#6366f1"

# Today's keyword list from modelIdentity(), with Codex joining ChatGPT.
_DEFAULT_FAMILIES: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("claude", "Claude", "#f59e0b", ("claude",)),
    ("chatgpt", "ChatGPT", "#10b981", ("chatgpt", "gpt", "openai", "codex")),
    ("gemini", "Gemini", "#38bdf8", ("gemini", "bard")),
    ("llama", "Llama", "#60a5fa", ("llama", "meta")),
    ("mistral", "Mistral", "#fb923c", ("mistral", "mixtral")),
    ("grok", "Grok", "#e879f9", ("grok",)),
    ("deepseek", "DeepSeek", "#2dd4bf", ("deepseek",)),
    ("qwen", "Qwen", "#c084fc", ("qwen",)),
)

logger = logging.getLogger(__name__)


def normalize_name(name: str) -> str:
    """The form names are compared in: lower case, single spaces, trimmed."""
    return " ".join(str(name).split()).lower()


def name_hash(value: str) -> int:
    """FNV-1a over UTF-16 code units, identical to ``nameHash`` in the browser."""
    text = str(value).strip().lower()
    units = text.encode("utf-16-le")
    h = 2166136261
    for i in range(0, len(units), 2):
        h ^= units[i] | (units[i + 1] << 8)
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def default_config() -> dict[str, Any]:
    return {
        "v": CONFIG_VERSION,
        "user": {"seed": name_hash("user"), "color": USER_COLOR},
        "families": [
            {"id": fid, "name": name, "color": color, "seed": name_hash(name), "keywords": list(keywords)}
            for fid, name, color, keywords in _DEFAULT_FAMILIES
        ],
        "assign": {},
    }


def _color(value: Any, where: str) -> str:
    if not isinstance(value, str) or not _COLOR.fullmatch(value.lower()):
        raise ValueError(f"{where}: color must look like #a1b2c3.")
    return value.lower()


def _seed(value: Any, where: str) -> int:
    # bool is an int in Python; a checkbox value must not pass as a seed.
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_SEED:
        raise ValueError(f"{where}: seed must be a whole number from 0 to {MAX_SEED}.")
    return value


def _image(value: Any, where: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _IMAGE_ID.fullmatch(value):
        raise ValueError(f"{where}: image must be an uploaded image id.")
    return value


def _with_image(entry: dict[str, Any], image: str | None) -> dict[str, Any]:
    if image:
        entry["image"] = image
    return entry


def _keywords(value: Any, where: str) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_KEYWORDS:
        raise ValueError(f"{where}: keywords must be a list of at most {MAX_KEYWORDS}.")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError(f"{where}: every keyword must be text.")
        keyword = normalize_name(item)
        if len(keyword) > MAX_KEYWORD_CHARS:
            raise ValueError(f"{where}: a keyword is longer than {MAX_KEYWORD_CHARS} characters.")
        if keyword and keyword not in cleaned:
            cleaned.append(keyword)
    return cleaned


def validate_config(raw: Any) -> dict[str, Any]:
    """Return a cleaned copy of ``raw`` or raise ``ValueError`` saying what is wrong."""
    if not isinstance(raw, dict):
        raise ValueError("Model icons must be an object.")
    if raw.get("v") != CONFIG_VERSION:
        raise ValueError(f"Unsupported model icons version; expected {CONFIG_VERSION}.")

    user = raw.get("user")
    if not isinstance(user, dict):
        raise ValueError("user must be an object.")
    clean_user = _with_image(
        {"seed": _seed(user.get("seed"), "user"), "color": _color(user.get("color"), "user")},
        _image(user.get("image"), "user"),
    )

    families = raw.get("families")
    if not isinstance(families, list) or len(families) > MAX_FAMILIES:
        raise ValueError(f"families must be a list of at most {MAX_FAMILIES}.")
    clean_families: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, family in enumerate(families):
        where = f"family {index + 1}"
        if not isinstance(family, dict):
            raise ValueError(f"{where} must be an object.")
        family_id = family.get("id")
        if not isinstance(family_id, str) or not _FAMILY_ID.fullmatch(family_id):
            raise ValueError(f"{where}: id must be 1-40 of a-z, 0-9, _ or -.")
        if family_id in seen:
            raise ValueError(f"{where}: id {family_id!r} is not unique.")
        seen.add(family_id)
        name = family.get("name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= MAX_FAMILY_NAME_CHARS:
            raise ValueError(f"{where}: name must be 1-{MAX_FAMILY_NAME_CHARS} characters.")
        clean_families.append(
            _with_image(
                {
                    "id": family_id,
                    "name": name.strip(),
                    "color": _color(family.get("color"), where),
                    "seed": _seed(family.get("seed"), where),
                    "keywords": _keywords(family.get("keywords", []), where),
                },
                _image(family.get("image"), where),
            )
        )

    assign = raw.get("assign", {})
    if not isinstance(assign, dict) or len(assign) > MAX_ASSIGNED_NAMES:
        raise ValueError(f"assign must be an object with at most {MAX_ASSIGNED_NAMES} names.")
    clean_assign: dict[str, str] = {}
    for name, family_id in assign.items():
        key = normalize_name(name)
        if not key or len(key) > MAX_ASSIGNED_NAME_CHARS:
            raise ValueError(f"assign: names must be 1-{MAX_ASSIGNED_NAME_CHARS} characters.")
        # "" is a deliberate move to Unsorted, which beats a matching keyword.
        if family_id != "" and family_id not in seen:
            raise ValueError(f"assign: {key!r} points at a family that does not exist.")
        clean_assign[key] = family_id

    return {"v": CONFIG_VERSION, "user": clean_user, "families": clean_families, "assign": clean_assign}


def load_config(store: Any) -> dict[str, Any]:
    """The saved config, or the defaults when nothing (valid) is saved. Never writes."""
    stored = store.get_app_setting(MODEL_ICONS_SETTING_KEY)
    if stored is None:
        return default_config()
    try:
        return validate_config(json.loads(stored))
    except (ValueError, TypeError) as exc:
        logger.warning("Ignoring unreadable model icons setting: %s", exc)
        return default_config()


def _images_in(config: dict[str, Any]) -> set[str]:
    return {entry["image"] for entry in [config["user"], *config["families"]] if entry.get("image")}


def save_config(store: Any, raw: Any) -> dict[str, Any]:
    config = validate_config(raw)
    used = _images_in(config)
    for image_id in used:
        if store.get_app_setting(ICON_IMAGE_PREFIX + image_id) is None:
            raise ValueError("An image in this config was never uploaded; upload it again.")
    store.set_app_setting(MODEL_ICONS_SETTING_KEY, json.dumps(config, separators=(",", ":")))
    _drop_unused_images(store, used)
    return config


def _drop_unused_images(store: Any, used: set[str]) -> None:
    cutoff = time.time() - UNUSED_IMAGE_GRACE_SECONDS
    for key, updated_at in store.list_app_setting_keys(ICON_IMAGE_PREFIX):
        if key[len(ICON_IMAGE_PREFIX):] not in used and updated_at < cutoff:
            store.delete_app_setting(key)


def store_icon_image(store: Any, png: bytes) -> str:
    """Keep a processed icon PNG and return its id (the SHA-256 of its bytes)."""
    image_id = hashlib.sha256(png).hexdigest()
    store.set_app_setting(ICON_IMAGE_PREFIX + image_id, base64.b64encode(png).decode("ascii"))
    return image_id


def load_icon_image(store: Any, image_id: str) -> bytes | None:
    if not isinstance(image_id, str) or not _IMAGE_ID.fullmatch(image_id):
        return None
    stored = store.get_app_setting(ICON_IMAGE_PREFIX + image_id)
    if stored is None:
        return None
    try:
        return base64.b64decode(stored, validate=True)
    except (ValueError, binascii.Error):
        return None

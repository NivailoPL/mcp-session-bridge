"""Model icon families: defaults, validation and storage (app/model_icons.py)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from app.model_icons import (
    MODEL_ICONS_SETTING_KEY,
    default_config,
    load_config,
    name_hash,
    normalize_name,
    save_config,
    validate_config,
)
from app.storage import Store
from tests.viewer_harness import requires_node, run_js

IDENTITY_PATH = Path(__file__).parents[1] / "web" / "bridge-identity.js"


def _family(config: dict, family_id: str) -> dict:
    return next(f for f in config["families"] if f["id"] == family_id)


# ---------- normalization and hashing ----------


def test_normalize_name_ignores_case_and_spacing() -> None:
    assert normalize_name("  Claude   Opus\t5.5 ") == "claude opus 5.5"
    assert normalize_name("") == ""


@requires_node
def test_name_hash_matches_the_browser() -> None:
    names = ["Claude", "ChatGPT", "user", "Gemini 3 Pro", "  Mixed Case  "]
    browser = run_js(
        f"""
global.window = {{}};
require({json.dumps(str(IDENTITY_PATH))});
emit({json.dumps(names)}.map((name) => window.BridgeIdentity.nameHash(name)));
""",
        dom=False,
    )
    assert [name_hash(name) for name in names] == browser


# ---------- defaults ----------


def test_default_config_merges_codex_into_chatgpt() -> None:
    config = default_config()
    chatgpt = _family(config, "chatgpt")
    assert {"chatgpt", "gpt", "openai", "codex"} <= set(chatgpt["keywords"])
    assert all("codex" not in f["keywords"] for f in config["families"] if f["id"] != "chatgpt")


def test_default_config_keeps_todays_colours_and_is_valid() -> None:
    config = default_config()
    assert _family(config, "claude")["color"] == "#f59e0b"
    assert _family(config, "gemini")["color"] == "#38bdf8"
    assert config["user"]["color"] == "#6366f1"
    assert config["user"]["seed"] == name_hash("user")
    assert _family(config, "claude")["seed"] == name_hash("Claude")
    assert config["assign"] == {}
    assert validate_config(copy.deepcopy(config)) == config


# ---------- validation ----------


def test_validate_normalizes_keywords_colours_and_assign_keys() -> None:
    config = default_config()
    claude = _family(config, "claude")
    claude["keywords"] = ["  Claude ", "OPUS", "claude", ""]
    claude["color"] = "#F59E0B"
    config["assign"] = {"  Sol  ": "claude", "Astra": ""}

    cleaned = validate_config(config)

    assert _family(cleaned, "claude")["keywords"] == ["claude", "opus"]
    assert _family(cleaned, "claude")["color"] == "#f59e0b"
    assert cleaned["assign"] == {"sol": "claude", "astra": ""}


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda c: c["families"][0].update(color="orange"), "color"),
        (lambda c: c["families"][0].update(seed=-1), "seed"),
        (lambda c: c["families"][0].update(seed=2**32), "seed"),
        (lambda c: c["families"][0].update(seed=True), "seed"),
        (lambda c: c["families"][0].update(seed="12"), "seed"),
        (lambda c: c["families"][0].update(id="Bad Id"), "id"),
        (lambda c: c["families"][1].update(id=c["families"][0]["id"]), "unique"),
        (lambda c: c["families"][0].update(name=""), "name"),
        (lambda c: c["families"][0].update(name="x" * 41), "name"),
        (lambda c: c["families"][0].update(keywords=["k"] * 21), "keywords"),
        (lambda c: c["families"][0].update(keywords=["x" * 41]), "keyword"),
        (lambda c: c.update(families=[dict(c["families"][0], id=f"f{i}") for i in range(51)]), "families"),
        (lambda c: c.update(assign={"sol": "nope"}), "assign"),
        (lambda c: c.update(assign={"x" * 121: ""}), "assign"),
        (lambda c: c["user"].update(color="#12345"), "color"),
        (lambda c: c.update(v=2), "version"),
    ],
)
def test_validate_rejects_bad_configs(mutate, message: str) -> None:
    config = default_config()
    mutate(config)
    with pytest.raises(ValueError, match=message):
        validate_config(config)


def test_validate_rejects_too_many_manual_moves() -> None:
    config = default_config()
    config["assign"] = {f"model {i}": "" for i in range(2001)}
    with pytest.raises(ValueError, match="assign"):
        validate_config(config)


def test_validate_rejects_non_objects() -> None:
    for bad in (None, [], "x", {"v": 1, "families": "nope", "user": {}, "assign": {}}):
        with pytest.raises(ValueError):
            validate_config(bad)


# ---------- storage ----------


def test_load_returns_defaults_without_writing(tmp_path: Path) -> None:
    store = Store(tmp_path / "bridge.db")
    assert load_config(store) == default_config()
    assert store.get_app_setting(MODEL_ICONS_SETTING_KEY) is None


def test_save_then_load_round_trips(tmp_path: Path) -> None:
    store = Store(tmp_path / "bridge.db")
    config = default_config()
    _family(config, "claude")["seed"] = 42
    config["assign"] = {"Sol": "claude"}

    saved = save_config(store, config)

    assert saved["assign"] == {"sol": "claude"}
    assert load_config(store) == saved


def test_save_rejects_invalid_and_keeps_previous(tmp_path: Path) -> None:
    store = Store(tmp_path / "bridge.db")
    good = save_config(store, default_config())
    bad = default_config()
    bad["families"][0]["color"] = "red"

    with pytest.raises(ValueError):
        save_config(store, bad)

    assert load_config(store) == good


def test_load_falls_back_to_defaults_when_stored_value_is_broken(tmp_path: Path) -> None:
    store = Store(tmp_path / "bridge.db")
    store.set_app_setting(MODEL_ICONS_SETTING_KEY, "{not json")
    assert load_config(store) == default_config()
    store.set_app_setting(MODEL_ICONS_SETTING_KEY, json.dumps({"v": 1, "families": "nope"}))
    assert load_config(store) == default_config()


# ---------- detected names ----------


def test_list_model_names_counts_live_replies_per_signed_name(tmp_path: Path) -> None:
    store = Store(tmp_path / "bridge.db")
    store.create_session("s1", "One")
    store.save_exchange("s1", "Claude Opus 5.5", "hi", "hello", 100)
    store.save_exchange("s1", "Claude Opus 5.5", "again", "sure", 200)
    store.save_exchange("s1", "claude-opus-5-5", "x", "y", 150)
    removed = store.save_exchange("s1", "Codex", "x", "y", 300)
    store.delete_exchange(removed.exchange_id)

    names = {row["name"]: row for row in store.list_model_names()}

    assert set(names) == {"Claude Opus 5.5", "claude-opus-5-5"}
    assert names["Claude Opus 5.5"]["replies"] == 2
    assert names["claude-opus-5-5"]["replies"] == 1
    assert names["Claude Opus 5.5"]["last_at"] >= names["claude-opus-5-5"]["last_at"]


# ---------- admin API ----------


def test_me_carries_the_icon_config(admin_client) -> None:
    client, _ = admin_client()
    assert client.get("/admin/api/me").json()["model_icons"] == default_config()


def test_model_icons_api_lists_names_and_saves(load_main, admin_client) -> None:
    main = load_main()
    main.store.create_session("s1", "One")
    main.store.save_exchange("s1", "Claude Opus 5.5", "hi", "hello")
    main.store.save_exchange("s1", "Unknown model", "hi", "hello")
    client, csrf = admin_client(main)

    listed = client.get("/admin/api/model-icons").json()
    assert listed["config"] == default_config()
    assert [row["name"] for row in listed["names"]] == ["Claude Opus 5.5"]

    config = default_config()
    config["assign"] = {"Claude Opus 5.5": "chatgpt"}
    saved = client.put("/admin/api/model-icons", json={"config": config}, headers={"x-csrf-token": csrf})
    assert saved.status_code == 200
    assert saved.json()["config"]["assign"] == {"claude opus 5.5": "chatgpt"}
    assert client.get("/admin/api/me").json()["model_icons"]["assign"] == {"claude opus 5.5": "chatgpt"}

    config["families"][0]["color"] = "red"
    rejected = client.put("/admin/api/model-icons", json={"config": config}, headers={"x-csrf-token": csrf})
    assert rejected.status_code == 400
    assert "color" in rejected.json()["error"]
    assert client.get("/admin/api/model-icons").json()["config"]["assign"] == {"claude opus 5.5": "chatgpt"}


def test_model_icons_put_needs_csrf(admin_client) -> None:
    client, _ = admin_client()
    response = client.put("/admin/api/model-icons", json={"config": default_config()})
    assert response.status_code == 403


# ---------- uploaded images (stage 2) ----------

import base64  # noqa: E402
import time  # noqa: E402
from io import BytesIO  # noqa: E402

from PIL import Image  # noqa: E402

from app.image_files import icon_image_isolated  # noqa: E402
from app.model_icons import ICON_IMAGE_PREFIX, load_icon_image, store_icon_image  # noqa: E402
from tests.image_samples import make_image  # noqa: E402


def _png_size(data: bytes) -> tuple[int, int]:
    with Image.open(BytesIO(data)) as image:
        assert image.format == "PNG"
        return image.size


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP"])
def test_icon_image_is_a_square_png(fmt: str) -> None:
    assert _png_size(icon_image_isolated(make_image(fmt, size=(300, 120)))) == (128, 128)


def test_icon_image_rejects_svg_and_junk() -> None:
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    for raw in (svg, b"not an image", b""):
        with pytest.raises(ValueError):
            icon_image_isolated(raw)


def test_config_accepts_only_stored_images(tmp_path: Path) -> None:
    store = Store(tmp_path / "bridge.db")
    image_id = store_icon_image(store, icon_image_isolated(make_image()))
    config = default_config()
    config["families"][0]["image"] = image_id
    config["user"]["image"] = image_id

    saved = save_config(store, config)
    assert saved["families"][0]["image"] == image_id
    assert saved["user"]["image"] == image_id
    assert load_icon_image(store, image_id).startswith(b"\x89PNG")

    config["families"][0]["image"] = "0" * 64
    with pytest.raises(ValueError, match="image"):
        save_config(store, config)
    config["families"][0]["image"] = "../etc/passwd"
    with pytest.raises(ValueError, match="image"):
        validate_config(config)


def test_unused_images_are_dropped_after_a_grace_period(tmp_path: Path, monkeypatch) -> None:
    store = Store(tmp_path / "bridge.db")
    def solid(color: str) -> bytes:
        output = BytesIO()
        Image.new("RGB", (20, 20), color).save(output, format="PNG")
        return icon_image_isolated(output.getvalue())

    old, fresh, kept = (store_icon_image(store, solid(color)) for color in ("red", "green", "blue"))
    # two hours pass; "fresh" is uploaded again just now (time.time is one module for both)
    real_time = time.time
    monkeypatch.setattr("app.model_icons.time.time", lambda: real_time() + 7200)
    store.set_app_setting(ICON_IMAGE_PREFIX + fresh, store.get_app_setting(ICON_IMAGE_PREFIX + fresh))
    config = default_config()
    config["families"][0]["image"] = kept

    save_config(store, config)

    assert load_icon_image(store, kept) is not None
    assert load_icon_image(store, old) is None
    assert load_icon_image(store, fresh) is not None  # an upload whose config save may still be on its way


def test_image_api_uploads_and_serves(load_main, admin_client) -> None:
    main = load_main()
    client, csrf = admin_client(main)
    body = {"filename": "logo.webp", "content_base64": base64.b64encode(make_image("WEBP", size=(64, 64))).decode()}

    uploaded = client.post("/admin/api/model-icons/image", json=body, headers={"x-csrf-token": csrf})
    assert uploaded.status_code == 200
    image_id = uploaded.json()["image"]

    served = client.get(f"/admin/api/model-icons/image/{image_id}")
    assert served.status_code == 200
    assert served.headers["content-type"] == "image/png"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert _png_size(served.content) == (128, 128)

    assert client.get(f"/admin/api/model-icons/image/{'0' * 64}").status_code == 404
    assert client.get("/admin/api/model-icons/image/nothex").status_code == 404
    assert client.post("/admin/api/model-icons/image", json=body).status_code == 403
    junk = {"filename": "x.png", "content_base64": base64.b64encode(b"<svg></svg>").decode()}
    assert client.post("/admin/api/model-icons/image", json=junk, headers={"x-csrf-token": csrf}).status_code == 422

"""The session header's topic summary: every topic one session's chapters are in."""
from __future__ import annotations

import asyncio

from starlette.testclient import TestClient

from app.strands import TOKEN_FEATURES_MASTER_KEY
from tests.conftest import ADMIN_BASE_URL
from tests.test_topics_api import MAP, SESSION, _setup

URL = f"/admin/api/topics/sessions/{SESSION}"


def _classify(main) -> None:
    async def run():
        await main.topic_runtime.start_classify({"mode": "all"}, actor="owner")
        await main.topic_runtime.wait()

    asyncio.run(run())


def test_requires_login_and_known_session(load_main, admin_client) -> None:
    main, client, _, _ = _setup(load_main, admin_client)
    anonymous = TestClient(main.app, base_url=ADMIN_BASE_URL, follow_redirects=False)
    assert anonymous.get(URL).status_code == 401
    missing = client.get("/admin/api/topics/sessions/20261017-000000-nope-000000")
    assert missing.status_code == 404 and missing.json()["code"] == "session_unknown"


def test_session_without_chapters(load_main, admin_client) -> None:
    main, client, _, _ = _setup(load_main, admin_client)
    main.store.create_session("20261017-130000-empty-d4e5f6", "Empty")
    main.store.save_exchange("20261017-130000-empty-d4e5f6", "Claude", "hi", "ok")
    body = client.get("/admin/api/topics/sessions/20261017-130000-empty-d4e5f6").json()
    assert body["state"] == "no_chapters" and body["topics"] == [] and body["main_key"] is None


def test_chapters_before_any_map_are_unsorted(load_main, admin_client) -> None:
    _, client, _, _ = _setup(load_main, admin_client)
    body = client.get(URL).json()
    assert body["state"] == "unsorted"
    assert body["unsorted_chapters"] == 2 and body["unsorted_turns"] == 4


def test_classified_session_names_its_topics(load_main, admin_client) -> None:
    main, client, headers, _ = _setup(load_main, admin_client)
    client.post("/admin/api/topics/versions", json={"topics": MAP, "origin": "import"}, headers=headers)
    client.put("/admin/api/topics/key", json={"api_key": "sk-or-secret"}, headers=headers)
    _classify(main)

    body = client.get(URL).json()
    assert body["state"] == "ok" and body["main_key"] == "radio_job"
    [topic] = body["topics"]
    assert topic["name"] and topic["color"].startswith("#")
    assert (topic["key"], topic["chapters"], topic["turns"]) == ("radio_job", 1, 2)
    # "Nowa sesja" went to the pool: it counts as unsorted, never as a topic
    assert body["unsorted_chapters"] == 1 and body["unsorted_turns"] == 2


def test_topics_switched_off(load_main, admin_client) -> None:
    main, client, _, _ = _setup(load_main, admin_client)
    main.store.set_app_setting(TOKEN_FEATURES_MASTER_KEY, "false")
    assert client.get(URL).json()["state"] == "off"

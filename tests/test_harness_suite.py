from collections.abc import Callable
from types import ModuleType
from typing import Any


def _start_suite(main: ModuleType, label: str = "chatgpt.com", **extra: Any) -> str:
    suite_id = extra.pop("suite_id", f"suite-test-{label}")
    main.store.create_harness_probe_suite(
        {
            "suite_id": suite_id,
            "harness_label": label,
            "content_profile": "transcript_markdown",
            "start_chars": 32_000,
            "created_by": "test",
            **extra,
        }
    )
    return suite_id


def _model_report(
    main: ModuleType,
    step: dict[str, Any],
    limit: int,
    *,
    truncates: bool,
    context_limit: int | None = None,
    file_limit: int | None = None,
) -> dict[str, Any]:
    """Act like a model in a harness that delivers at most `limit` payload chars.

    Results up to `context_limit` (default: everything delivered) stay in context;
    bigger ones go to a file, so the model cannot answer the memory check.
    """
    blocks = main.store.get_output_probe_run(step["run_id"])["blocks"]
    if step.get("phase") == "delivery" and file_limit is not None:
        limit = file_limit  # told to use the harness's file, the model reads further
    if step["payload_char_count"] > limit and not truncates:
        return main.report_harness_probe(step["suite_id"], [], 0, "", harness_error="Tool result too large")
    visible = [block for block in blocks if block["offset"] + block["char_count"] <= limit]
    checkpoints = [block["canary"] for block in visible if block["checkpoint_labels"]]
    last = visible[-1]
    in_context = context_limit is None or step["payload_char_count"] <= context_limit
    reported = main.report_harness_probe(
        step["suite_id"], checkpoints, last["index"], last["canary"],
        delivery="context" if in_context else "file",
    )
    if "recall_check" not in reported:
        return reported
    canaries = {block["index"]: block["canary"] for block in blocks}
    answers = [canaries[index] if in_context else "" for index in reported["recall_check"]["blocks"]]
    return main.answer_recall_check(step["suite_id"], answers)


def _run(main: ModuleType, suite_id: str, report: Callable[[dict[str, Any]], dict[str, Any]]) -> tuple[list[int], dict[str, Any]]:
    sizes: list[int] = []
    for _ in range(15):
        step = main.next_harness_probe(suite_id)
        if step.get("done"):
            return sizes, step
        sizes.append(step["target_chars"])
        reported = report(step)
        assert reported["ok"], reported
        if reported.get("done"):
            return sizes, reported
    raise AssertionError(f"suite did not finish: {sizes}")


def test_suite_finds_a_silent_cut_through_the_mcp_tools(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main)

    sizes, done = _run(main, suite_id, lambda step: _model_report(main, step, 98_400, truncates=True))

    # Fast X-ray jump (32k -> 128k), confirm at 92k, delivery check at 250k, and token-density check at 78k.
    assert sizes == [32_000, 128_000, 92_000, 250_000, 78_000]
    assert done["verdict"] == "truncates"
    assert done["limit_unit"] == "chars"
    assert done["largest_complete_chars"] == 92_000
    assert 97_000 <= done["smallest_failing_chars"] <= 98_400
    suite = main.store.get_harness_probe_suite(suite_id)
    assert suite["status"] == "done"
    assert [run["outcome"] for run in suite["steps"]] == ["complete", "truncated", "complete", "truncated", "complete"]
    assert done["largest_delivered_chars"] == 92_000


def test_suite_walks_down_on_rejections_and_keeps_the_error_text(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main, "small-harness")

    sizes, done = _run(main, suite_id, lambda step: _model_report(main, step, 12_999, truncates=False))

    assert sizes == [32_000, 16_000, 8_000, 12_000, 14_000, 10_000]
    assert done["verdict"] == "rejects"
    assert done["limit_unit"] == "chars"
    first = main.store.get_harness_probe_suite(suite_id)["steps"][0]
    assert first["outcome"] == "rejected"
    assert first["harness_error"] == "Tool result too large"


def test_unreported_step_counts_as_no_report_and_the_suite_resumes(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main)

    first = main.next_harness_probe(suite_id)
    resumed = main.next_harness_probe(f"  {suite_id} ")

    assert first["target_chars"] == 32_000
    assert resumed["target_chars"] == 16_000
    steps = main.store.get_harness_probe_suite(suite_id)["steps"]
    assert [(run["outcome"], run["status"]) for run in steps] == [("no_report", "no_report"), (None, "pending")]


def test_report_without_a_pending_step_or_suite_is_refused(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main)

    assert main.report_harness_probe(suite_id, [], 0, "")["ok"] is False
    assert main.next_harness_probe("suite-missing")["ok"] is False
    assert main.report_harness_probe("suite-missing", [], 0, "")["ok"] is False


def test_finished_suite_keeps_answering_done(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main)
    _run(main, suite_id, lambda step: _model_report(main, step, 10_000_000, truncates=True))

    again = main.next_harness_probe(suite_id)

    assert again["done"] is True
    assert again["verdict"] == "no_limit"
    assert len(main.store.get_harness_probe_suite(suite_id)["steps"]) == 3


def test_creating_a_suite_keeps_only_the_newest_five_per_harness(load_main) -> None:
    main = load_main()
    for index in range(7):
        suite_id = _start_suite(main, suite_id=f"suite-{index}")
        main.next_harness_probe(suite_id)
    other = _start_suite(main, "claude.ai", suite_id="suite-other")

    kept = [f"suite-{index}" for index in range(7) if main.store.get_harness_probe_suite(f"suite-{index}")]

    assert len(kept) == 5
    assert main.store.get_harness_probe_suite(other) is not None
    suite_runs = [run for run in main.store.list_output_probe_runs(limit=200) if run["suite_id"]]
    assert {run["suite_id"] for run in suite_runs} <= set(kept)


def test_standalone_probe_still_works_without_a_suite(load_main) -> None:
    main = load_main()

    started = main.run_output_probe("manual-check", 8_000, "transport_canary")

    stored = main.store.get_output_probe_run(started["run_id"])
    assert stored["suite_id"] is None
    assert "submit_output_probe_observation" in started["report_instructions"]


BASE = "/admin/api/settings/harness-tests"


def test_admin_starts_a_simple_suite_and_returns_a_prompt(load_main, admin_client) -> None:
    main = load_main()
    client, csrf = admin_client(main)

    started = client.post(BASE, json={"harness_label": "  chatgpt.com "}, headers={"x-csrf-token": csrf})

    assert started.status_code == 200
    body = started.json()
    suite_id = body["suite"]["suite_id"]
    assert body["suite"]["harness_label"] == "chatgpt.com"
    assert body["suite"]["content_profile"] == "transcript_markdown"
    assert body["suite"]["start_chars"] == 32_000
    assert f'suite_id="{suite_id}"' in body["prompt"]
    assert "report_harness_probe" in body["prompt"]
    assert body["harness_tests"]["suites"][0]["suite_id"] == suite_id


def test_admin_rejects_bad_input_and_missing_csrf(load_main, admin_client) -> None:
    main = load_main()
    client, csrf = admin_client(main)
    headers = {"x-csrf-token": csrf}

    assert client.post(BASE, json={"harness_label": "x"}).status_code == 403
    assert client.post(BASE, json={"harness_label": "   "}, headers=headers).status_code == 400
    assert client.post(
        BASE, json={"harness_label": "x", "mode": "advanced", "start_chars": 10}, headers=headers
    ).status_code == 400
    assert client.post(
        BASE, json={"harness_label": "x", "mode": "advanced", "content_profile": "nope"}, headers=headers
    ).status_code == 400
    assert client.get(f"{BASE}/suite-missing").status_code == 404


def test_admin_reads_live_progress_without_canaries(load_main, admin_client) -> None:
    main = load_main()
    client, csrf = admin_client(main)
    suite_id = client.post(
        BASE,
        json={"harness_label": "claude.ai", "mode": "advanced", "content_profile": "transport_canary", "start_chars": 8_000},
        headers={"x-csrf-token": csrf},
    ).json()["suite"]["suite_id"]
    step = main.next_harness_probe(suite_id)
    _model_report(main, step, 10_000_000, truncates=True)
    main.next_harness_probe(suite_id)

    suite = client.get(f"{BASE}/{suite_id}").json()["suite"]

    assert suite["status"] == "running"
    assert [item["target_chars"] for item in suite["steps"]] == [8_000, 16_000]
    assert [item["outcome"] for item in suite["steps"]] == ["complete", None]
    assert suite["verdict"]["verdict"] == "passes_up_to"
    assert "blocks" not in suite["steps"][0]
    assert "observed_canaries" not in suite["steps"][0]
    assert "last_complete_canary" not in suite["steps"][0]


def test_context_suspect_marks_failures_after_a_large_cumulative_payload(load_main, admin_client) -> None:
    main = load_main()
    client, _ = admin_client(main)
    suite_id = _start_suite(main)
    _run(main, suite_id, lambda step: _model_report(main, step, 200_000, truncates=False))

    steps = client.get(f"{BASE}/{suite_id}").json()["suite"]["steps"]

    # 160k chars were already in the chat (32k + 128k) before the 250k step was rejected.
    assert [(item["target_chars"], item["context_suspect"]) for item in steps][:3] == [
        (32_000, False), (128_000, False), (250_000, True),
    ]


def test_cleanup_keeps_latest_per_harness_or_clears_everything(load_main, admin_client) -> None:
    main = load_main()
    client, csrf = admin_client(main)
    headers = {"x-csrf-token": csrf}
    for index in range(3):
        _start_suite(main, "chatgpt.com", suite_id=f"suite-gpt-{index}")
    _start_suite(main, "claude.ai", suite_id="suite-claude")
    main.run_output_probe("manual", 8_000, "transcript_markdown")
    assert client.get(BASE).json()["harness_tests"]["cleanup"] == {
        "older_suites": 2, "standalone_runs": 1, "standalone_labels": ["manual"], "suites": 4,
    }

    kept = client.post(f"{BASE}/cleanup", json={"mode": "keep_latest"}, headers=headers).json()

    assert kept["deleted"] == {"suites": 2, "standalone_runs": 1}
    assert {suite["harness_label"] for suite in kept["harness_tests"]["suites"]} == {"chatgpt.com", "claude.ai"}

    one = client.delete(f"{BASE}?harness=claude.ai", headers=headers).json()
    assert [suite["harness_label"] for suite in one["harness_tests"]["suites"]] == ["chatgpt.com"]

    cleared = client.post(f"{BASE}/cleanup", json={"mode": "all"}, headers=headers).json()
    assert cleared["harness_tests"]["suites"] == []
    assert client.post(f"{BASE}/cleanup", json={"mode": "x"}, headers=headers).status_code == 400
    assert client.delete(BASE, headers=headers).status_code == 400


def test_safe_chunk_ignores_transport_canary_results(load_main, admin_client) -> None:
    main = load_main()
    client, _ = admin_client(main)
    for label, profile, size in (("gpt", "transcript_markdown", 40_000), ("gpt", "transport_canary", 8_000)):
        started = main.run_output_probe(label, size, profile)
        blocks = main.store.get_output_probe_run(started["run_id"])["blocks"]
        main.submit_output_probe_observation(
            started["run_id"],
            [block["canary"] for block in blocks if block["checkpoint_labels"]],
            blocks[-1]["index"],
            blocks[-1]["canary"],
        )

    transcript = client.get("/admin/api/settings").json()["settings"]["transcript"]

    assert len(transcript["recommendations"]) == 2
    assert transcript["safe_chunk"]["content_profile"] == "transcript_markdown"
    assert transcript["safe_chunk"]["recommended_chunk_chars"] == 32_000


def test_run_output_probe_refuses_a_suite_id_as_harness_label(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main)

    refused = main.run_output_probe(suite_id, 10_000, "transcript_markdown")

    assert refused["ok"] is False
    assert "next_harness_probe" in refused["error"]
    assert main.store.list_output_probe_runs() == []


def test_prompt_tells_a_model_without_the_tools_to_stop() -> None:
    from app.output_probe import harness_test_prompt

    prompt = harness_test_prompt("suite-x")

    assert "refresh this connector's tools" in prompt
    assert "do not use run_output_probe" in prompt


def test_suite_finds_the_context_limit_and_then_the_delivery_limit(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main, "grok.com")

    sizes, done = _run(
        main, suite_id,
        lambda step: _model_report(main, step, 10_000_000, truncates=True, context_limit=70_000),
    )

    assert sizes == [32_000, 128_000, 80_000, 56_000, 68_000, 74_000, 250_000, 57_000]
    assert done["verdict"] == "context_then_file"
    assert (done["largest_complete_chars"], done["smallest_failing_chars"]) == (68_000, 74_000)
    assert done["recommended_chunk_chars"] == 61_000
    assert done["safety_margin_percent"] == 10
    assert done["largest_delivered_chars"] == 250_000
    assert done["limit_unit"] == "chars"
    steps = main.store.get_harness_probe_suite(suite_id)["steps"]
    assert [run["phase"] for run in steps] == ["context"] * 6 + ["delivery", "token_check"]
    assert [run["outcome"] for run in steps[:2]] == ["complete", "spilled"]
    assert steps[1]["delivery"] == "file" and steps[1]["recall_score"] == 0
    assert steps[0]["recall_score"] == 3 and len(steps[0]["recall_blocks"]) == 3
    assert steps[-2]["recall_blocks"] == []


def test_skipped_memory_check_counts_as_spilled(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main)
    step = main.next_harness_probe(suite_id)
    blocks = main.store.get_output_probe_run(step["run_id"])["blocks"]
    reported = main.report_harness_probe(
        suite_id, [b["canary"] for b in blocks if b["checkpoint_labels"]], blocks[-1]["index"], blocks[-1]["canary"]
    )
    assert reported["outcome"] == "delivered_whole"

    following = main.next_harness_probe(suite_id)

    first = main.store.get_harness_probe_suite(suite_id)["steps"][0]
    assert (first["outcome"], first["recall_score"], first["delivery"]) == ("spilled", None, "unsure")
    assert following["target_chars"] == 16_000


def test_partial_recall_is_spilled_with_its_score(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main)
    step = main.next_harness_probe(suite_id)
    blocks = main.store.get_output_probe_run(step["run_id"])["blocks"]
    asked = main.report_harness_probe(
        suite_id, [b["canary"] for b in blocks if b["checkpoint_labels"]], blocks[-1]["index"], blocks[-1]["canary"],
        delivery="context",
    )["recall_check"]["blocks"]
    canaries = {b["index"]: b["canary"] for b in blocks}

    answered = main.answer_recall_check(suite_id, [f"BLOCK={asked[0]:06d}|CANARY={canaries[asked[0]]}", "", "WRONG"])

    assert answered["outcome"] == "spilled"
    assert answered["recalled"] == "1/3"
    assert main.store.get_harness_probe_suite(suite_id)["steps"][0]["recall_hits"] == [True, False, False]
    assert main.answer_recall_check(suite_id, [])["ok"] is False


def test_public_suite_exposes_recall_fields(load_main, admin_client) -> None:
    main = load_main()
    client, _ = admin_client(main)
    suite_id = _start_suite(main)
    _run(main, suite_id, lambda step: _model_report(main, step, 10_000_000, truncates=True, context_limit=40_000))

    suite = client.get(f"{BASE}/{suite_id}").json()["suite"]

    first = suite["steps"][0]
    assert first["phase"] == "context" and first["recall_score"] == 3 and first["delivery"] == "context"
    assert suite["verdict"]["largest_delivered_chars"] == 250_000
    assert "canary" not in str(first["recall_blocks"]).lower()


def test_cut_preview_gets_a_delivery_check_that_reads_the_file(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main, "grok.com")

    sizes, done = _run(
        main, suite_id,
        lambda step: _model_report(main, step, 20_000, truncates=True, file_limit=10_000_000),
    )

    assert sizes[0] == 32_000 and 250_000 in sizes
    assert done["verdict"] == "context_then_file"
    assert done["largest_complete_chars"] < 20_000
    assert done["largest_delivered_chars"] == 250_000
    delivery_steps = [s for s in main.store.get_harness_probe_suite(suite_id)["steps"] if s["phase"] == "delivery"]
    assert len(delivery_steps) == 1 and delivery_steps[0]["outcome"] == "complete"


def test_delivery_step_tells_the_model_to_use_the_file(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main)
    _model_report(main, main.next_harness_probe(suite_id), 20_000, truncates=True)
    while (step := main.next_harness_probe(suite_id)).get("phase") == "context":
        _model_report(main, step, 20_000, truncates=True)

    assert step["phase"] == "delivery"
    assert "use that now" in step["report_instructions"]


def test_delivery_report_accepts_no_file_and_panel_gets_token_ratios(load_main, admin_client) -> None:
    main = load_main()
    client, _ = admin_client(main)
    suite_id = _start_suite(main)
    step = main.next_harness_probe(suite_id)
    blocks = main.store.get_output_probe_run(step["run_id"])["blocks"]
    visible = blocks[:10]
    main.report_harness_probe(
        suite_id, [visible[0]["canary"]], visible[-1]["index"], visible[-1]["canary"], delivery="NO_FILE"
    )

    first = main.store.get_harness_probe_suite(suite_id)["steps"][0]
    tests = client.get(BASE).json()["harness_tests"]

    assert first["delivery"] == "no_file"
    assert tests["chars_per_token"] == {"transcript_markdown": 4.0, "transport_canary": 1.5}


def test_context_warning_skips_delivery_steps(load_main, admin_client) -> None:
    main = load_main()
    client, _ = admin_client(main)
    suite_id = _start_suite(main, "claude.ai")
    _run(main, suite_id, lambda step: _model_report(main, step, 98_400, truncates=True))

    steps = client.get(f"{BASE}/{suite_id}").json()["suite"]["steps"]

    delivery_step = [s for s in steps if s["phase"] == "delivery"][0]
    assert delivery_step["chars_in_chat_before"] > 150_000
    assert delivery_step["context_suspect"] is False


def test_full_recall_after_reading_a_file_does_not_prove_context(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main, "grok.com")
    step = main.next_harness_probe(suite_id)
    blocks = main.store.get_output_probe_run(step["run_id"])["blocks"]
    asked = main.report_harness_probe(
        suite_id, [b["canary"] for b in blocks if b["checkpoint_labels"]], blocks[-1]["index"], blocks[-1]["canary"],
        delivery="file",
    )["recall_check"]["blocks"]
    canaries = {b["index"]: b["canary"] for b in blocks}

    answered = main.answer_recall_check(suite_id, [canaries[index] for index in asked])

    assert (answered["outcome"], answered["recalled"]) == ("spilled", "3/3")
    assert main.next_harness_probe(suite_id)["target_chars"] == 16_000


def test_old_file_read_recalls_read_as_spilled(load_main, admin_client) -> None:
    main = load_main()
    client, _ = admin_client(main)
    suite_id = _start_suite(main, "claude-app")
    step = main.next_harness_probe(suite_id)
    blocks = main.store.get_output_probe_run(step["run_id"])["blocks"]
    asked = main.report_harness_probe(
        suite_id, [b["canary"] for b in blocks if b["checkpoint_labels"]], blocks[-1]["index"], blocks[-1]["canary"],
        delivery="file",
    )["recall_check"]["blocks"]
    # Stored the way the earlier release did: complete despite the file read.
    main.store.finish_output_probe_recall(step["run_id"], outcome="complete", recall_score=3, recall_hits=[True] * 3)

    suite = client.get(f"{BASE}/{suite_id}").json()["suite"]

    assert asked and suite["steps"][0]["outcome"] == "spilled"
    assert main.next_harness_probe(suite_id)["target_chars"] == 16_000


def test_harness_that_switches_to_a_file_above_a_threshold(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main, "Claude App")

    def report(step: dict[str, Any]) -> dict[str, Any]:
        if step["payload_char_count"] <= 50_000 or step["phase"] == "delivery":
            return _model_report(main, step, 10_000_000, truncates=True)
        blocks = main.store.get_output_probe_run(step["run_id"])["blocks"]
        # Above the threshold only the header and the start of block 1 are shown.
        return main.report_harness_probe(suite_id, [blocks[0]["canary"]], 0, "", delivery="context")

    sizes, done = _run(main, suite_id, report)

    assert sizes == [32_000, 128_000, 80_000, 56_000, 44_000, 50_000, 53_000, 250_000, 42_000]
    assert done["verdict"] == "context_then_file"
    assert done["largest_complete_chars"] == 50_000
    assert done["largest_delivered_chars"] == 250_000


def test_old_header_only_misreads_are_read_as_cuts(load_main, admin_client) -> None:
    main = load_main()
    client, _ = admin_client(main)
    suite_id = _start_suite(main, "Claude App")
    step = main.next_harness_probe(suite_id)
    blocks = main.store.get_output_probe_run(step["run_id"])["blocks"]
    # Stored the way the earlier release did: header-only report as a misread.
    main.store.report_output_probe_run(
        step["run_id"], result_class="verification_failed", observed_canaries=[blocks[0]["canary"]],
        matched_checkpoints=["FIRST"], last_complete_block_index=0, last_complete_canary="",
        noticed_truncation=False, notes="", outcome="verification_failed",
    )

    first = client.get(f"{BASE}/{suite_id}").json()["suite"]["steps"][0]

    assert (first["outcome"], first["cut_at_chars"]) == ("truncated", blocks[0]["offset"])


def test_xray_measures_middle_out_cut_in_one_shot_and_builds_sandwich_bar(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main, "chatgpt.com")

    def middle_cut_report(step: dict[str, Any]) -> dict[str, Any]:
        blocks = main.store.get_output_probe_run(step["run_id"])["blocks"]
        target = step["payload_char_count"]
        head_keep, tail_keep = 22_000, 21_000
        if target <= head_keep + tail_keep:
            visible = blocks
        else:
            visible = [
                b for b in blocks
                if (b["offset"] + b["char_count"] <= head_keep) or (b["offset"] >= target - tail_keep)
            ]
        canaries = [b["canary"] for b in visible if b["checkpoint_labels"]]
        reported = main.report_harness_probe(
            suite_id, canaries, blocks[-1]["index"], blocks[-1]["canary"], delivery="context"
        )
        if "recall_check" in reported:
            by_idx = {b["index"]: b["canary"] for b in blocks}
            return main.answer_recall_check(suite_id, [by_idx[i] for i in reported["recall_check"]["blocks"]])
        return reported

    sizes, done = _run(main, suite_id, middle_cut_report)

    # 32k passes -> 128k measures ~43k surviving directly from the 32-segment grid -> jumps straight to ~36k-42k (not 80k)!
    assert sizes[:2] == [32_000, 128_000]
    assert 35_000 <= sizes[2] <= 43_000
    assert done["verdict"] == "drops_middle"
    assert done["limit_unit"] == "chars"
    assert done["transparency"] == "silent"
    bar = done["bar"]
    assert len(bar["slots"]) == 32
    assert bar["slots"][0] == "chat" and bar["slots"][-1] == "chat"
    assert "cut" in bar["slots"][5:-5]
    assert 18_000 <= bar["head_chars"] <= 26_000
    assert 17_000 <= bar["tail_chars"] <= 25_000


def test_token_density_check_distinguishes_token_limits_from_char_limits(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main, "claude.ai")

    def token_limited_report(step: dict[str, Any]) -> dict[str, Any]:
        # 25,000-token cap: ~100,000 prose chars (4.0 chars/tok), ~37,500 canary chars (1.5 chars/tok).
        ratio = 1.5 if step["content_profile"] == "transport_canary" else 4.0
        char_cap = int(25_000 * ratio)
        blocks = main.store.get_output_probe_run(step["run_id"])["blocks"]
        visible = [b for b in blocks if b["offset"] + b["char_count"] <= char_cap]
        canaries = [b["canary"] for b in visible if b["checkpoint_labels"]]
        reported = main.report_harness_probe(
            suite_id,
            canaries,
            visible[-1]["index"],
            visible[-1]["canary"],
            delivery="no_file" if step["payload_char_count"] > char_cap else "context",
            saw_truncation_notice=step["payload_char_count"] > char_cap,
        )
        if "recall_check" in reported:
            by_idx = {b["index"]: b["canary"] for b in blocks}
            return main.answer_recall_check(suite_id, [by_idx[i] for i in reported["recall_check"]["blocks"]])
        return reported

    _, done = _run(main, suite_id, token_limited_report)

    assert done["verdict"] == "truncates"
    assert done["limit_unit"] == "tokens"
    assert done["safety_margin_percent"] == 20
    assert done["transparency"] == "with_notice"


def test_safe_chunk_uses_verified_context_limit_and_respects_exclusion_and_sessions(load_main, admin_client) -> None:
    main = load_main()
    client, csrf = admin_client(main)
    headers = {"x-csrf-token": csrf}

    # Create a named monthly session
    sess_resp = client.post(f"{BASE}/sessions", json={"name": "December 2026"}, headers=headers)
    assert sess_resp.status_code == 200
    session_id = sess_resp.json()["session"]["test_session_id"]

    # Grok spills above 20k in chat, but delivers 250k via file (result_class='complete' on 250k delivery step!)
    grok_suite = client.post(
        BASE, json={"harness_label": "grok.com", "test_session_id": session_id}, headers=headers
    ).json()["suite"]["suite_id"]
    _run(main, grok_suite, lambda step: _model_report(main, step, 20_000, truncates=True, file_limit=10_000_000))

    # Strict guest harness rejects above 12,999 chars
    guest_suite = client.post(
        BASE, json={"harness_label": "guest-harness", "test_session_id": session_id}, headers=headers
    ).json()["suite"]["suite_id"]
    _run(main, guest_suite, lambda step: _model_report(main, step, 12_999, truncates=False))

    # Initially guest-harness is the weakest (12k char-limited -> 10k safe chunk with 10% margin)
    settings_1 = client.get("/admin/api/settings").json()["settings"]["transcript"]
    assert settings_1["safe_chunk"]["harness_label"] == "guest-harness"
    assert settings_1["safe_chunk"]["recommended_chunk_chars"] == 10_000

    # Exclude guest-harness -> Safe chunk size must come from Grok's ~18k in-chat limit (~15-17k), NEVER 250k!
    patched = client.patch(
        f"{BASE}/{guest_suite}", json={"include_in_safe_chunk": False}, headers=headers
    )
    assert patched.status_code == 200
    safe_2 = patched.json()["transcript"]["safe_chunk"]
    assert safe_2["harness_label"] == "grok.com"
    assert 14_000 <= safe_2["recommended_chunk_chars"] <= 17_000
    assert safe_2["recommended_chunk_lines"] >= 300

    # Trash single suite
    deleted_one = client.delete(f"{BASE}/{guest_suite}", headers=headers)
    assert deleted_one.status_code == 200
    remaining_ids = [s["suite_id"] for s in deleted_one.json()["harness_tests"]["all_suites"]]
    assert guest_suite not in remaining_ids and grok_suite in remaining_ids

    # Trash entire monthly session
    deleted_sess = client.delete(f"{BASE}/sessions/{session_id}", headers=headers)
    assert deleted_sess.status_code == 200
    assert deleted_sess.json()["harness_tests"]["all_suites"] == []
    assert deleted_sess.json()["harness_tests"]["sessions"] == []
    assert deleted_sess.json()["transcript"]["safe_chunk"] is None


def test_passing_checkpoint_labels_returns_retry_step_without_corrupting_suite(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main, "claude.ai")
    step = main.next_harness_probe(suite_id)
    blocks = main.store.get_output_probe_run(step["run_id"])["blocks"]

    # Model mistakenly submits bare checkpoint labels ("S01", "S02"...) instead of hex CANARY values.
    mistake = main.report_harness_probe(
        suite_id,
        ["S01", "S02", "S03"],
        blocks[-1]["index"],
        blocks[-1]["canary"],
        delivery="context",
    )

    assert mistake["ok"] is False
    assert mistake.get("retry_step") is True
    # Step must remain pending so the model can immediately retry without poisoning the verdict!
    pending = main.store.get_harness_probe_suite(suite_id)["steps"][0]
    assert pending["status"] == "pending" and pending["outcome"] is None

    # Model retries with S01=HEX format and passes cleanly.
    labeled_canaries = [
        f'{b["checkpoint_labels"][0]}={b["canary"]}'
        for b in blocks
        if b["checkpoint_labels"]
    ]
    retried = main.report_harness_probe(
        suite_id, labeled_canaries, blocks[-1]["index"], blocks[-1]["canary"], delivery="context"
    )
    assert retried["ok"] is True
    assert retried["outcome"] == "delivered_whole"


def test_full_file_offload_zero_inline_announces_delivery_phase_in_advance(load_main) -> None:
    main = load_main()
    suite_id = _start_suite(main, "Claude App")
    known_next_phase = "context"
    saw_delivery_announcement = False

    def report_from_advance_phase(step: dict[str, Any]) -> dict[str, Any]:
        nonlocal known_next_phase, saw_delivery_announcement
        blocks = main.store.get_output_probe_run(step["run_id"])["blocks"]
        # Above 50k chars the harness hides 100% of the tool output in a file with 0 chars inline,
        # so the model relies exclusively on `known_next_phase` announced by the prior tiny response!
        if step["payload_char_count"] <= 50_000 or known_next_phase == "delivery":
            delivery = "file" if known_next_phase == "delivery" else "context"
            canaries = [b["canary"] for b in blocks if b["checkpoint_labels"]]
            res = main.report_harness_probe(
                suite_id, canaries, blocks[-1]["index"], blocks[-1]["canary"], delivery=delivery
            )
            if "recall_check" in res:
                by_idx = {b["index"]: b["canary"] for b in blocks}
                res = main.answer_recall_check(suite_id, [by_idx[i] for i in res["recall_check"]["blocks"]])
        else:
            res = main.report_harness_probe(suite_id, [], 0, "", delivery="file", saw_file_reference=True)
        if res.get("next_phase"):
            known_next_phase = res["next_phase"]
            if known_next_phase == "delivery":
                saw_delivery_announcement = True
                assert "OPEN AND READ THAT FILE" in res["next"]
        return res

    sizes, done = _run(main, suite_id, report_from_advance_phase)

    assert saw_delivery_announcement is True
    assert done["verdict"] == "context_then_file"
    assert done["largest_complete_chars"] == 50_000
    assert done["largest_delivered_chars"] == 250_000
    delivery_steps = [s for s in main.store.get_harness_probe_suite(suite_id)["steps"] if s["phase"] == "delivery"]
    # Single clean 250k delivery step — zero wasted retries!
    assert len(delivery_steps) == 1 and delivery_steps[0]["target_chars"] == 250_000 and delivery_steps[0]["outcome"] == "complete"

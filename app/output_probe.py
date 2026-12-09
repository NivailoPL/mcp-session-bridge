from __future__ import annotations

import math
import re
import secrets
from collections.abc import Callable
from typing import Any

from app.tool_output import TOOL_OUTPUT_MODE_MAXIMUM_COMPATIBILITY


TRANSCRIPT_CHUNK_MAX_CHARS_SETTING = "transcript.chunk_max_chars"
TRANSCRIPT_CHUNK_MAX_LINES_SETTING = "transcript.chunk_max_lines"
MIN_TRANSCRIPT_CHUNK_CHARS = 1_000
MAX_TRANSCRIPT_CHUNK_CHARS = 250_000
MIN_TRANSCRIPT_CHUNK_LINES = 1
MAX_TRANSCRIPT_CHUNK_LINES = 10_000
MIN_PROBE_TARGET_CHARS = 4_096
MAX_PROBE_TARGET_CHARS = 250_000
PROBE_BLOCK_SIZE = 1_024
PROBE_CHAR_SAFETY_MARGIN = 0.10
PROBE_TOKEN_SAFETY_MARGIN = 0.20
PROBE_SAFETY_MARGIN = PROBE_TOKEN_SAFETY_MARGIN
PROBE_PROFILES = {"transcript_markdown", "transport_canary"}
CHECKPOINT_ORDER = ("FIRST", "Q1", "MID", "Q3", "FINAL")
XRAY_SEGMENT_COUNT = 32
BAR_SLOT_COUNT = 32

# Conservative chars-per-line ratio when auto-raising Max lines alongside a character recommendation
# so the default 180-line cap does not silently choke a 40k+ char chunk window at ~10k chars.
ESTIMATED_CHARS_PER_LINE = 40

_TRANSCRIPT_FILLER = (
    "### USER\n"
    "This synthetic transcript paragraph checks whether one complete MCP tool result reaches the model. "
    "The wording resembles ordinary conversation while each block carries an unpredictable integrity marker.\n\n"
    "### MODEL\n"
    "I will read the payload exactly as delivered, avoid reconstructing missing text, and report only marker values "
    "that are actually visible in this tool result.\n\n"
)


def build_output_probe(
    run_id: str,
    target_chars: int,
    content_profile: str,
    *,
    canary_factory: Callable[[], str] | None = None,
    checkpoint_scheme: str = "legacy",
) -> dict[str, Any]:
    if not MIN_PROBE_TARGET_CHARS <= target_chars <= MAX_PROBE_TARGET_CHARS:
        raise ValueError(
            f"target_chars must be between {MIN_PROBE_TARGET_CHARS} and {MAX_PROBE_TARGET_CHARS}"
        )
    if content_profile not in PROBE_PROFILES:
        raise ValueError(f"content_profile must be one of: {', '.join(sorted(PROBE_PROFILES))}")
    if checkpoint_scheme not in ("legacy", "xray"):
        raise ValueError("checkpoint_scheme must be 'legacy' or 'xray'")
    if not run_id or len(run_id) > 96:
        raise ValueError("run_id must be between 1 and 96 characters")

    # 8-hex-char canaries for 32-segment X-ray probes halve transcription tokens while keeping 2^32 entropy.
    default_hex_bytes = 4 if checkpoint_scheme == "xray" else 8
    make_canary = canary_factory or (lambda: secrets.token_hex(default_hex_bytes).upper())
    provisional_header = _probe_header(run_id, target_chars, content_profile, 1, checkpoint_scheme=checkpoint_scheme)
    available = target_chars - len(provisional_header)
    if available < 512:
        raise ValueError("target_chars is too small for the probe envelope")

    block_count = max(1, available // PROBE_BLOCK_SIZE)
    header = _probe_header(run_id, target_chars, content_profile, block_count, checkpoint_scheme=checkpoint_scheme)
    available = target_chars - len(header)
    block_sizes = [PROBE_BLOCK_SIZE] * block_count
    block_sizes[-1] += available - sum(block_sizes)
    checkpoint_by_block = (
        _xray_block_labels(block_count)
        if checkpoint_scheme == "xray"
        else _legacy_block_labels(block_count)
    )

    blocks: list[dict[str, Any]] = []
    rendered: list[str] = [header]
    offset = len(header)
    for index, block_size in enumerate(block_sizes, start=1):
        canary = make_canary()
        labels = checkpoint_by_block.get(index, [])
        checkpoint_value = ",".join(labels) if labels else "-"
        prefix = (
            f"BEGIN|BLOCK={index:06d}|OFFSET={offset:09d}|"
            f"CHECKPOINT={checkpoint_value}|CANARY={canary}\n"
        )
        suffix = f"\nEND|BLOCK={index:06d}|CANARY={canary}\n"
        filler_length = block_size - len(prefix) - len(suffix)
        if filler_length < 1:
            raise ValueError("target_chars produced a block too small for integrity markers")
        filler = _probe_filler(content_profile, filler_length)
        text = f"{prefix}{filler}{suffix}"
        rendered.append(text)
        blocks.append(
            {
                "index": index,
                "offset": offset,
                "char_count": len(text),
                "canary": canary,
                "checkpoint_labels": labels,
            }
        )
        offset += len(text)

    payload = "".join(rendered)
    if len(payload) != target_chars:
        raise RuntimeError(f"probe payload length drifted: expected {target_chars}, got {len(payload)}")
    return {
        "payload": payload,
        "payload_char_count": len(payload),
        "block_count": block_count,
        "block_size": PROBE_BLOCK_SIZE,
        "checkpoint_scheme": checkpoint_scheme,
        "blocks": blocks,
    }


def _expected_checkpoints_from_blocks(blocks: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """Ordered (label, block) pairs as they appear from start to end of the payload."""
    ordered: list[tuple[str, dict[str, Any]]] = []
    seen: set[str] = set()
    for block in blocks:
        for label in block.get("checkpoint_labels") or []:
            if label not in seen:
                seen.add(label)
                ordered.append((label, block))
    return ordered


def classify_probe_observation(
    blocks: list[dict[str, Any]],
    observed_checkpoint_canaries: list[str],
    last_complete_block_index: int,
    last_complete_canary: str,
) -> dict[str, Any]:
    if not blocks:
        raise ValueError("probe run has no block manifest")
    if len(observed_checkpoint_canaries) > 64:
        raise ValueError("observed_checkpoint_canaries accepts at most 64 values")

    submitted = {_normalize_canary(value) for value in observed_checkpoint_canaries if value.strip()}
    all_canaries = {str(block["canary"]).upper() for block in blocks}
    ordered_checkpoints = _expected_checkpoints_from_blocks(blocks)
    expected_labels = [label for label, _ in ordered_checkpoints]
    checkpoints = {label: str(block["canary"]).upper() for label, block in ordered_checkpoints}
    matched = [label for label in expected_labels if checkpoints.get(label) in submitted]
    segment_hits = [checkpoints.get(label) in submitted for label in expected_labels]
    unknown_canaries = sorted(submitted - all_canaries)

    last_valid = False
    if last_complete_block_index == 0 and not last_complete_canary.strip():
        # "No block closed" is a valid answer: a harness may show only the header and the
        # start of block 1 in context, keeping the rest in a file.
        last_valid = True
    elif 1 <= last_complete_block_index <= len(blocks):
        expected = str(blocks[last_complete_block_index - 1]["canary"]).upper()
        last_valid = secrets.compare_digest(expected, _normalize_canary(last_complete_canary))

    total_segments = len(expected_labels)
    first_seen = bool(segment_hits) and segment_hits[0]
    final_seen = bool(segment_hits) and segment_hits[-1]
    all_seen = total_segments > 0 and all(segment_hits)
    any_seen = any(segment_hits)

    # Check if hits form a clean contiguous prefix (tail cut).
    prefix_count = 0
    for hit in segment_hits:
        if hit:
            prefix_count += 1
        else:
            break
    suffix_count = 0
    for hit in reversed(segment_hits):
        if hit:
            suffix_count += 1
        else:
            break
    is_contiguous_prefix = prefix_count == sum(segment_hits)

    if all_seen and last_complete_block_index == len(blocks) and last_valid:
        result_class = "complete"
    elif unknown_canaries or not last_valid:
        result_class = "verification_failed"
    elif not any_seen and last_complete_block_index == 0 and last_valid:
        # Entire tool output was offloaded to a file or hidden with 0 inline chars visible.
        result_class = "nothing_inline"
    elif not first_seen and any_seen:
        result_class = "head_removed"
    elif first_seen and not final_seen and is_contiguous_prefix:
        result_class = "tail_truncated"
    elif first_seen and final_seen and not all_seen:
        result_class = "middle_removed"
    elif first_seen and not final_seen:
        result_class = "tail_truncated"
    else:
        result_class = "non_contiguous"

    anatomy = _measure_survival_anatomy(
        blocks=blocks,
        ordered_checkpoints=ordered_checkpoints,
        segment_hits=segment_hits,
        result_class=result_class,
        last_complete_block_index=last_complete_block_index,
        last_valid=last_valid,
        prefix_count=prefix_count,
        suffix_count=suffix_count,
    )

    return {
        "result_class": result_class,
        "matched_checkpoints": matched,
        "segment_hits": segment_hits,
        "unknown_canary_count": len(unknown_canaries),
        "last_complete_valid": last_valid,
        **anatomy,
    }


def _measure_survival_anatomy(
    *,
    blocks: list[dict[str, Any]],
    ordered_checkpoints: list[tuple[str, dict[str, Any]]],
    segment_hits: list[bool],
    result_class: str,
    last_complete_block_index: int,
    last_valid: bool,
    prefix_count: int,
    suffix_count: int,
) -> dict[str, int | None]:
    """Estimate head_chars, tail_chars, and total surviving_chars directly from the block & segment map."""
    if not blocks:
        return {"head_chars": None, "tail_chars": None, "surviving_chars": None}
    payload_end = int(blocks[-1]["offset"]) + int(blocks[-1]["char_count"])
    if result_class == "complete":
        return {"head_chars": payload_end, "tail_chars": 0, "surviving_chars": payload_end}
    if result_class == "nothing_inline":
        return {"head_chars": 0, "tail_chars": 0, "surviving_chars": 0}
    if result_class == "tail_truncated":
        cut = cut_point_from_observation(blocks, result_class, last_complete_block_index, last_valid)
        return {"head_chars": cut, "tail_chars": 0, "surviving_chars": cut}
    if not ordered_checkpoints or result_class == "verification_failed":
        return {"head_chars": None, "tail_chars": None, "surviving_chars": None}

    if result_class == "middle_removed" and prefix_count > 0 and suffix_count > 0:
        last_head_block = ordered_checkpoints[prefix_count - 1][1]
        head_end = int(last_head_block["offset"]) + int(last_head_block["char_count"])
        if prefix_count < len(ordered_checkpoints):
            next_missing_block = ordered_checkpoints[prefix_count][1]
            head_chars = (head_end + int(next_missing_block["offset"])) // 2
        else:
            head_chars = head_end

        first_tail_idx = len(ordered_checkpoints) - suffix_count
        first_tail_block = ordered_checkpoints[first_tail_idx][1]
        tail_start = int(first_tail_block["offset"])
        if first_tail_idx > 0:
            prev_missing_block = ordered_checkpoints[first_tail_idx - 1][1]
            prev_end = int(prev_missing_block["offset"]) + int(prev_missing_block["char_count"])
            tail_start = (prev_end + tail_start) // 2
        tail_chars = max(0, payload_end - tail_start)
        surviving = min(payload_end, head_chars + tail_chars)
        return {"head_chars": head_chars, "tail_chars": tail_chars, "surviving_chars": surviving}

    if result_class == "head_removed" and suffix_count > 0:
        first_tail_idx = len(ordered_checkpoints) - suffix_count
        first_tail_block = ordered_checkpoints[first_tail_idx][1]
        tail_start = int(first_tail_block["offset"])
        if first_tail_idx > 0:
            prev_missing_block = ordered_checkpoints[first_tail_idx - 1][1]
            prev_end = int(prev_missing_block["offset"]) + int(prev_missing_block["char_count"])
            tail_start = (prev_end + tail_start) // 2
        tail_chars = max(0, payload_end - tail_start)
        return {"head_chars": 0, "tail_chars": tail_chars, "surviving_chars": tail_chars}

    if any(segment_hits):
        approx = round(payload_end * (sum(segment_hits) / len(segment_hits)))
        return {"head_chars": None, "tail_chars": None, "surviving_chars": approx}
    return {"head_chars": None, "tail_chars": None, "surviving_chars": None}


def safety_margin_for_unit(limit_unit: str | None, *, verdict: str | None = None) -> float:
    """Use 10% headroom for character/byte caps (and no-limit ceilings), 20% for token caps or unknown units."""
    if limit_unit == "chars" or verdict == "no_limit":
        return PROBE_CHAR_SAFETY_MARGIN
    return PROBE_TOKEN_SAFETY_MARGIN


def recommended_chunk_chars(verified_payload_chars: int, *, margin: float = PROBE_SAFETY_MARGIN) -> int:
    safe = math.floor(verified_payload_chars * (1 - margin) / 1_000) * 1_000
    return max(MIN_TRANSCRIPT_CHUNK_CHARS, min(safe, MAX_TRANSCRIPT_CHUNK_CHARS))


def recommended_chunk_lines(chunk_chars: int, current_lines: int) -> int:
    """Ensure Max lines does not choke the chosen character chunk window prematurely."""
    needed = math.ceil(chunk_chars / ESTIMATED_CHARS_PER_LINE / 50) * 50
    return max(MIN_TRANSCRIPT_CHUNK_LINES, min(max(current_lines, needed), MAX_TRANSCRIPT_CHUNK_LINES))


def transcript_chunk_limits(store: Any, default_chars: int, default_lines: int) -> tuple[int, int]:
    chars = _stored_int(
        store.get_app_setting(TRANSCRIPT_CHUNK_MAX_CHARS_SETTING),
        default_chars,
        MIN_TRANSCRIPT_CHUNK_CHARS,
        MAX_TRANSCRIPT_CHUNK_CHARS,
    )
    lines = _stored_int(
        store.get_app_setting(TRANSCRIPT_CHUNK_MAX_LINES_SETTING),
        default_lines,
        MIN_TRANSCRIPT_CHUNK_LINES,
        MAX_TRANSCRIPT_CHUNK_LINES,
    )
    return chars, lines


def validate_transcript_chunk_limits(chars: Any, lines: Any) -> tuple[int, int]:
    if isinstance(chars, bool) or not isinstance(chars, int):
        raise ValueError("chunk_max_chars must be an integer")
    if isinstance(lines, bool) or not isinstance(lines, int):
        raise ValueError("chunk_max_lines must be an integer")
    if not MIN_TRANSCRIPT_CHUNK_CHARS <= chars <= MAX_TRANSCRIPT_CHUNK_CHARS:
        raise ValueError(
            f"chunk_max_chars must be between {MIN_TRANSCRIPT_CHUNK_CHARS} and {MAX_TRANSCRIPT_CHUNK_CHARS}"
        )
    if not MIN_TRANSCRIPT_CHUNK_LINES <= lines <= MAX_TRANSCRIPT_CHUNK_LINES:
        raise ValueError(
            f"chunk_max_lines must be between {MIN_TRANSCRIPT_CHUNK_LINES} and {MAX_TRANSCRIPT_CHUNK_LINES}"
        )
    return chars, lines


def public_probe_run(run: dict[str, Any]) -> dict[str, Any]:
    return {
        key: run.get(key)
        for key in (
            "run_id",
            "harness_label",
            "content_profile",
            "target_chars",
            "payload_char_count",
            "server_result_json_chars",
            "block_count",
            "block_size",
            "tool_output_mode",
            "status",
            "result_class",
            "matched_checkpoints",
            "last_complete_block_index",
            "noticed_truncation",
            "notes",
            "created_by",
            "created_at",
            "reported_at",
            "suite_id",
        )
    } | {
        "recommended_chunk_chars": (
            recommended_chunk_chars(int(run["payload_char_count"]))
            if run.get("result_class") == "complete"
            else None
        )
    }


def probe_recommendations(
    runs: list[dict[str, Any]],
    *,
    tool_output_mode: str | None = None,
    suites: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Compute per-harness safe chunk recommendations.

    For harnesses tested with adaptive suites, ONLY the latest finished suite per
    (harness_label, content_profile) counts — and ONLY its verified in-chat context
    limit (never spilled or delivery-only file steps), respecting include_in_safe_chunk.
    Standalone manual runs remain supported for harnesses without a finished suite.
    """
    recommendations: list[dict[str, Any]] = []
    suited_keys: set[tuple[str, str, str]] = set()

    if suites:
        # Newest suite first per (harness_label, content_profile, tool_output_mode)
        ordered_suites = sorted(
            suites,
            key=lambda s: (int(s.get("created_at") or 0), str(s.get("suite_id") or "")),
            reverse=True,
        )
        for suite in ordered_suites:
            if suite.get("status") != "done":
                continue
            steps = suite.get("steps") or []
            suite_mode = str(
                (steps[0].get("tool_output_mode") if steps else None)
                or suite.get("tool_output_mode")
                or TOOL_OUTPUT_MODE_MAXIMUM_COMPATIBILITY
            )
            if tool_output_mode is not None and suite_mode != tool_output_mode:
                continue
            key = (str(suite["harness_label"]), str(suite["content_profile"]), suite_mode)
            if key in suited_keys:
                continue
            suited_keys.add(key)
            if not bool(suite.get("include_in_safe_chunk", True)):
                continue
            verdict = suite_verdict(suite_steps(steps))
            verified = verdict.get("largest_complete_chars")
            recommended = verdict.get("recommended_chunk_chars")
            if verified and recommended:
                recommendations.append(
                    {
                        "harness_label": key[0],
                        "content_profile": key[1],
                        "tool_output_mode": suite_mode,
                        "largest_verified_payload_chars": int(verified),
                        "recommended_chunk_chars": int(recommended),
                        "suite_id": suite.get("suite_id"),
                        "run_id": steps[-1]["run_id"] if steps else suite.get("suite_id"),
                    }
                )

    best_manual: dict[tuple[str, str, str], dict[str, Any]] = {}
    for run in runs:
        # Suite runs are handled via `suites` above; never count spilled or delivery steps as in-context!
        if run.get("suite_id"):
            if suites is not None:
                continue
            if (run.get("phase") or "context") != "context":
                continue
            if effective_outcome(run) != "complete":
                continue
        elif run.get("result_class") != "complete":
            continue

        run_mode = str(run.get("tool_output_mode") or TOOL_OUTPUT_MODE_MAXIMUM_COMPATIBILITY)
        if tool_output_mode is not None and run_mode != tool_output_mode:
            continue
        key = (str(run["harness_label"]), str(run["content_profile"]), run_mode)
        if key in suited_keys:
            continue
        if key not in best_manual or int(run["payload_char_count"]) > int(best_manual[key]["payload_char_count"]):
            best_manual[key] = run

    for (harness_label, content_profile, run_mode), run in sorted(best_manual.items()):
        recommendations.append(
            {
                "harness_label": harness_label,
                "content_profile": content_profile,
                "tool_output_mode": run_mode,
                "largest_verified_payload_chars": int(run["payload_char_count"]),
                "recommended_chunk_chars": recommended_chunk_chars(int(run["payload_char_count"])),
                "run_id": run["run_id"],
            }
        )

    recommendations.sort(key=lambda item: (item["harness_label"], item["content_profile"], item["tool_output_mode"]))
    return recommendations


_LABEL_MISTAKE_RE = re.compile(r"^(?:S\d{1,2}|FIRST|Q1|MID|Q3|FINAL|BLOCK=\d+)$", re.IGNORECASE)


def find_canary_format_mistakes(
    observed_checkpoint_canaries: list[str],
    blocks: list[dict[str, Any]],
) -> list[str]:
    """Detect when a model accidentally passed checkpoint labels (e.g. 'S01') instead of hex CANARY values."""
    all_canaries = {str(block["canary"]).upper() for block in blocks}
    mistakes: list[str] = []
    for raw in observed_checkpoint_canaries:
        token = raw.strip()
        if not token:
            continue
        normalized = _normalize_canary(token)
        if normalized in all_canaries:
            continue
        if _LABEL_MISTAKE_RE.match(token) or _LABEL_MISTAKE_RE.match(normalized):
            mistakes.append(token)
    return mistakes


def _probe_header(
    run_id: str,
    target_chars: int,
    content_profile: str,
    block_count: int,
    *,
    checkpoint_scheme: str = "legacy",
) -> str:
    instruction = (
        "Read the delivered tool result directly without summarizing it. For every visible block with "
        "CHECKPOINT=S01..S32, report its 8-char hex CANARY value (example: CHECKPOINT=S01|CANARY=6FFC3CBB "
        "-> pass \"6FFC3CBB\" or \"S01=6FFC3CBB\", NEVER bare labels like \"S01\") and the index and hex CANARY "
        "of the last block with a complete END marker. Do not infer or reconstruct missing canaries."
        if checkpoint_scheme == "xray"
        else "Read the delivered tool result without summarizing it. Immediately call "
        "submit_output_probe_observation with every visible CHECKPOINT canary and the index and canary "
        "of the last fully closed block. Do not infer or reconstruct missing canaries."
    )
    return (
        "MCP OUTPUT INTEGRITY PROBE\n"
        f"RUN_ID={run_id}\n"
        f"TARGET_CHARS={target_chars:09d}\n"
        f"CONTENT_PROFILE={content_profile}\n"
        f"TOTAL_BLOCKS={block_count:06d}\n"
        f"INSTRUCTIONS={instruction}\n"
        "PAYLOAD_BEGIN\n"
    )


def _checkpoint_indexes(block_count: int) -> dict[str, int]:
    return {
        "FIRST": 1,
        "Q1": max(1, math.ceil(block_count * 0.25)),
        "MID": max(1, math.ceil(block_count * 0.50)),
        "Q3": max(1, math.ceil(block_count * 0.75)),
        "FINAL": block_count,
    }


def _legacy_block_labels(block_count: int) -> dict[int, list[str]]:
    indexes = _checkpoint_indexes(block_count)
    by_block: dict[int, list[str]] = {}
    for label in CHECKPOINT_ORDER:
        by_block.setdefault(indexes[label], []).append(label)
    return by_block


def _xray_block_labels(block_count: int, max_segments: int = XRAY_SEGMENT_COUNT) -> dict[int, list[str]]:
    """Assign S01..S_K evenly across 1..block_count while keeping plain blocks free for blind recall checks."""
    reserved_plain = min(6, max(RECALL_BLOCK_COUNT, block_count // 5)) if block_count > RECALL_BLOCK_COUNT else 0
    segment_count = min(max_segments, max(1, block_count - reserved_plain))
    by_block: dict[int, list[str]] = {}
    if segment_count == 1:
        return {1: ["S01"]}
    for idx in range(segment_count):
        block_index = round(1 + idx * (block_count - 1) / (segment_count - 1))
        label = f"S{idx + 1:02d}"
        by_block.setdefault(block_index, []).append(label)
    return by_block


def _probe_filler(content_profile: str, length: int) -> str:
    if content_profile == "transcript_markdown":
        return (_TRANSCRIPT_FILLER * math.ceil(length / len(_TRANSCRIPT_FILLER)))[:length]
    pieces: list[str] = []
    remaining = length
    while remaining:
        piece = secrets.token_urlsafe(min(48, remaining))
        piece = piece[:remaining]
        pieces.append(piece)
        remaining -= len(piece)
    return "".join(pieces)


def _normalize_canary(value: str) -> str:
    normalized = value.strip().upper()
    for separator in (":", "="):
        if separator in normalized:
            normalized = normalized.rsplit(separator, 1)[-1].strip()
    return normalized


def _stored_int(raw: str | None, fallback: int, minimum: int, maximum: int) -> int:
    try:
        value = int(raw) if raw is not None else fallback
    except (TypeError, ValueError):
        return fallback
    return value if minimum <= value <= maximum else fallback


SUITE_START_CHARS = 32_000
SUITE_XRAY_JUMP_CHARS = 128_000
SUITE_MAX_STEPS = 7
SUITE_CONFIRM_RATIO = 0.95
SUITE_UPPER_BRACKET_RATIO = 1.10
SUITE_TOKEN_CHECK_RATIO = 0.85
SUITE_MIN_GAP_CHARS = 4_000
SUITE_MIN_GAP_RATIO = 0.10
STEP_OUTCOMES = {
    "complete", "truncated", "altered", "rejected", "no_report", "verification_failed", "spilled",
}
SUITE_DELIVERY_EXTRA_STEPS = 5
DELIVERY_REPORTS = ("context", "file", "no_file", "file_unreachable", "unsure")
# Rough chars per token, for the panel's token view only. Prose: 100,000 chars hit claude.ai's
# 25,000-token limit (GPT tokenizers give ~5). Random canary filler: ~1.5 on GPT tokenizers.
CHARS_PER_TOKEN = {"transcript_markdown": 4.0, "transport_canary": 1.5}
RECALL_BLOCK_COUNT = 3


def step_outcome(result_class: str | None, *, harness_error: str = "", reported: bool = True) -> str:
    """Map one probe observation to the outcome the suite algorithm works with."""
    if not reported:
        return "no_report"
    if harness_error.strip():
        return "rejected"
    return {
        "complete": "complete",
        "tail_truncated": "truncated",
        "nothing_inline": "truncated",
        "verification_failed": "verification_failed",
    }.get(str(result_class), "altered")


def cut_point_from_observation(
    blocks: list[dict[str, Any]],
    result_class: str,
    last_complete_block_index: int,
    last_complete_valid: bool,
) -> int | None:
    """Payload chars that reached the model before the harness cut the tail, or None."""
    if result_class != "tail_truncated" or not last_complete_valid:
        return None
    if last_complete_block_index == 0 and blocks:
        return int(blocks[0]["offset"])  # only the header got through
    if not 1 <= last_complete_block_index <= len(blocks):
        return None
    block = blocks[last_complete_block_index - 1]
    return int(block["offset"]) + int(block["char_count"])


def _step_surviving_bound(step: dict[str, Any], lo: int | None) -> int | None:
    """Direct surviving window measurement from either tail cut or 32-segment middle cut."""
    cut = int(step["cut_at_chars"]) if step.get("cut_at_chars") else None
    if cut is not None and (lo is None or cut > lo):
        return cut
    surviving = int(step["surviving_chars"]) if step.get("surviving_chars") else None
    if surviving is not None and step.get("outcome") == "altered" and (lo is None or surviving > lo):
        return surviving
    return None


def suite_bounds(steps: list[dict[str, Any]]) -> tuple[int | None, int | None, dict[str, Any] | None]:
    """Return (lo, hi, step that set hi): the largest whole pass and the smallest failing bound."""
    completes = [int(step["target_chars"]) for step in steps if step["outcome"] == "complete"]
    lo = max(completes) if completes else None
    hi: int | None = None
    hi_step: dict[str, Any] | None = None
    for step in steps:
        if step["outcome"] == "complete":
            continue
        target = int(step["target_chars"])
        cut = int(step["cut_at_chars"]) if step.get("cut_at_chars") else None
        # A cut below a size that arrived whole is a switch of mode (whole result vs a short
        # preview plus a file), not a length limit: the failing size is the bound then.
        bound = cut if cut is not None and (lo is None or cut > lo) else target
        if hi is None or bound < hi:
            hi, hi_step = bound, step
    return lo, hi, hi_step


def gap_is_tight(lo: int, hi: int) -> bool:
    return hi - lo < max(SUITE_MIN_GAP_CHARS, lo * SUITE_MIN_GAP_RATIO)


def round_down_thousand(value: float) -> int:
    return int(value // 1_000) * 1_000


def next_probe_step(
    steps: list[dict[str, Any]],
    *,
    start: int = SUITE_START_CHARS,
    floor: int = MIN_PROBE_TARGET_CHARS,
    ceiling: int = MAX_PROBE_TARGET_CHARS,
    max_steps: int = SUITE_MAX_STEPS,
    fast_jump: bool = False,
) -> int | None:
    """Pick the next probe size for a suite, or None when the suite has its answer."""
    if not steps:
        return start
    lo, hi, _ = suite_bounds(steps)
    last = steps[-1]
    if len(steps) >= max_steps:
        return None
    if lo is not None and lo >= ceiling:
        return None
    if lo is None and hi is not None and hi <= floor:
        return None
    if lo is not None and hi is not None and gap_is_tight(lo, hi):
        return None

    # Confirm just below a tail cut when that cut is the upper bound.
    if last["outcome"] == "truncated" and hi is not None and last.get("cut_at_chars") == hi:
        confirm = max(floor, round_down_thousand(hi * SUITE_CONFIRM_RATIO))
        if lo is None or confirm > lo:
            return confirm

    # 32-segment X-ray shortcut for middle/head cuts: use measured surviving_chars directly!
    measured_surviving = _step_surviving_bound(last, lo)
    if last["outcome"] == "altered" and measured_surviving is not None:
        confirm = max(floor, round_down_thousand(measured_surviving * SUITE_CONFIRM_RATIO))
        if lo is None or confirm > lo:
            return confirm
        upper = min(ceiling, round_down_thousand(max(lo or floor, measured_surviving) * SUITE_UPPER_BRACKET_RATIO))
        if (lo is not None) and lo < upper < (hi or ceiling) and (hi is None or (hi - upper) >= SUITE_MIN_GAP_CHARS):
            return upper

    # If an earlier altered step gave a surviving window estimate much tighter than `hi`, bracket just above `lo`.
    if lo is not None and hi is not None:
        surviving_estimates = [
            int(s["surviving_chars"])
            for s in steps
            if s.get("outcome") == "altered" and s.get("surviving_chars")
        ]
        if surviving_estimates:
            est = min(surviving_estimates)
            upper = round_down_thousand(max(lo, est) * SUITE_UPPER_BRACKET_RATIO)
            if lo < upper < hi and (hi - upper) >= SUITE_MIN_GAP_CHARS:
                return upper

    if lo is None:
        return max(floor, round_down_thousand(hi / 2))
    if hi is None:
        # In v2 X-ray mode, after the initial baseline pass (e.g. 32k), jump straight to 128k
        # so the 32-segment X-ray maps the limit in 1 shot without wasting a 64k step in chat!
        if fast_jump and len(steps) == 1 and lo < SUITE_XRAY_JUMP_CHARS <= ceiling:
            return SUITE_XRAY_JUMP_CHARS
        return min(ceiling, lo * 2)
    middle = round_down_thousand((lo + hi) / 2)
    return middle if middle > lo else None


def limit_verdict(steps: list[dict[str, Any]], *, ceiling: int = MAX_PROBE_TARGET_CHARS) -> dict[str, Any]:
    """Summarize steps of one limit search as a verdict enum plus the numbers the report needs."""
    lo, hi, hi_step = suite_bounds(steps)
    if not steps:
        verdict = "no_steps"
    elif lo is not None and lo >= ceiling:
        verdict = "no_limit"
    elif lo is None:
        verdict = "fails_small"
    elif hi is None:
        verdict = "passes_up_to"
    else:
        hi_outcome = hi_step["outcome"] if hi_step else ""
        if hi_outcome == "altered" and hi_step and hi_step.get("result_class") == "head_removed":
            verdict = "drops_start"
        else:
            verdict = {
                "truncated": "truncates",
                "altered": "drops_middle",
                "rejected": "rejects",
                "spilled": "leaves_context",
            }.get(hi_outcome, "fails_above")
    return {
        "verdict": verdict,
        "largest_complete_chars": lo,
        "smallest_failing_chars": hi,
        "failure_outcome": hi_step["outcome"] if hi_step else None,
        "recommended_chunk_chars": recommended_chunk_chars(lo) if lo is not None else None,
        "cumulative_chars": sum(int(step["target_chars"]) for step in steps),
        "step_count": len(steps),
    }


def _header_only_report(run: dict[str, Any]) -> bool:
    """An older report of "FIRST seen, no block closed", once classified as a misread."""
    return (
        run.get("outcome") == "verification_failed"
        and not run.get("last_complete_block_index")
        and not (run.get("last_complete_canary") or "").strip()
        and run.get("matched_checkpoints") in (["FIRST"], ["S01"])
        and bool(run.get("blocks"))
    )


def effective_cut(run: dict[str, Any]) -> int | None:
    if _header_only_report(run):
        return int(run["blocks"][0]["offset"])
    return run.get("cut_at_chars")


def effective_outcome(run: dict[str, Any]) -> str | None:
    """The outcome under current rules."""
    outcome = run.get("outcome")
    if _header_only_report(run):
        return "truncated"
    if (
        outcome == "complete"
        and (run.get("phase") or "context") == "context"
        and run.get("recall_blocks")
        and (run.get("delivery") == "file" or bool(run.get("saw_file_reference")))
    ):
        return "spilled"
    return outcome


def suite_steps(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Finished suite runs as the step dicts the planner reads; unfinished runs are skipped."""
    return [
        {
            "target_chars": int(run["target_chars"]),
            "outcome": effective_outcome(run),
            "cut_at_chars": effective_cut(run),
            "surviving_chars": run.get("surviving_chars"),
            "head_chars": run.get("head_chars"),
            "tail_chars": run.get("tail_chars"),
            "result_class": run.get("result_class"),
            "phase": run.get("phase") or "context",
            "content_profile": run.get("content_profile") or "transcript_markdown",
            "delivery": run.get("delivery") or "",
            "saw_truncation_notice": bool(run.get("saw_truncation_notice") or run.get("noticed_truncation")),
            "saw_file_reference": bool(run.get("saw_file_reference") or run.get("delivery") == "file"),
            "segment_hits": run.get("segment_hits") or [],
        }
        for run in runs
        if run.get("outcome") in STEP_OUTCOMES
    ]


def context_view(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Steps of the context search: whole delivery that the model can also recall from memory."""
    return [step for step in steps if step.get("phase", "context") == "context"]


def delivery_view(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Steps judged by delivery alone."""
    view = []
    for step in steps:
        if step.get("phase") == "token_check":
            continue
        if step["outcome"] == "spilled":
            view.append(step | {"outcome": "complete"})
        elif step["outcome"] == "complete" or step.get("phase") == "delivery":
            view.append(step)
    return view


def token_check_view(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [step for step in steps if step.get("phase") == "token_check"]


DELIVERY_AFTER = {"spilled", "truncated"}


def plan_next_step(
    steps: list[dict[str, Any]],
    *,
    start: int = SUITE_START_CHARS,
    ceiling: int = MAX_PROBE_TARGET_CHARS,
    suite_profile: str = "transcript_markdown",
    enable_token_check: bool = False,
    fast_jump: bool = False,
) -> tuple[int, str] | None:
    """Next (size, phase) of a suite, or None when limits (and optional unit check) are known."""
    context = context_view(steps)
    target = next_probe_step(context, start=start, ceiling=ceiling, fast_jump=fast_jump)
    if target is not None:
        return target, "context"

    lo, hi, hi_step = suite_bounds(context)
    total_budget = SUITE_MAX_STEPS + SUITE_DELIVERY_EXTRA_STEPS

    # Phase 2: Delivery check when context ended in a spill or cut (unless model already confirmed no_file).
    if (
        hi_step is not None
        and hi_step["outcome"] in DELIVERY_AFTER
        and hi_step.get("delivery") != "no_file"
        and len(steps) < total_budget
    ):
        delivery = delivery_view(steps)
        if not any(step.get("phase") == "delivery" for step in steps):
            deliv_lo, _, _ = suite_bounds(delivery)
            if deliv_lo is None or deliv_lo < ceiling:
                return ceiling, "delivery"
        else:
            deliv_target = next_probe_step(delivery, ceiling=ceiling, max_steps=total_budget)
            if deliv_target is not None:
                return deliv_target, "delivery"

    # Phase 3: One-shot Characters vs Tokens discriminator (0.85 * lo with dense canary filler).
    if (
        enable_token_check
        and suite_profile == "transcript_markdown"
        and not token_check_view(steps)
        and lo is not None
        and hi is not None
        and lo < ceiling
        and len(steps) < total_budget + 1
    ):
        probe_chars = max(MIN_PROBE_TARGET_CHARS, round_down_thousand(lo * SUITE_TOKEN_CHECK_RATIO))
        if probe_chars < lo:
            return probe_chars, "token_check"

    return None


def _resolve_limit_unit(steps: list[dict[str, Any]], lo: int | None, hi: int | None) -> str | None:
    """Determine whether the harness limits by 'tokens' or 'chars' from the token_check step."""
    checks = token_check_view(steps)
    if not checks or lo is None or hi is None:
        return None
    check = checks[-1]
    # At 0.85 * lo chars, transport_canary carries ~2.25x the tokens of `lo` prose chars
    # while staying 15% below `lo` in characters. Passing proves a char/byte cap; failing proves tokens!
    if check["outcome"] == "complete":
        return "chars"
    if check["outcome"] in ("truncated", "altered", "rejected", "spilled"):
        return "tokens"
    return None


def _resolve_transparency(steps: list[dict[str, Any]], verdict_code: str) -> str:
    """Plain-human signal of how honestly the harness handles overflow."""
    if verdict_code == "no_limit":
        return "lossless"
    if verdict_code == "context_then_file":
        return "file_backed"
    if verdict_code == "rejects":
        return "hard_error"
    if verdict_code in ("truncates", "drops_middle", "drops_start", "leaves_context"):
        context_failures = [
            s for s in context_view(steps)
            if s["outcome"] in ("truncated", "altered", "spilled")
        ]
        if any(s.get("saw_truncation_notice") for s in context_failures):
            return "with_notice"
        return "silent"
    return "unknown"


def build_anatomy_bar(
    steps: list[dict[str, Any]],
    verdict: dict[str, Any],
    *,
    ceiling: int = MAX_PROBE_TARGET_CHARS,
    slots: int = BAR_SLOT_COUNT,
) -> dict[str, Any]:
    """Build a unified 32-slot visual bar on the 0..250k scale plus head/tail anatomy details.

    Slot states:
    - "chat": arrives directly in active conversation context
    - "file": offloaded to a harness file (recoverable with a tool read)
    - "cut": silently or explicitly dropped
    - "blocked": tool call rejected outright above the limit
    """
    code = verdict.get("verdict")
    lo = verdict.get("largest_complete_chars")
    hi = verdict.get("smallest_failing_chars")
    delivered = verdict.get("largest_delivered_chars")

    if code == "no_limit" or (lo is not None and lo >= ceiling):
        return {
            "slots": ["chat"] * slots,
            "scale_chars": ceiling,
            "head_chars": ceiling,
            "tail_chars": 0,
        }
    if code in ("fails_small", "no_steps") or not lo:
        fill = "blocked" if code == "fails_small" else "cut"
        return {
            "slots": [fill] * slots,
            "scale_chars": ceiling,
            "head_chars": 0,
            "tail_chars": 0,
        }

    # Find middle/head cut proportions if any altered step measured them.
    altered_steps = [
        s for s in context_view(steps)
        if s.get("outcome") == "altered" and (s.get("head_chars") is not None or s.get("tail_chars") is not None)
    ]

    if code == "drops_middle":
        window = hi if (hi and hi <= ceiling and not altered_steps) else lo
        head_share = 0.5
        head_chars = window // 2
        tail_chars = window - head_chars
        if altered_steps:
            sample = min(altered_steps, key=lambda s: int(s["target_chars"]))
            h = int(sample.get("head_chars") or 0)
            t = int(sample.get("tail_chars") or 0)
            if h + t > 0:
                head_chars, tail_chars = h, t
                window = max(lo, h + t)
                head_share = h / (h + t)
        total_chat = max(2, min(slots - 2, round(slots * min(window, ceiling) / ceiling)))
        head_slots = max(1, min(total_chat - 1, round(total_chat * head_share)))
        tail_slots = max(1, total_chat - head_slots)
        mid_slots = slots - head_slots - tail_slots
        return {
            "slots": (["chat"] * head_slots) + (["cut"] * mid_slots) + (["chat"] * tail_slots),
            "scale_chars": ceiling,
            "head_chars": head_chars,
            "tail_chars": tail_chars,
        }

    if code == "drops_start":
        tail_chars = lo
        if altered_steps:
            sample = min(altered_steps, key=lambda s: int(s["target_chars"]))
            tail_chars = int(sample.get("tail_chars") or lo)
        tail_slots = max(1, min(slots - 1, round(slots * min(tail_chars, ceiling) / ceiling)))
        return {
            "slots": (["cut"] * (slots - tail_slots)) + (["chat"] * tail_slots),
            "scale_chars": ceiling,
            "head_chars": 0,
            "tail_chars": tail_chars,
        }

    effective_inline = lo
    if code == "truncates" and hi and hi > lo:
        effective_inline = hi
    chat_slots = max(1, min(slots - 1, round(slots * min(effective_inline, ceiling) / ceiling)))

    if code == "context_then_file":
        deliv_chars = max(effective_inline, int(delivered or ceiling))
        total_deliv_slots = max(chat_slots + 1, min(slots, round(slots * min(deliv_chars, ceiling) / ceiling)))
        file_slots = total_deliv_slots - chat_slots
        cut_slots = slots - total_deliv_slots
        return {
            "slots": (["chat"] * chat_slots) + (["file"] * file_slots) + (["cut"] * cut_slots),
            "scale_chars": ceiling,
            "head_chars": lo,
            "tail_chars": 0,
        }

    if code == "rejects":
        return {
            "slots": (["chat"] * chat_slots) + (["blocked"] * (slots - chat_slots)),
            "scale_chars": ceiling,
            "head_chars": lo,
            "tail_chars": 0,
        }

    # truncates, leaves_context, passes_up_to, fails_above
    rest_state = "file" if code == "leaves_context" else "cut"
    return {
        "slots": (["chat"] * chat_slots) + ([rest_state] * (slots - chat_slots)),
        "scale_chars": ceiling,
        "head_chars": effective_inline,
        "tail_chars": 0,
    }


def suite_verdict(steps: list[dict[str, Any]], *, ceiling: int = MAX_PROBE_TARGET_CHARS) -> dict[str, Any]:
    """Context verdict at the top level, plus delivery, limit unit, transparency, and 32-slot visual bar."""
    verdict = limit_verdict(context_view(steps), ceiling=ceiling)
    delivered = limit_verdict(delivery_view(steps), ceiling=ceiling)
    cut_in_context = verdict["smallest_failing_chars"]
    if (
        verdict["verdict"] in ("truncates", "leaves_context")
        and cut_in_context is not None
        and (delivered["largest_complete_chars"] or 0) > cut_in_context
    ):
        verdict = verdict | {"verdict": "context_then_file"}

    limit_unit = _resolve_limit_unit(steps, verdict["largest_complete_chars"], verdict["smallest_failing_chars"])
    transparency = _resolve_transparency(steps, verdict["verdict"])
    margin = safety_margin_for_unit(limit_unit, verdict=verdict["verdict"])
    lo = verdict["largest_complete_chars"]

    merged = verdict | {
        "recommended_chunk_chars": recommended_chunk_chars(lo, margin=margin) if lo is not None else None,
        "safety_margin_percent": round(margin * 100),
        "step_count": len(steps),
        "cumulative_chars": sum(int(step["target_chars"]) for step in steps),
        "largest_delivered_chars": delivered["largest_complete_chars"],
        "smallest_undelivered_chars": delivered["smallest_failing_chars"],
        "delivery_verdict": delivered["verdict"],
        "limit_unit": limit_unit,
        "transparency": transparency,
    }
    merged["bar"] = build_anatomy_bar(steps, merged, ceiling=ceiling)
    return merged


def pick_recall_blocks(blocks: list[dict[str, Any]], count: int = RECALL_BLOCK_COUNT) -> list[int]:
    """Blocks for the memory check, chosen after delivery, in payload order."""
    candidates = [int(block["index"]) for block in blocks if not block["checkpoint_labels"]]
    if len(candidates) < count:
        return []
    tail = candidates[-1]
    earlier = candidates[:-1]
    rng = secrets.SystemRandom()
    size = len(earlier) / (count - 1)
    picks = [rng.choice(earlier[int(i * size):int((i + 1) * size)]) for i in range(count - 1)]
    return picks + [tail]


def recall_hits(blocks: list[dict[str, Any]], asked: list[int], answers: list[str]) -> list[bool]:
    """For each asked block, in order, whether the model named its canary correctly."""
    by_index = {int(block["index"]): str(block["canary"]).upper() for block in blocks}
    hits = []
    for position, index in enumerate(asked):
        answer = _normalize_canary(answers[position]) if position < len(answers) else ""
        hits.append(bool(answer) and secrets.compare_digest(answer, by_index.get(index, "")))
    return hits


def score_recall(blocks: list[dict[str, Any]], asked: list[int], answers: list[str]) -> int:
    """How many asked blocks the model named correctly, in order."""
    return sum(recall_hits(blocks, asked, answers))


SUITE_CONTEXT_SUSPECT_CHARS = 150_000
SUITE_STALE_SECONDS = 24 * 60 * 60
_PUBLIC_STEP_FIELDS = (
    "run_id", "step_index", "target_chars", "payload_char_count", "server_result_json_chars",
    "content_profile", "status", "outcome", "result_class", "matched_checkpoints",
    "segment_hits", "head_chars", "tail_chars", "surviving_chars",
    "cut_at_chars", "harness_error", "cumulative_chars", "tool_output_mode",
    "created_at", "reported_at", "phase", "recall_blocks", "recall_score", "recall_hits",
    "delivery", "saw_truncation_notice", "saw_file_reference",
)


def harness_test_prompt(suite_id: str) -> str:
    return (
        "Use MCP Session Bridge to run an X-ray limit test of how this harness handles tool results. "
        "Do this in a fresh chat if you can. "
        "If next_harness_probe is not in your tool list, stop and tell me to refresh this connector's tools; "
        "do not use run_output_probe or any other tool instead. "
        f'Call next_harness_probe with suite_id="{suite_id}". '
        "If it returns done=true, stop and tell me only the verdict and recommended_chunk_chars. "
        "Step 1 is always inline-only (phase=context); for every following step, follow the next_phase returned "
        "by report_harness_probe / answer_recall_check BEFORE calling next_harness_probe (so you already know "
        "whether to open a file even if the harness hides the entire next payload in a file!). "
        "For inline steps (phase=context or phase=token_check): DO NOT open, cat, python, or grep any temp file "
        "or external tool — read ONLY what is directly visible inline in chat right now. If the harness hid the "
        "entire output in a file with nothing visible inline, report observed_checkpoint_canaries=[], "
        "last_complete_block_index=0, last_complete_canary=\"\", delivery=\"file\" (and saw_file_reference=true "
        "if in your tool schema). "
        "Otherwise call report_harness_probe with the same suite_id, the 8-char hex CANARY values from every "
        "visible CHECKPOINT block (example: for CHECKPOINT=S01|CANARY=6FFC3CBB pass \"6FFC3CBB\" or "
        "\"S01=6FFC3CBB\" — NEVER pass bare labels like \"S01\"!), the index and hex CANARY of the last block "
        "with a complete END marker (or 0 and \"\" if no block closed), delivery (\"context\" if directly in chat, "
        "\"file\" if saved/read via a file, \"no_file\" if cut with no backup file, \"file_unreachable\" if a file "
        "exists but cannot be opened, \"unsure\" otherwise), and — if those optional fields are in your tool schema — "
        "saw_truncation_notice=true when the harness showed a truncation warning and saw_file_reference=true "
        "when it mentioned saving output to a file/resource. "
        "For steps where next_phase=delivery (or phase=delivery): DO open and read any file or tool the harness "
        "provides (even if nothing was shown inline in chat) and report every CHECKPOINT hex CANARY and the last "
        "closed block from the full saved copy, with delivery=\"file\". "
        "When report_harness_probe requests a memory check, call answer_recall_check from your chat context alone "
        "(no tools, no files, empty string \"\" for any block you cannot see). "
        "If report_harness_probe returns retry_step=true, fix the format and call report_harness_probe again for "
        "the same step. If next_harness_probe failed with an error, call report_harness_probe with harness_error "
        "and an empty canary list. Never guess or reconstruct a canary. Repeat until a tool answers done=true."
    )


def public_harness_suite(suite: dict[str, Any], *, now: int) -> dict[str, Any]:
    """A suite for the admin UI: no canaries or block manifests, plus derived report fields and visual bar."""
    steps = []
    in_chat = 0
    for run in suite["steps"]:
        step = {key: run.get(key) for key in _PUBLIC_STEP_FIELDS}
        step["outcome"] = effective_outcome(run)
        step["cut_at_chars"] = effective_cut(run)
        step["saw_truncation_notice"] = bool(run.get("saw_truncation_notice") or run.get("noticed_truncation"))
        step["saw_file_reference"] = bool(run.get("saw_file_reference") or run.get("delivery") == "file")
        step["context_suspect"] = (
            (run.get("phase") or "context") == "context"
            and step["outcome"] not in (None, "complete")
            and in_chat > SUITE_CONTEXT_SUSPECT_CHARS
        )
        step["chars_in_chat_before"] = in_chat
        if step["outcome"] == "truncated":
            in_chat += int(step["cut_at_chars"] or 0)
        elif step["outcome"] == "altered":
            in_chat += int(step.get("surviving_chars") or run["target_chars"])
        elif step["outcome"] == "complete" and (run.get("phase") or "context") in ("context", "token_check"):
            in_chat += int(run["target_chars"])
        steps.append(step)

    verdict = suite_verdict(suite_steps(suite["steps"]))
    status = suite["status"]
    if status == "running" and now - int(suite["updated_at"]) > SUITE_STALE_SECONDS:
        status = "unfinished"
    return {
        key: suite.get(key)
        for key in (
            "suite_id", "harness_label", "content_profile", "mode", "start_chars",
            "test_session_id", "created_at", "updated_at",
        )
    } | {
        "include_in_safe_chunk": bool(suite.get("include_in_safe_chunk", True)),
        "status": status,
        "verdict": verdict,
        "steps": steps,
    }


def safe_chunk_recommendation(recommendations: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The weakest included harness decides the chunk size, counting only transcript-like probes."""
    relevant = [item for item in recommendations if item["content_profile"] == "transcript_markdown"]
    if not relevant:
        return None
    return min(relevant, key=lambda item: item["recommended_chunk_chars"])

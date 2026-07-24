"""Model router — free models only.

Walks a `model_chain` for one stage call. Two surfaces only:

  - *:cloud                                            → Ollama Cloud
  - openrouter/...                                     → OpenRouter free tier

No Claude or Gemini fallback. On total exhaustion the router writes the
prompt as a retry payload to `_meta/pending/<workflow>/_retry/` and
returns a paused result; the next workflow invocation drains the queue.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import jsonschema

# `integrations` (per-surface capability/status registry), `paths` (repo-root path
# constants, e.g. paths.META), and `tokenlog` (append-only token/cost ledger — a sibling
# variant of the one shown in exhibit 03) are omitted sibling modules — not included in
# this excerpt.

_TIMEOUTS = {"ollama": 120, "openrouter": 60, "agy": 180}
_DEFAULT_MAX_OUTPUT = 4096


@dataclass
class Attempt:
    entry: str
    surface: str
    outcome: str            # "ok" | "advance:<reason>" | "skip:<reason>"
    http_code: int | None = None
    duration_ms: int = 0
    notes: str = ""


@dataclass
class RouteResult:
    text: str = ""
    parsed: Any = None
    model_used: str = ""
    attempts: list[Attempt] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    paused: bool = False
    retry_payload_path: Path | None = None


def invoke(*, workflow: str, stage: str, chain: list[str], prompt: str,
           output_schema: dict | None = None, expect_json: bool = True,
           max_output_tokens: int = _DEFAULT_MAX_OUTPUT,
           temperature: float = 0.2,
           truncate_for_free_tier: int | None = 5000,
           timeout_overrides: dict | None = None,
           tags_extra: list[str] | None = None,
           retry_target: str | None = None) -> RouteResult:
    """Try each chain entry; return RouteResult on first success or paused=True if all fail.

    `retry_target` overrides the default retry queue directory name (defaults to `workflow`).
    """
    timeouts = dict(_TIMEOUTS)
    if timeout_overrides:
        timeouts.update(timeout_overrides)
    by_surface = integrations.by_surface(integrations.discover())
    extra_tags = list(tags_extra or [])
    result = RouteResult()

    for entry in chain:
        surface = _surface_for(entry)
        attempt = Attempt(entry=entry, surface=surface, outcome="advance:not-attempted")

        if surface == "unknown":
            attempt.outcome = "skip:unknown-shape"
            _log(workflow, stage, entry, surface, 0, 0, ["chain-skip"] + extra_tags,
                 f"unknown chain entry shape: {entry}")
            result.attempts.append(attempt)
            continue

        integ = by_surface.get(surface)
        if integ is None:
            attempt.outcome = "skip:no-integration"
            _log(workflow, stage, entry, surface, 0, 0, ["chain-skip"] + extra_tags,
                 f"no integration file for surface={surface}")
            result.attempts.append(attempt)
            continue
        if not integrations.usable(integ):
            attempt.outcome = f"skip:status-{integ.status}"
            _log(workflow, stage, entry, surface, 0, 0, ["chain-skip"] + extra_tags,
                 f"surface={surface} status={integ.status}")
            result.attempts.append(attempt)
            continue
        env_var = integrations.env_var_for(surface)
        if env_var and not os.environ.get(env_var):
            attempt.outcome = "skip:env-missing"
            _log(workflow, stage, entry, surface, 0, 0, ["chain-skip"] + extra_tags,
                 f"env var unset: {env_var}")
            result.attempts.append(attempt)
            continue

        applied_prompt = prompt[:truncate_for_free_tier] if truncate_for_free_tier else prompt

        for retry_with_strict in (False, True):
            t0 = time.monotonic()
            try:
                http_code, body, tokens_in, tokens_out, raw_text = _dispatch(
                    entry=entry,
                    prompt=(("Re-emit ONLY valid JSON matching: " + json.dumps(output_schema) + "\n\n" + applied_prompt)
                             if (retry_with_strict and output_schema) else applied_prompt),
                    max_output_tokens=max_output_tokens,
                    temperature=temperature,
                    timeouts=timeouts,
                )
            except _Advance as adv:
                attempt.outcome = f"advance:{adv.reason}"
                attempt.http_code = adv.http_code
                attempt.duration_ms = int((time.monotonic() - t0) * 1000)
                _log(workflow, stage, entry, surface, 0, 0,
                     _surface_tag(surface) + ["advance"] + extra_tags,
                     adv.reason + (f" http={adv.http_code}" if adv.http_code else ""))
                result.attempts.append(attempt)
                break

            attempt.http_code = http_code
            attempt.duration_ms = int((time.monotonic() - t0) * 1000)

            parsed = None
            if expect_json:
                parsed = _try_parse_json(raw_text)
                if parsed is None:
                    if retry_with_strict:
                        attempt.outcome = "advance:json-parse"
                        _log(workflow, stage, entry, surface, tokens_in, tokens_out,
                             _surface_tag(surface) + ["json-parse-fail"] + extra_tags,
                             "json parse failed twice")
                        result.attempts.append(attempt)
                        break
                    continue
                if output_schema:
                    try:
                        jsonschema.validate(parsed, output_schema)
                    except jsonschema.ValidationError as ve:
                        if retry_with_strict:
                            attempt.outcome = "advance:schema-fail"
                            _log(workflow, stage, entry, surface, tokens_in, tokens_out,
                                 _surface_tag(surface) + ["schema-fail"] + extra_tags,
                                 f"schema validation failed: {ve.message[:120]}")
                            result.attempts.append(attempt)
                            break
                        continue

            attempt.outcome = "ok"
            result.attempts.append(attempt)
            result.text = raw_text
            result.parsed = parsed
            result.model_used = entry
            result.tokens_in = tokens_in
            result.tokens_out = tokens_out

            tags = _surface_tag(surface) + extra_tags
            _log(workflow, stage, entry, surface, tokens_in, tokens_out, tags, notes="")
            return result

    retry_path = _write_retry_payload(
        workflow=workflow, stage=stage, prompt=prompt,
        target=retry_target or workflow, tags_extra=extra_tags,
    )
    _log(workflow, stage, "exhausted", "n/a", 0, 0,
         ["all-free-exhausted"] + extra_tags,
         f"all free chain options exhausted; retry payload: {retry_path}")
    result.paused = True
    result.retry_payload_path = retry_path
    return result


def invoke_vision(*, image_path: str, prompt: str, chain: list[str],
                  max_output_tokens: int = 1024, timeout: int = 120) -> RouteResult:
    """Try each chain entry for a vision (image) request; returns RouteResult on first success.

    For openrouter/ entries: calls _call_openrouter_vision.
    For agy: entries: advances immediately (agy has no image support).
    On exhaustion: returns RouteResult(paused=True) — no retry payload (base64 images are not
    useful as retry payloads).

    Note: all tokenlog calls inside this function use fixed workflow="resource-processor",
    stage="vision" because this function is currently called only from the resource-processor
    classify stage. If a second caller is ever added, promote those literals to parameters.
    """
    data_uri = _img_data_uri(image_path)
    by_surface = integrations.by_surface(integrations.discover())
    result = RouteResult()

    for entry in chain:
        surface = _surface_for(entry)
        attempt = Attempt(entry=entry, surface=surface, outcome="advance:not-attempted")

        if surface == "unknown":
            attempt.outcome = "skip:unknown-shape"
            _log("resource-processor", "vision", entry, surface, 0, 0,
                 ["chain-skip", "vision"], f"unknown chain entry shape: {entry}")
            result.attempts.append(attempt)
            continue

        integ = by_surface.get(surface)
        if integ is None:
            attempt.outcome = "skip:no-integration"
            _log("resource-processor", "vision", entry, surface, 0, 0,
                 ["chain-skip", "vision"], f"no integration file for surface={surface}")
            result.attempts.append(attempt)
            continue
        if not integrations.usable(integ):
            attempt.outcome = f"skip:status-{integ.status}"
            _log("resource-processor", "vision", entry, surface, 0, 0,
                 ["chain-skip", "vision"], f"surface={surface} status={integ.status}")
            result.attempts.append(attempt)
            continue
        env_var = integrations.env_var_for(surface)
        if env_var and not os.environ.get(env_var):
            attempt.outcome = "skip:env-missing"
            _log("resource-processor", "vision", entry, surface, 0, 0,
                 ["chain-skip", "vision"], f"env var unset: {env_var}")
            result.attempts.append(attempt)
            continue

        # agy has no image flag — advance immediately
        if surface == "antigravity-cli":
            attempt.outcome = "advance:no-image-support"
            _log("resource-processor", "vision", entry, surface, 0, 0,
                 ["advance", "vision"], "no-image-support")
            result.attempts.append(attempt)
            continue

        t0 = time.monotonic()
        try:
            http_code, _body, tokens_in, tokens_out, text = _call_openrouter_vision(
                entry, prompt, data_uri, timeout
            )
        except _Advance as adv:
            attempt.outcome = f"advance:{adv.reason}"
            attempt.http_code = adv.http_code
            attempt.duration_ms = int((time.monotonic() - t0) * 1000)
            _log("resource-processor", "vision", entry, surface, 0, 0,
                 _surface_tag(surface) + ["advance", "vision"],
                 adv.reason + (f" http={adv.http_code}" if adv.http_code else ""))
            result.attempts.append(attempt)
            continue

        attempt.outcome = "ok"
        attempt.http_code = http_code
        attempt.duration_ms = int((time.monotonic() - t0) * 1000)
        result.attempts.append(attempt)
        result.text = text
        result.model_used = entry
        result.tokens_in = tokens_in
        result.tokens_out = tokens_out
        _log("resource-processor", "vision", entry, surface, tokens_in, tokens_out,
             _surface_tag(surface) + ["vision"], notes="")
        return result

    # exhaustion — no retry payload for vision (images are not useful retry payloads)
    _log("resource-processor", "vision", "exhausted", "n/a", 0, 0,
         ["all-free-exhausted", "vision"], "all vision chain options exhausted")
    result.paused = True
    return result


def _img_data_uri(image_path: str) -> str:
    ext = image_path.rsplit(".", 1)[-1].lower()
    mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
            "webp": "image/webp"}.get(ext, "image/png")
    with open(image_path, "rb") as fh:
        b64 = base64.b64encode(fh.read()).decode()
    return f"data:{mime};base64,{b64}"


def _call_openrouter_vision(entry: str, prompt: str, data_uri: str, timeout: int):
    api_key = os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        raise _Advance("env-missing")
    model_id = entry[len("openrouter/"):]
    payload = {"model": model_id, "messages": [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": data_uri}}]}]}
    cmd = ["curl", "-s", "-w", "\n%{http_code}", "-m", str(timeout),
           "https://openrouter.ai/api/v1/chat/completions",
           "-H", f"Authorization: Bearer {api_key}",
           "-H", "Content-Type: application/json",
           "-H", "X-OpenRouter-Title: FridaiOS",
           "-d", json.dumps(payload)]
    body, http_code = _split_curl(_run_curl(cmd))
    if http_code == 429:
        raise _Advance("rate-limit", http_code)
    if http_code != 200:
        raise _Advance(f"http-{http_code}", http_code)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        raise _Advance("body-not-json", http_code)
    choices = data.get("choices") or []
    if not choices:
        raise _Advance("empty-choices", http_code)
    text = (choices[0].get("message") or {}).get("content", "")
    usage = data.get("usage") or {}
    return http_code, data, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0)), text


class _Advance(Exception):
    def __init__(self, reason: str, http_code: int | None = None):
        self.reason = reason
        self.http_code = http_code


def _surface_for(entry: str) -> str:
    if entry.startswith("openrouter/"):
        return "openrouter"
    if entry.endswith(":cloud") or (":" in entry and entry.endswith("-cloud")):
        return "ollama-cloud"
    if entry.startswith("agy:"):
        return "antigravity-cli"
    return "unknown"


def _surface_tag(surface: str) -> list[str]:
    if surface == "ollama-cloud":
        return ["ollama-cloud"]
    if surface == "openrouter":
        return ["openrouter"]
    return [surface]


def _log(workflow: str, stage: str, entry: str, surface: str,
         tokens_in: int, tokens_out: int, tags: list[str], notes: str) -> None:
    tokenlog.append(workflow=workflow, stage=stage, model=entry,
                    tokens_in=tokens_in, tokens_out=tokens_out,
                    tags=tags, notes=notes)


def _try_parse_json(text: str) -> Any:
    s = text.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*\n?", "", s)
        s = re.sub(r"\n?```\s*$", "", s)
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        m = re.search(r"(\{.*\}|\[.*\])", s, re.DOTALL)
        if not m:
            return None
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            return None


def _dispatch(*, entry: str, prompt: str, max_output_tokens: int,
              temperature: float, timeouts: dict) -> tuple[int, dict, int, int, str]:
    surface = _surface_for(entry)
    if surface == "ollama-cloud":
        return _call_ollama(entry, prompt, timeouts["ollama"])
    if surface == "openrouter":
        return _call_openrouter(entry, prompt, timeouts["openrouter"])
    if surface == "antigravity-cli":
        return _call_agy(prompt, timeouts.get("agy", 180))
    raise _Advance(f"unknown-entry-shape:{entry}")


def _call_ollama(model_id: str, prompt: str, timeout: int):
    api_key = os.environ.get("OLLAMA_API_KEY")
    if not api_key:
        raise _Advance("env-missing")
    payload = {"model": model_id, "messages": [{"role": "user", "content": prompt}], "stream": False}
    cmd = ["curl", "-s", "-w", "\n%{http_code}", "-m", str(timeout),
           "https://ollama.com/api/chat",
           "-H", f"Authorization: Bearer {api_key}",
           "-H", "Content-Type: application/json",
           "-d", json.dumps(payload)]
    out = _run_curl(cmd)
    body, http_code = _split_curl(out)
    if http_code == 429:
        raise _Advance("rate-limit", http_code)
    if http_code >= 500 or http_code != 200:
        raise _Advance(f"http-{http_code}", http_code)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        raise _Advance("body-not-json", http_code)
    text = (data.get("message") or {}).get("content", "")
    return http_code, data, int(data.get("prompt_eval_count", 0)), int(data.get("eval_count", 0)), text


def _call_openrouter(entry: str, prompt: str, timeout: int):
    api_key = os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        raise _Advance("env-missing")
    model_id = entry[len("openrouter/"):]
    payload = {"model": model_id, "messages": [{"role": "user", "content": prompt}]}
    cmd = ["curl", "-s", "-w", "\n%{http_code}", "-m", str(timeout),
           "https://openrouter.ai/api/v1/chat/completions",
           "-H", f"Authorization: Bearer {api_key}",
           "-H", "Content-Type: application/json",
           "-H", "X-OpenRouter-Title: FridaiOS",
           "-d", json.dumps(payload)]
    out = _run_curl(cmd)
    body, http_code = _split_curl(out)
    if http_code == 429:
        raise _Advance("rate-limit", http_code)
    if http_code >= 500 or http_code != 200:
        raise _Advance(f"http-{http_code}", http_code)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        raise _Advance("body-not-json", http_code)
    choices = data.get("choices") or []
    if not choices:
        raise _Advance("empty-choices", http_code)
    text = (choices[0].get("message") or {}).get("content", "")
    usage = data.get("usage") or {}
    return http_code, data, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0)), text


def _call_agy(prompt: str, timeout: int):
    """Antigravity CLI headless completion (free Individual-Plan quota, enforced by agy).
    stdin=DEVNULL is REQUIRED (open stdin hangs agy). Never pass
    --dangerously-skip-permissions (it makes agy run tools / explore the filesystem).
    On non-zero exit (quota/error) raise _Advance so the chain falls through to the free chain.

    Runs with cwd outside the synced data directory: agy drops a `.antigravitycli/` dir
    (containing a symlink into ~/.gemini) in its working directory; running that from
    inside a cloud-synced/mounted directory caused a symlink-handling crash in another
    local app, so we run from a dedicated Linux-fs work dir."""
    cmd = ["agy", "-p", prompt]
    workdir = Path.home() / ".cache" / "fridai-agy"
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        cp = subprocess.run(cmd, stdin=subprocess.DEVNULL, cwd=str(workdir),
                            capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise _Advance("timeout")
    if cp.returncode != 0:
        raise _Advance(f"agy-exit-{cp.returncode}")
    text = (cp.stdout or "").strip()
    if not text:
        raise _Advance("agy-empty")
    tin, tout = len(prompt) // 4, len(text) // 4   # estimated; CLI gives no token counts
    return 200, {"raw": text}, tin, tout, text


def _run_curl(cmd: list[str]) -> str:
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, timeout=_cmd_timeout(cmd) + 5)
    except subprocess.TimeoutExpired:
        raise _Advance("timeout")
    if cp.returncode != 0:
        raise _Advance(f"curl-exit-{cp.returncode}")
    return cp.stdout


def _cmd_timeout(cmd: list[str]) -> int:
    for i, tok in enumerate(cmd):
        if tok == "-m" and i + 1 < len(cmd):
            try: return int(cmd[i + 1])
            except ValueError: return 60
    return 60


def _split_curl(out: str) -> tuple[str, int]:
    if not out:
        raise _Advance("empty-response")
    nl = out.rfind("\n")
    if nl == -1:
        raise _Advance("no-status-line")
    body = out[:nl]
    code_str = out[nl + 1:].strip()
    try:
        return body, int(code_str)
    except ValueError:
        raise _Advance("bad-status-line")


def _write_retry_payload(*, workflow: str, stage: str, prompt: str,
                         target: str, tags_extra: list[str]) -> Path:
    retry_dir = paths.META / "pending" / target / "_retry"
    retry_dir.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha1(prompt.encode("utf-8")).hexdigest()[:8]
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    payload_path = retry_dir / f"{ts}-{sha}.md"
    payload_path.write_text(
        "---\n"
        f"type: retry-payload\n"
        f"workflow: {workflow}\n"
        f"stage: {stage}\n"
        f"queued_at: {datetime.now(timezone.utc).isoformat()}\n"
        f"tags: [{', '.join(tags_extra)}]\n"
        "---\n\n"
        "# Retry Payload — all free models exhausted\n\n"
        "The chain failed for every entry. The next workflow invocation will pick this up and re-run.\n\n"
        "## Prompt\n\n"
        f"```\n{prompt}\n```\n"
    )
    return payload_path

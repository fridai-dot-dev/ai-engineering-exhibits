"""Model router — free models only.

Walks a `chain` for one stage call. Three surfaces:

  - openrouter/...                                     → OpenRouter free tier
  - *:cloud                                            → Ollama Cloud
  - agy:...                                            → Antigravity CLI (free quota)

No Claude or paid Gemini fallback. Surface gating is config-driven
(<brain>/.fridaios/autonomy.json): a surface must be enabled and, if it
declares an env var, that var must be set. On total exhaustion the router
writes the prompt as a retry payload to `<brain>/.fridaios/retry/<target>/`
and returns a paused result; the next invocation drains the queue.
"""

from __future__ import annotations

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

# `config` (surface enable/env-var lookup against <brain>/.fridaios/autonomy.json) is an
# omitted sibling module — not included in this excerpt. `tokenlog` is included alongside
# this file.
import tokenlog

try:
    import jsonschema  # optional; schema validation is skipped if absent
except ImportError:
    jsonschema = None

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


def invoke(*, brain: Path, workflow: str, stage: str, chain: list[str], prompt: str,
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
    extra_tags = list(tags_extra or [])
    result = RouteResult()

    for entry in chain:
        surface = _surface_for(entry)
        attempt = Attempt(entry=entry, surface=surface, outcome="advance:not-attempted")

        if surface == "unknown":
            attempt.outcome = "skip:unknown-shape"
            _log(brain, workflow, stage, entry, surface, 0, 0, ["chain-skip"] + extra_tags,
                 f"unknown chain entry shape: {entry}")
            result.attempts.append(attempt)
            continue

        if not config.enabled(brain, surface):
            attempt.outcome = "skip:disabled"
            _log(brain, workflow, stage, entry, surface, 0, 0, ["chain-skip"] + extra_tags,
                 f"surface disabled: {surface}")
            result.attempts.append(attempt)
            continue

        env_var = config.env_var(brain, surface)
        if env_var and not os.environ.get(env_var):
            attempt.outcome = "skip:env-missing"
            _log(brain, workflow, stage, entry, surface, 0, 0, ["chain-skip"] + extra_tags,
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
                _log(brain, workflow, stage, entry, surface, 0, 0,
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
                        _log(brain, workflow, stage, entry, surface, tokens_in, tokens_out,
                             _surface_tag(surface) + ["json-parse-fail"] + extra_tags,
                             "json parse failed twice")
                        result.attempts.append(attempt)
                        break
                    continue
                if output_schema and jsonschema is not None:
                    try:
                        jsonschema.validate(parsed, output_schema)
                    except jsonschema.ValidationError as ve:
                        if retry_with_strict:
                            attempt.outcome = "advance:schema-fail"
                            _log(brain, workflow, stage, entry, surface, tokens_in, tokens_out,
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
            _log(brain, workflow, stage, entry, surface, tokens_in, tokens_out, tags, notes="")
            return result

    retry_path = _write_retry_payload(
        brain=brain, workflow=workflow, stage=stage, prompt=prompt,
        target=retry_target or workflow, tags_extra=extra_tags,
    )
    _log(brain, workflow, stage, "exhausted", "n/a", 0, 0,
         ["all-free-exhausted"] + extra_tags,
         f"all free chain options exhausted; retry payload: {retry_path}")
    result.paused = True
    result.retry_payload_path = retry_path
    return result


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


def _log(brain: Path, workflow: str, stage: str, entry: str, surface: str,
         tokens_in: int, tokens_out: int, tags: list[str], notes: str) -> None:
    tokenlog.append(brain, model=entry, tokens_in=tokens_in, tokens_out=tokens_out,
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

    Runs with cwd OUTSIDE the brain: agy drops a `.antigravitycli/` dir (containing a
    symlink into ~/.gemini) in its working directory; we run from a dedicated work dir."""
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


def _write_retry_payload(*, brain: Path, workflow: str, stage: str, prompt: str,
                         target: str, tags_extra: list[str]) -> Path:
    retry_dir = Path(brain) / ".fridaios" / "retry" / target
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
        "The chain failed for every entry. The next invocation will pick this up and re-run.\n\n"
        "## Prompt\n\n"
        f"```\n{prompt}\n```\n"
    )
    return payload_path

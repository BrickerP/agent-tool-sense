"""Multi-protocol stdlib HTTP tool-calling adapters with typed infra/TPM errors and FakeProvider."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import socket
import time
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

from .config import ModelSpec, ProviderSpec


class ProviderConfigError(RuntimeError):
    """Non-retryable configuration or authentication error."""


class InfraTransientError(RuntimeError):
    """Retryable upstream 5xx / timeout / connection-drop error."""


class InfraThrottleError(InfraTransientError):
    """Retryable upstream 429 / 503 / 529 TPM or RPM rate-limit error."""

    def __init__(self, message: str, status_code: int = 429, retry_after_s: float | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after_s = retry_after_s


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ProviderTurn:
    assistant_text: str
    tool_calls: tuple[ToolCall, ...]
    input_tokens: int | None
    output_tokens: int | None
    thinking_tokens: int | None
    latency_ms: int
    stop_reason: str = ""
    raw_assistant_message: dict[str, Any] = field(default_factory=dict)


def build_run_shell_schema(tool_description: str, max_timeout_s: int = 30) -> dict[str, Any]:
    return {
        "name": "run_shell",
        "description": tool_description,
        "parameters": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "Shell command executed with `/bin/bash -c` inside the workspace directory.",
                },
                "timeout_s": {
                    "type": "integer",
                    "description": f"Optional timeout in seconds (1 to {max_timeout_s}, default 15).",
                    "minimum": 1,
                    "maximum": max_timeout_s,
                },
            },
            "required": ["command"],
        },
    }


def _safe_int(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        return int(val)
    return None


def _parse_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            obj = json.loads(raw)
            return obj if isinstance(obj, dict) else {"command": raw}
        except Exception:
            return {"command": raw}
    return {}


def _safe_endpoint_label(url: str) -> str:
    """Return only the URL path (never hostnames or query tokens) for safe error logging."""
    try:
        path = urllib.parse.urlsplit(url).path or "/"
        return f"<endpoint>{path}"
    except Exception:
        return "<endpoint>"


def _http_post_json(
    url: str,
    headers: dict[str, str],
    body: dict[str, Any],
    timeout_s: int,
) -> tuple[dict[str, Any], int]:
    ep = _safe_endpoint_label(url)
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            latency_ms = int((time.monotonic() - t0) * 1000)
            try:
                parsed = json.loads(raw)
            except Exception as exc:
                raise InfraTransientError(f"Malformed JSON response from {ep}: {exc}") from exc
            if isinstance(parsed, dict) and "error" in parsed and not parsed.get("choices") and not parsed.get("content") and not parsed.get("output"):
                err_txt = json.dumps(parsed["error"], ensure_ascii=False)
                if any(k in err_txt.lower() for k in ("rate", "tpm", "rpm", "quota", "overload", "429")):
                    raise InfraThrottleError(f"Upstream rate error: {err_txt}", status_code=429)
                raise InfraTransientError(f"Upstream API error payload: {err_txt}")
            return parsed, latency_ms
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        retry_after: float | None = None
        ra_hdr = exc.headers.get("Retry-After") if exc.headers else None
        if ra_hdr:
            try:
                retry_after = float(ra_hdr)
            except ValueError:
                pass
        if exc.code in (429, 503, 529):
            raise InfraThrottleError(
                f"HTTP {exc.code} from {ep}: {err_body}",
                status_code=exc.code,
                retry_after_s=retry_after,
            ) from exc
        if exc.code in (500, 502, 504, 520, 522, 524):
            raise InfraTransientError(f"HTTP {exc.code} from {ep}: {err_body}") from exc
        if exc.code in (401, 403, 404):
            raise ProviderConfigError(f"HTTP {exc.code} from {ep}: {err_body}") from exc
        if any(k in err_body.lower() for k in ("rate", "tpm", "rpm", "overload")):
            raise InfraThrottleError(f"HTTP {exc.code} rate error: {err_body}", status_code=exc.code, retry_after_s=retry_after) from exc
        raise InfraTransientError(f"HTTP {exc.code} from {ep}: {err_body}") from exc
    except (TimeoutError, socket.timeout, urllib.error.URLError, ConnectionError, OSError) as exc:
        raise InfraTransientError(f"Network/timeout error calling {ep}: {exc}") from exc


def resolve_credentials(provider: ProviderSpec) -> tuple[str, str]:
    base_url = os.environ.get(provider.base_url_env, "").strip().rstrip("/")
    api_key = os.environ.get(provider.api_key_env, "").strip()
    if not base_url or not api_key:
        raise ProviderConfigError(
            f"Missing env vars for provider {provider.id!r}: set {provider.base_url_env} and {provider.api_key_env}"
        )
    return base_url, api_key


def _call_openai_chat(
    base_url: str,
    api_key: str,
    model: ModelSpec,
    system_prompt: str,
    history: list[dict[str, Any]],
    tool_schema: dict[str, Any],
    timeout_s: int,
) -> ProviderTurn:
    url = f"{base_url}/chat/completions" if not base_url.endswith("/chat/completions") else base_url
    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for item in history:
        kind = item["kind"]
        if kind == "user":
            messages.append({"role": "user", "content": item["text"]})
        elif kind == "assistant":
            msg: dict[str, Any] = {"role": "assistant", "content": item.get("text") or ""}
            tcs = item.get("tool_calls") or []
            if tcs:
                msg["tool_calls"] = [
                    {
                        "id": tc["id"],
                        "type": "function",
                        "function": {"name": tc["name"], "arguments": json.dumps(tc["arguments"])},
                    }
                    for tc in tcs
                ]
            messages.append(msg)
        elif kind == "tool_result":
            messages.append({
                "role": "tool",
                "tool_call_id": item["tool_call_id"],
                "content": item["content"],
            })

    body: dict[str, Any] = {
        "model": model.route,
        "messages": messages,
        "tools": [{"type": "function", "function": tool_schema}],
        "tool_choice": "auto",
    }
    body.update(model.params)
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    data, latency_ms = _http_post_json(url, headers, body, timeout_s)
    choices = data.get("choices") or []
    if not choices:
        raise InfraTransientError(f"Empty choices in openai_chat response: {json.dumps(data)[:300]}")
    ch = choices[0]
    msg_out = ch.get("message") or {}
    text = str(msg_out.get("content") or "")
    raw_tcs = msg_out.get("tool_calls") or []
    tcs = tuple(
        ToolCall(
            id=str(tc.get("id") or f"call_{i}"),
            name=str((tc.get("function") or {}).get("name") or ""),
            arguments=_parse_args((tc.get("function") or {}).get("arguments")),
        )
        for i, tc in enumerate(raw_tcs)
    )
    usage = data.get("usage") or {}
    comp_details = usage.get("completion_tokens_details") or {}
    thinking = _safe_int(
        comp_details.get("reasoning_tokens")
        if comp_details.get("reasoning_tokens") is not None
        else usage.get("reasoning_tokens")
    )
    return ProviderTurn(
        assistant_text=text,
        tool_calls=tcs,
        input_tokens=_safe_int(usage.get("prompt_tokens")),
        output_tokens=_safe_int(usage.get("completion_tokens")),
        thinking_tokens=thinking,
        latency_ms=latency_ms,
        stop_reason=str(ch.get("finish_reason") or ""),
    )


def _call_openai_responses(
    base_url: str,
    api_key: str,
    model: ModelSpec,
    system_prompt: str,
    history: list[dict[str, Any]],
    tool_schema: dict[str, Any],
    timeout_s: int,
) -> ProviderTurn:
    url = f"{base_url}/responses" if not base_url.endswith("/responses") else base_url
    inp: list[dict[str, Any]] = []
    for item in history:
        kind = item["kind"]
        if kind == "user":
            inp.append({"role": "user", "content": item["text"]})
        elif kind == "assistant":
            if item.get("text"):
                inp.append({"role": "assistant", "content": item["text"]})
            for tc in item.get("tool_calls") or []:
                inp.append({
                    "type": "function_call",
                    "call_id": tc["id"],
                    "name": tc["name"],
                    "arguments": json.dumps(tc["arguments"]),
                })
        elif kind == "tool_result":
            inp.append({
                "type": "function_call_output",
                "call_id": item["tool_call_id"],
                "output": item["content"],
            })

    body: dict[str, Any] = {
        "model": model.route,
        "instructions": system_prompt,
        "input": inp,
        "tools": [
            {
                "type": "function",
                "name": tool_schema["name"],
                "description": tool_schema["description"],
                "parameters": tool_schema["parameters"],
            }
        ],
    }
    body.update(model.params)
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    data, latency_ms = _http_post_json(url, headers, body, timeout_s)
    texts: list[str] = []
    tcs: list[ToolCall] = []
    for i, item in enumerate(data.get("output") or []):
        itype = item.get("type")
        if itype == "function_call":
            tcs.append(
                ToolCall(
                    id=str(item.get("call_id") or item.get("id") or f"fc_{i}"),
                    name=str(item.get("name") or ""),
                    arguments=_parse_args(item.get("arguments")),
                )
            )
        elif itype == "message":
            for part in item.get("content") or []:
                if isinstance(part, dict) and part.get("type") in ("output_text", "text"):
                    texts.append(str(part.get("text") or ""))
    usage = data.get("usage") or {}
    out_details = usage.get("output_tokens_details") or {}
    return ProviderTurn(
        assistant_text="\n".join(t for t in texts if t),
        tool_calls=tuple(tcs),
        input_tokens=_safe_int(usage.get("input_tokens")),
        output_tokens=_safe_int(usage.get("output_tokens")),
        thinking_tokens=_safe_int(out_details.get("reasoning_tokens")),
        latency_ms=latency_ms,
        stop_reason=str(data.get("status") or ""),
    )


def _call_anthropic_messages(
    base_url: str,
    api_key: str,
    model: ModelSpec,
    system_prompt: str,
    history: list[dict[str, Any]],
    tool_schema: dict[str, Any],
    timeout_s: int,
) -> ProviderTurn:
    if base_url.endswith("/messages"):
        url = base_url
    elif base_url.endswith("/v1"):
        url = f"{base_url}/messages"
    else:
        url = f"{base_url}/v1/messages"

    messages: list[dict[str, Any]] = []
    for item in history:
        kind = item["kind"]
        if kind == "user":
            messages.append({"role": "user", "content": item["text"]})
        elif kind == "assistant":
            blocks: list[dict[str, Any]] = []
            if item.get("text"):
                blocks.append({"type": "text", "text": item["text"]})
            for tc in item.get("tool_calls") or []:
                blocks.append({
                    "type": "tool_use",
                    "id": tc["id"],
                    "name": tc["name"],
                    "input": tc["arguments"],
                })
            messages.append({"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]})
        elif kind == "tool_result":
            block = {
                "type": "tool_result",
                "tool_use_id": item["tool_call_id"],
                "content": item["content"],
            }
            if messages and messages[-1]["role"] == "user" and isinstance(messages[-1]["content"], list):
                messages[-1]["content"].append(block)
            else:
                messages.append({"role": "user", "content": [block]})

    body: dict[str, Any] = {
        "model": model.route,
        "system": system_prompt,
        "messages": messages,
        "tools": [
            {
                "name": tool_schema["name"],
                "description": tool_schema["description"],
                "input_schema": tool_schema["parameters"],
            }
        ],
    }
    body.setdefault("max_tokens", int(model.params.get("max_tokens", 4096)))
    for k, v in model.params.items():
        body[k] = v

    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    data, latency_ms = _http_post_json(url, headers, body, timeout_s)
    texts: list[str] = []
    tcs: list[ToolCall] = []
    for i, block in enumerate(data.get("content") or []):
        btype = block.get("type")
        if btype == "text":
            texts.append(str(block.get("text") or ""))
        elif btype == "tool_use":
            tcs.append(
                ToolCall(
                    id=str(block.get("id") or f"tu_{i}"),
                    name=str(block.get("name") or ""),
                    arguments=_parse_args(block.get("input")),
                )
            )
    usage = data.get("usage") or {}
    return ProviderTurn(
        assistant_text="\n".join(t for t in texts if t),
        tool_calls=tuple(tcs),
        input_tokens=_safe_int(usage.get("input_tokens")),
        output_tokens=_safe_int(usage.get("output_tokens")),
        thinking_tokens=_safe_int(usage.get("thinking_tokens")),
        latency_ms=latency_ms,
        stop_reason=str(data.get("stop_reason") or ""),
    )


FakeResponder = Callable[[ModelSpec, str, list[dict[str, Any]], dict[str, Any]], ProviderTurn]


def call_provider(
    provider: ProviderSpec,
    model: ModelSpec,
    system_prompt: str,
    history: list[dict[str, Any]],
    tool_schema: dict[str, Any],
    *,
    fake_responder: FakeResponder | None = None,
) -> ProviderTurn:
    if provider.kind == "fake" or fake_responder is not None:
        if fake_responder is None:
            raise ProviderConfigError("fake provider requires fake_responder callback")
        return fake_responder(model, system_prompt, history, tool_schema)
    base_url, api_key = resolve_credentials(provider)
    if provider.kind == "openai_chat":
        return _call_openai_chat(base_url, api_key, model, system_prompt, history, tool_schema, provider.timeout_s)
    if provider.kind == "openai_responses":
        return _call_openai_responses(base_url, api_key, model, system_prompt, history, tool_schema, provider.timeout_s)
    if provider.kind == "anthropic_messages":
        return _call_anthropic_messages(base_url, api_key, model, system_prompt, history, tool_schema, provider.timeout_s)
    raise ProviderConfigError(f"Unsupported provider kind: {provider.kind!r}")

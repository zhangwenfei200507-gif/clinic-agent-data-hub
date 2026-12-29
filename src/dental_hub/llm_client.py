"""统一轻量 OpenAI 兼容 LLM 客户端（支持 Function Calling、JSON 结构化输出及本地 Ollama `/v1`）。"""

from __future__ import annotations

from dataclasses import dataclass
import random
import time
from typing import Any

import httpx

from dental_hub.config import get_settings


@dataclass
class LlmCompletionResult:
    content: str
    tool_calls: list[dict[str, Any]]
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_ms: int
    raw_message: dict[str, Any]


def _compute_backoff_seconds(attempt: int, retry_after_header: str | None = None) -> float:
    """计算带抖动的指数退避等待时长，优先尊重上游 Retry-After 响应头。"""
    if retry_after_header:
        try:
            parsed = float(retry_after_header.strip())
            if 0 < parsed <= 20:
                return parsed
        except ValueError:
            pass
    base = 0.8 * (2 ** attempt)
    return round(base + random.uniform(0.05, 0.35), 2)


class OpenAICompatibleClient:
    """兼容 OpenAI 官方、第三方中转及本地 Ollama `/v1/chat/completions` 接口的统一客户端。"""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        settings = get_settings()
        self.base_url = (base_url or settings.sim_llm_base_url).rstrip("/")
        self.api_key = (api_key if api_key is not None else settings.sim_llm_api_key).strip()
        self.timeout_seconds = float(timeout_seconds or settings.sim_llm_timeout_seconds)

    @property
    def is_configured(self) -> bool:
        if self.base_url.startswith(("http://127.0.0.1", "http://localhost")):
            return True
        return bool(self.api_key and not self.api_key.startswith("replace_with_"))

    def chat_completions(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        response_format: dict[str, Any] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 900,
    ) -> LlmCompletionResult:
        if not self.is_configured:
            raise RuntimeError("未配置有效的 LLM API Key，请检查本地 .env 配置。")

        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if model.startswith("gpt-5.4-mini"):
            payload["max_completion_tokens"] = payload.pop("max_tokens")
            payload.pop("temperature")
            payload["reasoning_effort"] = "none"
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice if tool_choice is not None else "auto"
        if response_format:
            payload["response_format"] = response_format

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        url = f"{self.base_url}/chat/completions"

        last_err: Exception | None = None
        for attempt in range(3):
            t0 = time.perf_counter()
            try:
                with httpx.Client(timeout=self.timeout_seconds) as client:
                    resp = client.post(url, headers=headers, json=payload)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep(_compute_backoff_seconds(attempt, resp.headers.get("Retry-After")))
                    continue
                resp.raise_for_status()
                body = resp.json()
                latency_ms = int((time.perf_counter() - t0) * 1000)
                msg = body["choices"][0]["message"]
                usage = body.get("usage") or {}
                return LlmCompletionResult(
                    content=(msg.get("content") or "").strip(),
                    tool_calls=list(msg.get("tool_calls") or []),
                    model=str(body.get("model") or model),
                    prompt_tokens=int(usage.get("prompt_tokens") or 0),
                    completion_tokens=int(usage.get("completion_tokens") or 0),
                    total_tokens=int(usage.get("total_tokens") or 0),
                    latency_ms=latency_ms,
                    raw_message=msg,
                )
            except Exception as exc:
                last_err = exc
                if attempt < 2:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                raise RuntimeError(f"调用 OpenAI 兼容接口失败 ({url}, model={model}): {exc}") from exc

        raise RuntimeError(f"调用 OpenAI 兼容接口失败: {last_err}")

    def create_embeddings(
        self,
        *,
        model: str,
        inputs: list[str],
        dimensions: int | None = None,
    ) -> tuple[list[list[float]], int]:
        """调用 OpenAI 兼容 `/v1/embeddings` 接口批量生成真语义向量（兼容 OpenAI 与本地 Ollama）。"""
        if not self.is_configured:
            raise RuntimeError("未配置有效的 Embedding API Key，请检查本地 .env 配置。")
        if not inputs:
            return [], 0

        payload: dict[str, Any] = {
            "model": model,
            "input": inputs,
        }
        # OpenAI text-embedding-3-* 支持原生 Matryoshka dimensions=1024，零改表对齐 pgvector(1024)
        if dimensions and "text-embedding-3" in model.lower():
            payload["dimensions"] = int(dimensions)

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        url = f"{self.base_url}/embeddings"

        last_err: Exception | None = None
        for attempt in range(3):
            try:
                with httpx.Client(timeout=self.timeout_seconds) as client:
                    resp = client.post(url, headers=headers, json=payload)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep(_compute_backoff_seconds(attempt, resp.headers.get("Retry-After")))
                    continue
                resp.raise_for_status()
                body = resp.json()
                data = sorted(body["data"], key=lambda x: x.get("index", 0))
                vectors = [[float(v) for v in item["embedding"]] for item in data]
                usage = body.get("usage") or {}
                total_tokens = int(usage.get("total_tokens") or usage.get("prompt_tokens") or 0)
                return vectors, total_tokens
            except Exception as exc:
                last_err = exc
                if attempt < 2:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                raise RuntimeError(f"调用 Embedding 接口失败 ({url}, model={model}): {exc}") from exc

        raise RuntimeError(f"调用 Embedding 接口失败: {last_err}")

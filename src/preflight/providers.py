"""多模型适配层。

设计目标：**加一家厂商 = 加一行配置**，不改业务代码。

绝大多数厂商都提供 OpenAI 兼容接口（`/chat/completions`），所以只需要一个
通用适配器；Anthropic 的消息格式不同，单独做一个。剩下就是「预设表」。

这也正是比赛里「兼容性加分」能够低成本拿到的原因：
本工具的 LLM 只负责把结构化事实讲成人话，天然与具体厂商解耦。

配置方式（优先级从高到低）：
    1. CLI 参数：--provider / --model / --base-url / --api-key
    2. 环境变量：PREFLIGHT_PROVIDER / PREFLIGHT_MODEL / PREFLIGHT_BASE_URL / PREFLIGHT_API_KEY
    3. 预设表 + 各厂商自己的 API key 环境变量
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol

from .errors import ProviderError


@dataclass(frozen=True)
class Preset:
    key: str
    label: str
    base_url: str
    model: str
    key_env: str
    api: str = "openai"  # "openai" | "anthropic"
    #: 该厂商/模型要求的采样温度。
    #:
    #: 实测踩坑：月之暗面 `kimi-k3` **只接受 temperature=1**，传 0 会直接
    #: HTTP 400 "only 1 is allowed for this model"。而 DeepSeek / 智谱用 0
    #: 更稳定（要求确定性输出）。所以温度必须按厂商配置，不能写死。
    temperature: float = 0.0
    #: 单次回复的 token 上限。
    #:
    #: 推理类模型（如 kimi-k3）会先消耗大量 token 做内部思考，
    #: 上限给 900 会导致正文被截断甚至返回空内容。实测 kimi-k3 需要 4000+。
    max_tokens: int = 900


#: 预设表。厂商改地址/型号/参数时改这里即可，不动业务代码。
PRESETS: dict[str, Preset] = {
    "deepseek": Preset("deepseek", "DeepSeek", "https://api.deepseek.com/v1",
                       "deepseek-chat", "DEEPSEEK_API_KEY"),
    "qwen": Preset("qwen", "通义千问", "https://dashscope.aliyuncs.com/compatible-mode/v1",
                   "qwen-plus", "DASHSCOPE_API_KEY"),
    "zhipu": Preset("zhipu", "智谱 GLM", "https://open.bigmodel.cn/api/paas/v4",
                    "glm-4-flash", "ZHIPU_API_KEY"),
    "moonshot": Preset("moonshot", "月之暗面 Kimi", "https://api.moonshot.cn/v1",
                       "kimi-k3", "MOONSHOT_API_KEY", temperature=1.0, max_tokens=4096),
    #: 字节豆包（火山方舟）。模型名随版本变化，以控制台「在线推理」页面为准；
    #: 首次使用需在方舟控制台**激活模型服务**，否则返回 ModelNotOpen。
    "doubao": Preset("doubao", "字节豆包", "https://ark.cn-beijing.volces.com/api/v3",
                     "doubao-seed-2-1-lite-260915", "ARK_API_KEY"),
    "openai": Preset("openai", "OpenAI", "https://api.openai.com/v1",
                     "gpt-4o-mini", "OPENAI_API_KEY"),
    "anthropic": Preset("anthropic", "Anthropic Claude", "https://api.anthropic.com",
                        "claude-3-5-haiku-latest", "ANTHROPIC_API_KEY", api="anthropic"),
}


class Provider(Protocol):
    name: str
    model: str

    def complete(self, system: str, user: str) -> str: ...


# ---------------------------------------------------------------------------
# OpenAI 兼容
# ---------------------------------------------------------------------------


@dataclass
class OpenAICompatProvider:
    name: str
    model: str
    base_url: str
    api_key: str
    timeout: float = 60.0
    retries: int = 2
    temperature: float = 0.0
    max_tokens: int = 900

    def complete(self, system: str, user: str) -> str:
        url = self.base_url.rstrip("/") + "/chat/completions"
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        data = self._post(url, body, {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        })
        try:
            return str(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(
                f"{self.name} 返回结构异常：{json.dumps(data, ensure_ascii=False)[:400]}"
            ) from exc

    def _post(self, url: str, body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        return _http_json_post(url, body, headers, self.timeout, self.retries, self.name)


# ---------------------------------------------------------------------------
# Anthropic
# ---------------------------------------------------------------------------


@dataclass
class AnthropicProvider:
    name: str
    model: str
    base_url: str
    api_key: str
    timeout: float = 60.0
    retries: int = 2
    temperature: float = 0.0
    max_tokens: int = 900

    def complete(self, system: str, user: str) -> str:
        url = self.base_url.rstrip("/") + "/v1/messages"
        body = {
            "model": self.model,
            "system": system,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "messages": [{"role": "user", "content": user}],
        }
        data = _http_json_post(url, body, {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }, self.timeout, self.retries, self.name)
        try:
            return str(data["content"][0]["text"])
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(
                f"{self.name} 返回结构异常：{json.dumps(data, ensure_ascii=False)[:400]}"
            ) from exc


# ---------------------------------------------------------------------------
# 测试用：固定回复 / 故意返回坏数据
# ---------------------------------------------------------------------------


@dataclass
class MockProvider:
    """测试用。`responses` 按顺序吐出，用完则重复最后一条。"""

    name: str = "mock"
    model: str = "mock-1"
    responses: list[str] = field(default_factory=list)
    calls: int = 0

    def complete(self, system: str, user: str) -> str:
        if not self.responses:
            raise ProviderError("MockProvider 没有配置任何回复")
        idx = min(self.calls, len(self.responses) - 1)
        self.calls += 1
        return self.responses[idx]


def _http_json_post(
    url: str,
    body: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
    retries: int,
    name: str,
) -> dict[str, Any]:
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    last_err: Exception | None = None

    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:500]
            except Exception:  # noqa: BLE001
                pass
            last_err = ProviderError(f"{name} HTTP {exc.code}: {detail}")
            if exc.code in (429, 500, 502, 503, 504):
                time.sleep(1.5 * (attempt + 1))
                continue
            raise last_err from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_err = ProviderError(f"{name} 调用失败：{exc}")
            time.sleep(1.0 * (attempt + 1))
            continue

    raise last_err or ProviderError(f"{name} 调用失败（未知原因）")


# ---------------------------------------------------------------------------
# 工厂
# ---------------------------------------------------------------------------


def available_presets() -> list[str]:
    return sorted(PRESETS)


def _api_key_for(preset: Preset, explicit: str | None) -> str:
    if explicit:
        return explicit
    key = os.environ.get(preset.key_env, "").strip()
    if not key:
        key = os.environ.get("PREFLIGHT_API_KEY", "").strip()
    return key


def build_provider(
    name: str,
    *,
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout: float = 60.0,
) -> Provider:
    """按厂商名构造 provider。名字不认识时按 OpenAI 兼容接口处理。"""
    key = (name or "deepseek").strip().lower()

    preset = PRESETS.get(key)
    if preset is not None:
        resolved_model = model or os.environ.get("PREFLIGHT_MODEL") or preset.model
        resolved_base = base_url or os.environ.get("PREFLIGHT_BASE_URL") or preset.base_url
        resolved_key = _api_key_for(preset, api_key)
        if not resolved_key:
            raise ProviderError(
                f"没有找到 {preset.label} 的 API key。请设置环境变量 {preset.key_env}，"
                f"或用 --api-key 传入。"
            )
        if preset.api == "anthropic":
            return AnthropicProvider(
                name=preset.label, model=resolved_model, base_url=resolved_base,
                api_key=resolved_key, timeout=timeout,
                temperature=preset.temperature, max_tokens=preset.max_tokens,
            )
        return OpenAICompatProvider(
            name=preset.label, model=resolved_model, base_url=resolved_base,
            api_key=resolved_key, timeout=timeout,
            temperature=preset.temperature, max_tokens=preset.max_tokens,
        )

    # 未知厂商：必须显式给 base_url / model / key
    resolved_base = base_url or os.environ.get("PREFLIGHT_BASE_URL", "")
    resolved_model = model or os.environ.get("PREFLIGHT_MODEL", "")
    resolved_key = api_key or os.environ.get("PREFLIGHT_API_KEY", "")
    if not (resolved_base and resolved_model and resolved_key):
        raise ProviderError(
            f"未收录的提供商 {name!r}。请同时提供 --base-url、--model、--api-key"
            f"（已收录：{', '.join(available_presets())}）"
        )
    return OpenAICompatProvider(
        name=name, model=resolved_model, base_url=resolved_base,
        api_key=resolved_key, timeout=timeout,
    )


def provider_or_none(config: dict[str, Any] | None) -> Provider | None:
    """根据配置尝试建立 provider；失败返回 None（走降级），不抛异常。"""
    if not config:
        return None
    name = str(config.get("provider") or "").strip()
    if not name or name in {"none", "off"}:
        return None
    try:
        return build_provider(
            name,
            model=config.get("model"),
            base_url=config.get("base_url"),
            api_key=config.get("api_key"),
        )
    except ProviderError:
        return None

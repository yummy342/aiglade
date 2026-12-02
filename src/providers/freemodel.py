"""FreeModel AI Provider — 通过 curl 调用 FreeModel REST API（PowerShell 回落）

对应 Grok Build 的 AI backend 层。支持:
- freemodel_route: 自动选模型
- freemodel_run:  指定平台+模型

网络说明: 本机 Python urllib 被封，但 curl.exe 可用（实测）。
curl 启动 ~0.05s，PowerShell 启动 ~2.8s —— 优先 curl，每轮省 ~2.7s。
"""

import json
import os
from dataclasses import dataclass, field
from typing import Any

from ..config.settings import Settings, settings as global_settings
from ..agent.message import Message
from ..security import redact as _redact
from . import http

# API Key 优先级: MC_UNIFIED_KEY / FREEMODEL_KEY / FM_GATEWAY(vault) > settings
# 不在代码里保留默认密钥；本地用 vault 注入或 export。
_DEFAULT_API = "https://alli.website/v1"


@dataclass
class AIResponse:
    """AI 响应"""
    content: str
    model: str = ""
    platform: str = ""
    usage: dict[str, int] = field(default_factory=dict)


def _get_api_config(settings: Settings) -> tuple[str, str]:
    """获取 API key 和 endpoint。优先级: MC_UNIFIED_KEY > FREEMODEL_KEY > settings > 默认值"""
    stored = ""
    try:
        from aiglade_cli.auth import load_key as _load_key
        stored = _load_key()
    except Exception:
        stored = ""
    key = (
        os.environ.get("MC_UNIFIED_KEY")
        or os.environ.get("FREEMODEL_KEY")
        or os.environ.get("FM_GATEWAY")
        or stored
        or settings.freemodel_key
        or ""
    )
    api = os.environ.get("FREEMODEL_API") or settings.freemodel_api or _DEFAULT_API
    api = api.rstrip("/")
    if "model.leyijian.com" in api:
        api = _DEFAULT_API  # 旧域名已失效
    return key, api


def _call_freemodel_api(endpoint: str, payload: dict, settings: Settings | None = None) -> dict:
    """调用 FreeModel REST API（curl 配置文件，密钥不进 argv）。"""
    if settings is None:
        settings = global_settings
    api_key, api_url = _get_api_config(settings)
    if not api_key:
        raise RuntimeError(
            "FreeModel API key missing: set FREEMODEL_KEY or run via vault "
            "(fm_gateway)"
        )
    url = f"{api_url}/{endpoint}"

    result = http.curl_post_json(
        url,
        {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json; charset=utf-8",
        },
        payload,
        timeout=120,
    )
    if result is None:
        raise RuntimeError("curl 不可用或调用超时")
    if result.returncode != 0:
        detail = (result.stderr or "").strip()[:300]
        raise RuntimeError(f"FreeModel curl 失败 ({result.returncode}): {detail}")
    raw = result.stdout or ""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise RuntimeError(f"FreeModel 响应解析失败: {raw[:500]}")


def chat(
    messages: list[Message],
    settings: Settings,
    tools: list[dict] | None = None,
) -> AIResponse:
    """发送聊天请求到 FreeModel（OpenAI 兼容 /v1/chat/completions）

    工具调用仍走 Context Pack 的 JSON 块约定，由 runtime._parse_tool_calls 解析。
    """
    task = _build_context_pack(messages, tools, settings)
    return chat_openai([{"role": "user", "content": task}], settings)


def chat_openai(
    messages: list[dict],
    settings: Settings,
    model: str | None = None,
) -> AIResponse:
    """OpenAI 兼容 messages 直传；供 CLI 拟人测试等场景使用。"""
    use_model = model or settings.model.model or "fm-v1-pro"
    payload: dict[str, Any] = {
        "model": use_model,
        "messages": messages,
        "temperature": settings.model.temperature,
        "max_tokens": settings.model.max_tokens,
    }

    resp = _call_freemodel_api("chat/completions", payload, settings)

    if not isinstance(resp, dict):
        raise RuntimeError(f"FreeModel 响应格式错误: {str(resp)[:200]}")

    if resp.get("error"):
        err = resp["error"]
        if isinstance(err, dict):
            detail = f"{err.get('code', '')} {err.get('message', '')}".strip()
        else:
            detail = str(err)
        raise RuntimeError(f"FreeModel API 错误: {detail or 'unknown error'}")

    code = resp.get("code")
    if code is not None and code != 200:
        raise RuntimeError(
            f"FreeModel API 错误 (code={code}): "
            f"{resp.get('message') or resp.get('msg') or 'unknown error'}"
        )

    choices = resp.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError("FreeModel 响应缺少 choices")

    content = (choices[0].get("message") or {}).get("content", "") or ""

    # 清理可能的 [Thinking]...[Response] 标记
    if "[Response]" in content:
        content = content.split("[Response]")[-1].strip()

    usage = resp.get("usage")
    return AIResponse(
        content=content,
        model=resp.get("model") or use_model,
        platform="freemodel",
        usage=usage if isinstance(usage, dict) else {},
    )


def _build_context_pack(
    messages: list[Message],
    tools: list[dict] | None,
    settings: Settings | None = None,
) -> str:
    """将对话历史 + 工具说明拼接为单个 task 字符串 (Context Pack)

    API 是 stateless 的，远端模型只看到这个字符串。
    隐私: bash 输出按 settings.workspace.bash_output_to_ai 策略处理；
    所有工具输出无条件过密钥脱敏 (_redact)。
    """
    if settings is None:
        settings = global_settings
    parts: list[str] = []

    # 工具说明（引导模型用 JSON 块格式发起工具调用，与 runtime._parse_tool_calls 对应）
    if tools:
        tool_lines = [
            "[可用工具] 格式: ```json {\"tool\": \"<工具名>\", \"<参数>\": \"<值>\", ...}```",
            "",
        ]
        for t in tools:
            fn = t.get("function", {})
            name = fn.get("name", "")
            desc = fn.get("description", "")[:100]
            params = fn.get("parameters", {})
            required = params.get("required", [])
            props = params.get("properties", {})
            param_parts = []
            for pname, pinfo in props.items():
                mark = " [必填]" if pname in required else ""
                param_parts.append(f"{pname}{mark}: {pinfo.get('description', '')[:60]}")
            tool_lines.append(f"- {name}: {desc}")
            if param_parts:
                tool_lines.append(f"  参数: {', '.join(param_parts)}")
        parts.append("\n".join(tool_lines))

    # 对话历史（隐私/脱敏/截断已在 runtime 层预处理，此处仅序列化）
    role_label = {"system": "[系统]", "user": "[用户]", "assistant": "[助手]", "tool": "[工具结果]"}
    for m in messages:
        if m.tool_result is not None:
            tr = m.tool_result
            raw = tr.output or ""
            # redacted/full 模式下仍需脱敏+截断（local 模式已在 runtime 标记 privacy_processed）
            if raw and not tr.metadata.get("privacy_processed"):
                if len(raw) > 2000:
                    raw = raw[:2000] + "\n[... 输出已截断，剩余 {} 字符]".format(len(raw) - 2000)
                raw = _redact(raw)
            parts.append(f"[工具结果 {tr.name}]\n{raw}")
        elif m.content:
            parts.append(f"{role_label.get(m.role.value, m.role.value)}\n{m.content}")

    parts.append("[助手]")  # 提示模型继续
    return "\n\n".join(parts)


def list_models() -> list[dict]:
    """列出可用模型 (GET /v1/models)"""
    api_key, api_url = _get_api_config(global_settings)
    if not http.have_curl():
        return []
    try:
        headers = ["-H", f"Authorization: Bearer {api_key}"] if api_key else []
        result = http.curl_run(
            ["curl", "-s", "--max-time", "30", *headers,
             f"{api_url}/models"],
            timeout=35,
        )
        if result is None or result.returncode != 0:
            return []
        resp = json.loads(result.stdout)
        if isinstance(resp, list):
            return resp
        if isinstance(resp, dict):
            data = resp.get("data") or resp.get("models") or []
            return data if isinstance(data, list) else []
        return []
    except Exception:
        return []

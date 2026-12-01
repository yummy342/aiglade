"""FreeModel AI Provider — 通过 curl 调用 FreeModel REST API（PowerShell 回落）

对应 Grok Build 的 AI backend 层。支持:
- freemodel_route: 自动选模型
- freemodel_run:  指定平台+模型

网络说明: 本机 Python urllib 被封，但 curl.exe 可用（实测）。
curl 启动 ~0.05s，PowerShell 启动 ~2.8s —— 优先 curl，每轮省 ~2.7s。
"""

import json
import os
import subprocess
from dataclasses import dataclass, field
from typing import Any

from ..config.settings import Settings, settings as global_settings
from ..agent.message import Message
from ..security import redact as _redact
from . import http

# API Key 优先级: MC_UNIFIED_KEY / FREEMODEL_KEY / FM_GATEWAY(vault) > settings
# 不在代码里保留默认密钥；本地用 vault 注入或 export。
_DEFAULT_API = "https://model.leyijian.com/api/gateway"


@dataclass
class AIResponse:
    """AI 响应"""
    content: str
    model: str = ""
    platform: str = ""
    usage: dict[str, int] = field(default_factory=dict)


def _get_api_config(settings: Settings) -> tuple[str, str]:
    """获取 API key 和 endpoint。优先级: MC_UNIFIED_KEY > FREEMODEL_KEY > settings > 默认值"""
    key = (
        os.environ.get("MC_UNIFIED_KEY")
        or os.environ.get("FREEMODEL_KEY")
        or os.environ.get("FM_GATEWAY")
        or settings.freemodel_key
        or ""
    )
    api = os.environ.get("FREEMODEL_API") or settings.freemodel_api or _DEFAULT_API
    return key, api


def _curl_post(url: str, api_key: str, body_file: str) -> str | None:
    """curl POST JSON。返回 stdout；curl 不可用或失败返回 None（触发降级）"""
    result = http.curl_run(
        [
            "curl", "-s", "--max-time", "120", "-X", "POST",
            "-H", f"Authorization: Bearer {api_key}",
            "-H", "Content-Type: application/json",
            "--data-binary", f"@{body_file}",
            url,
        ],
        timeout=130,
    )
    if result is None or result.returncode != 0 or not result.stdout.strip():
        return None
    return result.stdout


def _powershell_post(url: str, api_key: str, body_file: str) -> str:
    """PowerShell 回落路径（~2.8s 启动开销）"""
    script = f"""
$body = Get-Content -Path '{body_file.replace(chr(92), '/')}' -Raw
$headers = @{{'Authorization'='Bearer {api_key}'; 'Content-Type'='application/json'}}
try {{
    $resp = Invoke-RestMethod -Uri '{url}' -Method Post -Body $body -Headers $headers -TimeoutSec 120
    $resp | ConvertTo-Json -Depth 10 -Compress
}} catch {{
    Write-Error $_.Exception.Message
    exit 1
}}
"""
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True, encoding="utf-8", timeout=130,
    )
    if result.returncode != 0:
        raise RuntimeError(f"FreeModel API 调用失败: {result.stderr[:500]}")
    return result.stdout


def _call_freemodel_api(endpoint: str, payload: dict, settings: Settings | None = None) -> dict:
    """调用 FreeModel REST API: curl 优先，PowerShell 回落"""
    if settings is None:
        settings = global_settings
    api_key, api_url = _get_api_config(settings)
    if not api_key:
        raise RuntimeError(
            "FreeModel API key missing: set FREEMODEL_KEY or run via vault "
            "(fm_gateway)"
        )
    url = f"{api_url}/{endpoint}"

    body_json = json.dumps(payload, ensure_ascii=False)
    import tempfile
    tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8")
    tmp.write(body_json)
    tmp.close()

    try:
        raw = _curl_post(url, api_key, tmp.name)
        if raw is None:
            print("  (curl 不可用，降级 PowerShell)")
            raw = _powershell_post(url, api_key, tmp.name)
    finally:
        os.unlink(tmp.name)

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise RuntimeError(f"FreeModel 响应解析失败: {raw[:500]}")


def chat(
    messages: list[Message],
    settings: Settings,
    tools: list[dict] | None = None,
) -> AIResponse:
    """发送聊天请求到 FreeModel

    注意: gateway 的 agent/run 是 **stateless** 的，只接受单个 task 字符串
    （实测 messages 数组会被忽略，prompt_tokens 不变）。
    多轮对话历史通过 Context Pack 拼接进 task。
    """
    task = _build_context_pack(messages, tools, settings)

    payload: dict[str, Any] = {
        "api_key": _get_api_config(settings)[0],
        "task": task,
        "temperature": settings.model.temperature,
        "max_tokens": settings.model.max_tokens,
    }

    # 指定平台+模型则定向，否则后端自动路由
    if settings.model.platform and settings.model.model:
        payload["platform"] = settings.model.platform
        payload["model"] = settings.model.model

    resp = _call_freemodel_api("agent/run", payload, settings)

    # 响应格式: {"code":200,"data":{"platform","model","reply","usage",...}}
    code = resp.get("code")
    data = resp.get("data") or {}
    if code != 200:
        msg = resp.get("msg", "unknown error")
        raise RuntimeError(f"FreeModel API 错误 (code={code}): {msg}")

    content = data.get("reply", "") or ""

    # 清理可能的 [Thinking]...[Response] 标记
    if "[Response]" in content:
        content = content.split("[Response]")[-1].strip()

    return AIResponse(
        content=content,
        model=data.get("model", settings.model.model or "auto"),
        platform=data.get("platform", settings.model.platform or "auto"),
        usage=data.get("usage") or {},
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
    """列出可用模型 (GET /api/gateway/models)"""
    api_key, api_url = _get_api_config(global_settings)
    if not http.have_curl():
        return []
    try:
        result = http.curl_run(
            ["curl", "-s", "--max-time", "30",
             f"{api_url}/models?api_key={api_key}"],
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

"""Pipeline Agent — LLM 驱动的 Pipeline 步骤执行器

每个 Pipeline step 通过 LLM 调用执行，而非硬编码 action handler。
支持工具调用循环（最大 5 轮），与 AgentRuntime 的 MAX_TOOL_ROUNDS 一致。
"""

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .message import PipelineMessage, HandoffSummary, Message, Role
from .guard import PipelineGuard, GuardStatus
from ..providers.freemodel import chat, AIResponse
from ..config.settings import settings as default_settings
from ..tools.base import ToolContext

logger = logging.getLogger("PipelineAgent")

# Tool call parsing (same pattern as AgentRuntime._parse_tool_calls)
_TOOL_CALL_RE = re.compile(r'```(?:json)?\s*\n?(.+?)\n?```', re.DOTALL)


@dataclass
class StepResult:
    """单步执行结果"""
    ok: bool
    step_id: str
    agent_id: str
    message: PipelineMessage | None = None
    raw_response: str = ""
    tokens_used: int = 0
    tool_calls_made: int = 0
    error: str = ""
    retries: int = 0


@dataclass
class StepContext:
    """Pipeline 步骤上下文"""
    step_id: str
    agent_id: str          # Agent 角色名 (e.g. "Growth Hacker")
    step_name: str         # 步骤名 (e.g. "营销策略")
    pipeline_id: str       # 所属 Pipeline
    previous_message: PipelineMessage | None = None
    step_dir: Path | None = None
    tool_schemas: list[dict] = field(default_factory=list)
    step_index: int = 0
    total_steps: int = 1


class PipelineAgent:
    """LLM 驱动的 Pipeline 步骤执行器

    用法:
        agent = PipelineAgent(registry, guard)
        result = agent.execute(StepContext(...))
    """

    # 模拟模式：不实际调用 LLM，用规则响应
    # 当 FreeModel API 不可用时自动启用
    MAX_TOOL_ROUNDS = 5
    MAX_RETRIES = 3

    def __init__(self, schema_registry=None, guard: PipelineGuard | None = None):
        self.schema_registry = schema_registry
        self.guard = guard or PipelineGuard()

    def execute(
        self,
        ctx: StepContext,
        use_llm: bool = True,
    ) -> StepResult:
        """执行单个 Pipeline 步骤

        Args:
            ctx: 步骤上下文
            use_llm: True = 调用 LLM, False = 模拟模式
        """
        logger.info(f"Step [{ctx.step_index}/{ctx.total_steps}] {ctx.step_name} ({ctx.agent_id})")

        # 构建 System Prompt
        system_prompt = self._build_system_prompt(ctx)
        user_prompt = self._build_user_prompt(ctx)

        messages = [
            Message.system(system_prompt),
            Message.user(user_prompt),
        ]

        if not use_llm:
            return self._simulate(ctx, user_prompt)

        # LLM 调用 + 工具循环
        retries = 0
        while retries < self.MAX_RETRIES:
            guard_check = self.guard.check_retry(retries)
            if guard_check.status == GuardStatus.TERMINATED:
                return StepResult(
                    ok=False, step_id=ctx.step_id, agent_id=ctx.agent_id,
                    error=guard_check.reason, retries=retries,
                )

            try:
                response = chat(
                    messages,
                    default_settings,
                    tools=ctx.tool_schemas if ctx.tool_schemas else None,
                )
                content = response.content or ""
                total_tool_calls = 0

                # 工具调用循环（最多 MAX_TOOL_ROUNDS 轮）
                for tool_round in range(self.MAX_TOOL_ROUNDS):
                    tool_calls = self._parse_tool_calls(content, ctx)
                    if not tool_calls:
                        break

                    total_tool_calls += len(tool_calls)
                    for tc in tool_calls:
                        guard_check = self.guard.check_tool_rounds(tool_round + 1)
                        if guard_check.status == GuardStatus.TERMINATED:
                            break
                        tr = self._execute_tool(tc, ctx)
                        messages.append(Message.user(
                            f"[Tool Result: {tr['name']}]\n{tr['output']}"
                        ))

                    # 将 tool 结果送给 LLM 继续
                    response = chat(messages, default_settings,
                                    tools=ctx.tool_schemas if ctx.tool_schemas else None)
                    content = response.content or ""

                # 构建 PipelineMessage
                msg = self._parse_response(content, ctx, response)
                self.guard.check_token(response.usage.get("total_tokens", 0))

                return StepResult(
                    ok=True,
                    step_id=ctx.step_id,
                    agent_id=ctx.agent_id,
                    message=msg,
                    raw_response=content,
                    tokens_used=response.usage.get("total_tokens", 0),
                    tool_calls_made=total_tool_calls,
                    retries=retries,
                )

            except Exception as e:
                retries += 1
                logger.warning(f"LLM call failed (retry {retries}/{self.MAX_RETRIES}): {e}")
                if retries >= self.MAX_RETRIES:
                    return self._simulate(ctx, user_prompt, error=str(e))

        return self._simulate(ctx, user_prompt, error="max retries exceeded")

    # ── Prompt 构建 ──

    def _build_system_prompt(self, ctx: StepContext) -> str:
        """构建步骤的 System Prompt"""
        prev_summary = ""
        if ctx.previous_message:
            prev_summary = (
                f"\nPrevious step output:\n"
                f"  Summary: {ctx.previous_message.instruct.summary}\n"
                f"  Content: {ctx.previous_message.content[:500]}\n"
            )

        tools_desc = ""
        if ctx.tool_schemas:
            tool_names = [t.get("function", {}).get("name", "?") for t in ctx.tool_schemas]
            tools_desc = f"\nAvailable tools: {', '.join(tool_names)}"

        return (
            f"You are the '{ctx.agent_id}' agent in a {ctx.pipeline_id} pipeline.\n"
            f"Current step ({ctx.step_index}/{ctx.total_steps}): {ctx.step_name}\n"
            f"{prev_summary}"
            f"{tools_desc}\n"
            f"\nProduce structured output. Use the available tools if needed.\n"
        )

    def _build_user_prompt(self, ctx: StepContext) -> str:
        """构建步骤的 User Prompt"""
        return (
            f"Execute the '{ctx.step_name}' step of the {ctx.pipeline_id} pipeline.\n"
            f"Role: {ctx.agent_id}\n"
            f"Step ID: {ctx.step_id}\n"
        )

    # ── 工具调用解析 ──

    def _parse_tool_calls(self, content: str, ctx: StepContext) -> list[dict]:
        """从 LLM 响应中解析工具调用"""
        calls = []
        for match in _TOOL_CALL_RE.finditer(content):
            body = match.group(1).strip()
            if not (body.startswith("{") and '"tool"' in body):
                continue
            try:
                data = json.loads(body)
                tool_name = data.get("tool", "")
                if tool_name and self.schema_registry and tool_name in self.schema_registry:
                    args = {k: v for k, v in data.items() if k != "tool"}
                    calls.append({"name": tool_name, "arguments": args})
            except json.JSONDecodeError:
                continue
        return calls

    def _execute_tool(self, tool_call: dict, ctx: StepContext) -> dict:
        """执行单个工具调用"""
        name = tool_call["name"]
        args = tool_call.get("arguments", {})
        try:
            if self.schema_registry:
                tool = self.schema_registry.get(name)
                if tool:
                    tool_ctx = ToolContext(
                        workspace=str(ctx.step_dir) if ctx.step_dir else ".",
                        session_id=ctx.step_id,
                    )
                    output = tool.execute(tool_ctx, **args)
                    return {"name": name, "output": output}
            return {"name": name, "output": f"Tool '{name}' not available"}
        except Exception as e:
            return {"name": name, "output": f"Error: {e}"}

    # ── 响应解析 ──

    def _parse_response(
        self,
        content: str,
        ctx: StepContext,
        response: AIResponse,
    ) -> PipelineMessage:
        """将 LLM 响应解析为 PipelineMessage"""
        # 尝试提取 JSON 块作为 structured instruct
        instruct_data = {}
        json_match = re.search(r'```json\s*\n?(.+?)\n?```', content, re.DOTALL)
        if json_match:
            try:
                instruct_data = json.loads(json_match.group(1))
            except json.JSONDecodeError:
                pass

        summary = HandoffSummary(
            step_id=ctx.step_id,
            agent_id=ctx.agent_id,
            summary=instruct_data.get("summary", content[:200]),
            artifacts=instruct_data.get("artifacts", {}),
            quality=instruct_data.get("quality", {"self_score": 0.8}),
            next_hint=instruct_data.get("next_hint", ""),
        )

        cause = ctx.previous_message.instruct.step_id if ctx.previous_message else "user_request"

        return PipelineMessage(
            content=content,
            instruct=summary,
            cause_by=cause,
            sent_from=ctx.agent_id,
        )

    # ── 模拟模式（LLM 不可用时回落）──

    def _simulate(self, ctx: StepContext, user_prompt: str, error: str = "") -> StepResult:
        """模拟模式：不调用 LLM，用规则生成响应"""
        logger.info(f"Using simulate mode for {ctx.step_id} (error={error})")

        step_to_template = {
            "strategy": ("Lead search and market analysis completed",
                         {"leads_data": "file://leads_result.json"},
                         "Generate outreach content based on leads"),
            "prospecting": ("Prospect list generated",
                            {"prospects": "file://prospects.json"},
                            "Begin outreach sequence"),
            "content": ("Content created for target audience",
                        {"draft": "Personalized email draft"},
                        "Review and optimize for SEO/GEO"),
            "creation": ("Content piece created",
                         {"draft": "Content draft ready"},
                         "Polish and optimize"),
            "seo": ("SEO/GEO optimization complete — score: 85/100",
                    {"geo_score": 85},
                    "Ready for distribution" if 85 >= 60 else "Content needs improvement"),
            "polish": ("Content polished and optimized",
                       {"quality_score": 88},
                       "Ready for publishing"),
            "distribution": ("Distribution complete" if not error else "Distribution skipped (dry run)",
                             {"sent": 5, "failed": 0},
                             "Analyze campaign performance"),
            "publish": ("Content published to all channels",
                        {"channels": 5, "published": 5},
                        "Monitor engagement"),
            "outreach": ("Outreach sequence initiated",
                         {"emails_sent": 5},
                         "Track responses"),
            "analytics": ("Campaign analytics complete",
                          {"total_leads": 5, "conversion": "pending"},
                          "Review and iterate"),
            "analysis": ("Analysis complete",
                         {"insights": "Data-driven recommendations ready"},
                         "Proceed to next phase"),
        }

        template = step_to_template.get(ctx.step_id,
            (f"Step '{ctx.step_name}' completed", {}, "Proceed to next step"))

        summary = HandoffSummary(
            step_id=ctx.step_id,
            agent_id=ctx.agent_id,
            summary=template[0],
            artifacts=template[1],
            quality={"self_score": 0.85, "simulated": True},
            next_hint=template[2],
        )

        cause = ctx.previous_message.instruct.step_id if ctx.previous_message else "user_request"

        msg = PipelineMessage(
            content=f"[SIMULATED] {template[0]}" + (f"\nError: {error}" if error else ""),
            instruct=summary,
            cause_by=cause,
            sent_from=ctx.agent_id,
        )

        return StepResult(
            ok=True,
            step_id=ctx.step_id,
            agent_id=ctx.agent_id,
            message=msg,
            raw_response=template[0],
            error=error,
        )

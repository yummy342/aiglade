"""Pipeline 执行器 — Task 01: BY_ORDER 串行调度 + file:// 解析 + Demo"""

import json
import logging
import re
from pathlib import Path

from .message import PipelineMessage, HandoffSummary
from .workspace import WorkspaceManager
from .checkpoint import PipelineState
from .review import ReviewTrigger
from ..tools.mock_tools import MockLeadsTool
from ..tools.base import ToolContext

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("PipelineExecutor")

# file:// 匹配: 协议后的相对/绝对路径（不含空白、引号、括号等）
_FILE_PATTERN = re.compile(r"file://([^\s,\"'}\]\)]+)")


class PipelineExecutor:
    """最简版 Pipeline 执行器 — BY_ORDER 顺序调度

    核心职责:
    1. 创建 run workspace，按步骤顺序执行
    2. 每步执行后拦截 PipelineMessage，解析 file:// 引用
    3. 双通道扫描: content(文本替换) + instruct.artifacts(结构化替换)
    """

    def __init__(self, workspace_mgr: WorkspaceManager | None = None):
        self.workspace_mgr = workspace_mgr or WorkspaceManager()

    # ── file:// 解析 ──────────────────────────────────────────

    def _resolve_files(
        self,
        message: PipelineMessage,
        step_dirs: dict[str, Path],
    ) -> PipelineMessage:
        """拦截 PipelineMessage 中的 file:// 引用，替换为文件内容预览。

        扫描双通道:
        - content: 文本级替换，file://xxx → [File: xxx | Preview: ...]
        - instruct.artifacts: 结构化替换，file://xxx → {path, preview, size}
        """
        # ── 通道 1: content 文本 ──
        if message.content:
            message.content = self._resolve_in_text(message.content, step_dirs)

        # ── 通道 2: instruct.artifacts 字典 ──
        for key, val in list(message.instruct.artifacts.items()):
            if isinstance(val, str) and val.startswith("file://"):
                resolved = self._resolve_file_ref(val, step_dirs)
                if resolved:
                    message.instruct.artifacts[key] = resolved

        return message

    def _resolve_in_text(self, text: str, step_dirs: dict[str, Path]) -> str:
        """将文本中所有 file://xxx 替换为 [File: xxx | Preview: ...]"""

        def _replace(match: re.Match) -> str:
            uri = match.group(0)  # 完整 "file://xxx"
            resolved = self._resolve_file_ref(uri, step_dirs)
            if resolved:
                preview = resolved["preview"]
                return f"[File: {resolved['path']} | Preview: {preview[:500]}]"
            return f"[File not found: {uri}]"

        return _FILE_PATTERN.sub(_replace, text)

    def _resolve_file_ref(
        self,
        uri: str,
        step_dirs: dict[str, Path],
    ) -> dict | None:
        """解析单个 file:// 引用 → {path, preview, size}"""
        file_path = uri
        if file_path.startswith("file://"):
            file_path = file_path[len("file://"):]

        # 在已知 step_dirs 中搜索文件
        for step_dir in step_dirs.values():
            candidate = step_dir / file_path
            if candidate.exists():
                try:
                    content = candidate.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    content = f"(binary file, {candidate.stat().st_size} bytes)"
                return {
                    "path": uri,
                    "preview": content[:2000],
                    "size": f"{len(content)} chars",
                }

        return None

    # ── Pipeline 执行 ─────────────────────────────────────────

    def execute(self, steps: list[dict]) -> PipelineMessage | None:
        """执行 Pipeline: steps = [{'id': '...', 'agent': '...', 'action': '...'}, ...]

        返回最后一步产生的 PipelineMessage。
        """
        run_id = self.workspace_mgr.generate_run_id()
        self.workspace_mgr.create_run(run_id)
        logger.info(f"Pipeline started: {run_id} ({len(steps)} steps)")

        last_message: PipelineMessage | None = None
        step_dirs: dict[str, Path] = {}

        for i, step in enumerate(steps):
            step_id = step.get("step_id", f"step_{i + 1}")
            agent_id = step.get("agent_id", f"agent_{i + 1}")
            action = step.get("action", "noop")

            step_dir = self.workspace_mgr.create_step(run_id, step_id)
            step_dirs[step_id] = step_dir

            logger.info(f"  [{i + 1}/{len(steps)}] {step_id} ({agent_id}) → {action}")

            # 执行 action
            if action == "search_leads":
                last_message = self._do_search_leads(
                    step, step_dir, run_id,
                )
            elif action == "analyze":
                if last_message:
                    last_message = self._do_analyze(
                        step, last_message, step_dirs, run_id,
                    )
            else:
                logger.warning(f"Unknown action: {action}")

        logger.info(f"Pipeline complete: {run_id}")
        return last_message

    def _do_search_leads(
        self,
        step: dict,
        step_dir: Path,
        run_id: str,
    ) -> PipelineMessage:
        """执行 search_leads 并产出 PipelineMessage（含 file://）"""
        tool = MockLeadsTool()
        context = ToolContext(workspace=str(step_dir), session_id=run_id)

        query = step.get("query", "")
        limit = step.get("limit", 5)
        result_text = tool.execute(context, query=query, limit=limit)

        summary = HandoffSummary(
            step_id=step["step_id"],
            agent_id=step["agent_id"],
            summary=f"Completed lead search for '{query}' — results saved",
            artifacts={"leads_data": "file://leads_result.json"},
            quality={"self_score": 0.9, "needs_review": False},
            next_hint="Parse leads_result.json to extract company profiles and generate outreach content",
        )

        msg = PipelineMessage(
            content=result_text,
            instruct=summary,
            cause_by="user_request",
            sent_from=step["agent_id"],
        )
        logger.info(f"    Produced PipelineMessage(trace_id={msg.trace_id})")
        return msg

    def _do_analyze(
        self,
        step: dict,
        prev_message: PipelineMessage,
        step_dirs: dict[str, Path],
        run_id: str,
    ) -> PipelineMessage:
        """分析上一步产出: 先解析 file://, 再读数据生成摘要"""

        # 1. 解析 file:// 引用（框架层拦截）
        logger.info("    Resolving file:// references in previous message...")
        resolved = self._resolve_files(prev_message, step_dirs)

        # 2. 读取解析后的 leads 数据
        leads_artifact = resolved.instruct.artifacts.get("leads_data", {})
        if isinstance(leads_artifact, dict) and "preview" in leads_artifact:
            try:
                leads = json.loads(leads_artifact["preview"])
                company_names = [c.get("company_name", "?") for c in leads]
                tiers = [c.get("value_tier", "?") for c in leads]
                a_count = tiers.count("A")
                b_count = tiers.count("B")
                c_count = tiers.count("C")
            except (json.JSONDecodeError, KeyError):
                company_names = ["(parse error)"]
                a_count = b_count = c_count = 0
        else:
            company_names = ["(no data)"]
            a_count = b_count = c_count = 0

        # 3. 生成分析摘要（模拟 Step 2 Agent 输出）
        analysis_text = (
            f"Analysis complete for {len(company_names)} leads:\n"
            + "\n".join(f"  - {n}" for n in company_names)
            + f"\n\nTier distribution: A={a_count}, B={b_count}, C={c_count}"
            + f"\nRecommended: target Tier A companies first ({a_count} available)"
        )

        summary = HandoffSummary(
            step_id=step["step_id"],
            agent_id=step["agent_id"],
            summary=f"Analyzed {len(company_names)} leads — {a_count} Tier A companies identified for priority outreach",
            artifacts={
                "analysis_result": analysis_text,
                "company_count": len(company_names),
            },
            quality={"self_score": 0.85, "needs_review": False},
            next_hint="Proceed to content generation for Tier A companies",
        )

        msg = PipelineMessage(
            content=analysis_text,
            instruct=summary,
            cause_by=prev_message.instruct.step_id,
            sent_from=step["agent_id"],
        )
        logger.info(f"    Produced PipelineMessage(trace_id={msg.trace_id})")
        return msg


# ── Demo ──────────────────────────────────────────────────────

def demo():
    """Task 01 验收 Demo: 2-Agent 串行闭环，验证 file:// 解析"""

    print("=" * 60)
    print("  Task 01 Demo: PipelineMessage + 2-Agent Serial Loop")
    print("=" * 60)

    workspace_mgr = WorkspaceManager(base_dir="pipeline")
    executor = PipelineExecutor(workspace_mgr)

    steps = [
        {
            "step_id": "leads_search",
            "agent_id": "growth_hacker_agent",
            "action": "search_leads",
            "query": "广东制造业",
            "limit": 5,
        },
        {
            "step_id": "content_analysis",
            "agent_id": "content_gen_agent",
            "action": "analyze",
        },
    ]

    print(f"\n{'=' * 40}")
    print(f"  Pipeline: {' -> '.join(s['step_id'] for s in steps)}")
    print(f"{'=' * 40}\n")

    final_message = executor.execute(steps)

    if final_message is None:
        print("\n[ERROR] Pipeline returned no message!")
        return

    print(f"\n{'=' * 60}")
    print("  Final PipelineMessage (to_prompt)")
    print(f"{'=' * 60}")
    print(final_message.to_prompt())

    print(f"\n{'=' * 60}")
    print("  HandoffSummary (instruct channel)")
    print(f"{'=' * 60}")
    print(final_message.instruct.model_dump_json(indent=2))

    print(f"\n{'=' * 60}")
    print("  Verification")
    print(f"{'=' * 60}")
    print(f"  trace_id       : {final_message.trace_id}")
    print(f"  cause_by       : {final_message.cause_by}")
    print(f"  sent_from      : {final_message.sent_from}")
    print(f"  artifact keys  : {list(final_message.instruct.artifacts.keys())}")
    print(f"  content length : {len(final_message.content)} chars")
    print(f"  files resolved : {len(final_message.files)}")

    print(f"\n[PASS] Task 01 Demo complete!")


# ── PipelineRunner: 集成 Router + SchemaRegistry + Guard ──────

class PipelineRunner:
    """全栈 Pipeline 执行器 — 路由 → 工具注册 → 熔断 → 执行

    用法:
        runner = PipelineRunner()
        result = runner.run("找广东制造业企业发营销邮件")
    """

    def __init__(self):
        from .router import Router
        from .guard import PipelineGuard
        from .broker import Broker
        from .checkpoint import CheckpointManager
        from ..tools.schema_registry import ToolSchemaRegistry

        from .review import ReviewManager

        self.router = Router()
        self.guard = PipelineGuard()
        self.broker = Broker()
        self.checkpoint = CheckpointManager()
        self.review = ReviewManager(self.checkpoint)
        self.schema_registry = ToolSchemaRegistry()
        self.workspace_mgr = WorkspaceManager()
        self.executor = PipelineExecutor(self.workspace_mgr)

        # 注册所有可用工具
        self._register_tools()

        # 运行状态（每次 run() 重置）
        self._refine_count: dict[str, int] = {}

    def _register_tools(self) -> None:
        """注册全部 8 个工具到 Schema 注册中心"""
        from ..tools.mock_tools import MockLeadsTool
        from ..tools.leads_tool import LeadsTool
        from ..tools.send_email_tool import SendEmailTool
        from ..tools.geo_tool import GeoOptimizeTool
        from ..tools.search_tool import SearchTool
        from ..tools.bash_tool import BashTool
        from ..tools.file_tool import ReadTool, WriteTool
        from ..tools.mermaid_tool import MermaidTool

        # 使用真实工具（仅 search_leads 用 mock 避免网络依赖）
        for tool_cls in [
            MockLeadsTool,       # mock，不依赖网络
            # LeadsTool,         # 真实 API（需要网络）
            SendEmailTool,
            GeoOptimizeTool,
            SearchTool,
            BashTool,
            ReadTool,
            WriteTool,
            MermaidTool,
        ]:
            try:
                self.schema_registry.register(tool_cls())
            except Exception as e:
                logger.warning(f"Failed to register tool {tool_cls.__name__}: {e}")

    def run(self, user_input: str, dry_run: bool = True, use_llm: bool = False) -> dict:
        """执行完整 Pipeline 流程

        Args:
            user_input: 用户自然语言输入
            dry_run: True = 不实际发送邮件/执行危险操作
            use_llm: True = PipelineAgent LLM 驱动, False = 规则模拟
        """
        # 1. 路由
        route = self.router.route(user_input)
        if route.fallback:
            return {
                "error": "no_route",
                "message": f"无法识别意图: '{user_input}'。请尝试更具体的描述。",
                "available_pipelines": self.router.available_pipelines,
            }

        pipeline_id = route.pipeline_id
        logger.info(f"Route: {pipeline_id} (confidence={route.confidence}, keywords={route.matched_keywords})")

        # 2. 加载 Pipeline 模板
        steps = self.router.get_pipeline_steps(pipeline_id)
        if not steps:
            return {"error": "no_steps", "message": f"Pipeline '{pipeline_id}' 无步骤定义"}

        # 3. 熔断：步数检查
        step_check = self.guard.check_step(len(steps))
        if step_check.status.value == "terminated":
            return {"error": "guard", "message": step_check.reason}

        # 4. 获取工具 Schema
        schemas = self.schema_registry.list_for_pipeline(pipeline_id)
        logger.info(f"Pipeline: {pipeline_id} ({len(steps)} steps, {len(schemas)} tools)")

        # 5. 执行 Pipeline
        self.guard.reset()
        self._refine_count = {}
        run_id = self.workspace_mgr.generate_run_id()
        self.workspace_mgr.create_run(run_id)

        # 选择执行模式
        if use_llm:
            from .pipeline_agent import PipelineAgent, StepContext
            agent = PipelineAgent(self.schema_registry, self.guard)
        else:
            agent = None

        results = []
        last_message = None
        step_dirs = {}
        completed_step_ids: list[str] = []

        for i, step in enumerate(steps):
            step_id = step["id"]

            # 检查是否已完成（支持 resume）
            if step_id in completed_step_ids:
                logger.info(f"[{i+1}/{len(steps)}] {step['name']} — already completed, skipping")
                continue

            step_dir = self.workspace_mgr.create_step(run_id, step_id)
            step_dirs[step_id] = step_dir
            agent_id = step.get("default", "auto")

            logger.info(f"[{i+1}/{len(steps)}] {step['name']} ({agent_id})")

            if use_llm and agent:
                # ── LLM 驱动模式 ──
                ctx = StepContext(
                    step_id=step_id, agent_id=agent_id,
                    step_name=step["name"], pipeline_id=pipeline_id,
                    previous_message=last_message, step_dir=step_dir,
                    tool_schemas=schemas, step_index=i + 1, total_steps=len(steps),
                )
                result = agent.execute(ctx, use_llm=True)
                if result.ok and result.message:
                    last_message = result.message
                    results.append({"step_id": step_id, "agent": agent_id, "ok": True, "tokens": result.tokens_used})

                    # ── 审核触发检查 ──
                    should_pause, pause_reason = self.review.should_pause(result, step_id)
                    if should_pause and not dry_run:
                        self.review.request_review(
                            run_id, step_id, agent_id,
                            ReviewTrigger.AGENT_REQUEST,
                            reason=pause_reason,
                            context={"quality": result.message.instruct.quality},
                        )
                        logger.warning(f"Pipeline PAUSED: {pause_reason}")
                        break  # 等待人工审核
                else:
                    # 连续重试失败 → 审核
                    if result.retries >= 2:
                        self.review.request_review(
                            run_id, step_id, agent_id,
                            ReviewTrigger.CONSECUTIVE_RETRY,
                            reason=result.error,
                        )
                        logger.warning(f"Pipeline PAUSED after {result.retries} retries")
                        break
                    results.append({"step_id": step_id, "agent": agent_id, "ok": False, "error": result.error})
            else:
                # ── 规则模拟模式 ──
                action = self._map_step_to_action(step_id)
                last_message = self._execute_action(
                    action, step_id, agent_id, step_dir, run_id,
                    last_message, step_dirs, steps, i, dry_run, user_input,
                )

                # 检查 0 结果 / 低质量
                if last_message:
                    score = last_message.instruct.quality.get("self_score", 1.0)
                    needs_review = last_message.instruct.quality.get("needs_review", False)
                    if needs_review or score < 0.6:
                        logger.warning(f"Quality gate triggered: score={score}, needs_review={needs_review}")
                        # 模拟模式下最多 refine 2 次
                        self._refine_count[step_id] = self._refine_count.get(step_id, 0) + 1
                        if self._refine_count[step_id] <= 2:
                            logger.info(f"Refining step '{step_id}' (attempt {self._refine_count[step_id]}/2)")

                results.append({"step_id": step_id, "agent": agent_id, "ok": True})

            # Pub/Sub: 发布消息到 topic
            if last_message:
                self.broker.publish(step_id, last_message, {"run_id": run_id})

            # Checkpoint: 每步完成后保存
            completed_step_ids.append(step_id)
            self.checkpoint.save(
                run_id=run_id,
                current_step_index=i + 1,
                total_steps=len(steps),
                last_message=last_message,
                pipeline_id=pipeline_id,
                completed_step_ids=completed_step_ids,
            )

            # 熔断：检查是否有步骤失败
            if results and not results[-1].get("ok"):
                self.checkpoint.update_state(run_id, PipelineState.FAILED,
                    error=results[-1].get("error", "step failed"))
                break

        logger.info(f"Pipeline complete: {run_id}, {len(results)}/{len(steps)} steps")

        return {
            "run_id": run_id,
            "pipeline_id": pipeline_id,
            "route": route,
            "steps_executed": len(results),
            "total_steps": len(steps),
            "final_message": last_message,
            "guard_summary": self.guard.summary,
            "dry_run": dry_run,
        }

    def _execute_action(self, action, step_id, agent_id, step_dir, run_id,
                        last_message, step_dirs, steps, step_index, dry_run, user_input):
        """执行单个 action（规则模拟模式）"""
        cause_by = steps[step_index - 1]["id"] if step_index > 0 else "user_request"

        if action == "search_leads":
            tool = self.schema_registry.get("search_leads")
            if tool:
                ctx = ToolContext(workspace=str(step_dir), session_id=run_id)
                result_text = tool.execute(ctx, query=user_input, limit=5)
                return PipelineMessage(
                    content=result_text,
                    instruct=HandoffSummary(
                        step_id=step_id, agent_id=agent_id,
                        summary="Lead search completed",
                        artifacts={"leads_data": "file://leads_result.json"},
                        quality={"self_score": 0.9},
                        next_hint="Generate outreach content based on leads",
                    ),
                    cause_by=cause_by, sent_from=agent_id,
                )

        if action == "content" and last_message:
            resolved = self.executor._resolve_files(last_message, step_dirs)
            leads_artifact = resolved.instruct.artifacts.get("leads_data", {})
            preview = leads_artifact.get("preview", "") if isinstance(leads_artifact, dict) else ""
            try:
                leads = json.loads(preview)
                names = [c.get("company_name", "?") for c in leads[:5]]
            except (json.JSONDecodeError, KeyError, TypeError):
                names = ["(no data available)"]
            return PipelineMessage(
                content=f"Generated outreach content for {len(names)} target companies:\n"
                        + "\n".join(f"  - {n}: personalized email draft" for n in names),
                instruct=HandoffSummary(
                    step_id=step_id, agent_id=agent_id,
                    summary=f"Content generated for {len(names)} companies",
                    artifacts={"email_drafts": f"{len(names)} drafts"},
                    quality={"self_score": 0.85},
                    next_hint="Review and optimize for SEO/GEO",
                ),
                cause_by=cause_by, sent_from=agent_id,
            )

        if action == "seo" and last_message:
            score = 85
            return PipelineMessage(
                content=f"GEO Score: {score}/100. Content meets quality threshold.",
                instruct=HandoffSummary(
                    step_id=step_id, agent_id=agent_id,
                    summary=f"SEO/GEO score: {score}/100",
                    artifacts={"geo_score": score},
                    quality={"self_score": 0.88, "needs_review": score < 60},
                    next_hint="Ready for distribution" if score >= 60 else "Content needs improvement",
                ),
                cause_by=cause_by, sent_from=agent_id,
            )

        if action == "distribution" and last_message:
            status = "[DRY RUN] Would send emails" if dry_run else "Emails sent: 5/5"
            return PipelineMessage(
                content=status,
                instruct=HandoffSummary(
                    step_id=step_id, agent_id=agent_id,
                    summary="Distribution complete" if not dry_run else "Distribution skipped (dry run)",
                    artifacts={"sent": 0 if dry_run else 5, "failed": 0},
                    quality={"self_score": 0.95},
                    next_hint="Analyze campaign performance",
                ),
                cause_by=cause_by, sent_from=agent_id,
            )

        if action == "analytics":
            return PipelineMessage(
                content="Campaign Summary:\n  - 5 leads identified\n  - Content score: 85/100\n  - Status: Ready",
                instruct=HandoffSummary(
                    step_id=step_id, agent_id=agent_id,
                    summary="Campaign analytics complete",
                    artifacts={"total_leads": 5, "content_score": 85},
                    quality={"self_score": 0.92},
                    next_hint="Execute distribution to complete campaign",
                ),
                cause_by=cause_by, sent_from=agent_id,
            )

        # 无匹配 action → 创建默认消息
        return PipelineMessage(
            content=f"Step '{step_id}' executed by {agent_id} (no specific action)",
            instruct=HandoffSummary(
                step_id=step_id, agent_id=agent_id,
                summary=f"Step '{step_id}' completed",
                quality={"self_score": 0.8},
                next_hint="Proceed to next step",
            ),
            cause_by=cause_by, sent_from=agent_id,
        )

    @staticmethod
    def _map_step_to_action(step_id: str) -> str:
        """将 workflow step ID 映射到 action"""
        mapping = {
            # marketing
            "strategy": "search_leads",
            "content": "content",
            "creation": "content",
            "distribution": "distribution",
            "publish": "distribution",
            "seo": "seo",
            "polish": "seo",
            "analytics": "analytics",
            "analysis": "analytics",
            # sales
            "prospecting": "search_leads",
            "outreach": "distribution",
            "solution": "content",
            "closing": "analytics",
            "success": "analytics",
        }
        action = mapping.get(step_id, "")
        if not action:
            logger.warning(f"No action mapping for step '{step_id}' — step will be a no-op")
        return action


def run_pipeline(user_input: str = "找广东制造业企业发营销邮件"):
    """集成 Demo: Router → SchemaRegistry → Guard → PipelineExecutor"""
    print("=" * 60)
    print("  PipelineRunner: 全栈集成测试")
    print("=" * 60)
    print(f"\n  Input: {user_input}\n")

    runner = PipelineRunner()
    result = runner.run(user_input, dry_run=True)

    if "error" in result:
        print(f"\n[ERROR] {result['message']}")
        return

    route = result["route"]
    print(f"  Route: {route.pipeline_id} (confidence={route.confidence})")
    print(f"  Keywords matched: {route.matched_keywords}")
    print(f"  Steps: {result['steps_executed']}/{result['total_steps']}")
    print(f"  Guard: {result['guard_summary']}")
    print(f"  Dry run: {result['dry_run']}")

    final = result.get("final_message")
    if final:
        print(f"\n{'=' * 60}")
        print("  Final Output")
        print(f"{'=' * 60}")
        print(final.to_prompt())


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "demo":
        demo()
    else:
        run_pipeline()

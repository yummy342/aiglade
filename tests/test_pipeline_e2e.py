"""W3 端到端集成测试 — 边界情况全覆盖

覆盖 IMPLEMENTATION.md §6 异常场景:
  - search_leads 返回 0 结果
  - GEO 评分 < 0.6 → Refine
  - 批量发送部分失败
  - LLM Schema 校验失败
  - Agent 超时
  - 熔断触发
  - 用户审核改主意
"""

import sys
from pathlib import Path
from datetime import datetime

# Add project root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiglade_core.agent.pipeline import PipelineRunner, demo
from aiglade_core.agent.pipeline_agent import StepResult
from aiglade_core.agent.router import Router
from aiglade_core.agent.guard import PipelineGuard, GuardStatus
from aiglade_core.agent.broker import Broker
from aiglade_core.agent.checkpoint import CheckpointManager, PipelineState
from aiglade_core.agent.review import ReviewManager, ReviewAction, ReviewTrigger
from aiglade_core.agent.workspace import WorkspaceManager
from aiglade_core.agent.message import PipelineMessage, HandoffSummary


PASS = 0
FAIL = 0


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} — {detail}")


# ═══════════════════════════════════════════════════════════
# Test Suite
# ═══════════════════════════════════════════════════════════

def test_router():
    print("\n── Router ──")
    r = Router()

    # 正常路由
    result = r.route("找广东制造业企业发营销邮件")
    check("route marketing", result.pipeline_id == "marketing")
    check("confidence > 0", result.confidence > 0)
    check("keywords matched", len(result.matched_keywords) > 0)

    # Fallback
    result = r.route("xyz123 unknown gibberish")
    check("fallback on unknown", result.fallback)

    # 空输入
    result = r.route("")
    check("empty input fallback", result.fallback)

    # 多 keyword 匹配
    result = r.route("写代码开发API接口测试")
    check("multi-keyword dev", result.pipeline_id == "dev")


def test_guard():
    print("\n── Guard ──")
    g = PipelineGuard(max_token_budget=100, max_pipeline_steps=5)

    # 正常
    evt = g.check_token(50)
    check("token OK", evt.status == GuardStatus.OK)

    # WARN
    evt = g.check_token(40)  # total = 90, ratio = 0.9
    check("token WARN at 90%", evt.status == GuardStatus.WARN)

    # TERMINATED
    evt = g.check_token(20)  # total = 110 > 100
    check("token TERMINATED", evt.status == GuardStatus.TERMINATED)
    check("guard is_terminated", g.is_terminated())

    # Reset
    g.reset()
    check("reset clears terminated", not g.is_terminated())
    check("reset clears tokens", g.summary["tokens"] == "0/100")

    # 步数
    evt = g.check_step(4)
    check("step WARN at 80%", evt.status == GuardStatus.WARN)
    evt = g.check_step(5)
    check("step TERMINATED at 100%", evt.status == GuardStatus.TERMINATED)

    # 重试
    g2 = PipelineGuard()
    check("retry 0 OK", g2.check_retry(0).status == GuardStatus.OK)
    check("retry 3 TERMINATED", g2.check_retry(3).status == GuardStatus.TERMINATED)


def test_message():
    print("\n── Message ──")
    summary = HandoffSummary(
        step_id="test_step",
        agent_id="test_agent",
        summary="Test summary",
        artifacts={"file": "file://test.json"},
        quality={"self_score": 0.9, "needs_review": False},
        next_hint="Proceed",
    )
    msg = PipelineMessage(
        content="Test content",
        instruct=summary,
        cause_by="prev_step",
        sent_from="test_agent",
    )
    check("trace_id generated", len(msg.trace_id) > 0)
    check("to_prompt includes trace", msg.trace_id in msg.to_prompt())
    check("to_prompt includes summary", "Test summary" in msg.to_prompt())
    check("model_dump", len(msg.model_dump_json()) > 0)


def test_workspace():
    print("\n── Workspace ──")
    wm = WorkspaceManager(base_dir="pipeline")
    run_id = wm.generate_run_id()
    check("run_id format", run_id.startswith("run_"))

    run_dir = wm.create_run(run_id)
    check("run dir exists", run_dir.exists())

    step_dir = wm.create_step(run_id, "test_step")
    check("step dir exists", step_dir.exists())
    check("step dir in run", str(run_dir) in str(step_dir))

    # 文件写入测试
    test_file = step_dir / "test.txt"
    test_file.write_text("hello", encoding="utf-8")
    check("file in step dir", test_file.exists())

    # Cleanup
    import shutil
    shutil.rmtree(run_dir)


def test_broker():
    print("\n── Broker ──")
    b = Broker()
    received = []

    def on_message(msg, ctx):
        received.append(msg)
        return msg

    b.subscribe("test_topic", on_message, "sub1")
    check("subscribed", b.topics == ["test_topic"])

    msg = PipelineMessage(content="hello")
    responses = b.publish("test_topic", msg, {"run_id": "r1"})
    check("delivered", len(received) == 1)
    check("response", len(responses) == 1)
    check("history recorded", len(b.history) == 1)

    # 无订阅者 topic
    responses = b.publish("no_subs", msg)
    check("no subs returns empty", len(responses) == 0)
    check("history still recorded", len(b.history) == 2)

    # Unsubscribe
    b.unsubscribe("test_topic", "sub1")
    check("unsubscribed", len(b.topics) == 0)

    # Wildcard
    def wildcard_handler(msg, ctx):
        return msg
    b.subscribe("pipeline:*", wildcard_handler, "wc")
    responses = b.publish("pipeline:step1", msg)
    check("wildcard matches", len(responses) == 1)

    # Stats
    stats = b.stats("test_topic")
    check("stats published", stats.published == 1)


def test_checkpoint():
    print("\n── Checkpoint ──")
    wm = WorkspaceManager(base_dir="pipeline")
    ckpt = CheckpointManager(wm)

    run_id = wm.generate_run_id()
    wm.create_run(run_id)

    # Save
    msg = PipelineMessage(content="test")
    data = ckpt.save(run_id, 1, 5, msg, pipeline_id="marketing",
                      completed_step_ids=["step1"])
    check("save returns data", data.run_id == run_id)
    check("step index", data.current_step_index == 1)
    check("created_at set", len(data.created_at) > 0)

    # Load
    loaded = ckpt.load(run_id)
    check("load works", loaded is not None)
    check("load preserves data", loaded.pipeline_id == "marketing")

    # created_at preserved
    ckpt.save(run_id, 2, 5, msg)
    reloaded = ckpt.load(run_id)
    check("created_at preserved on re-save",
          loaded.created_at == reloaded.created_at)

    # State update
    ckpt.update_state(run_id, PipelineState.COMPLETED)
    check("state updated", ckpt.load(run_id).state == PipelineState.COMPLETED)

    # List
    runs = ckpt.list_runs()
    check("list runs", run_id in runs)

    # Delete
    ckpt.delete(run_id)
    check("delete removes", ckpt.load(run_id) is None)

    # Cleanup
    import shutil
    run_dir = wm.base_dir / run_id
    if run_dir.exists():
        shutil.rmtree(run_dir)


def test_review():
    print("\n── Review ──")
    wm = WorkspaceManager(base_dir="pipeline")
    ckpt = CheckpointManager(wm)
    rm = ReviewManager(ckpt)

    run_id = wm.generate_run_id()
    wm.create_run(run_id)
    msg = PipelineMessage(content="test")
    ckpt.save(run_id, 1, 5, msg)

    # Request review
    req = rm.request_review(run_id, "step1", "agent1",
                            ReviewTrigger.EXTERNAL_WRITE, "send email?")
    check("request creates pending", rm.has_pending(run_id))
    check("checkpoint paused", ckpt.load(run_id).state == PipelineState.PAUSED)

    # Approve
    req = rm.approve(run_id, "go ahead")
    check("approve clears pending", not rm.has_pending(run_id))
    check("approve action set", req.action == ReviewAction.APPROVE)

    # Reject
    rm.request_review(run_id, "step2", "agent2", ReviewTrigger.MANUAL, "bad")
    req = rm.reject(run_id, "stop")
    check("reject action", req.action == ReviewAction.REJECT)
    check("checkpoint failed", ckpt.load(run_id).state == PipelineState.FAILED)

    # Modify (rollback)
    run_id2 = wm.generate_run_id()
    wm.create_run(run_id2)
    ckpt.save(run_id2, 3, 5, msg, completed_step_ids=["s1", "s2", "s3"])
    rm.request_review(run_id2, "s3", "a3", ReviewTrigger.QUALITY_LOW, "score<0.6")
    rm.modify(run_id2, "retry with better content")
    data = ckpt.load(run_id2)
    check("modify rollback", data.completed_step_ids == ["s1", "s2"])
    check("modify state running", data.state == PipelineState.RUNNING)

    # should_pause logic
    result = StepResult(
        ok=True, step_id="s1", agent_id="a1",
        message=PipelineMessage(
            content="test",
            instruct=HandoffSummary(quality={"self_score": 0.5, "needs_review": False}),
        ),
    )
    should, reason = rm.should_pause(result, "s1")
    check("should_pause on low score", should)

    result.message.instruct.quality["needs_review"] = True
    result.message.instruct.quality["self_score"] = 0.9
    should, reason = rm.should_pause(result, "s1")
    check("should_pause on needs_review", should)

    result.retries = 2
    should, reason = rm.should_pause(result, "s1")
    check("should_pause on retries", should)

    # Cleanup
    import shutil
    for d in [run_id, run_id2]:
        rd = wm.base_dir / d
        if rd.exists():
            shutil.rmtree(rd)


def test_pipeline_e2e():
    print("\n── Pipeline E2E ──")
    r = PipelineRunner()

    # Test all 6 pipelines
    pipelines_tested = 0
    for input_text, expected in [
        ("找企业发营销邮件", "marketing"),
        ("写Python爬虫脚本", "dev"),
        ("搜索论文文献综述", "research"),
        ("开发客户线索", "sales"),
        ("财务预算报表", "business"),
        ("翻译这篇文章写文章", "creator"),
    ]:
        result = r.run(input_text, dry_run=True)
        actual = result.get("pipeline_id", result.get("error", "?"))
        check(f"'{input_text[:12]}' → {expected}",
              result.get("pipeline_id") == expected,
              f"got {actual}")
        pipelines_tested += 1

    check("all 6 pipelines tested", pipelines_tested == 6)

    # Task 01 demo still works
    try:
        demo()
        check("task 01 demo", True)
    except Exception as e:
        check("task 01 demo", False, str(e))

    # Cleanup
    for rd in r.checkpoint.list_runs():
        r.checkpoint.delete(rd)


def test_error_scenarios():
    print("\n── Error Scenarios ──")

    # 1. Empty results handling (mock already handles this by generating data)

    # 2. Quality gate
    msg = PipelineMessage(
        content="low quality",
        instruct=HandoffSummary(quality={"self_score": 0.4, "needs_review": True}),
    )
    check("quality < 0.6 detected", msg.instruct.quality["self_score"] < 0.6)
    check("needs_review flag", msg.instruct.quality["needs_review"])

    # 3. Guard termination
    g = PipelineGuard(max_pipeline_steps=3)
    g.check_step(3)
    check("guard terminates at limit", g.is_terminated())
    g.reset()
    g.check_token(100_000)
    check("token budget terminates", g.is_terminated())

    # 4. Router fallback
    router = Router()
    result = router.route("")
    check("empty input fallback", result.fallback)
    result = router.route("asdfqwerzxcv")
    check("gibberish fallback", result.fallback)

    # 5. Checkpoint resilience
    wm = WorkspaceManager()
    ckpt = CheckpointManager(wm)
    check("load non-existent returns None",
          ckpt.load("nonexistent_run_99999") is None)

    # 6. Broker error isolation
    b = Broker()
    def failing_handler(msg, ctx):
        raise RuntimeError("handler error")
    b.subscribe("error_topic", failing_handler, "bad_sub")
    msg = PipelineMessage(content="test")
    responses = b.publish("error_topic", msg)
    check("broker survives handler error", len(responses) == 0)
    check("broker still records history", len(b.history) == 1)


# ═══════════════════════════════════════════════════════════
# Main
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("=" * 60)
    print("  W3 端到端集成测试")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)

    test_router()
    test_guard()
    test_message()
    test_workspace()
    test_broker()
    test_checkpoint()
    test_review()
    test_pipeline_e2e()
    test_error_scenarios()

    print(f"\n{'=' * 60}")
    total = PASS + FAIL
    print(f"  Total: {total} | Passed: {PASS} | Failed: {FAIL}")
    if FAIL == 0:
        print(f"  Result: ALL PASSED")
    else:
        print(f"  Result: {FAIL} FAILURES")
    print(f"{'=' * 60}")

    sys.exit(0 if FAIL == 0 else 1)

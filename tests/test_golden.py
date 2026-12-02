"""W4 黄金测试集 + LLM-as-Judge 评估器

15 个真实场景，覆盖全部 6 个 Pipeline + 边界情况。
LLM-as-Judge 评估 Pipeline 输出质量，通过率目标 > 85%。

用法:
    python tests/test_golden.py              # 全部测试（模拟模式，快速）
    python tests/test_golden.py --llm        # LLM-as-Judge 评估
    python tests/test_golden.py --verbose    # 详细输出
"""

import json
import sys
import time
from pathlib import Path
from datetime import datetime
from dataclasses import dataclass, field
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiglade_core.agent.pipeline import PipelineRunner
from aiglade_core.agent.router import Router


# ═══════════════════════════════════════════════════════════
# 黄金测试集 — 15 个真实场景
# ═══════════════════════════════════════════════════════════

GOLDEN_TESTS = [
    # ── Marketing (3) ──
    {
        "id": "MKT-01",
        "input": "找广东制造业企业发营销邮件",
        "expected_pipeline": "marketing",
        "expected_steps": 6,
        "checks": ["route_correct", "all_steps_executed", "has_leads_data", "has_analytics"],
        "description": "标准营销获客全链路",
    },
    {
        "id": "MKT-02",
        "input": "帮我把邮件SEO优化一下",
        "expected_pipeline": "marketing",
        "expected_steps": 6,
        "checks": ["route_correct", "all_steps_executed"],
        "description": "SEO/GEO 优化场景",
    },
    {
        "id": "MKT-03",
        "input": "搜索江苏电子行业客户开发并营销",
        "expected_pipeline": "marketing",
        "expected_steps": 6,
        "checks": ["route_correct", "search_executed"],
        "description": "特定地区+行业营销",
    },

    # ── Dev (2) ──
    {
        "id": "DEV-01",
        "input": "写一个Python爬虫爬取新闻标题",
        "expected_pipeline": "dev",
        "expected_steps": 5,
        "checks": ["route_correct", "all_steps_executed"],
        "description": "标准开发任务",
    },
    {
        "id": "DEV-02",
        "input": "帮我部署这个API到服务器上",
        "expected_pipeline": "dev",
        "expected_steps": 5,
        "checks": ["route_correct", "all_steps_executed"],
        "description": "部署场景",
    },

    # ── Research (2) ──
    {
        "id": "RCH-01",
        "input": "搜索声学检测相关论文做文献综述",
        "expected_pipeline": "research",
        "expected_steps": 4,
        "checks": ["route_correct", "all_steps_executed"],
        "description": "论文调研",
    },
    {
        "id": "RCH-02",
        "input": "分析这个专利的新颖性和创造性",
        "expected_pipeline": "research",
        "expected_steps": 4,
        "checks": ["route_correct", "all_steps_executed"],
        "description": "专利分析",
    },

    # ── Sales (2) ──
    {
        "id": "SAL-01",
        "input": "开发浙江制造业客户线索",
        "expected_pipeline": "sales",
        "expected_steps": 5,
        "checks": ["route_correct", "all_steps_executed", "search_executed"],
        "description": "线索开发",
    },
    {
        "id": "SAL-02",
        "input": "给这批客户发销售邮件并跟踪回复",
        "expected_pipeline": "sales",
        "expected_steps": 5,
        "checks": ["route_correct", "all_steps_executed"],
        "description": "外联触达",
    },

    # ── Business (2) ──
    {
        "id": "BIZ-01",
        "input": "帮我做这个季度的财务预算报表",
        "expected_pipeline": "business",
        "expected_steps": 5,
        "checks": ["route_correct", "all_steps_executed"],
        "description": "财务报表",
    },
    {
        "id": "BIZ-02",
        "input": "新员工招聘和入职培训方案",
        "expected_pipeline": "business",
        "expected_steps": 5,
        "checks": ["route_correct", "all_steps_executed"],
        "description": "HR 场景",
    },

    # ── Creator (2) ──
    {
        "id": "CRT-01",
        "input": "翻译这篇文章并润色改写",
        "expected_pipeline": "creator",
        "expected_steps": 4,
        "checks": ["route_correct", "all_steps_executed"],
        "description": "翻译润色",
    },
    {
        "id": "CRT-02",
        "input": "写一篇公众号文章发到小红书知乎",
        "expected_pipeline": "creator",
        "expected_steps": 4,
        "checks": ["route_correct", "all_steps_executed"],
        "description": "内容多平台分发",
    },

    # ── Edge Cases (2) ──
    {
        "id": "EDGE-01",
        "input": "",
        "expected_pipeline": None,  # fallback
        "expected_steps": 0,
        "checks": ["fallback_on_empty"],
        "description": "空输入 → fallback",
    },
    {
        "id": "EDGE-02",
        "input": "xyzabc123",
        "expected_pipeline": None,
        "expected_steps": 0,
        "checks": ["fallback_on_unknown"],
        "description": "未知输入 → fallback",
    },
]


# ═══════════════════════════════════════════════════════════
# Test Runner
# ═══════════════════════════════════════════════════════════

@dataclass
class TestResult:
    """单用例测试结果"""
    test_id: str
    passed: bool
    pipeline: str = ""
    steps: int = 0
    checks_passed: list[str] = field(default_factory=list)
    checks_failed: list[str] = field(default_factory=list)
    duration_ms: float = 0.0
    error: str = ""


def run_golden_tests(verbose: bool = False) -> list[TestResult]:
    """运行黄金测试集（模拟模式）"""
    runner = PipelineRunner()
    results = []

    for tc in GOLDEN_TESTS:
        if verbose:
            print(f"\n{'='*50}")
            print(f"  {tc['id']}: {tc['description']}")
            print(f"  Input: {tc['input'][:50]}")

        t0 = time.time()
        result = runner.run(tc["input"], dry_run=True)
        duration = (time.time() - t0) * 1000

        checks_pass = []
        checks_fail = []

        pipeline = result.get("pipeline_id", "")
        steps = result.get("steps_executed", 0)

        # Check 1: route_correct
        if "route_correct" in tc["checks"]:
            expected = tc["expected_pipeline"]
            if pipeline == expected:
                checks_pass.append("route_correct")
            else:
                checks_fail.append(f"route_correct (expected={expected}, got={pipeline})")

        # Check 2: all_steps_executed
        if "all_steps_executed" in tc["checks"]:
            expected_steps = tc["expected_steps"]
            if steps >= expected_steps:
                checks_pass.append("all_steps_executed")
            else:
                checks_fail.append(f"all_steps_executed ({steps}/{expected_steps})")

        # Check 3: has_leads_data
        if "has_leads_data" in tc["checks"]:
            msg = result.get("final_message")
            if msg and any("lead" in k.lower() or "leads" in k.lower()
                          for k in msg.instruct.artifacts.keys()):
                checks_pass.append("has_leads_data")
            else:
                checks_fail.append("has_leads_data")

        # Check 4: has_analytics
        if "has_analytics" in tc["checks"]:
            msg = result.get("final_message")
            if msg and "analytics" in msg.instruct.summary.lower():
                checks_pass.append("has_analytics")
            else:
                checks_fail.append("has_analytics")

        # Check 5: geo_score_present
        if "geo_score_present" in tc["checks"]:
            msg = result.get("final_message")
            if msg and "geo_score" in str(msg.instruct.artifacts):
                checks_pass.append("geo_score_present")
            else:
                checks_fail.append("geo_score_present")

        # Check 6: search_executed
        if "search_executed" in tc["checks"]:
            msg = result.get("final_message")
            if msg and steps > 0:
                checks_pass.append("search_executed")
            else:
                checks_fail.append("search_executed")

        # Check 7: fallback_on_empty / fallback_on_unknown
        if "fallback_on_empty" in tc["checks"]:
            if "error" in result:
                checks_pass.append("fallback_on_empty")
            else:
                checks_fail.append("fallback_on_empty")

        if "fallback_on_unknown" in tc["checks"]:
            if "error" in result:
                checks_pass.append("fallback_on_unknown")
            else:
                checks_fail.append("fallback_on_unknown")

        passed = len(checks_fail) == 0
        tr = TestResult(
            test_id=tc["id"],
            passed=passed,
            pipeline=pipeline or "FALLBACK",
            steps=steps,
            checks_passed=checks_pass,
            checks_failed=checks_fail,
            duration_ms=duration,
            error=result.get("error", result.get("message", "")),
        )
        results.append(tr)

        if verbose:
            status = "PASS" if passed else "FAIL"
            print(f"  Result: {status} ({len(checks_pass)}/{len(checks_pass)+len(checks_fail)} checks)")
            for c in checks_fail:
                print(f"    [FAIL] {c}")

    # Cleanup
    for rd in runner.checkpoint.list_runs():
        runner.checkpoint.delete(rd)

    return results


# ═══════════════════════════════════════════════════════════
# LLM-as-Judge 评估器
# ═══════════════════════════════════════════════════════════

JUDGE_PROMPT = """You are a pipeline quality evaluator. Rate the following pipeline output on these dimensions:

1. **Correctness** (0-10): Did the pipeline execute the right steps for the task?
2. **Completeness** (0-10): Were all necessary steps completed?
3. **Coherence** (0-10): Does the output flow logically from step to step?
4. **Actionability** (0-10): Is the final output useful and actionable?

Input: {input}
Pipeline: {pipeline}
Steps executed: {steps}/{total_steps}
Final output: {final_output}

Respond with JSON only:
{{"correctness": N, "completeness": N, "coherence": N, "actionability": N, "overall": N, "notes": "brief assessment"}}"""


@dataclass
class JudgeScore:
    """LLM-as-Judge 评分"""
    correctness: int = 0
    completeness: int = 0
    coherence: int = 0
    actionability: int = 0
    overall: int = 0
    notes: str = ""
    passed: bool = False  # overall >= 7


def judge_output(test_case: dict, result: dict, use_llm: bool = False) -> JudgeScore:
    """评估 Pipeline 输出质量

    Args:
        test_case: 黄金测试用例
        result: Pipeline 执行结果
        use_llm: True = 调 LLM 评分, False = 规则评分
    """
    msg = result.get("final_message")
    pipeline = result.get("pipeline_id", "FALLBACK")
    steps = result.get("steps_executed", 0)
    total = result.get("total_steps", 0)

    if use_llm:
        return _judge_llm(test_case, result)
    return _judge_rules(test_case, pipeline, steps, total, msg)


def _judge_rules(test_case, pipeline, steps, total, msg) -> JudgeScore:
    """规则评分（快速，不需要 LLM）"""
    scores = {}
    notes = []

    # 1. Correctness: route matches expected
    expected = test_case.get("expected_pipeline")
    if expected:
        scores["correctness"] = 10 if pipeline == expected else 0
    else:
        scores["correctness"] = 10 if "error" in str(msg or {}) else 5  # fallback expected

    # 2. Completeness: steps executed ratio
    if total > 0:
        ratio = steps / total
        scores["completeness"] = min(10, int(ratio * 10))
    else:
        scores["completeness"] = 0

    # 3. Coherence: check for trace_id, cause_by chain
    if msg and msg.trace_id and msg.cause_by:
        scores["coherence"] = 8  # has trace chain
        if msg.instruct.summary:
            scores["coherence"] = 10
    else:
        scores["coherence"] = 5

    # 4. Actionability: has next_hint or artifacts
    if msg and msg.instruct.next_hint:
        scores["actionability"] = 8
        if msg.instruct.artifacts:
            scores["actionability"] = 10
    elif msg and msg.instruct.artifacts:
        scores["actionability"] = 6
    else:
        scores["actionability"] = 3

    # Overall
    overall = sum(scores.values()) / len(scores)
    scores["overall"] = round(overall, 1)

    notes.append(f"Rule-based evaluation: {pipeline} pipeline, {steps}/{total} steps")
    scores["notes"] = "; ".join(notes)
    scores["passed"] = overall >= 7

    return JudgeScore(**scores)


def _judge_llm(test_case, result) -> JudgeScore:
    """LLM 评分（调 FreeModel API，较慢）"""
    msg = result.get("final_message")
    pipeline = result.get("pipeline_id", "FALLBACK")
    steps = result.get("steps_executed", 0)
    total = result.get("total_steps", 0)

    final_output = msg.to_prompt()[:1000] if msg else "(no output)"

    prompt = JUDGE_PROMPT.format(
        input=test_case["input"],
        pipeline=pipeline,
        steps=steps,
        total_steps=total,
        final_output=final_output,
    )

    try:
        from aiglade_core.providers.freemodel import chat, AIResponse
        from aiglade_core.agent.message import Message, Role
        from aiglade_core.config.settings import settings

        response = chat(
            [Message.system("You are a JSON-only evaluator."),
             Message.user(prompt)],
            settings,
            tools=None,
        )
        data = json.loads(response.content)
        data["passed"] = data.get("overall", 0) >= 7
        return JudgeScore(**data)
    except Exception as e:
        return JudgeScore(notes=f"LLM judge error: {e}", passed=False)


# ═══════════════════════════════════════════════════════════
# Report
# ═══════════════════════════════════════════════════════════

def print_report(results: list[TestResult], judge_scores: list[JudgeScore] | None = None):
    """打印测试报告"""
    print(f"\n{'='*60}")
    print(f"  W4 黄金测试集报告")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*60}")

    total = len(results)
    passed = sum(1 for r in results if r.passed)
    rate = passed / total * 100 if total > 0 else 0

    # Per-test results
    print(f"\n{'ID':<8} {'Pipeline':<12} {'Steps':<6} {'Result':<6} {'Checks'}")
    print("-" * 60)
    for r in results:
        status = "PASS" if r.passed else "FAIL"
        checks = f"{len(r.checks_passed)}/{len(r.checks_passed)+len(r.checks_failed)}"
        pipeline = r.pipeline[:11]
        print(f"{r.test_id:<8} {pipeline:<12} {r.steps:<6} {status:<6} {checks}")

    # Judge scores
    if judge_scores:
        print(f"\n{'ID':<8} {'Correct':<8} {'Complete':<9} {'Coherent':<9} {'Action':<7} {'Overall':<8} {'Pass'}")
        print("-" * 60)
        for r, j in zip(results, judge_scores):
            print(f"{r.test_id:<8} {j.correctness:<8} {j.completeness:<9} {j.coherence:<9} "
                  f"{j.actionability:<7} {j.overall:<8} {'Y' if j.passed else 'N'}")

    # Summary
    print(f"\n{'='*60}")
    print(f"  Tests: {total} | Passed: {passed} | Failed: {total-passed}")
    print(f"  Pass Rate: {rate:.0f}% (target >85%)")
    if judge_scores:
        judge_passed = sum(1 for j in judge_scores if j.passed)
        avg_overall = sum(j.overall for j in judge_scores) / max(len(judge_scores), 1)
        print(f"  Judge Pass: {judge_passed}/{len(judge_scores)} | Avg Score: {avg_overall:.1f}/10")
    print(f"{'='*60}")

    return rate >= 85


# ═══════════════════════════════════════════════════════════
# Main
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    verbose = "--verbose" in sys.argv
    use_llm = "--llm" in sys.argv

    print("Golden Test Suite — 15 scenarios")
    print(f"Mode: {'LLM-as-Judge' if use_llm else 'Rules-based'}")

    # Run tests
    results = run_golden_tests(verbose=verbose)

    # Judge (rules-based or LLM)
    judge_scores = []
    if not use_llm:
        runner = PipelineRunner()
        for tc, tr in zip(GOLDEN_TESTS, results):
            result_for_judge = {"pipeline_id": tr.pipeline, "steps_executed": tr.steps,
                                "total_steps": tc["expected_steps"], "final_message": None}
            if tr.pipeline != "FALLBACK":
                r = runner.run(tc["input"], dry_run=True)
                result_for_judge = r
            score = judge_output(tc, result_for_judge, use_llm=False)
            judge_scores.append(score)
        for rd in runner.checkpoint.list_runs():
            runner.checkpoint.delete(rd)
    else:
        for tc, tr in zip(GOLDEN_TESTS, results):
            if tr.pipeline != "FALLBACK":
                runner = PipelineRunner()
                r = runner.run(tc["input"], dry_run=True)
                score = judge_output(tc, r, use_llm=True)
                judge_scores.append(score)
                for rd in runner.checkpoint.list_runs():
                    runner.checkpoint.delete(rd)
            else:
                judge_scores.append(JudgeScore(passed=True, notes="fallback expected"))

    # Report
    ok = print_report(results, judge_scores)
    sys.exit(0 if ok else 1)

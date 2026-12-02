"""GEO 内容优化工具 — 本地评分 + patentman GEO Monitor 远程生成"""

import re
import json
import os
from ..providers import http
from .base import BaseTool, ToolDefinition, ToolContext, ToolCategory

# GEO Monitor 服务地址 (patentman 服务器)
GEO_API = os.environ.get("GEO_API_URL", "http://39.107.95.134:8888")


class GeoOptimizeTool(BaseTool):
    category = ToolCategory.SEARCH

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="optimize_geo",
            description=(
                "Score and optimize content for Generative Engine Optimization (GEO). "
                "Local: 6-dimension scoring (BLUF, data, authority, structure, entity, CTA). "
                "Remote: integrated with patentman GEO Monitor for AI-optimized content generation "
                "across 8 AI engines (Qwen, Kimi, Hunyuan, Doubao, GPT-4o, Gemini, Claude, Wenxin). "
                "Use to improve email copy, landing pages, and marketing content for AI search visibility."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "content": {
                        "type": "string",
                        "description": "The content to evaluate (email body, landing page copy, etc.)",
                    },
                    "keywords": {
                        "type": "string",
                        "description": "Target keywords (e.g. '制造业 ERP 软件'). Used for entity check + GEO generate.",
                    },
                    "generate": {
                        "type": "boolean",
                        "description": "If true, also generate an AI-optimized version via patentman GEO Monitor (default false).",
                        "default": False,
                    },
                },
                "required": ["content"],
            },
        )

    def execute(
        self,
        context: ToolContext,
        content: str,
        keywords: str = "",
        generate: bool = False,
        **kwargs,
    ) -> str:
        checks = []
        score = 0
        max_score = 100

        # ── 1. BLUF 结构 (Bottom Line Up Front) — 15 分 ──
        # 前 200 字符内包含核心信息（非问候/寒暄开头）
        first_200 = content[:200].lower()
        bluf_openers = [
            r'(?:我们|本公司|本产品|该方案)',
            r'(?:提供|帮助|解决|实现|专注|致力于)',
            r'(?:hi|hello|dear|尊敬的|您好|你好)',
        ]
        has_bluf = any(re.search(p, first_200) for p in bluf_openers[:2])
        has_greeting_only = re.search(bluf_openers[2], first_200) and not has_bluf
        if has_bluf:
            score += 15
            checks.append({"item": "BLUF 结构", "pass": True, "score": 15, "note": "开头直接切入核心价值"})
        elif has_greeting_only:
            score += 5
            checks.append({"item": "BLUF 结构", "pass": False, "score": 5, "note": "开头以问候语开始，建议前移核心信息"})
        else:
            checks.append({"item": "BLUF 结构", "pass": False, "score": 0, "note": "缺少明确的开门见山结构"})

        # ── 2. 统计数据引用 — 15 分 ──
        data_patterns = [
            r'\d+%', r'\d+\.\d+%',  # 百分比
            r'\d+[万亿千百]',          # 中文数字单位
            r'\d+,\d{3}',             # 千分位
            r'\d+[倍成]',             # 倍数
            r'(?:超过|达到|增长|提升|降低|减少)\s*\d+',
        ]
        data_matches = sum(1 for p in data_patterns if re.search(p, content))
        if data_matches >= 3:
            score += 15
            checks.append({"item": "统计数据", "pass": True, "score": 15, "note": f"包含 {data_matches} 处数据引用"})
        elif data_matches >= 1:
            score += 8
            checks.append({"item": "统计数据", "pass": False, "score": 8, "note": f"仅 {data_matches} 处数据，建议增加具体数字增强可信度"})
        else:
            checks.append({"item": "统计数据", "pass": False, "score": 0, "note": "缺少统计数据引用，AI 搜索偏好有数据支撑的内容"})

        # ── 3. 权威来源 — 15 分 ──
        authority_patterns = [
            r'https?://[^\s\)）]+',   # URL
            r'(?:根据|据|参考|来源|引用).{1,30}(?:报告|研究|调查|数据|统计)',
            r'(?:[A-Z][a-z]+(?:\s[A-Z][a-z]+)?)\s*(?:University|Institute|Research|Report|Study)',
            r'(?:国家|省|市|部|局|委|院|会).{1,20}(?:发布|报告|数据|统计|认证)',
        ]
        auth_matches = sum(1 for p in authority_patterns if re.search(p, content))
        if auth_matches >= 2:
            score += 15
            checks.append({"item": "权威来源", "pass": True, "score": 15, "note": f"引用了 {auth_matches} 处权威来源"})
        elif auth_matches >= 1:
            score += 8
            checks.append({"item": "权威来源", "pass": False, "score": 8, "note": "仅 1 处引用，建议增加权威背书"})
        else:
            checks.append({"item": "权威来源", "pass": False, "score": 0, "note": "缺少权威来源引用，AI 生成内容会优先采纳高权威内容"})

        # ── 4. 结构化格式 — 15 分 ──
        struct_patterns = [
            r'^#{1,3}\s',          # Markdown 标题
            r'^\d+[\.\、\)]\s',    # 编号列表
            r'^[-*•]\s',            # 无序列表
            r'<h[1-6]',            # HTML 标题
            r'<(?:ul|ol|li)>',     # HTML 列表
        ]
        struct_lines = 0
        for line in content.split('\n'):
            if any(re.search(p, line.strip()) for p in struct_patterns):
                struct_lines += 1
        if struct_lines >= 4:
            score += 15
            checks.append({"item": "结构化格式", "pass": True, "score": 15, "note": f"{struct_lines} 处结构化元素"})
        elif struct_lines >= 1:
            score += 7
            checks.append({"item": "结构化格式", "pass": False, "score": 7, "note": f"仅 {struct_lines} 处，建议多用标题/列表组织内容"})
        else:
            checks.append({"item": "结构化格式", "pass": False, "score": 0, "note": "缺少标题/列表等结构化元素，不利于 AI 解析和引用"})

        # ── 5. 实体一致性 — 20 分 ──
        entity_score = 0
        if keywords:
            kw_list = [k.strip() for k in keywords.replace(',', ' ').split() if k.strip()]
            content_lower = content.lower()
            matched = sum(1 for k in kw_list if k.lower() in content_lower)
            if matched > 0:
                entity_score = min(20, matched * 5)
                score += entity_score
                checks.append({"item": "实体一致性", "pass": matched >= len(kw_list) // 2,
                    "score": entity_score,
                    "note": f"关键词覆盖 {matched}/{len(kw_list)}"})
            else:
                checks.append({"item": "实体一致性", "pass": False, "score": 0,
                    "note": "目标关键词未在内容中出现"})
        else:
            # 无关键词时检查内容自洽性
            entity_score = 10
            score += entity_score
            checks.append({"item": "实体一致性", "pass": True, "score": entity_score,
                "note": "未提供关键词，默认通过（建议指定关键词以获得准确评分）"})

        # ── 6. CTA (Call to Action) — 20 分 ──
        cta_patterns = [
            r'(?:立即|马上|现在|点击|访问|联系|咨询|注册|申请|试用|获取|下载|了解)',
            r'(?:扫码|添加|加微信|电话|邮件|官网|网站)',
            r'(?:call\s*to\s*action|cta|contact\s*us|get\s*started|try\s*free|sign\s*up|learn\s*more)',
        ]
        cta_matches = [p for p in cta_patterns if re.search(p, content.lower())]
        if len(cta_matches) >= 2:
            score += 20
            checks.append({"item": "CTA 明确性", "pass": True, "score": 20, "note": "有明确的行动号召"})
        elif len(cta_matches) >= 1:
            score += 10
            checks.append({"item": "CTA 明确性", "pass": False, "score": 10, "note": "有行动号召但不够突出"})
        else:
            checks.append({"item": "CTA 明确性", "pass": False, "score": 0, "note": "缺少行动号召 (CTA)，收件人不知道下一步做什么"})

        # ── 生成建议 ──
        suggestions = []
        for c in checks:
            if not c["pass"] and c["score"] < c.get("max", 15):
                suggestions.append(c["note"])

        # ── 输出 ──
        grade = "A" if score >= 85 else "B" if score >= 70 else "C" if score >= 55 else "D" if score >= 40 else "F"

        lines = [
            f"GEO Score: {score}/100 ({grade})",
            "",
            "── 检查清单 ──",
        ]
        for c in checks:
            icon = "✅" if c["pass"] else "⚠️"
            lines.append(f"  {icon} {c['item']}: +{c['score']}分 — {c['note']}")

        if suggestions:
            lines.append("")
            lines.append("── 改进建议 ──")
            for i, s in enumerate(suggestions, 1):
                lines.append(f"  [{i}] {s}")

        # ── 远程：patentman GEO Monitor 生成优化版本 ──
        if generate and keywords:
            lines.append("")
            lines.append("── AI 优化版本 (GEO Monitor) ──")
            try:
                gen_url = f"{GEO_API}/api/content/generate"
                gen_payload = json.dumps({
                    "keywords": keywords,
                    "platform": "知乎",
                    "type": 0,
                    "brand": keywords.split()[0] if keywords else "产品",
                }, ensure_ascii=False)

                import tempfile
                tmp = tempfile.NamedTemporaryFile(
                    mode="w", suffix=".json", delete=False, encoding="utf-8"
                )
                tmp.write(gen_payload)
                tmp.close()

                result = http.curl_run(
                    ["curl", "-s", "--max-time", "60", "-X", "POST",
                     "-H", "Content-Type: application/json",
                     "-d", f"@{tmp.name}", gen_url],
                    timeout=65,
                )

                if result and result.returncode == 0 and result.stdout:
                    improved = result.stdout.strip()
                    if len(improved) > 100:
                        lines.append(improved[:2000])
                        if len(improved) > 2000:
                            lines.append(f"\n... (截断，全文 {len(improved)} 字符)")
                    else:
                        lines.append("(GEO Monitor 返回为空，请稍后重试)")
                else:
                    lines.append(f"(GEO Monitor 不可用: {GEO_API})")
            except Exception as e:
                lines.append(f"(GEO Monitor 调用失败: {e})")
            finally:
                try:
                    os.unlink(tmp.name)
                except OSError:
                    pass

        return "\n".join(lines)

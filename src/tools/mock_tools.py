"""Mock 工具 — Task 01 硬编码模拟，不发起网络请求"""

import json
from pathlib import Path

from .base import BaseTool, ToolContext, ToolDefinition, ToolCategory


MOCK_COMPANIES = [
    {
        "company_name": "广州钢铁集团有限公司",
        "industry": "制造业-钢铁",
        "city": "广州",
        "province": "广东",
        "email": "info@gzsteel.com",
        "phone": "020-88888888",
        "score": 92,
        "value_tier": "A",
        "website": "https://www.gzsteel.com",
    },
    {
        "company_name": "深圳华星光电技术有限公司",
        "industry": "制造业-电子",
        "city": "深圳",
        "province": "广东",
        "email": "contact@huaxing.cn",
        "phone": "0755-66666666",
        "score": 88,
        "value_tier": "A",
        "website": "https://www.huaxing.cn",
    },
    {
        "company_name": "佛山美的集团有限公司",
        "industry": "制造业-家电",
        "city": "佛山",
        "province": "广东",
        "email": "business@midea.com",
        "phone": "0757-22222222",
        "score": 95,
        "value_tier": "A",
        "website": "https://www.midea.com",
    },
    {
        "company_name": "东莞鸿海精密工业有限公司",
        "industry": "制造业-精密加工",
        "city": "东莞",
        "province": "广东",
        "email": "sales@honghai.com",
        "phone": "0769-33333333",
        "score": 78,
        "value_tier": "B",
        "website": "",
    },
    {
        "company_name": "珠海格力电器股份有限公司",
        "industry": "制造业-家电",
        "city": "珠海",
        "province": "广东",
        "email": "info@gree.com",
        "phone": "0756-55555555",
        "score": 91,
        "value_tier": "A",
        "website": "https://www.gree.com",
    },
    {
        "company_name": "中山欧普照明股份有限公司",
        "industry": "制造业-照明",
        "city": "中山",
        "province": "广东",
        "email": "sales@opple.com",
        "phone": "0760-77777777",
        "score": 72,
        "value_tier": "B",
        "website": "https://www.opple.com",
    },
    {
        "company_name": "惠州TCL集团股份有限公司",
        "industry": "制造业-电子",
        "city": "惠州",
        "province": "广东",
        "email": "info@tcl.com",
        "phone": "0752-44444444",
        "score": 85,
        "value_tier": "A",
        "website": "https://www.tcl.com",
    },
    {
        "company_name": "江门大长江集团有限公司",
        "industry": "制造业-摩托车",
        "city": "江门",
        "province": "广东",
        "email": "sales@dachangjiang.com",
        "phone": "0750-99999999",
        "score": 65,
        "value_tier": "C",
        "website": "",
    },
]


class MockLeadsTool(BaseTool):
    """Mock search_leads — Task 01 不发起网络请求，生成模拟企业数据"""

    category = ToolCategory.SEARCH

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="search_leads",
            description=(
                "Search the enterprise leads database (mock). "
                "Returns simulated company profiles for Task 01 pipeline testing."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query for company name or industry.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max results to return (default 5, max 20).",
                        "default": 5,
                    },
                },
                "required": ["query"],
            },
        )

    def execute(
        self,
        context: ToolContext,
        query: str = "",
        limit: int = 5,
        **kwargs,
    ) -> str:
        limit = min(max(limit, 1), len(MOCK_COMPANIES))

        # 简单过滤：query 拆分为关键词，任一关键词命中即匹配
        query_lower = query.lower().strip() if query else ""
        if query_lower:
            # 中文: 按 2-gram 切词 + 完整查询
            keywords = {query_lower}
            if any('一' <= c <= '鿿' for c in query_lower):
                # 中文 2-gram 切词
                for i in range(len(query_lower) - 1):
                    keywords.add(query_lower[i:i + 2])

            def _matches(company: dict) -> bool:
                fields = " ".join([
                    company["company_name"].lower(),
                    company["industry"].lower(),
                    company["city"].lower(),
                    company["province"].lower(),
                ])
                return any(kw in fields for kw in keywords)

            filtered = [c for c in MOCK_COMPANIES if _matches(c)]
        else:
            filtered = list(MOCK_COMPANIES)

        results = filtered[:limit]

        # 写入 JSON 文件到当前 step 的 workspace
        workspace_path = Path(context.workspace)
        workspace_path.mkdir(parents=True, exist_ok=True)
        file_path = workspace_path / "leads_result.json"
        file_path.write_text(
            json.dumps(results, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        # 构建可读输出
        lines = [f"Found {len(results)} companies matching '{query}':", ""]
        for i, r in enumerate(results, 1):
            location = f"{r['province']} {r['city']}".strip()
            contact = " | ".join(filter(None, [r["email"], r["phone"], r["website"]]))
            lines.append(f"  [{i}] {r['company_name']}")
            lines.append(f"      Industry: {r['industry']} | Tier: {r['value_tier']} | Score: {r['score']}")
            lines.append(f"      Location: {location}")
            if contact:
                lines.append(f"      Contact: {contact}")
            lines.append("")

        lines.append(f"Data saved to file://leads_result.json")
        return "\n".join(lines)

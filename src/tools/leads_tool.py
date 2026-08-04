"""企业搜索工具 — 查询 314 万企业数据库（通过 101 服务器 leads API）"""

import json
import urllib.parse
import os
from ..providers import http
from .base import BaseTool, ToolDefinition, ToolContext, ToolCategory


# API 配置（可通过环境变量覆盖）
LEADS_API_BASE = os.environ.get(
    "LEADS_API_URL",
    "https://leads.leyijian.com/admin/leads/api"
)
LEADS_API_TOKEN = os.environ.get("LEADS_API_TOKEN", "warmup2026")


class LeadsTool(BaseTool):
    category = ToolCategory.SEARCH

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="search_leads",
            description=(
                "Search the enterprise leads database (3.14M Chinese companies). "
                "Returns company profiles with contact info and value scores. "
                "Use to find potential B2B customers, filter by industry, province, and value tier."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query for company name or industry (e.g. 制造业, 环保, 建筑, 电子). Supports Chinese.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max results to return (default 20, max 200).",
                        "default": 20,
                    },
                    "value_tier": {
                        "type": "string",
                        "description": "Value tier filter: A, B, C, or empty for all.",
                    },
                    "province": {
                        "type": "string",
                        "description": "Province/region filter (e.g. 广东, 浙江, 江苏). Supports partial match.",
                    },
                },
                "required": ["query"],
            },
        )

    def execute(
        self,
        context: ToolContext,
        query: str,
        limit: int = 20,
        value_tier: str = "",
        province: str = "",
        **kwargs,
    ) -> str:
        limit = min(max(limit, 1), 200)
        params = {
            "q": query,
            "pageSize": str(limit),
            "page": "1",
            "token": LEADS_API_TOKEN,
        }
        if value_tier:
            params["value_tier"] = value_tier
        if province:
            params["province"] = province

        url = f"{LEADS_API_BASE}/search?{urllib.parse.urlencode(params)}"

        try:
            result = http.curl_run(
                ["curl", "-s", "--max-time", "15", url],
                timeout=20,
            )
            if result is None:
                return "Error: curl not available (network requests blocked)"

            if result.returncode != 0:
                return (
                    f"Error: leads API unreachable.\n"
                    f"URL: {LEADS_API_BASE}\n"
                    f"Details: {result.stderr[:200] if result.stderr else 'no stderr'}"
                )

            data = json.loads(result.stdout)

            if data.get("code") != 200:
                return f"Error: leads API returned {data.get('code')}: {data.get('msg', 'unknown error')}"

            resp_data = data.get("data", {})
            rows = resp_data.get("rows", [])
            total = resp_data.get("total", 0)

            if not rows:
                return f"(no results found for '{query}' in {total} total companies)"

            lines = [
                f"Found {len(rows)} companies (from {total:,} total):",
                "",
            ]
            for i, r in enumerate(rows, 1):
                name = r.get("company_name", "N/A")
                industry = r.get("industry", "")
                city = r.get("city", "")
                province_v = r.get("province", "")
                email = r.get("email", "")
                phone = r.get("phone", "")
                score = r.get("score", 0)
                tier = r.get("value_tier", "")
                website = r.get("website", "")

                location = f"{province_v} {city}".strip()
                contact = " | ".join(filter(None, [email, phone, website]))

                lines.append(
                    f"  [{i}] {name}"
                )
                if industry:
                    lines.append(f"      Industry: {industry} | Tier: {tier} | Score: {score}")
                if location:
                    lines.append(f"      Location: {location}")
                if contact:
                    lines.append(f"      Contact: {contact}")
                lines.append("")

            return "\n".join(lines)

        except json.JSONDecodeError:
            return f"Error: invalid response from leads API\nRaw: {result.stdout[:500]}"
        except Exception as e:
            return f"Error searching leads: {e}"

"""RAG 搜索工具 — 查询本地论文/专利知识库"""

import json
from ..providers import http
from .base import BaseTool, ToolDefinition, ToolContext, ToolCategory


class SearchTool(BaseTool):
    category = ToolCategory.SEARCH

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="search_papers",
            description="Search the research paper and patent database (BM25, 663k documents). Use to find relevant academic papers, patents, and technical literature.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query in Chinese or English"},
                    "domain": {"type": "string", "description": "Filter by domain (e.g. 声学检测, 人工智能). Omit for all domains."},
                    "count": {"type": "integer", "description": "Number of results (default 5, max 20)", "default": 5},
                },
                "required": ["query"],
            },
        )

    def execute(self, context: ToolContext, query: str, domain: str = "", count: int = 5, **kwargs) -> str:
        import urllib.parse
        params = {"q": query, "n": str(min(count, 20))}
        if domain:
            params["domain"] = domain
        url = f"http://localhost:8765/search?{urllib.parse.urlencode(params)}"

        try:
            result = http.curl_run(
                ["curl", "-s", "--max-time", "10", url], timeout=15,
            )
            if result is None:
                return "Error: curl not available"
            if result.returncode != 0:
                return f"Error: RAG server not reachable (localhost:8765). Is it running?\n{result.stderr[:200]}"

            data = json.loads(result.stdout)
            results = data.get("results", [])
            if not results:
                return "(no results found)"

            lines = [f"Found {len(results)} papers:\n"]
            for i, r in enumerate(results, 1):
                title = r.get("title", "Untitled")
                score = r.get("score", 0)
                domain_val = r.get("domain", "")
                date = r.get("date", "")
                doi = r.get("doi", "")
                lines.append(
                    f"  [{i}] {title}\n"
                    f"      Score: {score:.2f} | Domain: {domain_val} | Date: {date}\n"
                    f"      DOI: {doi}"
                )
            return "\n".join(lines)

        except json.JSONDecodeError:
            return f"Error: invalid response from RAG server\n{result.stdout[:500]}"
        except Exception as e:
            return f"Error searching papers: {e}"

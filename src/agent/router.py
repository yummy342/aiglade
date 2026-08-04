"""分层路由 — Layer1 关键词/正则 → Layer3 大模型兜底

参照 IMPLEMENTATION.md §3.4:
  用户输入 → Layer 1: 关键词（<10ms，90% 场景）
    ├── 命中 → 加载 Pipeline 模板
    └── 未命中 → Layer 3: 大模型兜底
"""

from dataclasses import dataclass, field


# ── 硬编码路由表（v1 不做 YAML，直接在代码里定义）──
ROUTES: dict[str, dict] = {
    "marketing": {
        "keywords": [
            "找企业", "搜客户", "发邮件", "营销", "获客", "SEO", "GEO",
            "找客户", "客户开发", "邮件营销", "邮件预热", "leads",
            "marketing", "email", "outreach", "cold email",
        ],
        "pipeline": "marketing",
        "description": "营销获客：找企业→写邮件→SEO优化→分发→分析",
    },
    "dev": {
        "keywords": [
            "写代码", "编程", "开发", "爬虫", "脚本", "debug", "重构",
            "实现", "函数", "API", "接口", "算法", "build", "compile",
            "修复", "bug", "优化性能", "部署", "测试", "架构",
            "code", "programming", "dev",
        ],
        "pipeline": "dev",
        "description": "产品开发：需求→架构→编码→测试→部署",
    },
    "research": {
        "keywords": [
            "论文", "专利", "研究", "文献", "综述", "检索", "调研",
            "科研", "学术", "实验", "分析", "数据", "统计",
            "paper", "patent", "research", "literature",
        ],
        "pipeline": "research",
        "description": "研发创新：趋势→调研→分析→文档",
    },
    "sales": {
        "keywords": [
            "销售", "客户", "线索", "开发", "外联", "触达", "谈判",
            "成交", "签约", "合同", "CRM", "pipeline", "deal",
            "sales", "prospect", "closing", "cold call",
        ],
        "pipeline": "sales",
        "description": "销售转化：线索→外联→方案→谈判→成交",
    },
    "business": {
        "keywords": [
            "财务", "人事", "法务", "运营", "战略", "预算",
            "招聘", "培训", "合规", "供应链", "报表",
            "finance", "HR", "legal", "operations", "strategy",
        ],
        "pipeline": "business",
        "description": "企业经营：战略→财务→人事→法务→运营",
    },
    "creator": {
        "keywords": [
            "写文章", "翻译", "润色", "改写", "总结", "内容创作",
            "视频", "公众号", "小红书", "抖音", "知乎", "设计",
            "content", "writing", "video", "social media",
        ],
        "pipeline": "creator",
        "description": "内容创作：策划→创作→优化→发布",
    },
}


@dataclass
class RouteResult:
    """路由结果"""
    pipeline_id: str = ""
    confidence: float = 0.0       # 0.0-1.0
    matched_keywords: list[str] = field(default_factory=list)
    description: str = ""
    fallback: bool = False        # True = Layer3 LLM 决定


class Router:
    """分层路由器

    用法:
        router = Router()
        result = router.route("找广东制造业企业发营销邮件")
        # → RouteResult(pipeline_id="marketing", confidence=0.9, ...)
    """

    def __init__(self, routes: dict | None = None):
        self._routes = routes or ROUTES
        # 预编译关键词 → pipeline 映射
        self._keyword_map: dict[str, str] = {}
        for pipeline_id, cfg in self._routes.items():
            for kw in cfg.get("keywords", []):
                kw_lower = kw.lower()
                # 保留最长匹配
                if kw_lower not in self._keyword_map or len(kw) > len(self._keyword_map[kw_lower]):
                    self._keyword_map[kw_lower] = pipeline_id

    def route(self, user_input: str) -> RouteResult:
        """Layer1 关键词匹配路由

        返回 RouteResult。若 confidence < 0.3，caller 应走 Layer3 LLM 兜底。
        """
        input_lower = user_input.lower().strip()
        if not input_lower:
            return RouteResult(fallback=True)

        # 匹配所有命中关键词
        hits: dict[str, int] = {}  # pipeline_id → total match length
        matched_kws: list[str] = []

        for kw, pipeline_id in self._keyword_map.items():
            if kw in input_lower:
                hits[pipeline_id] = hits.get(pipeline_id, 0) + len(kw)
                matched_kws.append(kw)

        if not hits:
            return RouteResult(fallback=True)

        # 选累计匹配长度最大的 pipeline
        best = max(hits, key=hits.get)
        total_match_len = hits[best]

        # confidence = min(1.0, match_len / input_len)
        confidence = min(1.0, total_match_len / max(len(input_lower), 1))
        cfg = self._routes.get(best, {})

        return RouteResult(
            pipeline_id=best,
            confidence=round(confidence, 2),
            matched_keywords=matched_kws,
            description=cfg.get("description", ""),
            fallback=False,
        )

    def get_pipeline_steps(self, pipeline_id: str) -> list[dict]:
        """获取 Pipeline 步骤定义"""
        # 延迟导入避免循环依赖
        from ..client.workflows import WORKFLOWS

        wf = WORKFLOWS.get(pipeline_id, {})
        return wf.get("steps", [])

    def get_pipeline_tools(self, pipeline_id: str) -> list[str]:
        """获取 Pipeline 所需工具列表"""
        from ..client.workflows import WORKFLOWS

        wf = WORKFLOWS.get(pipeline_id, {})
        return wf.get("tools", [])

    @property
    def available_pipelines(self) -> list[str]:
        return list(self._routes.keys())

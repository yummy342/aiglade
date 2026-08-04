"""配置系统 — Grok Build Config 的 Python 实现

配置优先级: 环境变量 > config.toml > 默认值
使用 Python 3.11+ 标准库 tomllib，零外部依赖。
"""

import os
import sys
from pathlib import Path
from dataclasses import dataclass, field

# Python 3.11+ tomllib, 3.10 及以下用 tomli
if sys.version_info >= (3, 11):
    import tomllib
else:
    try:
        import tomli as tomllib
    except ImportError:
        tomllib = None  # type: ignore


@dataclass
class ModelConfig:
    """AI 模型配置"""
    platform: str = ""
    model: str = ""
    temperature: float = 0.7
    max_tokens: int = 4096


@dataclass
class RAGConfig:
    """RAG 搜索配置"""
    server_url: str = "http://localhost:8765"
    default_count: int = 5
    enabled: bool = True


@dataclass
class MermaidConfig:
    """Mermaid 渲染配置"""
    theme: str = "default"
    output_dir: str = "."
    exe_path: str = ""   # Rust mermaid.exe 路径，空 = 自动查找


@dataclass
class MemoryConfig:
    """记忆系统配置 — 对应 Grok Build Memory 层"""
    enabled: bool = True
    dir: str = ""              # 空 = ~/.rd-cli/memory
    sync_mcshared: bool = True  # 异步同步到 mc-shared 知识图谱


@dataclass
class MCPServerConfig:
    """单个 MCP 服务器配置"""
    url: str = ""
    auth: str = ""  # 完整 header 值，如 "Bearer sk-xxx"


@dataclass
class MCPConfig:
    """MCP 客户端配置 — 对应 Grok Build xai-grok-mcp"""
    enabled: bool = True
    servers: dict[str, dict] = field(default_factory=dict)  # name → {url, auth}


@dataclass
class WorkspaceConfig:
    """工作区配置"""
    allowed_paths: list[str] = field(default_factory=lambda: [
        "E:/wiki",
        "E:/claude carb",
        "E:/rag",
    ])
    # 隐私模式 — 工具输出(bash/read_file/search等)发送到外部 AI 的策略:
    #   "local"    = 本地模式: 所有工具输出不外发，AI 只收到元数据(行数/字节)
    #   "redacted" = 脱敏模式: 密钥/密码 pattern 替换为 [REDACTED] 后外发 (默认)
    #   "full"     = 完全模式: 原文外发 (密钥 pattern 仍强制脱敏)
    privacy_mode: str = "redacted"


@dataclass
class Settings:
    """顶层配置"""
    model: ModelConfig = field(default_factory=ModelConfig)
    rag: RAGConfig = field(default_factory=RAGConfig)
    mermaid: MermaidConfig = field(default_factory=MermaidConfig)
    workspace: WorkspaceConfig = field(default_factory=WorkspaceConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    mcp: MCPConfig = field(default_factory=MCPConfig)

    # FreeModel API
    freemodel_api: str = "https://model.leyijian.com/api/gateway"
    freemodel_key: str = ""

    @classmethod
    def from_toml(cls, path: str | None = None) -> "Settings":
        """从 TOML 文件加载配置"""
        settings = cls()
        settings.freemodel_key = os.environ.get("FREEMODEL_KEY", "")

        if path is None:
            candidates = [
                Path("config.toml"),
                Path(__file__).parent.parent.parent / "config.toml",
            ]
            for c in candidates:
                if c.exists():
                    path = str(c)
                    break

        if path and Path(path).exists() and tomllib is not None:
            with open(path, "rb") as f:
                data = tomllib.load(f)

            # 顶层字段: freemodel_api, freemodel_key
            for key in ("freemodel_api", "freemodel_key"):
                if key in data and not os.environ.get(key.upper()):
                    setattr(settings, key, data[key])

            if "model" in data:
                _apply(settings.model, data["model"])
            if "rag" in data:
                _apply(settings.rag, data["rag"])
            if "mermaid" in data:
                _apply(settings.mermaid, data["mermaid"])
            if "workspace" in data:
                _apply(settings.workspace, data["workspace"])
            if "memory" in data:
                _apply(settings.memory, data["memory"])
            if "mcp" in data:
                # MCP servers: 每个子表是服务器名 → {url, auth}
                mcp_data = data["mcp"]
                if "servers" in mcp_data:
                    settings.mcp.servers = dict(mcp_data["servers"])
                _apply(settings.mcp, {k: v for k, v in mcp_data.items() if k != "servers"})

        return settings


def _apply(obj, data: dict) -> None:
    """将 dict 安全应用到 dataclass 对象"""
    for k, v in data.items():
        if hasattr(obj, k):
            setattr(obj, k, v)


# 全局配置实例
settings = Settings.from_toml()

"""ACP 通道 — Grok Build AcpAgentChannel 的简化实现

提供请求-响应模式的 Agent 通信接口，替代直接函数调用。
"""

from dataclasses import dataclass, field


@dataclass
class AgentRequest:
    """ACP 请求"""
    method: str            # "chat" | "run_command" | "read_file" | ...
    params: dict = field(default_factory=dict)
    request_id: str = ""


@dataclass
class AgentResponse:
    """ACP 响应"""
    request_id: str = ""
    content: str = ""
    error: str = ""
    metadata: dict = field(default_factory=dict)


class AgentChannel:
    """Agent 通信通道 — 双向消息传递

    当前实现: 直接函数调用适配（与 runtime.process() 接口兼容）
    未来: 可替换为 WebSocket/stdio 传输层
    """

    def __init__(self):
        self._runtime = None   # AgentRuntime 实例（延迟注入）
        self._handlers: dict[str, callable] = {}

    def bind_runtime(self, runtime) -> None:
        """绑定 Agent 运行时实例"""
        self._runtime = runtime

    def on(self, method: str, handler: callable) -> None:
        """注册消息处理器"""
        self._handlers[method] = handler

    def send(self, request: AgentRequest) -> AgentResponse:
        """发送请求并等待响应（同步）"""
        if not self._runtime:
            return AgentResponse(
                request_id=request.request_id,
                error="runtime not bound",
            )

        method = request.method
        params = request.params

        try:
            if method == "chat":
                msg = params.get("message", "").strip()
                if not msg:
                    return AgentResponse(
                        request_id=request.request_id,
                        error="message required for chat method",
                    )
                content = self._runtime.process(msg)
                return AgentResponse(
                    request_id=request.request_id,
                    content=content,
                )
            elif method in self._handlers:
                result = self._handlers[method](params)
                return AgentResponse(
                    request_id=request.request_id,
                    content=str(result),
                )
            else:
                return AgentResponse(
                    request_id=request.request_id,
                    error=f"unknown method: {method}",
                )
        except Exception as e:
            return AgentResponse(
                request_id=request.request_id,
                error=str(e),
            )

    def close(self) -> None:
        """关闭通道"""
        self._handlers.clear()
        self._runtime = None

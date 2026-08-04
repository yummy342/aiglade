"""Pub/Sub Broker — 消息订阅与路由

W2: 将 W1 的串行直传升级为发布-订阅模式。
每个 Agent 订阅自己关注的 topic，Broker 负责消息路由。

用法:
    broker = Broker()
    broker.subscribe("content", content_agent.on_message)
    broker.publish("leads_search", message)
"""

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable

from .message import PipelineMessage

logger = logging.getLogger("Broker")

# 回调类型: (PipelineMessage, dict) -> PipelineMessage | None
Subscriber = Callable[[PipelineMessage, dict], PipelineMessage | None]


@dataclass
class TopicStats:
    """Topic 统计"""
    published: int = 0
    delivered: int = 0
    subscribers: int = 0


@dataclass
class Subscription:
    """单个订阅记录"""
    topic: str
    subscriber_id: str
    callback: Subscriber
    metadata: dict = field(default_factory=dict)


class Broker:
    """轻量级 Pub/Sub Broker

    特性:
    - Topic-based 路由 (step_id = topic)
    - 多订阅者（W2 支持并行分发）
    - Wildcard 订阅: "pipeline:*" 匹配所有 step
    - 消息历史（最近 100 条，用于 debug）
    """

    def __init__(self):
        self._subscriptions: dict[str, list[Subscription]] = defaultdict(list)
        self._history: list[dict] = []         # 最近消息
        self._max_history = 100
        self._stats: dict[str, TopicStats] = defaultdict(TopicStats)

    # ── 订阅 ──

    def subscribe(
        self,
        topic: str,
        callback: Subscriber,
        subscriber_id: str = "",
        metadata: dict | None = None,
    ) -> Subscription:
        """订阅 topic

        Args:
            topic: 订阅主题（step_id 或 "pipeline:*"）
            callback: 消息回调
            subscriber_id: 订阅者标识
            metadata: 额外元数据
        """
        sub = Subscription(
            topic=topic,
            subscriber_id=subscriber_id or f"sub_{id(callback)}",
            callback=callback,
            metadata=metadata or {},
        )
        self._subscriptions[topic].append(sub)
        self._stats[topic].subscribers = len(self._subscriptions[topic])
        logger.debug(f"Subscribe: {subscriber_id} -> '{topic}'")
        return sub

    def unsubscribe(self, topic: str, subscriber_id: str) -> bool:
        """取消订阅"""
        before = len(self._subscriptions[topic])
        self._subscriptions[topic] = [
            s for s in self._subscriptions[topic]
            if s.subscriber_id != subscriber_id
        ]
        removed = before - len(self._subscriptions[topic])
        if removed > 0:
            self._stats[topic].subscribers = len(self._subscriptions[topic])
            logger.debug(f"Unsubscribe: {subscriber_id} from '{topic}'")
        return removed > 0

    # ── 发布 ──

    def publish(
        self,
        topic: str,
        message: PipelineMessage,
        context: dict | None = None,
    ) -> list[PipelineMessage]:
        """发布消息到 topic，返回所有订阅者的响应"""
        ctx = context or {}

        # 精确匹配 + wildcard 匹配
        subscribers = list(self._subscriptions.get(topic, []))
        for wildcard_topic, subs in self._subscriptions.items():
            if wildcard_topic.endswith("*"):
                prefix = wildcard_topic[:-1]
                if topic.startswith(prefix):
                    subscribers.extend(subs)

        self._stats[topic].published += 1

        # 记录历史（即使无订阅者也记录）
        responses = []
        if subscribers:
            for sub in subscribers:
                try:
                    result = sub.callback(message, ctx)
                    if result is not None:
                        responses.append(result)
                    self._stats[topic].delivered += 1
                except Exception as e:
                    logger.error(f"Subscriber '{sub.subscriber_id}' error on '{topic}': {e}")
        else:
            logger.debug(f"No subscribers for topic '{topic}'")

        self._record(topic, message, len(subscribers), len(responses))
        return responses

    def publish_all(
        self,
        message: PipelineMessage,
        context: dict | None = None,
    ) -> dict[str, list[PipelineMessage]]:
        """广播消息到所有 topic"""
        results = {}
        for topic in list(self._subscriptions.keys()):
            if not topic.endswith("*"):
                responses = self.publish(topic, message, context)
                if responses:
                    results[topic] = responses
        return results

    # ── 历史 ──

    def _record(self, topic: str, message: PipelineMessage, subs: int, responses: int):
        """记录消息历史"""
        self._history.append({
            "topic": topic,
            "trace_id": message.trace_id,
            "cause_by": message.cause_by,
            "sent_from": message.sent_from,
            "subscribers": subs,
            "responses": responses,
        })
        if len(self._history) > self._max_history:
            self._history = self._history[-self._max_history:]

    @property
    def history(self) -> list[dict]:
        return list(self._history)

    @property
    def topics(self) -> list[str]:
        return [k for k, v in self._subscriptions.items() if v]

    def stats(self, topic: str = "") -> TopicStats | dict[str, TopicStats]:
        """获取 topic 统计"""
        if topic:
            return self._stats.get(topic, TopicStats())
        return dict(self._stats)

    def reset(self) -> None:
        """重置所有状态"""
        self._subscriptions.clear()
        self._history.clear()
        self._stats.clear()

"""多轮对话上下文验证（需网络）— 验证 Context Pack 把历史带给 stateless API"""
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from aiglade_core.__main__ import create_runtime

runtime = create_runtime()
r1 = runtime.process("我的幸运数字是 42，请记住。只回复：好的")
print("R1:", r1[:100])
r2 = runtime.process("我的幸运数字是多少？只回复数字")
print("R2:", r2[:100])
assert "42" in r2, f"多轮上下文丢失: {r2[:200]}"
print("[PASS] Context Pack 多轮上下文有效")

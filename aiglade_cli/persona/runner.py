"""headless 拟人测试：Playwright + 网关模型。"""

from __future__ import annotations

from pathlib import Path

from .core import build_messages, parse_action, summarize

SNAPSHOT_JS = r"""
() => {
  document.querySelectorAll('[data-aiglade-idx]').forEach((el) => {
    el.removeAttribute('data-aiglade-idx');
  });
  const selector = 'a,button,input,textarea,select,[role=button],[role=link]';
  const nodes = Array.from(document.querySelectorAll(selector));
  const elements = [];
  let idx = 0;
  for (const el of nodes) {
    const rect = el.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) continue;
    if (el.disabled) continue;
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') continue;
    const type = (el.type || '').toLowerCase();
    const autocomplete = (el.getAttribute('autocomplete') || '').toLowerCase();
    if (type === 'hidden') continue;
    const sensitive = type === 'password' || autocomplete.startsWith('cc-');
    const raw = el.innerText || (sensitive ? '' : el.value) ||
      el.getAttribute('aria-label') || el.placeholder || '';
    const text = String(raw).trim().replace(/\s+/g, ' ').slice(0, 80) ||
      (sensitive ? '(敏感输入框)' : '');
    if (!text && el.tagName === 'A') continue;
    el.setAttribute('data-aiglade-idx', String(idx));
    elements.push({
      idx,
      tag: el.tagName.toLowerCase(),
      type: el.type || '',
      text,
      sensitive,
      placeholder: el.placeholder || '',
      href: el.tagName === 'A' ? (el.href || '').slice(0, 120) : '',
    });
    idx += 1;
    if (elements.length >= 80) break;
  }
  return {
    url: location.href,
    title: document.title,
    text: ((document.body && document.body.innerText) || '')
      .replace(/\s+/g, ' ').slice(0, 4000),
    elements,
  };
}
"""

ACTION_JS = r"""
(action) => {
  if (action.action === 'scroll') {
    window.scrollBy(0, window.innerHeight * 0.8);
    return {ok: true};
  }
  const el = document.querySelector('[data-aiglade-idx="' + action.index + '"]');
  if (!el) return {ok: false, reason: 'element not found'};
  el.scrollIntoView({block: 'center'});
  if (action.action === 'click') {
    el.click();
    return {ok: true};
  }
  if (action.action === 'type') {
    el.focus();
    const value = String(action.text || '');
    if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') {
      const proto = el.tagName === 'TEXTAREA'
        ? window.HTMLTextAreaElement.prototype
        : window.HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
      setter.call(el, value);
      el.dispatchEvent(new Event('input', {bubbles: true}));
      el.dispatchEvent(new Event('change', {bubbles: true}));
    } else if (el.tagName === 'SELECT') {
      el.value = value;
      el.dispatchEvent(new Event('change', {bubbles: true}));
    } else {
      return {ok: false, reason: 'element is not editable'};
    }
    return {ok: true};
  }
  return {ok: false, reason: 'unknown action'};
}
"""


def run_persona(
    url: str,
    persona: str,
    goal: str,
    max_steps: int = 8,
    headless: bool = True,
    model: str | None = None,
    screenshot_dir: str | None = None,
) -> dict:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - depends on extra
        raise RuntimeError(
            "需要 Playwright：pipx install 'aiglade-cli[persona]' "
            "然后 playwright install chromium"
        ) from exc

    from aiglade_core.config.settings import settings
    from aiglade_core.providers.freemodel import chat_openai

    max_steps = max(1, min(int(max_steps), 30))
    shot_dir = Path(screenshot_dir) if screenshot_dir else None
    if shot_dir:
        shot_dir.mkdir(parents=True, exist_ok=True)

    steps: list[dict] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=headless)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        try:
            page.goto(url, wait_until="load", timeout=30000)
        except Exception as exc:
            browser.close()
            raise RuntimeError(f"打开页面失败：{exc}") from exc

        try:
            for i in range(max_steps):
                snapshot = page.evaluate(SNAPSHOT_JS)
                messages = build_messages(persona, goal, snapshot, steps)
                content = chat_openai(messages, settings, model=model).content
                action = parse_action(content)
                if not action:
                    content = chat_openai(
                        messages + [{
                            "role": "user",
                            "content": "上一条不是合法 JSON。只输出一个 JSON 对象。",
                        }],
                        settings,
                        model=model,
                    ).content
                    action = parse_action(content)
                if not action:
                    steps.append({
                        "n": i + 1,
                        "page": snapshot,
                        "action": {"action": "error",
                                   "reason": "模型输出不是合法 JSON"},
                        "result": {"ok": False,
                                   "reason": content[:300]},
                    })
                    break

                if (action["action"] in ("click", "type")
                        and not any(el["idx"] == action["index"]
                                    for el in snapshot["elements"])):
                    steps.append({
                        "n": i + 1,
                        "page": snapshot,
                        "action": {"action": "error",
                                   "reason": "index 不在页面元素里"},
                        "result": {"ok": False, "reason": "invalid index"},
                    })
                    break

                if action["action"] in ("click", "type"):
                    info = next(
                        (el for el in snapshot["elements"]
                         if el["idx"] == action["index"]), None,
                    )
                    if info and info.get("sensitive"):
                        action["sensitive"] = True

                if action["action"] == "done":
                    steps.append({
                        "n": i + 1, "page": snapshot, "action": action,
                        "result": {"ok": True},
                    })
                    break

                result = page.evaluate(ACTION_JS, action)
                page.wait_for_timeout(700)
                try:
                    page.wait_for_load_state("load", timeout=5000)
                except Exception:
                    pass
                shot = None
                if shot_dir:
                    shot = str(shot_dir / f"step-{i + 1}.jpg")
                    try:
                        page.screenshot(path=shot, type="jpeg", quality=60)
                    except Exception:
                        shot = None
                steps.append({
                    "n": i + 1,
                    "page": snapshot,
                    "action": action,
                    "result": result,
                    "shot": shot,
                })
        finally:
            browser.close()

    return {
        "url": url,
        "persona": persona,
        "goal": goal,
        "steps": steps,
        "report": summarize(persona, goal, steps),
    }

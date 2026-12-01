/* 纯逻辑，无 chrome API；Node 下也可加载测试 */
(function (root) {
  const ACTIONS = new Set(['click', 'type', 'scroll', 'done']);

  function elementLines(elements) {
    return (elements || []).map((el) => {
      const parts = [`#${el.idx}`, el.tag];
      if (el.type) parts.push(`type=${el.type}`);
      if (el.placeholder) parts.push(`placeholder="${el.placeholder}"`);
      if (el.text) parts.push(`text="${el.text}"`);
      if (el.href) parts.push(`href="${el.href}"`);
      return parts.join(' ');
    }).join('\n');
  }

  function historyLines(steps) {
    return (steps || []).slice(-6).map((step) => {
      const a = step.action || {};
      const r = step.result || {};
      return `${step.n}. ${a.action}${a.index != null ? ' #' + a.index : ''} ` +
        `${a.text ? 'text="' + a.text + '" ' : ''}` +
        `=> ${r.ok ? 'ok' : 'fail'}${r.reason ? ': ' + r.reason : ''}` +
        `${a.issue ? ' | issue: ' + a.issue : ''}`;
    }).join('\n');
  }

  function buildMessages(persona, goal, page, steps) {
    const system =
      '你是一个网页可用性测试员。你必须只输出一个 JSON 对象，不要解释。\n' +
      '可用动作：\n' +
      '{"action":"click","index":数字,"reason":"为什么点","issue":"发现的问题，可选"}\n' +
      '{"action":"type","index":数字,"text":"输入内容","reason":"为什么输入","issue":"可选"}\n' +
      '{"action":"scroll","reason":"为什么滚动"}\n' +
      '{"action":"done","reason":"结束原因","issue":"总结发现的问题，可选"}\n' +
      '规则：index 只能来自页面元素列表；不要重复无效操作；最多一步一步来。';

    const user = [
      `人设：${persona}`,
      `目标：${goal}`,
      `当前页面：${page.url}`,
      `标题：${page.title}`,
      `页面文字（截断）：${page.text}`,
      '可操作元素：',
      elementLines(page.elements) || '(无)',
      '已执行步骤：',
      historyLines(steps) || '(无)',
      '输出下一步动作 JSON：',
    ].join('\n');

    return [
      {role: 'system', content: system},
      {role: 'user', content: user},
    ];
  }

  function extractJson(text) {
    if (!text) return null;
    const fence = text.match(/```(?:json)?\s*([\s\S]*?)```/i);
    const candidate = fence ? fence[1] : text;
    const start = candidate.indexOf('{');
    if (start < 0) return null;
    let depth = 0;
    for (let i = start; i < candidate.length; i += 1) {
      if (candidate[i] === '{') depth += 1;
      else if (candidate[i] === '}') {
        depth -= 1;
        if (depth === 0) {
          try {
            return JSON.parse(candidate.slice(start, i + 1));
          } catch (e) {
            return null;
          }
        }
      }
    }
    return null;
  }

  function parseAction(text) {
    const obj = extractJson(text);
    if (!obj || typeof obj !== 'object') return null;
    const action = String(obj.action || '').toLowerCase();
    if (!ACTIONS.has(action)) return null;
    const out = {
      action,
      reason: String(obj.reason || '').slice(0, 300),
      issue: String(obj.issue || '').slice(0, 500),
    };
    if (action === 'click' || action === 'type') {
      const idx = Number(obj.index);
      if (!Number.isInteger(idx) || idx < 0) return null;
      out.index = idx;
    }
    if (action === 'type') out.text = String(obj.text || '');
    return out;
  }

  function summarize(persona, goal, steps) {
    const issues = (steps || [])
      .map((s) => (s.action && s.action.issue) || '')
      .filter(Boolean);
    return {
      persona,
      goal,
      steps: (steps || []).length,
      issues,
      finished: (steps || []).some((s) => s.action && s.action.action === 'done'),
    };
  }

  root.PersonaCore = {buildMessages, parseAction, summarize};
})(typeof globalThis !== 'undefined' ? globalThis : this);

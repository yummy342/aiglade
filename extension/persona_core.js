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

  function describeElement(desc) {
    if (!desc) return '(unknown)';
    const parts = [desc.tag || 'element'];
    if (desc.id) parts.push(`id="${desc.id}"`);
    if (desc.name) parts.push(`name="${desc.name}"`);
    if (desc.type) parts.push(`type=${desc.type}`);
    if (desc.placeholder) parts.push(`placeholder="${desc.placeholder}"`);
    if (desc.text) parts.push(`text="${desc.text}"`);
    return parts.join(' ');
  }

  function buildReplayMessages(persona, goal, step, page, steps) {
    const system =
      '你是网页回归测试员，正在按录制好的流程重放。' +
      '你必须只输出一个 JSON 对象，不要解释。\n' +
      '可用动作：\n' +
      '{"action":"perform","text":"输入内容（仅 type 步骤需要）","reason":"...","issue":"发现的问题，可选"}\n' +
      '{"action":"skip","reason":"为什么跳过","issue":"可选"}\n' +
      '{"action":"stop","reason":"为什么停止","issue":"总结问题，可选"}\n' +
      '规则：click 步骤一般 perform；type 步骤按人设改写输入内容；' +
      '如果当前页面已经没有目标元素，选择 skip 或 stop。';

    const user = [
      `人设：${persona}`,
      `目标：${goal}`,
      `录制步骤：${step.action} ${describeElement(step.desc)}` +
        (step.value ? ` 原值="${step.value}"` : ''),
      `当前页面：${page.url}`,
      `标题：${page.title}`,
      `页面文字（截断）：${page.text}`,
      '当前可操作元素：',
      elementLines(page.elements) || '(无)',
      '已执行步骤：',
      historyLines(steps) || '(无)',
      '输出本步动作 JSON：',
    ].join('\n');

    return [
      {role: 'system', content: system},
      {role: 'user', content: user},
    ];
  }

  function parseReplayAction(text) {
    const obj = extractJson(text);
    if (!obj || typeof obj !== 'object') return null;
    const action = String(obj.action || '').toLowerCase();
    if (!['perform', 'skip', 'stop'].includes(action)) return null;
    return {
      action,
      text: String(obj.text || ''),
      reason: String(obj.reason || '').slice(0, 300),
      issue: String(obj.issue || '').slice(0, 500),
    };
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

  root.PersonaCore = {
    buildMessages, parseAction, summarize,
    buildReplayMessages, parseReplayAction, describeElement,
  };
})(typeof globalThis !== 'undefined' ? globalThis : this);

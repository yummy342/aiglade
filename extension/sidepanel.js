/* Aiglade 拟人测试 side panel */
const $ = (id) => document.getElementById(id);
const DEFAULT_DAEMON = 'http://127.0.0.1:17600';

const state = {
  daemon: DEFAULT_DAEMON,
  token: '',
  running: false,
  stop: false,
  steps: [],
  report: null,
  runId: '',
  mode: 'auto',
  flow: [],
  recording: false,
  recBase: 0,
  recUrl: '',
  recTimer: null,
};

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function setStatus(text, kind = '') {
  const el = $('status');
  el.textContent = text;
  el.className = 'status ' + kind;
}

function setPairStatus() {
  const el = $('pairStatus');
  el.textContent = state.token ? '已配对' : '未配对';
  el.className = 'pill' + (state.token ? ' on' : '');
}

function setQuota(text) {
  $('quota').textContent = text || '';
}

function showTopup(url) {
  const safe = /^https:\/\//i.test(url || '')
    ? url
    : 'https://alli.website/console/';
  $('topupLink').href = safe;
  $('topup').hidden = false;
}

function hideTopup() {
  $('topup').hidden = true;
}

async function beginRun() {
  const resp = await fetch(state.daemon + '/api/persona/begin', {
    method: 'POST',
    headers: {
      'Authorization': 'Bearer ' + state.token,
      'Content-Type': 'application/json',
    },
    body: '{}',
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok || !data.ok) {
    if (data.url) showTopup(data.url);
    throw new Error(data.error || ('HTTP ' + resp.status));
  }
  hideTopup();
  state.runId = data.run_id || '';
  if (data.mode === 'trial') {
    setQuota('免费测试剩余 ' + data.free_remaining + ' 次');
  } else {
    setQuota('已登录，使用自己的额度');
  }
}

async function init() {
  const saved = await chrome.storage.local.get(
    ['daemonUrl', 'token', 'flow', 'mode'],
  );
  state.daemon = saved.daemonUrl || DEFAULT_DAEMON;
  state.token = saved.token || '';
  state.flow = Array.isArray(saved.flow) ? saved.flow : [];
  state.mode = saved.mode || 'auto';
  $('daemonUrl').value = state.daemon;
  $('mode').value = state.mode;
  setPairStatus();
  syncMode();
  await refreshTabs();
}

async function refreshTabs() {
  const select = $('targetTab');
  select.innerHTML = '';
  const tabs = await chrome.tabs.query({});
  for (const tab of tabs) {
    if (!/^https?:/.test(tab.url || '')) continue;
    const option = document.createElement('option');
    option.value = String(tab.id);
    option.textContent = tab.title || tab.url;
    select.appendChild(option);
  }
  const [active] = await chrome.tabs.query({active: true, currentWindow: true});
  if (active && [...select.options].some(
    (o) => o.value === String(active.id),
  )) {
    select.value = String(active.id);
  }
}

async function selectedTab() {
  const id = Number($('targetTab').value);
  if (!id) return null;
  try {
    return await chrome.tabs.get(id);
  } catch (e) {
    return null;
  }
}

async function pair() {
  const daemon = $('daemonUrl').value.trim().replace(/\/+$/, '');
  const code = $('pairCode').value.trim();
  if (!code) {
    setStatus('先输入 daemon 打印的配对码', 'err');
    return;
  }
  try {
    const parsed = new URL(daemon);
    if (parsed.protocol !== 'http:' ||
        !['127.0.0.1', 'localhost', '::1'].includes(parsed.hostname)) {
      throw new Error('daemon 必须是 http://127.0.0.1 或 localhost');
    }
  } catch (err) {
    setStatus('地址无效：' + err.message, 'err');
    return;
  }
  try {
    const resp = await fetch(daemon + '/api/pair', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({code}),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.token) {
      throw new Error(data.error || ('HTTP ' + resp.status));
    }
    state.daemon = daemon;
    state.token = data.token;
    await chrome.storage.local.set({daemonUrl: daemon, token: data.token});
    setPairStatus();
    setStatus('配对成功', 'ok');
  } catch (err) {
    setStatus('配对失败：' + err.message, 'err');
  }
}

async function grantCurrent() {
  try {
    const tab = await selectedTab();
    if (!tab || !/^https?:/.test(tab.url || '')) {
      setStatus('请先打开一个 http/https 页面', 'err');
      return;
    }
    const origin = new URL(tab.url).origin;
    const granted = await chrome.permissions.request({origins: [origin + '/*']});
    setStatus(granted ? ('已授权 ' + origin) : '未授权该站点', granted ? 'ok' : 'err');
  } catch (err) {
    setStatus('授权失败：' + err.message, 'err');
  }
}

async function chat(messages) {
  const resp = await fetch(state.daemon + '/api/llm/chat', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Authorization': 'Bearer ' + state.token,
      ...(state.runId ? {'X-Aiglade-Run': state.runId} : {}),
    },
    body: JSON.stringify({
      messages,
      model: ($('model').value || '').trim() || undefined,
    }),
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok || data.error) {
    if (data.url) showTopup(data.url);
    if (data.action === 'login') setQuota('登录已失效，运行 aiglade login');
    const msg = data.error && (data.error.message || data.error) || ('HTTP ' + resp.status);
    throw new Error(String(msg));
  }
  return (data.choices && data.choices[0] && data.choices[0].message &&
    data.choices[0].message.content) || '';
}

async function snapshot(tabId) {
  const [result] = await chrome.scripting.executeScript({
    target: {tabId},
    func: pageSnapshot,
  });
  return result.result;
}

async function act(tabId, action) {
  const [result] = await chrome.scripting.executeScript({
    target: {tabId},
    func: pageAction,
    args: [action],
  });
  return result.result;
}

async function replayStep(tabId, step, text) {
  const [result] = await chrome.scripting.executeScript({
    target: {tabId},
    func: pageReplay,
    args: [step, text],
  });
  return result.result;
}

/* ── 录制 ───────────────────────────────────────────────── */

async function startRecord() {
  if (state.recording) return;
  const tab = await selectedTab();
  if (!tab || !/^https?:/.test(tab.url || '')) {
    setStatus('请先打开一个 http/https 页面', 'err');
    return;
  }
  const origin = new URL(tab.url).origin;
  const allowed = await chrome.permissions.contains({origins: [origin + '/*']});
  if (!allowed) {
    setStatus('先点「授权当前站点」', 'err');
    return;
  }
  state.flow = [];
  state.recording = true;
  state.recBase = 0;
  state.recUrl = tab.url || '';
  try {
    await chrome.scripting.executeScript({
      target: {tabId: tab.id},
      func: recorderStop,
    });
  } catch (e) { /* ignore */ }
  try {
    await chrome.scripting.executeScript({
      target: {tabId: tab.id},
      func: recorderInject,
    });
  } catch (err) {
    state.recording = false;
    setStatus('录制启动失败：' + err.message, 'err');
    return;
  }
  state.recTimer = setInterval(pollRecorder, 500);
  $('recordBtn').disabled = true;
  $('recordStopBtn').disabled = false;
  setStatus('录制中…操作页面，完成后点停止');
  renderFlow();
}

async function pollRecorder() {
  if (!state.recording) return;
  const tab = await selectedTab();
  if (!tab) return;
  if (tab.url && tab.url !== state.recUrl && /^https?:/.test(tab.url)) {
    let sameDocument = false;
    try {
      const [probe] = await chrome.scripting.executeScript({
        target: {tabId: tab.id},
        func: recorderCollect,
      });
      sameDocument = !!probe.result;
    } catch (e) {
      /* 页面跳转中 */
    }
    state.recUrl = tab.url;
    if (!sameDocument) {
      state.flow.push({action: 'navigate', url: tab.url});
      state.recBase = 0;
      try {
        await chrome.scripting.executeScript({
          target: {tabId: tab.id},
          func: recorderInject,
        });
      } catch (e) {
        /* 页面还在加载，下次再注入 */
      }
    }
    renderFlow();
    return;
  }
  try {
    const [result] = await chrome.scripting.executeScript({
      target: {tabId: tab.id},
      func: recorderCollect,
    });
    const rec = result.result;
    if (!rec) {
      // 注入丢失（导航或页面替换），重试一次
      try {
        await chrome.scripting.executeScript({
          target: {tabId: tab.id},
          func: recorderInject,
        });
      } catch (e) { /* 下次再试 */ }
      return;
    }
    if (rec.steps.length > state.recBase) {
      state.flow.push(...rec.steps.slice(state.recBase));
      state.recBase = rec.steps.length;
      renderFlow();
    }
  } catch (e) {
    /* 页面跳转中 */
  }
}

async function stopRecord() {
  if (!state.recording) return;
  state.recording = false;
  if (state.recTimer) {
    clearInterval(state.recTimer);
    state.recTimer = null;
  }
  const tab = await selectedTab();
  if (tab) {
    try {
      const [result] = await chrome.scripting.executeScript({
        target: {tabId: tab.id},
        func: recorderCollect,
      });
      if (result.result) {
        state.flow.push(...result.result.steps.slice(state.recBase));
      }
      await chrome.scripting.executeScript({
        target: {tabId: tab.id},
        func: recorderStop,
      });
    } catch (e) {
      /* ignore */
    }
  }
  state.flow = dedupeFlow(state.flow);
  await chrome.storage.local.set({flow: state.flow});
  $('recordBtn').disabled = false;
  $('recordStopBtn').disabled = true;
  setStatus(`录制完成：${state.flow.length} 步`, 'ok');
  renderFlow();
}

function dedupeFlow(flow) {
  const out = [];
  for (const step of flow) {
    const prev = out[out.length - 1];
    if (step.action === 'type' && prev && prev.action === 'type' &&
        prev.desc && step.desc &&
        prev.desc.cssPath && prev.desc.cssPath === step.desc.cssPath) {
      out[out.length - 1] = step;
      continue;
    }
    out.push(step);
  }
  return out;
}

function renderFlow() {
  $('flowInfo').textContent = state.flow.length
    ? `已录制 ${state.flow.length} 步`
    : '未录制流程';
}

function syncMode() {
  state.mode = $('mode').value;
  $('recordRow').hidden = state.mode !== 'replay';
  chrome.storage.local.set({mode: state.mode});
  renderFlow();
}

async function waitLoad(tabId, timeout = 8000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    try {
      const tab = await chrome.tabs.get(tabId);
      if (tab.status === 'complete') return;
    } catch (e) {
      return;
    }
    await sleep(250);
  }
}

async function waitAfterAction(tabId, beforeUrl, timeout = 8000) {
  const start = Date.now();
  let sawLoading = false;
  while (Date.now() - start < timeout) {
    let tab;
    try {
      tab = await chrome.tabs.get(tabId);
    } catch (e) {
      return;
    }
    if (tab.status === 'loading') sawLoading = true;
    if (tab.status === 'complete' &&
        (sawLoading || tab.url !== beforeUrl || Date.now() - start > 1500)) {
      return;
    }
    await sleep(150);
  }
}

async function capture(windowId) {
  try {
    return await chrome.tabs.captureVisibleTab(windowId, {
      format: 'jpeg', quality: 55,
    });
  } catch (e) {
    return '';
  }
}

async function start(tab) {
  if (state.running) return;
  if (!state.token) throw new Error('先配对 daemon');
  const persona = $('persona').value.trim();
  const goal = $('goal').value.trim();
  if (!persona || !goal) throw new Error('填写人设和目标');
  if (!tab || !/^https?:/.test(tab.url || '')) {
    throw new Error('请先打开一个 http/https 页面');
  }
  const mode = $('mode').value;
  if (mode === 'replay' && !state.flow.length) {
    throw new Error('先录制一段流程');
  }
  state.running = true;
  state.stop = false;
  state.steps = [];
  state.report = null;
  $('startBtn').disabled = true;
  $('stopBtn').disabled = false;
  $('exportBtn').disabled = true;
  render();

  try {
    const origin = new URL(tab.url).origin;
    const allowed = await chrome.permissions.contains({
      origins: [origin + '/*'],
    });
    if (!allowed) throw new Error('先点「授权当前站点」');

    state.runId = '';
    await beginRun();

    const maxSteps = Math.max(
      1, Math.min(Number($('maxSteps').value) || 10, 30),
    );
    if (mode === 'replay') {
      await replayLoop(tab, persona, goal, maxSteps);
    } else {
      await autoLoop(tab, persona, goal, maxSteps);
    }
    if (!state.report) {
      state.report = PersonaCore.summarize(persona, goal, state.steps);
    }
    renderReport();
    setStatus(state.stop ? '已停止' : '完成', 'ok');
    $('exportBtn').disabled = false;
  } catch (err) {
    setStatus('失败：' + err.message, 'err');
  } finally {
    state.running = false;
    $('startBtn').disabled = false;
    $('stopBtn').disabled = true;
  }
}

async function autoLoop(tab, persona, goal, maxSteps) {
  let errors = 0;
  for (let i = 0; i < maxSteps && !state.stop; i += 1) {
    try {
    setStatus(`第 ${i + 1} 步：读取页面…`);
    const page = await snapshot(tab.id);
    setStatus(`第 ${i + 1} 步：模型决策…`);
    const messages = PersonaCore.buildMessages(
      persona, goal, page, state.steps,
    );
    let content = await chat(messages);
    let action = PersonaCore.parseAction(content);
    if (!action) {
      // 模型偶尔只叙述计划，强制重试一次
      content = await chat([
        ...messages,
        {role: 'user', content: '上一条不是合法 JSON。只输出一个 JSON 对象，不要解释。'},
      ]);
      action = PersonaCore.parseAction(content);
    }
    if (!action) {
      state.steps.push({
        n: i + 1,
        page: {url: page.url, title: page.title},
        action: {action: 'error', reason: '模型输出不是合法 JSON'},
        result: {ok: false, reason: content.slice(0, 300)},
        shot: '',
      });
      render();
      break;
    }
    if (action.action === 'click' || action.action === 'type') {
      const info = page.elements.find((el) => el.idx === action.index);
      if (!info) {
        state.steps.push({
          n: i + 1,
          page: {url: page.url, title: page.title},
          action: {action: 'error', reason: '模型给出的 index 不在页面元素里'},
          result: {ok: false, reason: 'invalid index'},
          shot: '',
        });
        render();
        errors += 1;
        if (errors >= 2) break;
        continue;
      }
      if (info.sensitive) action.sensitive = true;
    }
    if (action.action === 'done') {
      state.steps.push({
        n: i + 1,
        page: {url: page.url, title: page.title},
        action,
        result: {ok: true},
        shot: await capture(tab.windowId),
      });
      render();
      break;
    }
    setStatus(`第 ${i + 1} 步：${action.action} #${action.index ?? ''}`);
    const result = await act(tab.id, action);
    await waitAfterAction(tab.id, page.url);
    const shot = await capture(tab.windowId);
    state.steps.push({
      n: i + 1,
      page: {url: page.url, title: page.title},
      action,
      result,
      shot,
    });
    errors = 0;
    render();
    } catch (err) {
      errors += 1;
      state.steps.push({
        n: i + 1,
        page: {url: '', title: ''},
        action: {action: 'error', reason: err.message},
        result: {ok: false, reason: err.message},
        shot: '',
      });
      render();
      if (errors >= 2) break;
      await sleep(500);
    }
  }
}

async function replayLoop(tab, persona, goal, maxSteps) {
  const flow = state.flow.slice(0, maxSteps);
  let errors = 0;
  for (let i = 0; i < flow.length && !state.stop; i += 1) {
    const step = flow[i];
    try {
      if (step.action === 'navigate') {
        try {
          const current = await chrome.tabs.get(tab.id);
          if (step.url && current.url !== step.url) {
            await chrome.tabs.update(tab.id, {url: step.url});
            await waitLoad(tab.id);
          }
        } catch (e) { /* ignore */ }
        state.steps.push({
          n: i + 1,
          page: {url: step.url, title: ''},
          action: {action: 'navigate', reason: '打开录制页面'},
          result: {ok: true},
          shot: '',
        });
        render();
        continue;
      }
      if (step.action !== 'click' && step.action !== 'type') continue;

      setStatus(`回放 ${i + 1}/${flow.length}：${step.action}`);
      const page = await snapshot(tab.id);
      const messages = PersonaCore.buildReplayMessages(
        persona, goal, step, page, state.steps,
      );
      let content = await chat(messages);
      let action = PersonaCore.parseReplayAction(content);
      if (!action) {
        content = await chat([
          ...messages,
          {role: 'user', content: '上一条不是合法 JSON。只输出一个对象。'},
        ]);
        action = PersonaCore.parseReplayAction(content);
      }
      if (!action) {
        state.steps.push({
          n: i + 1,
          page: {url: page.url, title: page.title},
          action: {action: 'error', reason: '模型输出不是合法 JSON'},
          result: {ok: false, reason: content.slice(0, 300)},
          shot: '',
        });
        render();
        errors += 1;
        if (errors >= 2) break;
        continue;
      }
      if (action.action === 'stop') {
        state.steps.push({
          n: i + 1,
          page: {url: page.url, title: page.title},
          action: {
            action: 'done', reason: action.reason, issue: action.issue,
          },
          result: {ok: true},
          shot: await capture(tab.windowId),
        });
        render();
        break;
      }
      if (action.action === 'skip') {
        state.steps.push({
          n: i + 1,
          page: {url: page.url, title: page.title},
          action: {
            action: 'skip', reason: action.reason, issue: action.issue,
          },
          result: {ok: true},
          shot: '',
        });
        render();
        continue;
      }
      const text = action.text != null ? action.text : (step.value || '');
      const sensitive = !!(step.desc && step.desc.type === 'password');
      const result = await replayStep(tab.id, step, text);
      await waitAfterAction(tab.id, page.url);
      state.steps.push({
        n: i + 1,
        page: {url: page.url, title: page.title},
        action: {
          action: step.action, text, sensitive,
          reason: action.reason, issue: action.issue,
        },
        result,
        shot: await capture(tab.windowId),
      });
      errors = 0;
      render();
    } catch (err) {
      errors += 1;
      state.steps.push({
        n: i + 1,
        page: {url: '', title: ''},
        action: {action: 'error', reason: err.message},
        result: {ok: false, reason: err.message},
        shot: '',
      });
      render();
      if (errors >= 2) break;
      await sleep(500);
    }
  }
}

function render() {
  const box = $('steps');
  box.innerHTML = '';
  for (const step of state.steps) {
    const div = document.createElement('div');
    const ok = step.result && step.result.ok;
    div.className = 'step ' + (ok ? 'ok' : 'fail');
    const a = step.action || {};
    const head = document.createElement('div');
    head.textContent = `#${step.n} ${a.action}` +
      (a.index != null ? ` #${a.index}` : '') +
      (a.text ? ` "${a.sensitive ? '(已隐藏)' : a.text}"` : '') +
      (step.result && step.result.reason ? ` — ${step.result.reason}` : '');
    const meta = document.createElement('div');
    meta.className = 'meta';
    meta.textContent = step.page ? step.page.url : '';
    div.appendChild(head);
    div.appendChild(meta);
    if (a.issue) {
      const issue = document.createElement('div');
      issue.className = 'issue';
      issue.textContent = '问题：' + a.issue;
      div.appendChild(issue);
    }
    box.appendChild(div);
  }
  const lastShot = [...state.steps].reverse().find((s) => s.shot);
  $('shotBox').innerHTML = '';
  if (lastShot) {
    const img = document.createElement('img');
    img.src = lastShot.shot;
    $('shotBox').appendChild(img);
  }
}

function renderReport() {
  if (!state.report) {
    $('report').textContent = '—';
    return;
  }
  const r = state.report;
  const lines = [
    `人设：${r.persona}`,
    `目标：${r.goal}`,
    `步数：${r.steps}`,
  ];
  if (r.issues.length) {
    lines.push('发现的问题：');
    for (const issue of r.issues) lines.push(' - ' + issue);
  } else {
    lines.push('未记录问题。');
  }
  $('report').textContent = lines.join('\n');
}

function exportReport() {
  const r = state.report;
  if (!r) return;
  const lines = [
    `# Aiglade 拟人测试报告`,
    '',
    `- 人设：${r.persona}`,
    `- 目标：${r.goal}`,
    `- 步数：${r.steps}`,
    '',
    '## 步骤',
  ];
  for (const step of state.steps) {
    const a = step.action || {};
    lines.push(
      `${step.n}. ${a.action}` +
      (a.index != null ? ` #${a.index}` : '') +
      (a.sensitive ? ' text="(已隐藏)"'
        : (a.text ? ` text="${a.text}"` : '')) +
      (a.reason ? ` — ${a.reason}` : ''),
    );
    if (a.issue) lines.push(`   - 问题：${a.issue}`);
    if (step.result && !step.result.ok) {
      lines.push(`   - 失败：${step.result.reason || ''}`);
    }
  }
  const blob = new Blob([lines.join('\n')], {type: 'text/markdown'});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'aiglade-persona-report.md';
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/* ── 注入到页面的函数（必须自包含） ─────────────────────── */

function pageSnapshot() {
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
      el.getAttribute('aria-label') || el.getAttribute('placeholder') || '';
    const text = raw.trim().replace(/\s+/g, ' ').slice(0, 80) ||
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

function pageAction(action) {
  const el = document.querySelector(
    '[data-aiglade-idx="' + action.index + '"]',
  );
  if (action.action === 'scroll') {
    window.scrollBy(0, window.innerHeight * 0.8);
    return {ok: true};
  }
  if (!el) return {ok: false, reason: 'element not found'};
  el.scrollIntoView({block: 'center'});
  if (action.action === 'click') {
    el.click();
    return {ok: true};
  }
  if (action.action === 'type') {
    el.focus();
    const text = action.text || '';
    if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') {
      const proto = el.tagName === 'TEXTAREA'
        ? window.HTMLTextAreaElement.prototype
        : window.HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
      setter.call(el, text);
      el.dispatchEvent(new Event('input', {bubbles: true}));
      el.dispatchEvent(new Event('change', {bubbles: true}));
    } else if (el.isContentEditable) {
      el.innerText = text;
      el.dispatchEvent(new Event('input', {bubbles: true}));
    } else {
      return {ok: false, reason: 'element is not editable'};
    }
    return {ok: true};
  }
  return {ok: false, reason: 'unknown action'};
}

function pageReplay(step, text) {
  const desc = step.desc || {};
  let el = null;
  if (desc.id) el = document.getElementById(desc.id);
  if (!el && desc.name) {
    try {
      el = document.querySelector('[name="' + CSS.escape(desc.name) + '"]');
    } catch (e) { /* ignore */ }
  }
  if (!el && desc.cssPath) {
    try {
      el = document.querySelector(desc.cssPath);
    } catch (e) { /* ignore */ }
  }
  if (!el) {
    const nodes = Array.from(document.querySelectorAll(
      'a,button,input,textarea,select,[role=button],[role=link]',
    ));
    const matches = nodes.filter((node) => {
      const value = (node.innerText || node.value ||
        node.getAttribute('aria-label') || node.placeholder || '')
        .trim().replace(/\s+/g, ' ').slice(0, 80);
      return value === desc.text &&
        node.tagName.toLowerCase() === desc.tag;
    });
    if (matches.length === 1) el = matches[0];
  }
  if (!el) return {ok: false, reason: 'element not found'};
  el.scrollIntoView({block: 'center'});

  if (step.action === 'click') {
    el.click();
    return {ok: true};
  }
  if (step.action === 'type') {
    el.focus();
    const value = text != null && text !== '' ? String(text) : String(step.value || '');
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
  return {ok: false, reason: 'unsupported recorded action'};
}

function recorderInject() {
  if (window.__aigladeRec && window.__aigladeRec.active) return 'exists';
  const rec = {steps: [], active: true};
  window.__aigladeRec = rec;
  const selector = 'a,button,input,textarea,select,[role=button],[role=link]';

  function cssPath(el) {
    if (el.id) return '#' + CSS.escape(el.id);
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && parts.length < 5) {
      let part = node.tagName.toLowerCase();
      if (node.getAttribute && node.getAttribute('name')) {
        part += '[name="' + node.getAttribute('name') + '"]';
      } else if (typeof node.className === 'string' && node.className.trim()) {
        part += '.' + CSS.escape(node.className.trim().split(/\s+/)[0]);
      }
      parts.unshift(part);
      node = node.parentElement;
    }
    return parts.join(' > ');
  }

  function describe(el) {
    const type = (el.type || '').toLowerCase();
    const sensitive = type === 'password' ||
      (el.getAttribute('autocomplete') || '').toLowerCase().startsWith('cc-');
    const text = (el.innerText || (sensitive ? '' : el.value) ||
      el.getAttribute('aria-label') || el.placeholder || '')
      .trim().replace(/\s+/g, ' ').slice(0, 80);
    return {
      tag: el.tagName.toLowerCase(),
      id: el.id || '',
      name: el.getAttribute('name') || '',
      type: el.type || '',
      sensitive,
      placeholder: el.placeholder || '',
      ariaLabel: el.getAttribute('aria-label') || '',
      text,
      cssPath: cssPath(el),
    };
  }

  const onClick = (event) => {
    if (!rec.active) return;
    const el = event.target.closest(selector);
    if (!el) return;
    rec.steps.push({action: 'click', desc: describe(el), ts: Date.now()});
  };

  const onValue = (event) => {
    if (!rec.active) return;
    const el = event.target;
    if (!el || !['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName)) return;
    const isPassword = (el.type || '').toLowerCase() === 'password';
    rec.steps.push({
      action: 'type', desc: describe(el),
      value: isPassword ? '' : String(el.value || ''),
      ts: Date.now(),
    });
  };

  rec.handlers = {click: onClick, value: onValue};
  document.addEventListener('click', onClick, true);
  document.addEventListener('change', onValue, true);
  document.addEventListener('blur', onValue, true);
  return 'ok';
}

function recorderStop() {
  const rec = window.__aigladeRec;
  if (!rec) return 0;
  rec.active = false;
  const handlers = rec.handlers || {};
  try {
    document.removeEventListener('click', handlers.click, true);
    document.removeEventListener('change', handlers.value, true);
    document.removeEventListener('blur', handlers.value, true);
  } catch (e) { /* ignore */ }
  const count = rec.steps.length;
  window.__aigladeRec = null;
  return count;
}

function recorderCollect() {
  return window.__aigladeRec
    ? {steps: window.__aigladeRec.steps}
    : null;
}

/* ── 绑定 ───────────────────────────────────────────────── */

$('pairBtn').addEventListener('click', pair);
$('grantBtn').addEventListener('click', grantCurrent);
$('mode').addEventListener('change', syncMode);
$('recordBtn').addEventListener('click', startRecord);
$('recordStopBtn').addEventListener('click', stopRecord);
$('startBtn').addEventListener('click', async () => {
  try {
    const tab = await selectedTab();
    await start(tab);
  } catch (err) {
    setStatus('失败：' + err.message, 'err');
  }
});
$('stopBtn').addEventListener('click', () => {
  state.stop = true;
  setStatus('正在停止…');
});
$('exportBtn').addEventListener('click', exportReport);

init();

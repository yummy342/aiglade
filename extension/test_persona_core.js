const assert = require('assert');
require('./persona_core.js');

const C = globalThis.PersonaCore;

const click = C.parseAction('```json\n{"action":"click","index":2,"reason":"登录"}\n```');
assert.strictEqual(click.action, 'click');
assert.strictEqual(click.index, 2);

const typed = C.parseAction('{"action":"type","index":1,"text":"13800138000"}');
assert.strictEqual(typed.text, '13800138000');

const done = C.parseAction('prefix {"action":"done","issue":"找不到退款入口"} suffix');
assert.strictEqual(done.action, 'done');
assert.strictEqual(done.issue, '找不到退款入口');

assert.strictEqual(C.parseAction('not json'), null);
assert.strictEqual(C.parseAction('{"action":"click"}'), null);
assert.strictEqual(C.parseAction('{"action":"unknown"}'), null);

const messages = C.buildMessages(
  '急躁的用户', '完成注册',
  {url: 'https://x', title: 'T', text: 'hello',
   elements: [{idx: 0, tag: 'button', text: '登录'}]},
  [],
);
assert.strictEqual(messages.length, 2);
assert.ok(messages[1].content.includes('button'));
assert.ok(messages[1].content.includes('急躁的用户'));

const summary = C.summarize('p', 'g', [
  {action: {action: 'done', issue: 'bad'}, result: {ok: true}},
]);
assert.deepStrictEqual(summary.issues, ['bad']);
assert.strictEqual(summary.finished, true);

const perform = C.parseReplayAction(
  '{"action":"perform","text":"user@example.com","reason":"填写"}',
);
assert.strictEqual(perform.action, 'perform');
assert.strictEqual(perform.text, 'user@example.com');
assert.strictEqual(C.parseReplayAction('{"action":"skip","reason":"x"}').action, 'skip');
assert.strictEqual(C.parseReplayAction('{"action":"stop"}').action, 'stop');
assert.strictEqual(C.parseReplayAction('not json'), null);

const replayMsgs = C.buildReplayMessages(
  '急躁的用户', '完成注册',
  {action: 'type', desc: {tag: 'input', placeholder: '邮箱'}, value: 'a@b'},
  {url: 'https://x', title: 'T', text: 'hi', elements: []},
  [],
);
assert.ok(replayMsgs[1].content.includes('录制步骤'));
assert.ok(replayMsgs[1].content.includes('邮箱'));

console.log('persona_core ok');

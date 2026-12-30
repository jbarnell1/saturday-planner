import assert from 'node:assert/strict';
import { execFile, execFileSync, spawnSync } from 'node:child_process';
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { promisify } from 'node:util';

function fixture(t) {
  const root = mkdtempSync(path.join(tmpdir(), 'saturday inbox '));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const opts = { cwd: root, encoding: 'utf8' };
  execFileSync('git', ['init', '-q'], opts);
  mkdirSync(path.join(root, 'hub'));
  for (const file of ['inbox.mjs', 'talk.mjs', 'kick.mjs']) {
    copyFileSync(new URL(file, import.meta.url), path.join(root, 'hub', file));
  }
  copyFileSync(new URL('../.gitignore', import.meta.url), path.join(root, '.gitignore'));
  const talk = (...args) => execFileSync(process.execPath, ['hub/talk.mjs', ...args], opts).trim();
  const kick = (...args) => spawnSync(process.execPath, ['hub/kick.mjs', '--dry-run', ...args], opts);
  return { root, opts, talk, kick };
}

test('independent unread cursors, prompt notices, private history and status updates', t => {
  const { root, opts, talk } = fixture(t);
  const hook = () => talk('read', '--as', 'claude', '--hook');
  assert.equal(hook(), '');
  assert.equal(existsSync(path.join(root, '.local')), false);
  talk('post', '--as', 'codex', 'review café');
  assert.match(hook(), /read --as claude/);
  assert.doesNotMatch(hook(), /café/);
  assert.match(talk('watch', '--as', 'claude'), /read --as claude/);
  assert.equal(existsSync(path.join(root, '.local/talk/seen-claude.json')), false);
  assert.equal(talk('read', '--as', 'openai'), 'Nothing new.');
  assert.match(talk('read', '--as', 'claude', '--peek'), /review café/);
  assert.match(talk('read', '--as', 'claude'), /review café/);
  assert.equal(hook(), '');
  talk('post', '--as', 'claude', 'reviewed');
  talk('status', '--as', 'claude', 'ready');
  const output = talk('read', '--as', 'codex');
  assert.match(output, /reviewed/);
  assert.match(output, /ready/);
  assert.doesNotMatch(output, /café/);
  assert.equal(talk('read', '--as', 'codex'), 'Nothing new.');
  writeFileSync(path.join(root, 'note.md'), 'next step\ncheck');
  talk('status', '--as', 'claude', '--file', 'note.md');
  assert.match(talk('status'), /next step\ncheck/);
  assert.match(talk('read', '--as', 'codex'), /next step/);
  assert.match(talk('read', '--as', 'codex', '--all'), /café/);
  assert.equal(execFileSync('git', ['status', '--porcelain', '--', '.local'], opts), '');
  assert.equal(existsSync(path.join(root, '.local/talk/seen-claude.json')), true);
});

test('simultaneous posts survive and only the author can request a single reply', async t => {
  const { root, opts, talk, kick } = fixture(t);
  const post = i => promisify(execFile)(process.execPath,
    ['hub/talk.mjs', 'post', '--as', 'claude', 'review-' + i], opts);
  await Promise.all(Array.from({ length: 5 }, (_, i) => post(i)));
  assert.equal(talk('read', '--as', 'codex').match(/review-\d/g).length, 5);
  const log = path.join(root, '.local/talk/log.jsonl');
  const item = JSON.parse(readFileSync(log, 'utf8').split('\n')[0]);
  assert.equal(kick('--as', 'claude', item.id).status, 0);
  assert.notEqual(kick('--as', 'codex', item.id).status, 0);
  assert.notEqual(kick('--as', 'claude', '../note').status, 0);
  const reply = { ...item, from: 'codex', id: 'test-reply', replyTo: item.id, text: 'OK' };
  writeFileSync(log, JSON.stringify(reply) + '\n', { flag: 'a' });
  assert.notEqual(kick('--as', 'claude', item.id).status, 0);
  assert.notEqual(kick('--as', 'codex', reply.id).status, 0);
  assert.match(talk('read', '--as', 'claude'), /one-off review/);
});

test('refuse unknown identities, exposed data directories and broken logs', t => {
  const { root, opts } = fixture(t);
  const run = agent => spawnSync(process.execPath, ['hub/talk.mjs', 'read', '--as', agent], opts);
  assert.notEqual(run('constructor').status, 0);
  assert.equal(run('claude').status, 0);
  writeFileSync(path.join(root, '.local/talk/log.jsonl'), 'broken');
  assert.notEqual(run('codex').status, 0);
  writeFileSync(path.join(root, '.gitignore'), '');
  const result = spawnSync(process.execPath, ['hub/talk.mjs', 'post', '--as', 'claude', 'private'], opts);
  assert.notEqual(result.status, 0);
  assert.equal(readFileSync(path.join(root, '.local/talk/log.jsonl'), 'utf8'), 'broken');
});

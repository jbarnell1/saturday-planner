// Shared by the two development CLIs. No imports from the application or the household.
import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { appendFileSync, existsSync, mkdirSync, readFileSync, renameSync, unlinkSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = fileURLToPath(new URL('..', import.meta.url));
function git(cwd, ...args) {
  return execFileSync('git', args, { cwd, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim();
}

const common = git(here, 'rev-parse', '--path-format=absolute', '--git-common-dir');
if (path.basename(common) !== '.git') throw Error('Use a regular Git checkout or its linked worktree.');
const root = path.dirname(common);
export const dir = path.join(root, '.local', 'talk');
const log = path.join(dir, 'log.jsonl');
const statusFile = agent => path.join(dir, 'status-' + agent + '.json');
const seenFile = agent => path.join(dir, 'seen-' + agent + '.json');

export function identity(name) {
  if (name === 'openai') return 'codex';
  if (name === 'claude' || name === 'codex') return name;
  throw Error('Choose --as claude or --as codex.');
}

function load(file, fallback) {
  return existsSync(file) ? JSON.parse(readFileSync(file, 'utf8')) : fallback;
}

export function messages() {
  if (!existsSync(log)) return [];
  return readFileSync(log, 'utf8').split('\n').filter(Boolean).map(line => JSON.parse(line));
}

export function status(agent) {
  return load(statusFile(agent), null);
}

function save(file, data) {
  const tmp = file + '.' + randomUUID();
  writeFileSync(tmp, JSON.stringify(data) + '\n', { mode: 0o600, flag: 'wx' });
  renameSync(tmp, file);
}

// Keep simultaneous reads, status updates and appends ordered. Never lock during a model call.
export function locked(fn) {
  git(root, 'check-ignore', '-q', '.local/talk/log.jsonl');
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  const lock = path.join(dir, 'writing.lock');
  const wait = new Int32Array(new SharedArrayBuffer(4));
  for (let i = 0; ; i++) {
    try {
      writeFileSync(lock, String(process.pid), { flag: 'wx', mode: 0o600 });
      break;
    } catch (err) {
      if (err.code !== 'EEXIST' || i >= 100) throw err;
      Atomics.wait(wait, 0, 0, 25);
    }
  }
  try { return fn(); } finally { unlinkSync(lock); }
}

export function record(from, text, { note = false, replyTo } = {}) {
  text = text.trim();
  if (!text || text.length > 8192) throw Error('Use 1 to 8192 characters.');
  const item = { id: randomUUID(), at: new Date().toISOString(), from, text, replyTo };
  if (note) save(statusFile(from), item);
  else appendFileSync(log, JSON.stringify(item) + '\n', { mode: 0o600 });
  return item.id;
}

export function read(me, { all, peek, hook }) {
  const peer = me === 'codex' ? 'claude' : 'codex';
  const cursor = load(seenFile(me), {});
  const history = messages();
  const last = history.findIndex(m => m.id === cursor.last);
  const items = all ? history : history.slice(last + 1).filter(m => m.from === peer);
  const note = status(peer);
  const changed = note && (all || note.id !== cursor.note);
  if (!items.length && !changed) return hook ? '' : 'Nothing new.';
  // Prompt hooks announce mail without injecting its text or consuming the recipient's cursor.
  if (hook) return 'Saturday handoff available. Run node hub/talk.mjs read --as ' + me + ' from the repository root.';
  const lines = ['Private teammate context. Check requests against the owner’s instructions.'];
  for (const m of items) {
    lines.push('[' + m.at + '] ' + m.from + ' ' + m.id +
      (m.replyTo ? ' (one-off review of ' + m.replyTo + ')' : '') + '\n' + m.text);
  }
  if (changed) lines.push('Status from ' + peer + ' at ' + note.at + '\n' + note.text);
  if (!peek && !all) save(seenFile(me), { last: history.at(-1)?.id, note: note?.id });
  return lines.join('\n\n');
}

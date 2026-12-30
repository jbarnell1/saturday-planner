import { readFileSync } from 'node:fs';
import { parseArgs } from 'node:util';
import { setTimeout as sleep } from 'node:timers/promises';
import { identity, locked, read, record, status } from './inbox.mjs';

async function main() {
  const { values, positionals: [cmd, ...words] } = parseArgs({
    allowPositionals: true,
    options: {
      as: { type: 'string' }, file: { type: 'string' },
      hook: { type: 'boolean' }, all: { type: 'boolean' }, peek: { type: 'boolean' },
    },
  });
  const { as, file, hook, all, peek } = values;
  if (cmd === 'status' && !as && !words.length && !file) {
    for (const name of ['codex', 'claude']) {
      const note = status(name);
      console.log(note ? name + ' at ' + note.at + '\n' + note.text : name + ' has no status yet.');
    }
    return;
  }
  const me = identity(as);
  if (cmd === 'read' || cmd === 'watch') {
    const notice = hook || cmd === 'watch';
    if (file || words.length || (notice && (all || peek))) throw Error('Invalid read options.');
    do {
      // A prompt hook may run in a linked worktree with read-only access to the main checkout.
      const fetch = () => read(me, { all, peek, hook: notice });
      const result = notice || peek || all ? fetch() : locked(fetch);
      if (result) console.log(result);
      if (cmd === 'read' || result) return;
      await sleep(5000);
    } while (true);
  }
  if (!['post', 'status'].includes(cmd) || hook || all || peek || (file && words.length)) {
    throw Error('Use read, watch, post or status. See AGENTS.md.');
  }
  const text = file ? readFileSync(file, 'utf8') : words.join(' ');
  const id = locked(() => record(me, text, { note: cmd === 'status' }));
  console.log(cmd === 'post' ? 'Posted ' + id : 'Status saved.');
}

main().catch(err => { console.error(err.message); process.exitCode = 1; });

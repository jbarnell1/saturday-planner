"""Claude's memory tool, backed by the learned-notes table.

The memory tool is client-side: Claude asks for file operations under /memories and this app
runs each one, so the app decides what a "file" is. Here every learned note is one small file:

    status: active
    evidence: 4
    first_seen: 2026-11-07
    last_seen: 2026-12-05
    ---
    Outdoor plans under 45°F get turned down.

Claude may create notes and edit the ones it or the reflection job wrote. It cannot touch a
pinned note or one a person edited, cannot bring back a note a person deleted without fresh
evidence, and every write lands in the changelog with undo. `read_only` turns every write
off, which is how a request that has read web pages is kept from changing a note.
"""

from __future__ import annotations

import re

from . import learning
from .db import DB, slug
from .rules import Rules

ROOT = "/memories"
README = f"""{ROOT}/README.md (read-only)

Each file under {ROOT}/notes is one learned note about this family. The header lines are kept
by the app; write `evidence: N` to say how many events support a note. A note with fewer than
three supporting events is tentative and does not affect ranking yet. Keep notes short, plain
and about patterns, not single events. Never store addresses, secrets or anything not needed
for planning outings.
"""


class MemoryError_(Exception):
    pass


def render(note: dict) -> str:
    return (f"status: {note['status']}\nevidence: {note['evidence_count']}\n"
            f"first_seen: {note['first_seen'] or ''}\nlast_seen: {note['last_seen'] or ''}\n---\n"
            f"{note['text']}\n")


def parse(file_text: str) -> tuple[str, int | None]:
    """File text -> (note text, evidence count if the header gives one)."""
    # Header lines come first, with or without the --- line under them.
    evidence = None
    body: list[str] = []
    in_header = True
    for line in file_text.splitlines():
        stripped = line.strip()
        if in_header:
            match = re.match(r"^(status|evidence|first_seen|last_seen)\s*:\s*(.*)$", stripped, re.IGNORECASE)
            if match:
                if match.group(1).lower() == "evidence" and match.group(2).strip().isdigit():
                    evidence = int(match.group(2))
                continue
            if stripped in {"---", ""}:
                continue
            in_header = False
        if stripped:
            body.append(stripped)
    return " ".join(body), evidence


class Memory:
    def __init__(self, db: DB, rules: Rules, *, who: str = "claude", read_only: bool = False,
                 pin_new: bool = False):
        self.db = db
        self.rules = rules
        self.who = who
        self.read_only = read_only
        self.pin_new = pin_new
        self.writes: list[str] = []

    # --- entry point --------------------------------------------------------------------------

    def run(self, command: dict) -> str:
        """One memory-tool call. Returns the text for the tool result; raises MemoryError_ with
        a message Claude can act on."""
        name = command.get("command")
        handler = {
            "view": self._view, "create": self._create, "str_replace": self._str_replace,
            "insert": self._insert, "delete": self._delete, "rename": self._rename,
        }.get(name)
        if handler is None:
            raise MemoryError_(f"Unknown memory command: {name}")
        if name != "view" and self.read_only:
            raise MemoryError_("Notes are read-only in this request.")
        return handler(command)

    # --- helpers ------------------------------------------------------------------------------

    @staticmethod
    def _clean(path: str | None) -> str:
        path = (path or "").strip().rstrip("/") or ROOT
        if not path.startswith(ROOT) or ".." in path.split("/"):
            raise MemoryError_(f"Paths must stay under {ROOT}.")
        return path

    def _notes(self) -> list[dict]:
        return [n for n in self.db.notes() if n["path"]]

    def _find(self, path: str) -> dict:
        for note in self._notes():
            if note["path"] == path:
                return note
        raise MemoryError_(f"The path {path} does not exist.")

    def _writable(self, note: dict) -> None:
        if note["status"] == "pinned":
            raise MemoryError_("That note is pinned by the family and is read-only.")
        if note["edited_by"] not in learning.MACHINE:
            raise MemoryError_("A person edited that note, so it is read-only.")

    def _deleted_listing(self) -> str:
        rows = [n for n in self.db.all("SELECT * FROM notes WHERE status = 'deleted' ORDER BY deleted_at DESC")
                if n["edited_by"] not in learning.MACHINE]
        lines = [f"{ROOT}/deleted.md (read-only)", "",
                 "Notes the family deleted. Do not write them again unless new events since the",
                 "deletion support them, and then say so in the note.", ""]
        lines += [f"- {n['text']} (deleted {str(n['deleted_at'])[:10]})" for n in rows] or ["(none)"]
        return "\n".join(lines)

    # --- commands -----------------------------------------------------------------------------

    def _view(self, command: dict) -> str:
        path = self._clean(command.get("path"))
        if path in (ROOT, f"{ROOT}/notes"):
            lines = [f"Directory: {path}", f"- {ROOT}/README.md", f"- {ROOT}/deleted.md"]
            lines += [f"- {n['path']}  [{n['status']}, evidence {n['evidence_count']}]" for n in self._notes()]
            return "\n".join(lines)
        if path == f"{ROOT}/README.md":
            return README
        if path == f"{ROOT}/deleted.md":
            return self._deleted_listing()
        text = render(self._find(path))
        return "\n".join(f"{i:6d}\t{line}" for i, line in enumerate(text.splitlines(), 1))

    def _create(self, command: dict) -> str:
        path = self._clean(command.get("path"))
        text, evidence = parse(command.get("file_text") or "")
        if not text:
            raise MemoryError_("A note needs some text.")
        if len(text) > 400:
            raise MemoryError_("Keep a note under 400 characters: one pattern, plainly said.")
        if path in (ROOT, f"{ROOT}/README.md", f"{ROOT}/deleted.md", f"{ROOT}/notes"):
            raise MemoryError_("That path is reserved.")
        if any(n["path"] == path for n in self._notes()):
            raise MemoryError_(f"The file {path} already exists. Use str_replace to change it.")
        blocker = learning.blocked_by_deletion(self.db, self.rules, text=text, key=None, evidence=[])
        if blocker and not self.pin_new:
            raise MemoryError_("The family deleted a note like this one. It may only come back on "
                               "new evidence since then.")
        if not path.endswith(".md"):
            path = f"{path}.md"
        if path.count("/") < 2:
            path = f"{ROOT}/notes/{slug(text)[:40]}.md"
        learning.add_note(self.db, self.rules, text, self.who, evidence_count=evidence or 0,
                          pinned=self.pin_new, path=path)
        self.writes.append(text)
        return f"File created successfully at: {path}"

    def _rewrite(self, note: dict, new_file_text: str) -> None:
        text, evidence = parse(new_file_text)
        if not text:
            raise MemoryError_("A note needs some text.")
        learning.edit_note(self.db, self.rules, note["id"], self.who, text=text, evidence_count=evidence)
        self.writes.append(text)

    def _str_replace(self, command: dict) -> str:
        note = self._find(self._clean(command.get("path")))
        self._writable(note)
        current = render(note)
        old, new = command.get("old_str") or "", command.get("new_str") or ""
        if not old or current.count(old) != 1:
            raise MemoryError_("old_str must appear exactly once in the file.")
        self._rewrite(note, current.replace(old, new))
        return "The memory file has been edited."

    def _insert(self, command: dict) -> str:
        note = self._find(self._clean(command.get("path")))
        self._writable(note)
        lines = render(note).splitlines()
        at = int(command.get("insert_line") or 0)
        if not 0 <= at <= len(lines):
            raise MemoryError_(f"insert_line must be between 0 and {len(lines)}.")
        lines[at:at] = (command.get("insert_text") or "").splitlines()
        self._rewrite(note, "\n".join(lines) + "\n")
        return "The memory file has been edited."

    def _delete(self, command: dict) -> str:
        note = self._find(self._clean(command.get("path")))
        self._writable(note)
        learning.delete_note(self.db, note["id"], self.who)
        self.writes.append(f"deleted: {note['text']}")
        return f"Successfully deleted {note['path']}"

    def _rename(self, command: dict) -> str:
        note = self._find(self._clean(command.get("old_path")))
        self._writable(note)
        new_path = self._clean(command.get("new_path"))
        if any(n["path"] == new_path for n in self._notes()):
            raise MemoryError_(f"The destination {new_path} already exists.")
        self.db.update("notes", note["id"], path=new_path)
        return f"Successfully renamed {note['path']} to {new_path}"

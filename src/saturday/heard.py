"""Take spoken place reminders, and errands the owner said were finished, on stdin from the
host's refresh job: python -m saturday.heard

Run inside the app's container by the same local job that already reads both databases, so there
is no new network path or credential. Prints a count and never the words."""

import sys
from datetime import datetime

from pydantic import ValidationError

from .companion import HeardBatch, hear
from .config import load
from .db import DB


def main() -> int:
    settings = load()
    try:
        batch = HeardBatch.model_validate_json(sys.stdin.read(65536))
    except ValidationError:
        print("rejected")
        return 1
    if settings.demo or settings.context_owner != str(batch.owner):
        print("rejected")
        return 1
    print(hear(DB(settings.db_path), datetime.now(settings.tz), batch))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

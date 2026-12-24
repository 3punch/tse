"""Give or take the admin role. Run on the server; there is no API for this.

    python -m live.set_role ali admin
    python -m live.set_role ali user

It lives in `live/` because the Docker image does not ship `scripts/`.
"""

from __future__ import annotations

import sys

from live import user_store


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    try:
        done = user_store.set_role(argv[0], argv[1])
    except user_store.UserError as exc:
        print(exc)
        return 1
    print(f"{done['username']}: {done['role']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

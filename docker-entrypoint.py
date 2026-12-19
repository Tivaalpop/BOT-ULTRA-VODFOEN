#!/usr/bin/env python3
"""Docker / Railway entrypoint for BOT-ULTRA-VODFOEN.

Starts as root only to make sure the mounted data volume (for example /data on
Railway) is owned by the unprivileged ``botuser`` account, then drops
privileges and execs the bot so SIGTERM/SIGINT are delivered directly to it.
"""
from __future__ import annotations

import os
import pwd
import sys
from pathlib import Path

BOT_USER = "botuser"


def ensure_volume_writable(data_dir: Path, username: str = BOT_USER) -> None:
    """Fix ownership of the data volume and drop root privileges if needed."""
    if os.geteuid() != 0:
        return

    try:
        pw = pwd.getpwnam(username)
    except KeyError:
        return

    try:
        data_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"[entrypoint] WARN: cannot create {data_dir}: {exc}", file=sys.stderr, flush=True)
        return

    # A newly attached Railway/Docker volume can be root-owned; fix it and any
    # restored database/log/secret already inside it so botuser can write.
    try:
        paths = [data_dir, *data_dir.rglob("*")]
    except OSError:
        paths = [data_dir]
    for path in paths:
        try:
            os.chown(path, pw.pw_uid, pw.pw_gid, follow_symlinks=False)
        except (OSError, NotImplementedError):
            pass

    os.environ["HOME"] = pw.pw_dir
    os.initgroups(pw.pw_name, pw.pw_gid)
    os.setgid(pw.pw_gid)
    os.setuid(pw.pw_uid)


def main() -> None:
    data_dir = Path(os.environ.get("BOT_DATA_DIR") or "/data")
    ensure_volume_writable(data_dir)
    cmd = sys.argv[1:] or ["python", "bot.py"]
    os.execvp(cmd[0], cmd)


if __name__ == "__main__":
    main()

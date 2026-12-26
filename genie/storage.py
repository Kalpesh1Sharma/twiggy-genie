"""Container state invariants. No application imports before dropping privileges."""

import logging
import os
import shutil
import stat
import sys
from pathlib import Path

ROOT = Path("/state")
DB = ROOT / "twiggy.db"


def mounted(directory):
    # Bind mounts can share a device number with their parent.
    if os.path.ismount(directory):
        return True
    info = Path("/proc/self/mountinfo")
    return info.is_file() and any(
        line.split()[4] == str(directory) for line in info.read_text().splitlines()
    )


def check_mount():
    if ROOT.is_symlink() or not ROOT.is_dir() or not mounted(ROOT):
        raise RuntimeError("Persistent /state mount required")
    if os.getenv("RAILWAY_VOLUME_MOUNT_PATH", str(ROOT)) != str(ROOT):
        raise RuntimeError("Unexpected volume mount path")
    if os.getenv("DB") != str(DB):
        raise RuntimeError("Container DB must use /state/twiggy.db")
    for path in (
        DB,
        Path(str(DB) + "-wal"),
        Path(str(DB) + "-shm"),
        Path(str(DB) + "-journal"),
    ):
        if path.is_symlink() or (
            path.exists() and (not path.is_file() or path.stat().st_nlink != 1)
        ):
            raise RuntimeError("Invalid SQLite file type")


def capacity(directory):
    usage = shutil.disk_usage(directory)
    if usage.free < 50_000_000 or usage.free < usage.total * 0.1:
        logging.getLogger("uvicorn.error").warning(
            "State volume below free-space threshold. Review storage before further writes."
        )
        return False
    return True


def writable():
    check_mount()
    if (
        not os.access(ROOT, os.W_OK | os.X_OK)
        or DB.exists()
        and not os.access(DB, os.W_OK | os.R_OK)
    ):
        raise RuntimeError("State must be writable by genie")
    capacity(ROOT)


def main():
    import pwd

    account = pwd.getpwnam("genie")
    os.umask(0o077)
    check_mount()
    if os.geteuid() == 0:
        # No recursion. Only the dedicated mount and known SQLite files.
        for path in (
            ROOT,
            DB,
            Path(str(DB) + "-wal"),
            Path(str(DB) + "-shm"),
            Path(str(DB) + "-journal"),
        ):
            if path.exists():
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                try:
                    meta = os.fstat(fd)
                    if not (
                        stat.S_ISDIR(meta.st_mode)
                        if path == ROOT
                        else stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1
                    ):
                        raise RuntimeError("Unexpected state entry")
                    os.fchown(fd, account.pw_uid, account.pw_gid)
                    os.fchmod(fd, 0o700 if path == ROOT else 0o600)
                finally:
                    os.close(fd)
        os.setgroups([])
        os.setgid(account.pw_gid)
        os.setuid(account.pw_uid)
    if (
        os.geteuid() != account.pw_uid
        or os.getegid() != account.pw_gid
        or not os.geteuid()
    ):
        raise RuntimeError("Refusing to serve as an unexpected identity")
    writable()
    os.environ["HOME"] = account.pw_dir
    os.execv(
        sys.executable, [sys.executable, "-B", "-m", "genie.serve", "--host", "0.0.0.0"]
    )


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, KeyError):
        raise SystemExit(
            "State initialization failed. Check /state mount, DB and process permissions."
        ) from None

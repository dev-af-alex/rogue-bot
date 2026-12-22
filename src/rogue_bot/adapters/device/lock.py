import os

from rogue_bot.bootstrap.messages import Message


def lock_phone(path):
    from pathlib import Path

    Path(path).parent.mkdir(parents=True, exist_ok=True)
    lock = open(path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        lock.close()
        raise RuntimeError(Message("lock")) from exc
    return lock

"""Own startup resources and activate a validated session under the device lock."""

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from pathlib import Path

from rogue_bot.adapters.storage.history import replace_recording, save_recording
from rogue_bot.bootstrap.config import Options


@contextmanager
def close_on_failure(resource):
    """Keep the original failure visible even when resource cleanup also fails."""
    try:
        yield resource
    except BaseException as failure:
        try:
            resource.close()
        except Exception as cleanup:
            failure.add_note(f"Error closing {type(resource).__name__}: {cleanup}")
        raise


@contextmanager
def owned(resource):
    with close_on_failure(resource):
        yield resource
    resource.close()


def activate_run(folder: Path, options: Options, *, resume: bool, commit: Callable[[], None]):
    """Keep the previous launch files until the journal accepts this launch."""
    recording = folder / "recording.json"
    previous = recording.read_bytes() if recording.exists() else None
    with ExitStack() as rollback:
        if resume:
            for flag in (folder / "pause", folder / "stop"):
                try:
                    contents = flag.read_bytes()
                    flag.unlink()
                except FileNotFoundError:
                    continue
                rollback.callback(flag.write_bytes, contents)
        save_recording(folder, options)
        if previous is None:
            rollback.callback(recording.unlink, missing_ok=True)
        else:
            rollback.callback(replace_recording, folder, previous)
        commit()
        rollback.pop_all()

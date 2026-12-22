"""Read-only scrcpy transport and browser subscription."""

import asyncio
import logging
import secrets
import struct
from contextlib import asynccontextmanager
from pathlib import Path
from typing import NamedTuple

import anyio
from fastapi.responses import StreamingResponse

import phone
from portable import VERSION, download, is_portable, verified

SERVER = "3.3.4"
NAME = f"scrcpy-server-v{SERVER}"
URL = f"https://github.com/Genymobile/scrcpy/releases/download/v{SERVER}/{NAME}"
SHA256 = "8588238c9a5a00aa542906b6ec7e6d5541d9ffb9b5d0f6e1bc0e365e2303079e"
CONFIG = 1 << 63
KEY = 1 << 62
HEADER = struct.Struct(">QI")
viewer = asyncio.Lock()
log = logging.getLogger(__name__)


def server_path():
    if is_portable():
        path = Path.cwd() / "tools" / VERSION / NAME
        if not verified(path, SHA256):
            raise RuntimeError("Проверь комплект scrcpy в настройках.")
    else:
        path = Path(__file__).parent / "build/downloads" / NAME
        download(URL, SHA256, path)
    return path


async def adb(*args):
    process = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), 10)
        if process.returncode:
            raise OSError("ADB command failed")
        return output.decode().strip()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def connect(port, process):
    # ADB accepts TCP before the Android server starts. Wait for its dummy byte.
    async with asyncio.timeout(10):
        while process.returncode is None:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            try:
                if await reader.read(1) == b"\0":
                    return reader, writer
            except ConnectionResetError:
                pass
            except BaseException:
                writer.close()
                raise
            writer.close()
            await asyncio.sleep(0.1)
    raise OSError("scrcpy exited")


class Connection(NamedTuple):
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter


@asynccontextmanager
async def session(path, serial=None):
    executable = phone.adb_executable()
    if not executable:
        raise OSError("ADB unavailable")
    serial = serial or await adb(executable, "get-serialno")
    device = (executable, "-s", serial)
    scid = f"{secrets.randbits(31):08x}"
    remote = f"/data/local/tmp/rogue-{scid}.jar"
    port = process = writer = None
    try:
        await adb(*device, "push", str(path), remote)
        # Keep ownership of the allocated port even if the viewer disconnects
        # while ADB is creating the tunnel or the server is starting.
        with anyio.CancelScope(shield=True):
            port = int(
                await adb(*device, "forward", "tcp:0", f"localabstract:scrcpy_{scid}")
            )
            process = await asyncio.create_subprocess_exec(
                *device,
                "shell",
                f"CLASSPATH={remote}",
                "app_process",
                "/",
                "com.genymobile.scrcpy.Server",
                SERVER,
                f"scid={scid}",
                "audio=false",
                "control=false",
                "tunnel_forward=true",
                "send_device_meta=false",
                "send_codec_meta=false",
                "video_codec_options=i-frame-interval=1",
                "max_fps=20",
                "video_bit_rate=16000000",
                stdout=asyncio.subprocess.DEVNULL,
            )
            reader, writer = await connect(port, process)
        yield Connection(reader, writer)
    finally:
        with anyio.CancelScope(shield=True):
            if writer:
                writer.close()
            if process and process.returncode is None:
                try:
                    await asyncio.wait_for(process.wait(), 1)
                except TimeoutError:
                    process.kill()
                    await process.wait()
            if port:
                try:
                    await adb(*device, "forward", "--remove", f"tcp:{port}")
                except OSError:
                    log.warning("ADB disconnected during scrcpy cleanup")
            # scrcpy unlinks its jar on startup. Remove it if startup failed.
            if not writer:
                await adb(*device, "shell", "rm", "-f", remote)


async def timed_packets(reader):
    """Prefix each Annex B access unit with its length and a keyframe flag."""
    config = b""
    while True:
        async with asyncio.timeout(3):
            flags, size = HEADER.unpack(await reader.readexactly(HEADER.size))
            if not 0 < size <= 4 * 1024 * 1024:
                raise ValueError("Invalid scrcpy packet")
            data = await reader.readexactly(size)
        if flags & CONFIG:
            config = data
            continue
        if flags & KEY:
            data = config + data
        yield (flags & (KEY - 1)) / 1_000_000, struct.pack(
            ">I", len(data) | (0x80000000 if flags & KEY else 0)
        ) + data


async def stream():
    import capture
    from queue import Empty

    async with viewer:
        client = capture.Viewer()
        source = None
        try:
            serial = await adb(phone.adb_executable() or "adb", "get-serialno")
            source = capture.acquire(serial, client)
            while source.running:
                try:
                    yield await anyio.to_thread.run_sync(client.queue.get, True, 0.25)
                except Empty:
                    continue
        except (OSError, RuntimeError):
            log.warning("scrcpy stream ended", exc_info=True)
        finally:
            if source:
                with anyio.CancelScope(shield=True):
                    await anyio.to_thread.run_sync(capture.release, source, client)


def response():
    return StreamingResponse(
        stream(),
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )

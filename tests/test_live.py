import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException, Request

from rogue_bot.adapters.device import scrcpy as live
from rogue_bot.interfaces.dashboard import video


def packet(flags, data):
    return live.HEADER.pack(flags, len(data)) + data


class LiveTest(unittest.IsolatedAsyncioTestCase):
    async def test_config_joins_keyframe_and_changes_on_rotation(self):
        reader = asyncio.StreamReader()
        frames = live.timed_packets(reader)
        first = packet(live.CONFIG, b"sps") + packet(live.KEY | 120, b"idr")
        reader.feed_data(first[:3])
        asyncio.get_running_loop().call_soon(reader.feed_data, first[3:])
        self.assertEqual(await anext(frames), (0.00012, b"\x80\0\0\x06spsidr"))
        reader.feed_data(packet(150, b"p"))
        self.assertEqual(await anext(frames), (0.00015, b"\0\0\0\x01p"))
        reader.feed_data(packet(live.CONFIG, b"new") + packet(live.KEY, b"i"))
        self.assertEqual(await anext(frames), (0, b"\x80\0\0\x04newi"))
        reader.feed_eof()
        with self.assertRaises(asyncio.IncompleteReadError):
            await anext(frames)

    async def test_reject_invalid_sizes_before_reading_payload(self):
        for size in (0, 2**32 - 1):
            reader = asyncio.StreamReader()
            reader.feed_data(live.HEADER.pack(0, size))
            with self.assertRaises(ValueError):
                await anext(live.timed_packets(reader))

    async def test_only_local_dashboard_and_one_viewer(self):
        def request(origin):
            return Request(
                dict(
                    type="http",
                    scheme="http",
                    path="/live",
                    headers=[(b"host", b"localhost:8765"), (b"origin", origin)],
                )
            )

        with self.assertRaises(HTTPException) as error:
            await video(request(b"https://example.com"))
        self.assertEqual(error.exception.status_code, 403)
        from rogue_bot.interfaces.live import viewer

        async with viewer:
            with self.assertRaises(HTTPException) as error:
                await video(request(b"http://localhost:8765"))
            self.assertEqual(error.exception.status_code, 409)

    async def test_disconnect_releases_only_own_forward(self):
        process = Mock(returncode=None, wait=AsyncMock(return_value=0))
        writer = Mock()
        with (
            patch("rogue_bot.adapters.device.scrcpy.adb_executable", return_value="adb"),
            patch(
                "rogue_bot.adapters.device.scrcpy.adb", side_effect=["device", "", "1234", ""]
            ) as adb,
            patch(
                "rogue_bot.adapters.device.scrcpy.asyncio.create_subprocess_exec",
                return_value=process,
            ) as launch,
            patch("rogue_bot.adapters.device.scrcpy.connect", return_value=(Mock(), writer)),
            self.assertRaises(asyncio.CancelledError),
        ):
            async with live.session("server"):
                raise asyncio.CancelledError()
        self.assertIn("control=false", launch.call_args.args)
        self.assertIn("audio=false", launch.call_args.args)
        writer.close.assert_called_once()
        process.wait.assert_awaited_once()
        adb.assert_awaited_with("adb", "-s", "device", "forward", "--remove", "tcp:1234")

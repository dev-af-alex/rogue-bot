import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from rogue_bot.adapters.device import scrcpy


def packet(flags, data):
    return scrcpy.HEADER.pack(flags, len(data)) + data


class LiveTest(unittest.IsolatedAsyncioTestCase):
    async def test_every_packet_split_preserves_config_key_and_pts(self):
        raw = (
            packet(scrcpy.CONFIG, b"sps")
            + packet(scrcpy.KEY | 123000, b"idr")
            + packet(250000, b"p")
        )
        for split in range(1, len(raw) + 1):
            reader = asyncio.StreamReader()
            reader.feed_data(raw[:split])
            asyncio.get_running_loop().call_soon(reader.feed_data, raw[split:])
            frames = scrcpy.timed_packets(reader)
            self.assertEqual(await anext(frames), (0.123, b"\x80\0\0\x06spsidr"))
            self.assertEqual(await anext(frames), (0.25, b"\0\0\0\x01p"))
            await frames.aclose()

    async def test_config_joins_keyframe_and_changes_on_rotation(self):
        reader = asyncio.StreamReader()
        frames = scrcpy.timed_packets(reader)
        first = packet(scrcpy.CONFIG, b"sps") + packet(scrcpy.KEY | 120, b"idr")
        reader.feed_data(first[:3])
        asyncio.get_running_loop().call_soon(reader.feed_data, first[3:])
        self.assertEqual(await anext(frames), (0.00012, b"\x80\0\0\x06spsidr"))
        reader.feed_data(packet(150, b"p"))
        self.assertEqual(await anext(frames), (0.00015, b"\0\0\0\x01p"))
        reader.feed_data(packet(scrcpy.CONFIG, b"new") + packet(scrcpy.KEY, b"i"))
        self.assertEqual(await anext(frames), (0, b"\x80\0\0\x04newi"))
        reader.feed_eof()
        with self.assertRaises(asyncio.IncompleteReadError):
            await anext(frames)

    async def test_reject_invalid_sizes_before_reading_payload(self):
        for size in (0, 2**32 - 1):
            reader = asyncio.StreamReader()
            reader.feed_data(scrcpy.HEADER.pack(0, size))
            with self.assertRaises(ValueError):
                await anext(scrcpy.timed_packets(reader))

    async def test_disconnect_releases_only_own_forward(self):
        process = Mock(returncode=None, wait=AsyncMock(return_value=0))
        writer = Mock()
        with (
            patch("rogue_bot.adapters.device.scrcpy.adb_executable", return_value="adb"),
            patch("rogue_bot.adapters.device.scrcpy.adb", side_effect=["", "1234", ""]) as adb,
            patch(
                "rogue_bot.adapters.device.scrcpy.asyncio.create_subprocess_exec",
                return_value=process,
            ) as launch,
            patch("rogue_bot.adapters.device.scrcpy.connect", return_value=(Mock(), writer)),
            self.assertRaises(asyncio.CancelledError),
        ):
            async with scrcpy.session("server", "device"):
                raise asyncio.CancelledError()
        self.assertIn("control=false", launch.call_args.args)
        self.assertIn("audio=false", launch.call_args.args)
        writer.close.assert_called_once()
        process.wait.assert_awaited_once()
        adb.assert_awaited_with("adb", "-s", "device", "forward", "--remove", "tcp:1234")

    def test_emulator_packets_round_trip_to_webcodec_size(self):
        import av
        import numpy as np

        from rogue_bot.adapters.device.video import emulator_packets

        frames = Mock()
        frames.read.return_value = Mock(image=np.zeros((2772, 1272, 3), np.uint8), timestamp=2)
        packets = emulator_packets(frames)
        key = next(packets)
        self.assertEqual(int.from_bytes(key[:4], "big"), 0x80000000 | (len(key) - 4))
        decoder = av.CodecContext.create("h264", "r")
        (image,) = decoder.decode(av.Packet(key[4:]))
        self.assertEqual((image.width, image.height), (1272, 2772))
        self.assertFalse(next(packets)[0] & 128)
        frames.read.assert_called_with(2)
        packets.close()

    def test_windows_view_keeps_25_fps_and_limits_faster_sources(self):
        import sys

        import av
        import numpy as np

        from rogue_bot.adapters.device import video
        from rogue_bot.adapters.device.capture import VideoFrame
        from rogue_bot.application.manual import View

        image = np.zeros((16, 16, 3), np.uint8)
        codec = Mock()

        def encode(frame):
            output = av.Packet(b"packet")
            output.pts = frame.pts
            return [output]

        codec.encode.side_effect = encode
        with (
            patch.object(sys, "platform", "win32"),
            patch.object(video, "encoder", return_value=codec),
        ):
            for fps, expected in ((11, 11), (25, 25), (30, 30), (60, 30)):
                with self.subTest(fps=fps):
                    frames = Mock()
                    frames.read.side_effect = [
                        VideoFrame(image, i + 1, 100 + i / fps, 0) for i in range(fps)
                    ] + [EOFError()]
                    stream = video.emulator_packets(frames, View())
                    sent = []
                    with self.assertRaises(EOFError):
                        for packet_data in stream:
                            sent.append(int.from_bytes(packet_data[4:8], "big"))
                    self.assertEqual(len(sent), expected)
                    self.assertEqual(sent, sorted(set(sent)))

    def test_nvenc_failure_falls_back_and_tags_the_presented_frame(self):
        import os

        import av
        import numpy as np

        from rogue_bot.adapters.device import video
        from rogue_bot.adapters.device.capture import VideoFrame
        from rogue_bot.application.manual import View

        frame = VideoFrame(np.zeros((2772, 1272, 3), np.uint8), 47, 2, 0)
        frames = Mock()
        frames.read.return_value = frame
        view = View()
        software = video.encoder("libx264")
        with (
            patch.dict(os.environ, ROGUE_NVENC="1"),
            patch.object(video, "encoder", side_effect=[OSError(), software]) as select,
            self.assertLogs(video.log),
        ):
            key = next(video.emulator_packets(frames, view))
        self.assertEqual(
            [call.args[0] for call in select.call_args_list], ["h264_nvenc", "libx264"]
        )
        self.assertEqual(view.encoder, "x264")
        self.assertEqual(int.from_bytes(key[:4], "big"), 0x80000000 | (len(key) - 4))
        self.assertEqual(int.from_bytes(key[4:8], "big"), 47)
        (decoded,) = av.CodecContext.create("h264", "r").decode(av.Packet(key[8:]))
        self.assertEqual((decoded.width, decoded.height), (1272, 2772))

    def test_buffered_video_must_not_relabel_an_old_image_as_current(self):
        import os

        import av
        import numpy as np

        from rogue_bot.adapters.device import video
        from rogue_bot.adapters.device.capture import VideoFrame
        from rogue_bot.application.manual import View

        frames = Mock()
        image = np.zeros((2772, 1272, 3), np.uint8)
        frames.read.side_effect = [VideoFrame(image, i, i, 0) for i in (42, 43)]
        packet = av.Packet(b"packet")
        packet.pts = 0
        codec = Mock()
        codec.encode.side_effect = [[], [packet]]
        with (
            patch.dict(os.environ, ROGUE_NVENC="0"),
            patch.object(video, "encoder", return_value=codec),
        ):
            output = next(video.emulator_packets(frames, View()))
        self.assertEqual(int.from_bytes(output[4:8], "big"), 42)

    async def test_emulator_viewer_releases_only_its_reader(self):
        from contextlib import aclosing

        from rogue_bot.adapters.device import capture
        from rogue_bot.interfaces import live

        with (
            patch.object(capture, "_source", None),
            patch.object(capture, "Thread") as thread,
            patch.object(live, "defaults", return_value=Mock(capture="grpc")),
            patch.object(live, "adb", return_value="emulator-5554"),
            patch.object(live, "emulator_packets", return_value=iter([b"packet"])) as encode,
        ):
            thread.return_value.ident = 1
            source = capture.acquire("emulator-5554", mode="grpc")
            async with aclosing(live.stream()) as stream:
                self.assertEqual(await anext(stream), b"packet")
                encode.assert_called_once_with(source.frames)
                self.assertEqual(source.readers, 2)
            self.assertEqual(source.readers, 1)
            self.assertTrue(source.running)
            capture.release(source)
            self.assertFalse(source.running)

    async def test_detach_failure_still_releases_source(self):
        from rogue_bot.adapters.device import capture
        from rogue_bot.application.manual import View
        from rogue_bot.interfaces import live

        control = Mock()
        control.detach.side_effect = RuntimeError("detach")
        view = View()
        with (
            patch.object(capture, "_source", None),
            patch.object(capture, "Thread"),
            patch.object(live, "defaults", return_value=Mock(capture="grpc")),
            patch.object(live, "adb", return_value="emulator-5554"),
            patch.object(live, "emulator_packets", return_value=iter([b"packet"])),
        ):
            stream = live.stream(control, view)
            self.assertEqual(await anext(stream), b"packet")
            with self.assertRaisesRegex(RuntimeError, "detach"):
                await stream.aclose()
            control.detach.assert_called_once_with(view)
            self.assertIsNone(capture._source)

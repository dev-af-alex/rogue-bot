import asyncio
import time
import unittest
from contextlib import ExitStack, asynccontextmanager
from unittest.mock import AsyncMock, Mock, patch

from rogue_bot.adapters.device import capture
from rogue_bot.adapters.device.capture import FrameBuffer, Viewer, game_image
from rogue_bot.adapters.device.phone import Phone


class BufferTest(unittest.TestCase):
    def setUp(self):
        self.frames = FrameBuffer()

    def test_failed_producer_start_releases_shared_slot(self):
        with patch.object(capture, "_source", None), patch.object(capture, "Thread") as thread:
            thread.return_value.ident = None
            thread.return_value.start.side_effect = RuntimeError("thread unavailable")
            with self.assertRaisesRegex(RuntimeError, "thread unavailable"):
                capture.acquire("a")
            self.assertIsNone(capture._source)

    def test_subscription_on_retired_source_cannot_stop_next_producer(self):
        with (
            patch.object(capture, "_source", None),
            patch.object(capture, "Thread"),
            ExitStack() as stack,
        ):
            with capture.subscription("a", mode="grpc") as first:
                capture.retire(first)
                replacement = stack.enter_context(capture.subscription("a", mode="grpc"))
            self.assertIs(capture._source, replacement)
            self.assertTrue(replacement.running)
            self.assertEqual(replacement.readers, 1)

    def test_failed_channel_close_still_joins_thread_and_releases_slot(self):
        for retire in (True, False):
            with (
                self.subTest(retire=retire),
                patch.object(capture, "_source", None),
                patch.object(capture, "Thread"),
            ):
                with self.assertRaisesRegex(OSError, "channel unavailable"):
                    with capture.subscription("a", mode="grpc") as source:
                        source.channel = Mock()
                        source.channel.close.side_effect = OSError("channel unavailable")
                        if retire:
                            capture.retire(source)
                self.assertIsNone(capture._source)
                source.thread.join.assert_called_once()

    def test_second_viewer_cannot_replace_or_release_first(self):
        with patch.object(capture, "_source", None), patch.object(capture, "Thread"):
            first, second = Viewer(), Viewer()
            with capture.subscription("a", first) as source:
                with self.assertRaises(RuntimeError):
                    capture.acquire("a", second)
                capture.release(source, second)
                self.assertIs(source.viewer, first)
            self.assertIsNone(capture._source)

    def test_stream_read_failure_can_be_closed_twice_then_reopened(self):
        with (
            patch("rogue_bot.adapters.device.phone.adb_executable", return_value="adb"),
            patch("rogue_bot.adapters.device.phone.subprocess.check_output", return_value="a"),
            patch.object(capture, "_source", None),
            patch.object(capture, "Thread"),
            patch.object(
                FrameBuffer,
                "read",
                side_effect=[
                    RuntimeError("disconnected"),
                    Mock(image="frame", timestamp=time.monotonic()),
                ],
            ),
        ):
            phone = Phone("grpc")
            phone.verify = Mock()
            with self.assertRaises(RuntimeError):
                phone.frame()
            phone.cast_latency = 0.090
            phone.close()
            phone.close()
            self.assertIsNone(phone.cast_latency)
            self.assertIsNone(capture._source)
            self.assertEqual(phone.frame(), "frame")
            phone.close()
            self.assertIsNone(capture._source)

    def test_latest_only_and_strictly_newer_than_request(self):
        now = time.monotonic()
        self.frames.publish("old", now - 0.1)
        self.frames.publish("new", now)
        current = self.frames.read(now - 0.05, 0)
        self.assertEqual((current.image, current.sequence), ("new", 2))
        self.frames.guard(current)
        with self.assertRaises(RuntimeError):
            self.frames.read(now, 0)

    def test_lost_or_delayed_frames_cannot_authorize_input(self):
        now = time.monotonic()
        self.frames.publish("delayed", now - 1)
        with self.assertRaises(RuntimeError):
            self.frames.read(now - 2, 0)
        with self.assertRaises(RuntimeError):
            self.frames.guard(self.frames.latest)
        self.frames.publish("current", now)
        before = self.frames.latest
        self.frames.reset()
        self.frames.publish("reconnected", now)
        with self.assertRaises(RuntimeError):
            self.frames.guard(before)
        self.frames.reset("disconnected")
        with self.assertRaisesRegex(RuntimeError, "disconnected"):
            self.frames.read(0, 0)

    def test_mmap_overwrite_never_restores_a_decision_or_hides_a_reset(self):
        frames = FrameBuffer("grpc-mmap")
        frames.publish("original", time.monotonic())
        original = frames.latest
        assert original is not None
        frames.reset(overwritten=True)
        frames.publish("fresh", time.monotonic())
        self.assertTrue(frames.only_overwrites_since(original.generation, frames.latest))
        with self.assertRaises(RuntimeError):
            frames.guard(original)
        frames.reset()
        frames.reset(overwritten=True)
        frames.publish("restarted", time.monotonic())
        self.assertFalse(frames.only_overwrites_since(original.generation, frames.latest))

    def test_reject_rotation_or_downscaling(self):
        for size in [(2768, 1272), (544, 1184), (1272, 2700)]:
            with self.assertRaises(RuntimeError):
                game_image(Mock(width=size[0], height=size[1]))

    def test_slow_viewer_waits_for_next_key(self):
        client = Viewer()
        delta, key = b"\x00p", b"\x80i"
        client.send(delta)
        self.assertTrue(client.queue.empty())
        client.send(key)
        for _ in range(50):
            client.send(delta)
        self.assertTrue(client.queue.full())
        while not client.queue.empty():
            client.queue.get_nowait()
        client.send(delta)
        client.send(key)
        self.assertEqual(client.queue.get_nowait(), key)

    def test_full_viewer_queue_never_blocks_new_bot_generation(self):
        client = Viewer()
        self.frames.publish("old", time.monotonic())
        old = self.frames.latest
        for seq in range(14):
            client.send(bytes([128 if seq in (0, 13) else 0, seq]))
        self.assertTrue(client.wait_key)
        self.assertTrue(client.queue.full())
        self.frames.reset()
        self.frames.publish("new", time.monotonic())
        with self.assertRaises(capture.StaleFrame):
            self.frames.guard(old)
        self.frames.guard(self.frames.latest)
        tail = []
        while not client.queue.empty():
            tail.append(client.queue.get_nowait()[1])
        self.assertLessEqual(len(tail), 12)
        self.assertEqual(tail, sorted(tail))
        client.send(bytes([0, 14]))
        client.send(bytes([128, 15]))
        self.assertEqual(client.queue.get_nowait(), bytes([128, 15]))
        self.assertTrue(client.queue.empty())

    def test_single_owner_for_bot_and_viewer_in_either_order(self):
        for first, second in [(None, Viewer()), (Viewer(), None)]:
            with (
                patch("rogue_bot.adapters.device.capture.Thread") as thread,
                patch("rogue_bot.adapters.device.capture._source", None),
            ):
                thread.return_value.ident = None
                src = capture.acquire("a", first)
                thread.return_value.ident = 42
                self.assertIs(src, capture.acquire("a", second))
                with self.assertRaises(RuntimeError):
                    capture.acquire("b")
                thread.return_value.start.assert_called_once()
                capture.release(src, first)
                self.assertTrue(src.running)
                capture.release(src, second)
                self.assertFalse(src.running)
                self.assertIsNone(capture._source)

    def test_phone_only_uses_adb_screenshots_when_selected(self):
        with (
            patch("rogue_bot.adapters.device.phone.adb_executable", return_value="adb"),
            patch("rogue_bot.adapters.device.phone.subprocess.check_output", return_value="a"),
        ):
            p = Phone("scrcpy")
            p.verify = Mock()
            p.adb = Mock()
            p.source = Mock(frames=self.frames)
            p.screenshot = Mock()
            with patch("rogue_bot.adapters.device.phone.time.monotonic", return_value=10):
                self.frames.publish("image", 10.01)
                self.assertEqual(p.frame(), "image")
                p.tap((1, 2), False)
                self.assertGreater(p.after_input, 10)
                with self.assertRaises(RuntimeError):
                    p.scroll_chapters("later")
                p.adb.assert_called_once_with("shell", "input", "tap", "4", "8")
                p.screenshot.assert_not_called()
            other = Phone("adb")
            other.verify = Mock()
            other.screenshot = Mock(return_value="adb")
            self.assertEqual(other.frame(), "adb")


class ReconnectTest(unittest.IsolatedAsyncioTestCase):
    async def test_disconnect_restarts_same_device_and_invalidates_old_frame(self):
        source = capture.Source("device")
        source.frames.publish("first", time.monotonic())
        serials = []

        @asynccontextmanager
        async def session(path, serial):
            serials.append(serial)
            yield Mock()

        async def packets(reader):
            if len(serials) == 1:
                raise EOFError()
            self.assertIsNone(source.frames.latest)
            source.running = False
            yield 1, b""

        with (
            patch("rogue_bot.adapters.device.scrcpy.server_path", return_value="server"),
            patch("rogue_bot.adapters.device.scrcpy.session", session),
            patch("rogue_bot.adapters.device.scrcpy.timed_packets", packets),
            patch("rogue_bot.adapters.device.capture.asyncio.sleep", new_callable=AsyncMock),
            self.assertLogs("rogue_bot.adapters.device.capture"),
        ):
            await asyncio.wait_for(source.produce(), 1)
        self.assertEqual(serials, ["device", "device"])

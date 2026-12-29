import mmap
import os
import tempfile
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import grpc

from rogue_bot.adapters.device import capture, emulator
from rogue_bot.adapters.device.phone import Phone
from rogue_bot.adapters.device.screenshot_pb2 import Image, ImageFormat


class EmulatorTest(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows named mappings")
    def test_windows_emulator_can_write_to_shared_buffer(self):
        size = emulator.WIDTH * emulator.HEIGHT * 4
        with emulator.shared_buffer() as (request, buffer):
            handle = request.transport.handle
            self.assertFalse(handle.startswith("file:"))
            with mmap.mmap(-1, size, tagname="SHM_" + handle) as producer:
                producer[-4:] = b"rgba"
                self.assertEqual(buffer[-4:], b"rgba")
            with emulator.shared_buffer() as (other, _):
                self.assertNotEqual(handle, other.transport.handle)
        self.assertTrue(buffer.closed)

    def test_grpc_requires_fresh_frame_and_cancels_after_reset(self):
        with (
            patch("rogue_bot.adapters.device.phone.adb_executable", return_value="adb"),
            patch(
                "rogue_bot.adapters.device.phone.subprocess.check_output",
                return_value="emulator-5554",
            ),
        ):
            p = Phone("grpc")
        p.source = Mock(frames=capture.FrameBuffer())
        p.adb = Mock()
        p.verify = Mock()
        with patch("time.monotonic", return_value=10):
            p.source.frames.publish("current", 10.01)
            self.assertEqual(p.frame(), "current")
            p.source.frames.reset()
            with self.assertRaises(RuntimeError):
                p.tap((1, 1), False)
            p.adb.assert_not_called()

    def test_select_only_matching_avd_with_token(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(emulator, "discovery_dir", return_value=Path(tmp)),
            patch.object(emulator, "adb_executable", return_value="adb"),
            patch.object(
                emulator.subprocess, "check_output", return_value="RogueLegend37\nOK\n"
            ),
        ):
            settings = (
                "avd.name=RogueLegend37\nport.serial=5554\nport.adb=5555\ngrpc.port=8554\n"
            )
            path = Path(tmp, "pid_123.ini")
            path.write_text(settings)
            with self.assertRaises(RuntimeError):
                emulator.endpoint("emulator-5554")
            path.write_text(settings + "grpc.token=test\n")
            self.assertEqual(emulator.endpoint("emulator-5554"), (8554, "test"))
            for serial in ("phone", "emulator-5556"):
                with self.assertRaises(RuntimeError):
                    emulator.endpoint(serial)
            Path(tmp, "pid_123_info.ini").write_text(path.read_text())
            with self.assertRaises(RuntimeError):
                emulator.endpoint("emulator-5554")

    def test_decoded_frames_are_owned_and_bgr(self):
        with patch.object(emulator, "WIDTH", 1), patch.object(emulator, "HEIGHT", 1):
            rgb = Image(
                format=ImageFormat(width=1, height=1, format=ImageFormat.RGB888),
                image=b"\x01\x02\x03",
            )
            self.assertEqual(emulator.decode(rgb, None).tolist(), [[[3, 2, 1]]])
            rgb.image = b""
            with self.assertRaises(RuntimeError):
                emulator.decode(rgb, None)
            rgb.format.format = ImageFormat.RGBA8888
            buffer = bytearray([10, 20, 30, 255])
            image = emulator.decode(rgb, buffer)
            buffer[0] = 0
            self.assertEqual(image.tolist(), [[[30, 20, 10]]])
            rgb.format.height = 2
            with self.assertRaises(RuntimeError):
                emulator.decode(rgb, buffer)

    def test_overwritten_shared_memory_is_never_published(self):
        image = Image(
            format=ImageFormat(
                width=emulator.WIDTH, height=emulator.HEIGHT, format=ImageFormat.RGBA8888
            )
        )
        buffer = MagicMock()
        buffer.__getitem__.side_effect = [b"first", b"second"]
        with self.assertRaises(emulator.SharedMemoryError):
            emulator.decode(image, buffer)

    def receive_shared(self, frames, reads, sequences=None):
        channel = Mock()
        call = MagicMock()
        channel.unary_stream.return_value.return_value = call
        call.__iter__.return_value = [
            Image(
                seq=sequences[i] if sequences else i,
                timestamp_us=9_900_000 + i,
                format=ImageFormat(width=1, height=1, format=ImageFormat.RGBA8888),
            )
            for i in range(len(reads) // 2)
        ]
        buffer = MagicMock()
        buffer.__getitem__.side_effect = reads
        self.addCleanup(call.cancel.assert_called_once)
        with (
            patch.object(emulator, "WIDTH", 1),
            patch.object(emulator, "HEIGHT", 1),
            patch.object(
                emulator, "shared_buffer", return_value=nullcontext((ImageFormat(), buffer))
            ),
            patch("time.time", return_value=10),
            patch("time.monotonic", return_value=20),
            self.assertLogs(emulator.log, level="WARNING"),
        ):
            emulator.receive(channel, "test", frames, True)

    def test_isolated_overwrites_drop_pending_input_and_keep_shared_stream(self):
        frames = capture.FrameBuffer()
        frames.publish("old", 19.85)
        old = frames.latest
        pixel = bytes([10, 20, 30, 255])
        # End of the simulated stream after both valid frames were consumed.
        with self.assertRaisesRegex(RuntimeError, "Video stream lost"):
            self.receive_shared(frames, [b"first", b"second", pixel, pixel] * 2)
        self.assertEqual(frames.sequence, 3)
        self.assertEqual(frames.latest.image.tolist(), [[[30, 20, 10]]])
        self.assertAlmostEqual(frames.latest.timestamp, 19.900003)
        self.assertEqual(frames.generation, 2)
        self.assertEqual(frames.diagnostics()["overwrites"], 2)
        with patch("time.monotonic", return_value=20):
            frames.guard(frames.latest)
            with self.assertRaises(capture.StaleFrame):
                frames.guard(old)

    def test_short_overwrite_burst_resumes_only_on_a_new_intact_frame(self):
        frames = capture.FrameBuffer("grpc-mmap")
        frames.publish("old", 19.85)
        old = frames.latest
        pixel = bytes([10, 20, 30, 255])
        with self.assertRaisesRegex(RuntimeError, "Video stream lost"):
            self.receive_shared(frames, [b"first", b"second"] * 2 + [pixel, pixel])
        self.assertEqual(frames.overwrites, 2)
        self.assertEqual(frames.sequence, 2)
        self.assertEqual(frames.latest.transport, "grpc-mmap")
        self.assertAlmostEqual(frames.latest.timestamp, 19.900002)
        with patch("time.monotonic", return_value=20):
            frames.guard(frames.latest)
            with self.assertRaises(capture.StaleFrame):
                frames.guard(old)

    def test_consecutive_overwrites_require_rgb_fallback(self):
        frames = capture.FrameBuffer()
        with self.assertRaises(emulator.SharedMemoryError):
            self.receive_shared(frames, [b"first", b"second"] * emulator.MAX_OVERWRITES)
        self.assertEqual(frames.overwrites, emulator.MAX_OVERWRITES)
        self.assertIsNone(frames.latest)
        self.assertEqual(frames.sequence, 0)

    def test_slow_overwrites_exhaust_time_budget_before_frame_limit(self):
        frames = capture.FrameBuffer()
        with (
            patch.object(emulator, "OVERWRITE_WINDOW", 0),
            self.assertRaises(emulator.FrameOverwritten),
        ):
            self.receive_shared(frames, [b"first", b"second"])
        self.assertIsNone(frames.latest)
        self.assertEqual(frames.sequence, 0)

    def test_overwrite_then_regression_never_publishes_or_reuses_old_frame(self):
        frames = capture.FrameBuffer()
        frames.publish("old", time.monotonic())
        old = frames.latest
        pixel = bytes([0, 0, 0, 255])
        with self.assertRaises(RuntimeError):
            self.receive_shared(frames, [b"first", b"second", pixel, pixel], sequences=[2, 1])
        self.assertIsNone(frames.latest)
        self.assertEqual(frames.sequence, 1)
        self.assertEqual(frames.overwrites, 1)
        with self.assertRaises(capture.StaleFrame):
            frames.guard(old)

    def test_unwritten_shared_memory_is_never_published(self):
        image = Image(
            format=ImageFormat(
                width=emulator.WIDTH, height=emulator.HEIGHT, format=ImageFormat.RGBA8888
            )
        )
        with emulator.shared_buffer() as (_, buffer):
            with self.assertRaises(emulator.SharedMemoryError):
                emulator.decode(image, buffer)

    def test_receive_checks_source_sequence_and_capture_time_and_cancels(self):
        for invalid in (
            Image(seq=7, timestamp_us=9_950_000),
            Image(seq=6, timestamp_us=9_950_000),
            Image(seq=8, timestamp_us=10_050_000),
            Image(seq=8),
        ):
            channel, frames = Mock(), Mock()
            stream = channel.unary_stream.return_value
            stream.return_value = call = MagicMock()
            call.__iter__.return_value = [Image(seq=7, timestamp_us=9_750_000), invalid]
            with (
                patch.object(emulator, "decode", return_value="bgr"),
                patch("time.time", return_value=10),
                patch("time.monotonic", return_value=20),
                self.assertRaisesRegex(RuntimeError, "Invalid emulator frame"),
            ):
                emulator.receive(channel, "test", frames, False)
            self.assertEqual(
                stream.call_args.kwargs["metadata"], (("authorization", "Bearer test"),)
            )
            frames.publish.assert_called_once_with("bgr", 19.75)
            call.cancel.assert_called_once()

    def test_shared_memory_failure_invalidates_pending_tap(self):
        source = capture.Source("emulator-5554", "grpc")
        source.frames.publish("old", time.monotonic())
        old = source.frames.latest

        def receive(channel, token, frames, shared):
            if shared:
                raise emulator.SharedMemoryError
            self.assertIsNone(frames.latest)
            frames.publish("new", time.monotonic())

        with (
            patch.object(emulator, "endpoint", return_value=(8554, "test")),
            patch.object(emulator.grpc, "insecure_channel", return_value=MagicMock()),
            patch.object(emulator, "receive", side_effect=receive) as calls,
            self.assertLogs(emulator.log),
        ):
            emulator.produce(source)
        self.assertEqual([c.args[3] for c in calls.call_args_list], [True, False])
        self.assertEqual(source.frames.latest.transport, "grpc-rgb")
        info = source.frames.diagnostics()
        self.assertEqual(
            (info["transport"], info["resets"], info["fallbacks"]), ("grpc-rgb", 1, 1)
        )
        with self.assertRaises(RuntimeError):
            source.frames.guard(old)

    def test_transport_category_survives_the_video_thread_boundary(self):
        from rogue_bot.application.autonomy import transient
        from rogue_bot.bootstrap.messages import panel_error

        for status, retry in (
            (grpc.StatusCode.UNAVAILABLE, True),
            (grpc.StatusCode.CANCELLED, True),
            (grpc.StatusCode.DEADLINE_EXCEEDED, True),
            (grpc.StatusCode.UNAUTHENTICATED, False),
            (grpc.StatusCode.PERMISSION_DENIED, False),
        ):
            source = capture.Source("emulator-5554", "grpc")
            failure = grpc.RpcError("private test token")
            failure.code = Mock(return_value=status)
            with (
                self.subTest(status=status),
                patch.object(emulator, "endpoint", return_value=(8554, "test")),
                patch.object(emulator.grpc, "insecure_channel", return_value=MagicMock()),
                patch.object(emulator, "receive", side_effect=failure),
                self.assertLogs(capture.log, level="ERROR"),
            ):
                source.run()
                for read in (source.frames.read, source.frames.wait_update):
                    with self.assertRaises(RuntimeError) as err:
                        read(0, 0)
                    self.assertIs(transient(err.exception), retry)
                    self.assertEqual(
                        panel_error(err.exception),
                        {"key": "errors.grpc_error", "params": {"error": status.name}},
                    )

    def test_failed_auth_does_not_change_transport(self):
        source = capture.Source("emulator-5554", "grpc")
        failure = grpc.RpcError("private test token")
        failure.code = Mock(return_value=grpc.StatusCode.UNAUTHENTICATED)
        with (
            patch.object(emulator, "endpoint", return_value=(8554, "test")),
            patch.object(emulator.grpc, "insecure_channel", return_value=MagicMock()),
            patch.object(emulator, "receive", side_effect=failure) as calls,
            self.assertRaisesRegex(RuntimeError, "^UNAUTHENTICATED$"),
        ):
            emulator.produce(source)
        calls.assert_called_once()

    def test_shared_reader_does_not_switch_mode(self):
        with patch.object(capture, "Thread") as thread, patch.object(capture, "_source", None):
            thread.return_value.ident = 1
            first = capture.acquire("emulator-5554", mode="grpc")
            second = capture.acquire("emulator-5554", mode="grpc")
            self.assertIs(first, second)
            with self.assertRaises(RuntimeError):
                capture.acquire("emulator-5554")
            capture.release(first)
            self.assertTrue(second.running)
            capture.release(second)
            self.assertFalse(first.running)

    def test_wait_for_skill_input_to_unlock_and_recheck_offer(self):
        from tests.support import make_session

        run = make_session(self)
        run.series.phase = "playing"
        run.phone.mode = "grpc"
        run.verify_and_execute = Mock()
        run.record = Mock()
        view = dict(
            screen="skills",
            skills=["Wound Shuriken", "Affliction Affection", "Enraged Recovery"],
            reroll=True,
        )
        changed = dict(view, skills=list(reversed(view["skills"])))
        run.clock = Mock(return_value=10)
        run.process_observation(None, view)
        run.verify_and_execute.assert_not_called()
        run.clock.return_value = 10.5
        run.process_observation(None, changed)
        run.verify_and_execute.assert_not_called()
        run.clock.return_value = 11
        run.process_observation(None, changed)
        run.verify_and_execute.assert_called_once_with(
            changed, "Affliction Affection", (156, 388)
        )

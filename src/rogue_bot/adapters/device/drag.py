"""One pressure-controlled contact on the same AVD as the verified video."""

from contextlib import contextmanager
from time import monotonic

import grpc

from rogue_bot.adapters.device.capture import StaleFrame
from rogue_bot.adapters.device.emulator import endpoint, rpc_status
from rogue_bot.adapters.device.screenshot_pb2 import Touch, TouchEvent
from rogue_bot.application.device_errors import TransportInterrupted
from rogue_bot.domain.time_attack import Point

RPC = "/android.emulation.control.EmulatorController/sendTouch"


@contextmanager
def drag_session(phone, training=None):
    port, token = endpoint(phone.serial)
    with grpc.insecure_channel(
        f"127.0.0.1:{port}", options=(("grpc.enable_http_proxy", 0),)
    ) as channel:
        rpc = channel.unary_unary(RPC, request_serializer=TouchEvent.SerializeToString)

        def send(point: Point, pressure: int):
            touch = Touch(x=point[0] * 4, y=point[1] * 4, identifier=7, pressure=pressure)
            try:
                rpc(
                    TouchEvent(touches=[touch]),
                    timeout=0.5,
                    metadata=(("authorization", "Bearer " + token),),
                )
            except grpc.RpcError as error:
                raise TransportInterrupted(rpc_status(error).name) from None
            if training:
                training.event("contact", point=point, pressure=pressure)

        drag = Drag(phone, send)
        try:
            yield drag
        finally:
            drag.release()


class Drag:
    def __init__(self, phone, send):
        self.origin: Point = (0, 0)
        self.phone = phone
        self.send = send
        self.point: Point | None = None

    def release(self):
        # UP must also be possible after cancellation or loss of focus.
        if self.point is not None:
            self.send(self.point, 0)
            self.point = None

    def move(self, hero: Point, delta: Point, cancelled) -> bool:
        if cancelled():
            self.release()
            return False
        # The renderer is several frames behind input. Resolve a destination
        # against DOWN, so repeated observations never accumulate deltas.
        if self.point is None:
            self.origin = hero
        ox, oy = self.origin
        anchor = max(40, min(277, ox))
        dx, dy = delta
        target = (
            anchor + round((hero[0] + dx - ox) / 1.14),
            580 + round((hero[1] + dy - oy) / 1.14),
        )
        if not (24 <= target[0] <= 294 and 300 <= target[1] <= 665):
            self.release()
            return False
        # A boss flash can hide the hero on the very next frame. Send the
        # first MOVE on the verified DOWN frame, rechecking both events.
        if self.point is None:
            if not self._press((anchor, 580), cancelled):
                return False
            if target == self.point:
                return True
        return self._press(target, cancelled)

    def _press(self, target: Point, cancelled) -> bool:
        if target != self.point:
            self.phone._verify_input_focus()
        try:
            _, frame = self.phone._guard_input_frame()
        except StaleFrame:
            self.release()
            return False
        if monotonic() - frame.timestamp > 0.14 or cancelled():
            self.release()
            return False
        if target == self.point:
            return False
        # Record ownership before the RPC in case the reply is lost.
        self.point = target
        self.send(target, 512)
        return True

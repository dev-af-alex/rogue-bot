"""Recovery signals from the device, independent of user-facing diagnostics."""


class TransportInterrupted(RuntimeError):
    """The device lost focus or capture. Recovery still requires a safe input boundary."""


class InputNotStarted(TransportInterrupted):
    """Focus or stream validation failed before the device could receive input."""

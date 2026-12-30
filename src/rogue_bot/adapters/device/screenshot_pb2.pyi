"""Static declarations for the dynamic protobuf classes in screenshot.proto."""

from typing import ClassVar, Literal

from google.protobuf.descriptor import FileDescriptor
from google.protobuf.internal.enum_type_wrapper import EnumTypeWrapper
from google.protobuf.message import Message

DESCRIPTOR: FileDescriptor

class ImageTransport(Message):
    Channel: ClassVar[EnumTypeWrapper]
    INLINE: ClassVar[Literal[0]]
    MMAP: ClassVar[Literal[1]]
    channel: int
    handle: str

    def __init__(
        self,
        *,
        channel: int | Literal["INLINE", "MMAP"] | None = ...,
        handle: str | None = ...,
    ) -> None: ...

class ImageFormat(Message):
    Format: ClassVar[EnumTypeWrapper]
    PNG: ClassVar[Literal[0]]
    RGBA8888: ClassVar[Literal[1]]
    RGB888: ClassVar[Literal[2]]
    format: int
    width: int
    height: int

    @property
    def transport(self) -> ImageTransport: ...
    def __init__(
        self,
        *,
        format: int | Literal["PNG", "RGBA8888", "RGB888"] | None = ...,
        width: int | None = ...,
        height: int | None = ...,
        transport: ImageTransport | None = ...,
    ) -> None: ...

class Image(Message):
    image: bytes
    seq: int
    timestamp_us: int

    @property
    def format(self) -> ImageFormat: ...
    def __init__(
        self,
        *,
        format: ImageFormat | None = ...,
        image: bytes | None = ...,
        seq: int | None = ...,
        timestamp_us: int | None = ...,
    ) -> None: ...

class Touch(Message):
    x: int
    y: int
    identifier: int
    pressure: int
    def __init__(
        self, *, x: int = ..., y: int = ..., identifier: int = ..., pressure: int = ...
    ) -> None: ...

class TouchEvent(Message):
    @property
    def touches(self) -> list[Touch]: ...
    def __init__(self, *, touches: list[Touch] = ...) -> None: ...

"""One Tesseract C API handle per recognition thread."""

import ctypes as C
import os
import weakref
from ctypes.util import find_library
from pathlib import Path

import numpy as np


def library(local, executable):
    if os.name == "nt":
        folder = Path(executable).parent
        if not folder.is_absolute():
            raise OSError("Expected an absolute Tesseract install path")
        dll = next(folder.glob("*tesseract*.dll"), None)
        if not dll:
            raise OSError("Tesseract DLL unavailable")
        return C.CDLL(str(dll.resolve()))
    folder = local / "lib/x86_64-linux-gnu"
    if (folder / "libtesseract.so.5").exists():
        C.CDLL(str(folder / "libleptonica.so.6"))
        return C.CDLL(str(folder / "libtesseract.so.5"))
    name = find_library("tesseract")
    if not name:
        raise OSError("libtesseract unavailable")
    return C.CDLL(name)


class Engine:
    def __init__(self, local, executable, data):
        os.environ.setdefault("OMP_THREAD_LIMIT", "1")
        lib = library(local, executable)
        ptr, integer, string = C.c_void_p, C.c_int, C.c_char_p

        def bind(name, result, *args):
            fn = getattr(lib, name)
            fn.argtypes = args
            fn.restype = result
            return fn

        create = bind("TessBaseAPICreate", ptr)
        delete = bind("TessBaseAPIDelete", None, ptr)
        init = bind("TessBaseAPIInit3", integer, ptr, string, string)
        variable = bind("TessBaseAPISetVariable", integer, ptr, string, string)
        self.mode = bind("TessBaseAPISetPageSegMode", None, ptr, integer)
        self.image = bind(
            "TessBaseAPISetImage", None, ptr, ptr, integer, integer, integer, integer
        )
        self.text = bind("TessBaseAPIGetUTF8Text", ptr, ptr)
        self.free = bind("TessDeleteText", None, ptr)
        self.clear = bind("TessBaseAPIClear", None, ptr)
        self.handle = create()
        if not self.handle:
            raise RuntimeError("Tesseract initialization failed")
        self.close = weakref.finalize(self, delete, self.handle)
        # Avoid narrow Windows path handling for profiles with non-ASCII names.
        if data and not str(data).isascii():
            model = (Path(data) / "eng.traineddata").read_bytes()
            init_data = bind(
                "TessBaseAPIInit5",
                integer,
                ptr,
                string,
                integer,
                string,
                integer,
                ptr,
                integer,
                ptr,
                ptr,
                C.c_size_t,
                integer,
            )
            status = init_data(
                self.handle, model, len(model), b"eng", 3, None, 0, None, None, 0, 0
            )
        else:
            status = init(self.handle, str(data).encode() if data else None, b"eng")
        if status:
            self.close()
            raise RuntimeError("Cannot load English Tesseract model")

        variable(self.handle, b"debug_file", os.devnull.encode())

    def read(self, mask, psm):
        pixels = np.ascontiguousarray(mask, dtype=np.uint8)
        height, width = pixels.shape
        self.mode(self.handle, psm)
        self.image(self.handle, pixels.ctypes.data, width, height, 1, pixels.strides[0])
        result = self.text(self.handle)
        try:
            if not result:
                raise RuntimeError("Tesseract failed to read the image")
            return C.string_at(result).decode().strip()
        finally:
            if result:
                self.free(result)
            self.clear(self.handle)

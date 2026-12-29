"""Check the installed package without starting a server or accessing a device."""

from rogue_bot.bootstrap.config import is_portable

DASHBOARD_ASSETS = (
    "analytics.js",
    "build.js",
    "device.js",
    "events.js",
    "history.js",
    "i18n.js",
    "launch.js",
    "manual.js",
    "monitor.js",
    "panel.css",
    "panel.js",
    "planner.js",
    "setup.js",
    "video.js",
)

REQUIRED_RESOURCES = (
    "domain/skills.json",
    "domain/build.json",
    "interfaces/index.html",
    "locales/en.toml",
    "locales/ru.toml",
    *(f"interfaces/static/{name}" for name in DASHBOARD_ASSETS),
)


def check_resources(package):
    for relative in REQUIRED_RESOURCES:
        resource = package / relative
        if not resource.is_file() or not resource.stat().st_size:
            raise FileNotFoundError(f"Missing or empty resource: {relative}")


def check_codecs():
    import av

    from rogue_bot.adapters.device.emulator import ImageFormat
    from rogue_bot.interfaces.live import encoder

    request = ImageFormat(format=ImageFormat.RGB888)
    if ImageFormat.FromString(request.SerializeToString()) != request:
        raise RuntimeError("Invalid emulator capture schema")
    encoder("libx264")
    av.CodecContext.create("h264", "r")


def check_portable_tools():
    import cv2
    import numpy as np

    from rogue_bot.adapters.vision import ocr
    from rogue_bot.bootstrap.portable import prepare_tools
    from rogue_bot.bootstrap.preflight import check_ocr
    from rogue_bot.bootstrap.wizard import check_cli

    prepare_tools(codex=True)
    check_ocr()
    if ocr.ocr_engine() is None:
        raise RuntimeError("Native Tesseract unavailable")
    check_cli()
    sample = np.full((120, 600, 3), 255, np.uint8)
    cv2.putText(sample, "START", (20, 90), cv2.FONT_HERSHEY_SIMPLEX, 2.5, (0, 0, 0), 5)
    if ocr.read(sample, (0, 0, 150, 30), 0).strip() != "START":
        raise RuntimeError("English OCR failed")


def check_installation(package):
    from rogue_bot.application.skills import policy
    from rogue_bot.bootstrap.messages import CATALOGS

    check_resources(package)
    if not policy().skills:
        raise RuntimeError("Missing skill catalog")
    if not {"en", "ru"} <= CATALOGS.keys():
        raise RuntimeError("Missing dashboard translations")
    check_codecs()
    if is_portable():
        check_portable_tools()

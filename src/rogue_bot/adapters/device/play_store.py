"""Narrow Android UI checks for the managed Rogue Legend launch."""

import re
import time
from xml.etree import ElementTree

from rogue_bot.adapters.device.phone import GAME
from rogue_bot.bootstrap.messages import Message

PACKAGE = GAME.rstrip("/")
STORE = "com.android.vending"
PLAY = STORE + "/com.google.android.finsky.activities.MainActivity"
PERMISSIONS = "com.google.android.permissioncontroller"
GRANT = PERMISSIONS + "/com.android.permissioncontroller.permission.ui.GrantPermissionsActivity"


def game_version(device):
    info = device.adb("shell", "dumpsys", "package", PACKAGE)
    code = re.search(r"\bversionCode=(\d+)\b", info)
    if not code or f"installerPackageName={STORE}" not in info.split():
        raise RuntimeError(Message("game_update"))
    return int(code[1])


def hierarchy(device):
    dump = device.adb("exec-out", "uiautomator", "dump", "/dev/tty", timeout=12)
    # UIAutomator appends a diagnostic after the XML document.
    xml, end, _ = dump.partition("</hierarchy>")
    if not end:
        return None
    try:
        return ElementTree.fromstring(xml + end)
    except ElementTree.ParseError:
        return None


def button_center(node):
    if node.get("enabled") != "true" or node.get("clickable") != "true":
        return None
    bounds = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
    if bounds:
        left, top, right, bottom = map(int, bounds.groups())
        if left < right <= 1272 and top < bottom <= 2772:
            return (left + right) // 2, (top + bottom) // 2
    return None


def deny_button(root):
    nodes = root.findall(f".//node[@package='{PERMISSIONS}']")
    if not any(
        n.get("resource-id") == "com.android.permissioncontroller:id/permission_message"
        and n.get("text") == "Allow Rogue Legend to send you notifications?"
        for n in nodes
    ):
        return None
    buttons = [
        n
        for n in nodes
        if n.get("resource-id")
        in {
            "com.android.permissioncontroller:id/permission_deny_button",
            "com.android.permissioncontroller:id/permission_deny_and_dont_ask_again_button",
        }
    ]
    return button_center(buttons[0]) if len(buttons) == 1 else None


def update_button(root):
    nodes = root.findall(f".//node[@package='{STORE}']")
    labels = {n.get("text") for n in nodes}
    if not {"PocketHaven", "Rogue Legend - Roguelike RPG", "Uninstall"} <= labels:
        return None
    # In Play's Compose UI the clickable parent wraps the label and Button.
    buttons = [
        n
        for n in nodes
        if n.find("./node[@content-desc='Update']/node[@text='Update']") is not None
        and n.find("./node[@class='android.widget.Button']") is not None
    ]
    return button_center(buttons[0]) if len(buttons) == 1 else None


def correct_activity(device, activity):
    # Check only the foreground record. A previous game listing can remain in history.
    records = device.adb("shell", "dumpsys activity activities").split("* Hist", 2)
    if len(records) < 2 or activity not in records[1].partition("\n")[0].split():
        return False
    fields = records[1].split()
    if activity == GRANT:
        return f"launchedFromPackage={PACKAGE}" in fields
    return f"dat=https://play.google.com/store/apps/details?id={PACKAGE}" in fields


def tap_verified(device, activity, button, cancelled):
    error = Message("permission_prompt" if activity == GRANT else "game_update")
    window = device.focus()
    if not window.endswith(" " + activity + "}") or not correct_activity(device, activity):
        raise RuntimeError(error)
    previous = None
    deadline = time.monotonic() + 25
    while not cancelled() and time.monotonic() < deadline:
        root = hierarchy(device)
        point = button(root) if root is not None else None
        if activity == GRANT and root is not None and not point:
            raise RuntimeError(error)
        confirmed = point and point == previous
        if confirmed and not correct_activity(device, activity):
            raise RuntimeError(error)
        if not device.matches_avd() or device.focus() != window:
            raise RuntimeError(error)
        if confirmed:
            if not cancelled():
                device.adb("shell", "input", "tap", *map(str, point))
            return
        previous = point
        time.sleep(0.25)
    if not cancelled():
        raise RuntimeError(error)


def install_update(device, version, cancelled):
    deadline = time.monotonic() + 25
    while not cancelled() and time.monotonic() < deadline:
        focus = device.focus()
        if PLAY in focus:
            break
        if "Window{" in focus and GAME not in focus and f"Splash Screen {STORE}" not in focus:
            raise RuntimeError(Message("game_update"))
        time.sleep(0.35)
    else:
        if cancelled():
            return
        raise RuntimeError(Message("game_update"))

    tap_verified(device, PLAY, update_button, cancelled)
    deadline = time.monotonic() + 300
    while not cancelled() and time.monotonic() < deadline:
        if not device.matches_avd() or PLAY not in device.focus():
            raise RuntimeError(Message("game_update"))
        if device.game_version() > version:
            if not correct_activity(device, PLAY) or PLAY not in device.focus():
                raise RuntimeError(Message("game_update"))
            if not cancelled():
                device.launch_game()
                device.ensure(cancelled)
            return
        time.sleep(1)
    if not cancelled():
        raise RuntimeError(Message("game_update"))

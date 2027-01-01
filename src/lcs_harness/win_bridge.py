"""Private child attached to one native console. The dashboard keeps its own console."""

import json
import sys
import time

import win32api
import win32con
import win32console as console
import win32file

from lcs_harness.screen import Screen

SPECIAL = {
    "Enter": (13, "\r"),
    "Esc": (27, "\x1b"),
    "Space": (32, " "),
    "Tab": (9, "\t"),
    "Backspace": (8, "\b"),
    **{
        name: (vk, "\0")
        for vk, name in enumerate(["PageUp", "PageDown", "End", "Home", "Left", "Up", "Right", "Down"], 33)
    },
    "Insert": (45, "\0"),
    "Delete": (46, "\0"),
    **{f"F{i}": (111 + i, "\0") for i in range(1, 13)},
}


def handle(name: str):
    raw = win32file.CreateFile(
        name,
        win32con.GENERIC_READ | win32con.GENERIC_WRITE,
        win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE,
        None,
        win32con.OPEN_EXISTING,
        0,
        None,
    )
    return console.PyConsoleScreenBufferType(raw.Detach())


def send_key(target, key: str):
    flags = 0
    if key in SPECIAL:
        vk, char = SPECIAL[key]
        if vk in range(33, 47):
            flags = 0x100  # ENHANCED_KEY
    else:
        char = key
        code = win32api.VkKeyScan(char)
        if code == -1:
            raise ValueError("Key unavailable on this keyboard layout")
        vk = code & 255
        flags = (0x10 if code & 256 else 0) | (8 if code & 512 else 0) | (2 if code & 1024 else 0)
    records = []
    for down in (True, False):
        record = console.PyINPUT_RECORDType(console.KEY_EVENT)
        record.KeyDown = down
        record.Char = char
        record.VirtualKeyCode = vk
        record.VirtualScanCode = win32api.MapVirtualKey(vk, 0)
        record.ControlKeyState = flags
        record.RepeatCount = 1
        records.append(record)
    if target.WriteConsoleInput(records) != 2:
        raise OSError("Console did not accept the complete key")


def snapshot(buffer, width: int, height: int) -> Screen:
    info = buffer.GetConsoleScreenBufferInfo()
    stride = info["Size"].X
    if height > info["Size"].Y or stride < width or stride > 4096:
        raise OSError(f"Unexpected console dimensions {info['Size']}")
    origin = console.PyCOORDType(0, 0)
    size = stride * height
    chars = buffer.ReadConsoleOutputCharacter(size, origin)
    attrs = buffer.ReadConsoleOutputAttribute(size, origin)
    pos = info["CursorPosition"]
    cursor = (pos.X, pos.Y) if buffer.GetConsoleCursorInfo()[1] and width > pos.X and height > pos.Y else None
    return Screen.from_cells(width, height, stride, chars, attrs, cursor, console.GetConsoleTitle())


def main(pid: int, width: int, height: int) -> None:
    console.FreeConsole()
    for attempt in range(60):
        try:
            console.AttachConsole(pid)
            break
        except console.error:
            if attempt == 59:
                raise
            time.sleep(0.025)
    keyboard = handle("CONIN$")
    buffer = handle("CONOUT$")
    for line in sys.stdin.buffer:
        key = json.loads(line)
        if pid not in console.GetConsoleProcessList():
            print('{"exit":true}', flush=True)
            break
        frame = snapshot(buffer, width, height)
        if key is not None:
            send_key(keyboard, key)
            # Wait for input consumption and a quiet screen. Ignored keys still get a receipt.
            start = stable = time.monotonic()
            changed = False
            while True:
                time.sleep(0.015)
                if pid not in console.GetConsoleProcessList():
                    if changed:
                        print(json.dumps({"transition": frame.as_dict(), "elapsed": stable - start}), flush=True)
                    print('{"exit":true}', flush=True)
                    return
                current = snapshot(buffer, width, height)
                now = time.monotonic()
                if current != frame:
                    if changed:
                        print(json.dumps({"transition": frame.as_dict(), "elapsed": stable - start}), flush=True)
                    changed = True
                    frame = current
                    stable = now
                if now - start > 3:
                    break
                if not keyboard.GetNumberOfConsoleInputEvents() and now - stable >= (0.065 if changed else 0.24):
                    break
            if now - start > 3:
                print(json.dumps({"screen": frame.as_dict(), "unsettled": True}), flush=True)
                continue
        print(json.dumps({"screen": frame.as_dict()}), flush=True)


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]))

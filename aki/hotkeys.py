"""System-wide RegisterHotKey without keyboard hooks."""

import threading, ctypes, os
from ctypes import wintypes


def parse(value):
    parts = value.upper().split("+")
    if not parts or len(parts) != len(set(parts)):
        raise ValueError("Проверьте сочетание клавиш.")
    key = parts[-1]
    mods = {"CTRL": 2, "ALT": 1, "SHIFT": 4, "META": 8, "WIN": 8}
    vk = {"SPACE": 32, **{f"F{i}": 111 + i for i in range(1, 13)}}.get(key)
    if len(key) == 1 and key in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
        vk = ord(key)
    if not vk or not all(m in mods for m in parts[:-1]) or len(parts) < 2:
        raise ValueError("Пример сочетания — Ctrl+Space.")
    return sum(mods[m] for m in parts[:-1]) | 0x4000, vk


class Hotkeys:
    def __init__(self, bindings, error):
        self.done = threading.Event()
        self.thread = threading.Thread(
            target=self.run, args=(bindings, error), daemon=True
        )
        if os.name == "nt":
            self.thread.start()

    def stop(self):
        self.done.set()
        if self.thread.is_alive():
            self.thread.join(0.3)

    def run(self, bindings, error):
        user = ctypes.windll.user32
        active = {}
        try:
            for i, (keys, fn) in enumerate(bindings, 1):
                try:
                    if not user.RegisterHotKey(None, i, *parse(keys)):
                        raise ValueError("Сочетание занято.")
                    active[i] = fn
                except ValueError as e:
                    error(f"{keys} • {e}")
            msg = wintypes.MSG()
            while not self.done.wait(0.06):
                while user.PeekMessageW(ctypes.byref(msg), None, 786, 786, 1):
                    if msg.wParam in active:
                        active[msg.wParam]()
        finally:
            for i in active:
                user.UnregisterHotKey(None, i)

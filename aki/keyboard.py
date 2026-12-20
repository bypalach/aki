"""Atomic Windows keyboard chords, fixed virtual keys only, no text synthesis."""

import ctypes as c


class Key(c.Structure):
    _fields_ = [
        ("vk", c.c_uint16),
        ("scan", c.c_uint16),
        ("flags", c.c_uint32),
        ("time", c.c_uint32),
        ("extra", c.c_size_t),
    ]


class Payload(c.Union):
    # INPUT is sized by MOUSEINPUT, even when sending KEYBDINPUT.
    _fields_ = [
        ("key", Key),
        ("mouse", c.c_ubyte * (32 if c.sizeof(c.c_void_p) == 8 else 24)),
    ]


class Input(c.Structure):
    _fields_ = [("kind", c.c_uint32), ("data", Payload)]


def chord(keys, user32):
    if not 1 <= len(keys) <= 5 or any(
        type(k) != int or not 1 <= k <= 254 for k in keys
    ):
        raise ValueError("Неверное сочетание клавиш.")
    if any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (16, 17, 18, 91, 92)):
        raise ValueError("Отпустите Ctrl, Alt, Shift и Windows, затем повторите.")
    events = []
    for flags, order in ((0, keys), (2, reversed(keys))):
        for vk in order:
            extended = vk in {
                33,
                34,
                35,
                36,
                37,
                38,
                39,
                40,
                44,
                45,
                46,
                91,
                92,
                176,
                177,
                179,
            }
            events.append(
                Input(1, Payload(key=Key(vk, 0, flags | int(extended), 0, 0)))
            )
    batch = (Input * len(events))(*events)
    sent = user32.SendInput(len(batch), batch, c.sizeof(Input))
    if sent != len(batch):
        if sent:
            # Release only keys whose down events were inserted but not yet released.
            held = min(sent, len(batch) - sent)
            release = (Input * held)(*events[-held:])
            user32.SendInput(held, release, c.sizeof(Input))
        raise ValueError("Windows не приняла сочетание клавиш. Проверьте права окна.")

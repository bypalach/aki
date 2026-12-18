"""Speaker verification with Windows per-user DPAPI protection."""

import numpy as np
from .core import activate, clean


def unit(v):
    x = np.asarray(v, dtype="f")
    n = np.linalg.norm(x)
    if x.shape != (128,) or not np.isfinite(n) or n < 0.01:
        raise ValueError("Недостаточно данных о голосе.")
    return x / n


class Profile:
    def __init__(self, db):
        self.db = db
        self.path = db.root / "owner.dpapi"
        self.samples = []

    def reset(self):
        self.samples.clear()
        self.path.unlink(missing_ok=True)

    def enroll(self, x, result):
        if (
            len(x) < 40000
            or result.get("spk_frames", 0) < 180
            or np.sqrt(np.mean(x * x)) < 0.008
            or np.mean(abs(x) > 0.99) > 0.015
        ):
            raise ValueError("Нужна чистая речь 4–7 секунд без перегрузки.")
        v = unit(result.get("spk"))
        if self.samples and min(float(v @ s) for s in self.samples) < 0.38:
            raise ValueError("Голос отличается. Повторите.")
        self.samples.append(v)
        if len(self.samples) < 3:
            return len(self.samples)
        import win32crypt

        protected = win32crypt.CryptProtectData(
            unit(np.mean(self.samples, axis=0)).tobytes(), "AKI", None, None, None, 1
        )
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(protected)
        tmp.replace(self.path)
        self.samples.clear()
        return 3

    def load(self):
        if not self.path.exists():
            raise ValueError("Зарегистрируйте голос в разделе «Голос».")
        import win32crypt

        data = win32crypt.CryptUnprotectData(
            self.path.read_bytes(), None, None, None, 1
        )[1]
        return unit(np.frombuffer(data, dtype="f"))

    def authorize(self, result, manual=False, asleep=False, indicator=lambda x: None):
        text = result.get("text", "")
        if self.db.get("okay", False) and text.startswith("окей "):
            text = "аки " + text[5:]
        command = activate(
            text, manual and not asleep, self.db.get("free", False) and not asleep
        )
        if not command or asleep and clean(command) not in ("проснись", "пробудись"):
            return ""
        if self.db.get("verify", True):
            reference = self.load()
            score = float(reference @ unit(result.get("spk")))
            indicator(round(score * 100))
            if (
                result.get("spk_frames", 0) < 65
                or score < self.db.get("threshold", 55) / 100
            ):
                raise ValueError("Голос не подтверждён.")
        words = result.get("result", [])
        if (
            not words
            or min(w.get("conf", 0) for w in words) < 0.48
            or np.mean([w["conf"] for w in words]) < 0.77
        ):
            raise ValueError("Не уверен, что правильно расслышал. Повторите.")
        return command

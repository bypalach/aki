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
        if len(self.samples) < 2:
            self.samples.append(v)
            return len(self.samples)
        import win32crypt

        # Keep the first two usable samples if protection or writing the last
        # one fails. A new attempt never silently averages in a failed take.
        protected = win32crypt.CryptProtectData(
            unit(np.mean([*self.samples, v], axis=0)).tobytes(),
            "AKI",
            None,
            None,
            None,
            1,
        )
        from tempfile import NamedTemporaryFile
        from pathlib import Path

        with NamedTemporaryFile(
            dir=self.path.parent, suffix=".tmp", delete=False
        ) as target:
            tmp = Path(target.name)
            try:
                target.write(protected)
            except OSError:
                target.close()
                tmp.unlink(missing_ok=True)
                raise
        try:
            tmp.replace(self.path)
        finally:
            tmp.unlink(missing_ok=True)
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

    def verify_speaker(self, result, indicator):
        """Apply the same owner threshold in normal and non-executing modes."""
        reference = self.load()
        if result.get("spk_frames", 0) < 65:
            raise ValueError("Голос не подтверждён. Скажите более длинную фразу.")
        score = float(reference @ unit(result.get("spk")))
        indicator(min(100, max(0, round(score * 100))))
        if score < self.db.get("threshold", 55) / 100:
            raise ValueError("Голос не подтверждён.")

    @staticmethod
    def confident(result):
        values = [w.get("conf", 0) for w in result.get("result", [])]
        return bool(values and min(values) >= 0.48 and np.mean(values) >= 0.77)

    def probe(self, samples, result, indicator=lambda x: None):
        """Report signal quality and recognition, never emit or persist a command."""
        x = np.asarray(samples, dtype="f")
        if not x.size or not np.isfinite(x).all():
            return "Не удалось измерить уровень звука."
        level = float(np.sqrt(np.mean(x * x)))
        quality = (
            "Микрофон перегружен. Уменьшите усиление."
            if np.mean(abs(x) > 0.99) > 0.015
            else "Слабый сигнал. Говорите ближе к микрофону."
            if level < 0.008
            else "Уровень звука в норме."
        )
        wake = (
            "Имя услышано."
            if activate(result.get("text", ""))
            else "Имя «Аки» не распознано."
        )
        clarity = (
            "Речь разборчива."
            if self.confident(result)
            else "Речь распознана неуверенно."
        )
        try:
            self.verify_speaker(result, indicator)
            owner = "Голос подтверждён."
        except ValueError as error:
            owner = str(error)
        return f"{x.size / 16000:.1f} с  •  {quality} {owner} {wake} {clarity}"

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
            self.verify_speaker(result, indicator)
        if not self.confident(result):
            raise ValueError("Не уверен, что правильно расслышал. Повторите.")
        return command

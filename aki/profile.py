"""Speaker verification with Windows per-user DPAPI protection."""

import numpy as np
from .core import activate, clean

DEFAULT_THRESHOLD = 68
VOSK_DIM = 128
WESPEAKER_DIM = 256
DUAL_HEADER = b"AKI-WS34\x01"


def unit(v):
    x = np.asarray(v, dtype="f")
    n = np.linalg.norm(x)
    if x.shape not in ((VOSK_DIM,), (WESPEAKER_DIM,)) or not np.isfinite(n) or n < 0.01:
        raise ValueError("Недостаточно данных о голосе.")
    return x / n


def broadband_noise(samples):
    """Flag persistent high-frequency hiss. Select one reference before scoring.

    At 16 kHz the upper bins correspond to 5–7.8 kHz. Use a low temporal
    quantile across frequencies so a brief consonant or single tone does
    not trigger the warning. This is a heuristic, not a calibrated SNR.
    """
    count = len(samples) // 512
    if count < 20:
        return False
    frames = samples[: count * 512].reshape(count, 512)
    power = np.abs(np.fft.rfft(frames * np.hanning(512), axis=1)) ** 2
    floor = np.median(np.quantile(power[:, 160:250], 0.2, axis=0))
    return bool(floor > 0.001 * np.mean(power))


def sample_vectors(result):
    """One recording may also provide a reference with simulated room noise."""
    clean = unit(result.get("spk"))
    alternate = unit(result["spk_noise"]) if "spk_noise" in result else None
    if alternate is not None and (
        alternate.size != WESPEAKER_DIM or clean.size != WESPEAKER_DIM
    ):
        raise ValueError("Не совпадают модели диктора.")
    return clean, alternate


def references(samples):
    clean = unit(np.mean([s[0] for s in samples], axis=0))
    if all(s[1] is not None for s in samples):
        variant = unit(np.mean([s[1] for s in samples], axis=0))
        return clean, unit(clean + variant)
    return clean, None


class Profile:
    def __init__(self, db):
        self.db = db
        self.path = db.root / "owner.dpapi"
        self.samples = []

    def discard_samples(self):
        """Abandon a partial re-enrollment without deleting the current owner."""
        self.samples.clear()

    def reset(self):
        self.discard_samples()
        self.path.unlink(missing_ok=True)

    def enroll(self, x, result):
        if (
            len(x) < 40000
            or not np.isfinite(x).all()
            or result.get("spk_frames", 0) < 180
            or np.sqrt(np.mean(x * x)) < 0.008
            or np.mean(abs(x) > 0.99) > 0.015
        ):
            raise ValueError("Нужна чистая речь 4–7 секунд без перегрузки.")
        pair = sample_vectors(result)
        v = pair[0]
        if self.samples and self.samples[0][0].shape != v.shape:
            raise ValueError("Изменилась модель диктора. Начните регистрацию заново.")
        consistency = 0.65 if v.size == WESPEAKER_DIM else 0.38
        if self.samples and min(float(v @ s[0]) for s in self.samples) < consistency:
            raise ValueError("Голос отличается. Повторите.")
        if len(self.samples) < 2:
            self.samples.append(pair)
            return len(self.samples)
        import win32crypt

        # Keep the first two usable samples if protection or writing the last
        # one fails. A new attempt never silently averages in a failed take.
        primary, alternate = references([*self.samples, pair])
        payload = primary.tobytes()
        if alternate is not None:
            payload = DUAL_HEADER + payload + alternate.tobytes()
        protected = win32crypt.CryptProtectData(
            payload,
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

    def load(self, *, noisy=False):
        if not self.path.exists():
            raise ValueError("Зарегистрируйте голос в разделе «Голос».")
        try:
            import win32crypt

            if self.path.is_symlink() or not self.path.is_file():
                raise ValueError("Недопустимый путь к профилю.")
            with self.path.open("rb") as file:
                encrypted = file.read(16385)
            if not 0 < len(encrypted) <= 16384:
                raise ValueError("Неверный размер профиля.")
            data = win32crypt.CryptUnprotectData(encrypted, None, None, None, 1)[1]
            if data.startswith(DUAL_HEADER):
                matrix = np.frombuffer(
                    data, dtype="f", offset=len(DUAL_HEADER)
                ).reshape(2, WESPEAKER_DIM)
                primary, alternate = (unit(row) for row in matrix)
                return alternate if noisy else primary
            return unit(np.frombuffer(data, dtype="f"))
        except Exception as exc:
            raise ValueError(
                "Не удалось прочитать голосовой профиль. Запишите образцы заново."
            ) from exc

    def legacy(self):
        """Pre-0.1.3 DPAPI profiles have exactly 128 floats. Never convert vectors."""
        if not self.path.is_file():
            return False
        return self.load().size == VOSK_DIM

    def verify_speaker(self, result, indicator):
        """Apply the same owner threshold in normal and non-executing modes."""
        # No second try after a failed comparison. Only the acoustic condition
        # selects a reference, neither the transcript nor the match score.
        reference = self.load(noisy=True) if result.get("broadband") else self.load()
        if result.get("spk_frames", 0) < 65:
            raise ValueError("Голос не подтверждён. Скажите более длинную фразу.")
        candidate = unit(result.get("spk"))
        if reference.shape != candidate.shape:
            raise ValueError("Профиль изменился. Повторите команду.")
        score = float(reference @ candidate)
        # Keep the displayed whole number and the decision consistent at the boundary.
        level = min(100, max(0, int(score * 100 + 1e-5)))
        indicator(level)
        threshold = self.db.get("threshold", DEFAULT_THRESHOLD)
        if type(threshold) is not int or not 30 <= threshold <= 95:
            raise ValueError("Проверьте порог совпадения в разделе «Голос».")
        if level < threshold:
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
            else "Заметен постоянный шум. Подойдите ближе к микрофону или отключите источник шума."
            if broadband_noise(x)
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

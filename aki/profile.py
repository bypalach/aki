"""Speaker verification with Windows per-user DPAPI protection."""

import stat

import numpy as np

from .core import WAKE, activate, clean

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


class VoiceError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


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
        from pathlib import Path
        from tempfile import NamedTemporaryFile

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

    def present(self):
        try:
            if not stat.S_ISREG(self.path.lstat().st_mode):
                raise VoiceError(
                    "PROFILE",
                    "Голосовой профиль недоступен. Проверьте файл профиля в папке AKI.",
                )
            return True
        except FileNotFoundError:
            return False
        except OSError:
            raise VoiceError(
                "PROFILE",
                "Голосовой профиль недоступен. Проверьте права чтения папки AKI.",
            ) from None

    def load(self, *, noisy=False):
        if not self.present():
            raise VoiceError(
                "PROFILE",
                "Голосовой профиль не найден. Зарегистрируйте голос в разделе «Голос».",
            )
        try:
            with self.path.open("rb") as file:
                encrypted = file.read(16385)
        except OSError:
            raise VoiceError(
                "PROFILE",
                "Голосовой профиль недоступен. Проверьте права чтения файла профиля.",
            ) from None
        if not 0 < len(encrypted) <= 16384:
            raise VoiceError(
                "PROFILE",
                "Голосовой профиль недоступен. Неверный размер файла. Проверьте резервную копию.",
            )
        try:
            import win32crypt
        except ImportError:
            raise VoiceError(
                "PROFILE",
                "Голосовой профиль недоступен. Проверьте установку AKI и Windows DPAPI. Запишите образцы заново только при необходимости.",
            ) from None
        try:
            data = win32crypt.CryptUnprotectData(encrypted, None, None, None, 1)[1]
        except Exception:  # noqa: BLE001 — never expose provider diagnostics
            # Windows may report the same error for corrupt data or a different
            # account. Do not show raw exceptions or overwrite either profile.
            raise VoiceError(
                "PROFILE",
                "Голосовой профиль недоступен. Не удалось расшифровать его через Windows DPAPI. "
                "Проверьте исходную учётную запись Windows. Запишите образцы заново только при необходимости.",
            ) from None
        try:
            if data.startswith(DUAL_HEADER):
                matrix = np.frombuffer(
                    data, dtype="f", offset=len(DUAL_HEADER)
                ).reshape(2, WESPEAKER_DIM)
                primary, alternate = (unit(row) for row in matrix)
                return alternate if noisy else primary
            return unit(np.frombuffer(data, dtype="f"))
        except (AttributeError, TypeError, ValueError):
            raise VoiceError(
                "PROFILE",
                "Голосовой профиль недоступен. Неподдерживаемый формат или повреждение данных. Проверьте резервную копию.",
            ) from None

    def legacy(self):
        """Pre-0.1.3 DPAPI profiles have exactly 128 floats. Never convert vectors."""
        return self.present() and self.load().size == VOSK_DIM

    def verify_speaker(self, result, indicator):
        """Apply the same owner threshold in normal and non-executing modes."""
        # No second try after a failed comparison. Only the acoustic condition
        # selects a reference, neither the transcript nor the match score.
        reference = self.load(noisy=True) if result.get("broadband") else self.load()
        frames = result.get("spk_frames", 0)
        if not isinstance(frames, (int, np.integer)) or frames < 65:
            raise VoiceError(
                "SHORT",
                "Слишком мало речи для сравнения. Скажите более длинную фразу, например «Аки, скажи сколько сейчас времени».",
            )
        try:
            candidate = unit(result.get("spk"))
        except (ValueError, TypeError, OverflowError):
            raise VoiceError(
                "SHORT",
                "Не удалось выделить голос для сравнения. Скажите более длинную фразу без шума.",
            ) from None
        if reference.shape != candidate.shape:
            raise VoiceError(
                "PROFILE",
                "Профиль изменился или не подходит к модели диктора. Проверьте модель в разделе «Голос».",
            )
        score = float(reference @ candidate)
        # Keep the displayed whole number and the decision consistent at the boundary.
        level = min(100, max(0, int(score * 100 + 1e-5)))
        indicator(level)
        threshold = self.db.get("threshold", DEFAULT_THRESHOLD)
        if type(threshold) is not int or not 30 <= threshold <= 95:
            raise VoiceError("PROFILE", "Проверьте порог совпадения в разделе «Голос».")
        if level < threshold:
            raise VoiceError(
                "MISMATCH",
                "Голос не подтверждён. Голос не совпал с профилем владельца. Проверьте микрофон и повторите в тишине.",
            )

    @staticmethod
    def confident(result):
        words = result.get("result")
        if not isinstance(words, (list, tuple)) or not words:
            return False
        values = [w.get("conf") if isinstance(w, dict) else None for w in words]
        return bool(
            all(type(value) in (float, int) and 0.48 <= value <= 1 for value in values)
            and np.mean(values) >= 0.77
        )

    @staticmethod
    def input_quality(samples):
        """The same input thresholds apply to both non-executing checks."""
        x = np.asarray(samples, dtype="f")
        if not x.size or not np.isfinite(x).all():
            return "SILENCE", "Не удалось измерить уровень звука."
        level = float(np.sqrt(np.mean(x * x)))
        if level == 0:
            return (
                "SILENCE",
                "Слабый вход • нет сигнала. Проверьте микрофон и устройство ввода.",
            )
        if np.mean(abs(x) > 0.99) > 0.015:
            return "INPUT_CLIPPED", "Микрофон перегружен. Уменьшите усиление."
        if level < 0.008:
            return "INPUT_WEAK", "Слабый сигнал. Говорите ближе к микрофону."
        if broadband_noise(x):
            return (
                "INPUT_NOISE",
                "Заметен постоянный шум. Подойдите ближе к микрофону или отключите источник шума.",
            )
        return "INPUT_OK", "Уровень звука в норме."

    def test_name(self, samples, result):
        """One explicit local check only. Never authorize, route or journal a phrase."""
        quality_code, quality = self.input_quality(samples)
        raw = result.get("text", "").strip()
        text = self.wake_text(result)
        if not raw or quality_code == "SILENCE":
            return (quality_code, "WAKE_EMPTY"), quality + " Слова не распознаны."
        if not WAKE.match(text):
            stage = "WAKE_MISS"
            verdict = "Обращение не распознано. Начните с «Аки»."
        elif not self.confident(result):
            stage = "WAKE_UNCLEAR"
            verdict = "Имя найдено, но уверенности в произнесённой фразе недостаточно."
        elif text != raw:
            stage = "WAKE_ALIAS"
            verdict = "Обращение принято по включённой настройке «Окей»."
        else:
            stage = "WAKE_FOUND"
            verdict = "Имя распознано."
        preview = " ".join(raw.split())[:160]
        return (
            quality_code,
            stage,
        ), f"{quality} {verdict} Распознано на ПК — «{preview}»."

    def probe(
        self, samples, result, indicator=lambda x: None, *, step=lambda code: None
    ):
        """Report signal quality and recognition, never emit or persist a command."""
        x = np.asarray(samples, dtype="f")
        code, quality = self.input_quality(x)
        if code == "SILENCE":
            step(code)
            return quality
        wake = (
            "Имя услышано."
            if WAKE.match(self.wake_text(result))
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
            step("VERIFIED")
        except ValueError as error:
            owner = str(error)
            step(getattr(error, "code", "PROFILE"))
        if not WAKE.match(self.wake_text(result)):
            step("NO_NAME")
        elif not self.confident(result):
            step("UNCLEAR")
        return f"{x.size / 16000:.1f} с  •  {quality} {owner} {wake} {clarity}"

    def wake_text(self, result):
        text = result.get("text", "").strip()
        if self.db.get("okay", False) and (text == "окей" or text.startswith("окей ")):
            return "аки" + text[4:]
        return text

    def authorize(
        self,
        result,
        manual=False,
        asleep=False,
        indicator=lambda x: None,
        *,
        require_owner=False,
    ):
        text = self.wake_text(result)
        command = activate(
            text, manual and not asleep, self.db.get("free", False) and not asleep
        )
        if not command or asleep and clean(command) not in ("проснись", "пробудись"):
            return ""
        if require_owner or self.db.get("verify", True):
            self.verify_speaker(result, indicator)
        if not self.confident(result):
            raise VoiceError(
                "UNCLEAR", "Не уверен, что правильно расслышал. Повторите."
            )
        return command

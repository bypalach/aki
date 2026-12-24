"""Local PCM source using the same callback contract as PortAudio."""

from contextlib import contextmanager
from threading import Event, Thread
from types import SimpleNamespace
from time import monotonic
from unittest.mock import MagicMock


def callback_driver():
    driver = MagicMock()
    driver.query_devices.return_value = {"default_samplerate": 16000}
    stream = MagicMock()

    @contextmanager
    def open_stream(*, callback, samplerate, blocksize, **options):
        assert callback is not None
        done = Event()
        failures = []

        def play():
            due = monotonic()
            try:
                while not done.is_set():
                    data, overflow = stream.read(blocksize)
                    if done.is_set():
                        return
                    callback(
                        data, len(data), None, SimpleNamespace(input_overflow=overflow)
                    )
                    due += len(data) / samplerate
                    # One packet at a time, also when the source yields silence.
                    done.wait(max(0, due - monotonic()))
            except (OSError, StopIteration):
                # The input has ended. The listener detects loss via its own timeout.
                return
            except Exception as exc:
                failures.append(exc)

        thread = Thread(target=play, daemon=True)
        thread.start()
        try:
            yield stream
        finally:
            done.set()
            thread.join(6)
            assert not thread.is_alive()
            if failures:
                raise failures[0]

    driver.InputStream.side_effect = open_stream
    return driver, stream

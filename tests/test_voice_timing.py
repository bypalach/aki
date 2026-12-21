"""Validate the sample clock without loading any speech models."""

from unittest.mock import Mock

import numpy as np
import pytest

from checks.voice_timing import BLOCK, endpoint, segment


def test_vad_wait_uses_sample_clock_not_cpu_time():
    data = np.zeros(BLOCK * 4, dtype="f")
    data[BLOCK - 1] = -0.05
    data[2 * BLOCK] = 0.001
    detector = Mock()
    detector.empty.side_effect = [True, True, False]
    detector.front.samples = [0.2, 0.3]
    audio, decision = segment(detector, data)
    assert decision - endpoint(data) == 2 * BLOCK
    assert detector.accept_waveform.call_count == 3
    assert len(audio) == 2
    detector.pop.assert_called_once()


def test_no_speech_or_missing_vad_result_is_not_a_timing():
    silence = np.zeros(BLOCK, dtype="f")
    with pytest.raises(ValueError, match="No synthetic speech"):
        endpoint(silence)
    with pytest.raises(ValueError, match="did not emit"):
        segment(Mock(), silence)

"""Local second pass for Discord, absent from the bundled RU vocabulary."""

import json
import re

from .profile import Profile

# Only a complete, affirmative, single-app request can start a second pass.
# A homophone alone is never enough evidence to substitute an app name.
_REQUEST = re.compile(
    r"(?P<prefix>(?:(?:(?:эй|слушай) )?аки )?"
    r"(?P<action>открой|запусти|переключись на|переключись в|перейди в окно)) (?:дисконт|де с карты|ди с карты)"
)
# Both syllables are in the Vosk small RU lexicon. Include real competing
# targets and unknown speech to avoid forcing an arbitrary name to match.
_CHOICES = ("дис корд", "дисконт", "диск", "диско", "карты", "не", "код")


def _match(model, pcm, prefix):
    import vosk

    grammar = [prefix + word for word in _CHOICES]
    if prefix:
        grammar.append("не")
    grammar.append("[unk]")
    decoder = vosk.KaldiRecognizer(
        model, 16000, json.dumps(grammar, ensure_ascii=False)
    )
    decoder.SetWords(True)
    decoder.AcceptWaveform(pcm)
    data = json.loads(decoder.FinalResult())
    words = data.get("result", [])
    expected = prefix + "дис корд"
    return (
        data.get("text") == expected
        and [word["word"] for word in words] == expected.split()
        and all(0.90 <= word["conf"] <= 1.0 for word in words)
    )


def discord_command(model, result, pcm):
    """Return a candidate for the regular command router, never grant activation.

    Preserve the first-pass transcript, confidence and speaker data. Require
    agreement on both the instruction and the time-aligned name alone.
    """
    try:
        text = result["text"]
        heard = _REQUEST.fullmatch(text)
        if not heard or not Profile.confident(result):
            return ""
        words = result["result"]
        if [w["word"] for w in words] != text.split():
            return ""
        prefix = heard["prefix"]
        # Never reuse samples from the wake word or verb as evidence for
        # the app. Verify every boundary, including multi-word targets.
        start = round(words[len(prefix.split())]["start"] * 16000)
        end = 0
        for word in words:
            left = round(word["start"] * 16000)
            right = round(word["end"] * 16000)
            if not end <= left < right:
                return ""
            end = right
        if not 0 < start < end <= len(pcm) // 2 or not 3200 <= end - start <= 24000:
            return ""
        instruction = pcm
        # In a named window switch the extra wake syllables distort the
        # long "переключись на" grammar. Decode the verb and target together
        # with 50 ms of onset context. Wake and owner verification still use
        # the original full recording. Switching always needs confirmation.
        action = heard["action"]
        if action.startswith("пере") and prefix != action:
            verb = words[len(prefix.split()) - len(action.split())]
            onset = max(0, round(verb["start"] * 16000) - 800)
            instruction = pcm[2 * onset :]
            prefix = action
        if _match(model, instruction, prefix + " ") and _match(
            model, pcm[2 * start : 2 * end], ""
        ):
            return heard["action"] + " дискорд"
    except Exception:
        # Vosk raises plain Exception on decoder failure. Keep the original
        # request for clarification if the optional recheck is unavailable.
        pass
    return ""

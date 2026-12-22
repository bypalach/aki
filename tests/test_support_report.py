"""A support TXT should disclose fixed diagnostics only, even on bad settings."""

from contextlib import closing

import pytest

from aki import diagnostics, models
from aki.storage import Store


@pytest.fixture
def db(tmp_path):
    with closing(Store(tmp_path)) as store:
        yield store


def test_snapshot_has_no_user_text_or_content_checks(db, monkeypatch):
    sentinel = "private-AKI-marker"
    for key in ("input_name", "owner", "output_name", "threshold"):
        db.set(key, sentinel)
    db.add("event", sentinel)
    db.add("diagnostic", sentinel)
    db.set("voice_log", True)
    db.set("verify", False)
    db.set("free", {"name": sentinel})
    db.set("command_giga", True)
    db.set("okay", 1)
    db.db.execute("INSERT INTO prefs VALUES ('hard_mute', 'invalid-json')")
    db.db.execute(
        "INSERT INTO items(kind,body,stamp) VALUES ('diagnostic','MISMATCH',?)",
        (sentinel,),
    )

    def fast_only(root, key, *, full=False):
        assert root == db.root / "models" and not full
        return key in ("Речь RU", models.GIGA)

    monkeypatch.setattr(models, "valid", fast_only)
    report = diagnostics.report(db)
    assert "Проверка владельца · нет" in report
    assert "Обращение без имени · неизвестно" in report
    assert "Принимать «окей» за имя · неизвестно" in report
    assert "Запрет автозахвата · неизвестно" in report
    assert "GigaAM для команд · да" in report
    assert "Журнал текста обращений · да" in report
    assert "Речь RU, GigaAM v4" in report
    assert all(
        token not in report
        for token in (sentinel, str(db.root), "MISMATCH", "invalid-json")
    )


def test_inaccessible_model_directory_does_not_modify_db(db):
    db.set("model_directory", "not-a-valid-path")
    report = diagnostics.report(db)
    assert "проверьте выбранную папку" in report
    assert "not-a-valid-path" not in report
    assert "Проверка владельца · да" in report
    assert "GigaAM для команд · нет" in report
    assert not db.rows("event") and not db.rows("diagnostic")


def test_distinguish_voice_from_keyboard_and_clear_after_success(db):
    for code in ("ASR", "VOICE", "CLARIFY", "KEYS", "APP", "LOCAL_FAIL"):
        diagnostics.trace(db, code)
    report = diagnostics.report(db)
    summary, events = report.split("Ход обработки")
    assert "CLARIFY" in summary and "LOCAL_FAIL" not in summary
    assert events.index("[CLARIFY]") < events.index("[LOCAL_FAIL]")
    for code in ("VOICE", "CLOCK", "DONE"):
        diagnostics.trace(db, code)
    assert "Последнее затруднение" not in diagnostics.report(db)
    assert "[CLARIFY]" in diagnostics.report(db)


def test_giga_diagnostic_fallback_and_recovery(db):
    for code in ("GIGA_CHECK", "GIGA_FAIL", "VOICE", "DONE"):
        diagnostics.trace(db, code)
    report = diagnostics.report(db)
    assert "Проверьте GigaAM v4" in report
    assert "[GIGA_CHECK]" in report and "[GIGA_FAIL]" in report
    diagnostics.trace(db, "GIGA_PROPOSAL")
    diagnostics.trace(db, "GIGA_MATCH")
    report = diagnostics.report(db)
    assert "Проверьте GigaAM v4" not in report
    assert "[GIGA_PROPOSAL]" in report and "[GIGA_MATCH]" in report


def test_tip_uses_current_session_and_latest_stage(db):
    for code in ("DENIED", "START", "SILENCE", "SIGNAL"):
        diagnostics.trace(db, code)
    assert "Последнее затруднение" not in diagnostics.report(db)
    for code in ("NO_NAME", "NAME", "MISMATCH", "INPUT_END"):
        diagnostics.trace(db, code)
    summary = diagnostics.report(db).split("Ход обработки")[0]
    assert "MISMATCH" in summary and "Проверить голос" in summary
    assert "NO_NAME" not in summary


def test_room_speech_does_not_erase_actionable_failures(db):
    for code in (
        "START",
        "CONTINUOUS",
        "INPUT",
        "SIGNAL",
        "ASR",
        "NAME",
        "ANY",
        "VOICE",
        "CLOCK",
        "DONE",
        "ASR",
        "NAME",
        "ANY",
        "GIGA_CHECK",
        "VOICE",
        "APP",
        "CLARIFY",
        "ASR",
        "NO_NAME",
        "ASR",
        "ASR_EMPTY",
        "KEYS",
        "LOCAL",
        "DONE",
    ):
        diagnostics.trace(db, code)
    summary, timeline = diagnostics.report(db).split("Ход обработки")
    assert "Начатые распознавания · 4" in summary
    assert "Без имени · 1" in summary and "Без слов · 1" in summary
    assert "Выполнено · 1" in summary and "Уточнение · 1" in summary
    assert "Передано голосом · 2" in summary
    assert "CLARIFY" in summary and "NO_NAME" not in summary
    assert "[NO_NAME]" in timeline and "[ASR_EMPTY]" in timeline
    diagnostics.trace(db, "START")
    assert "Последнее затруднение" not in diagnostics.report(db)


@pytest.mark.parametrize("begin", ["ONCE", "WAIT"])
def test_empty_direct_utterance_is_still_actionable(db, begin):
    for code in ("CONTINUOUS", "ASR", "NO_NAME", begin, "ASR", "ASR_EMPTY"):
        diagnostics.trace(db, code)
    summary = diagnostics.report(db).split("Ход обработки")[0]
    assert "ASR_EMPTY" in summary


def test_new_wake_check_replaces_previous_result(db):
    for code in ("WAKE_TEST", "INPUT_NOISE", "WAKE_MISS", "INPUT_END"):
        diagnostics.trace(db, code)
    assert "WAKE_MISS" in diagnostics.report(db).split("Ход обработки")[0]
    for code in ("WAKE_TEST", "INPUT_OK", "WAKE_FOUND", "INPUT_END"):
        diagnostics.trace(db, code)
    assert "Последнее затруднение" not in diagnostics.report(db)


def test_recycling_does_not_create_or_replace_microphone_problems(db):
    for code in ("START", "MIC_OFF", "MODEL_REMOVE_FAIL"):
        diagnostics.trace(db, code)
    summary, steps = diagnostics.report(db).split("Ход обработки")
    assert "Последнее затруднение" not in summary
    assert "[MODEL_REMOVE_FAIL]" in steps
    for code in ("MISMATCH", "MODEL_REMOVE_FAIL", "MODEL_REMOVED"):
        diagnostics.trace(db, code)
    summary, steps = diagnostics.report(db).split("Ход обработки")
    assert "MISMATCH" in summary and "Проверить голос" in summary
    assert "MODEL_REMOVE" not in summary and "[MODEL_REMOVED]" in steps

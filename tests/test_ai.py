from aki.intelligence import Brain, proposal
from aki.storage import Store
from aki.core import Engine
import pytest


@pytest.mark.parametrize(
    "raw",
    [
        "{}",
        '"time"',
        '{"action":"shutdown"}',
        '{"action":"time","args":"x"}',
        '{"action":"volume","percent":true}',
        '{"action":"volume","percent":200}',
        '{"action":[]}',
        "вызови процесс",
    ],
)
def test_reject(raw):
    assert proposal(raw) is None


def test_lazy(tmp_path):
    e = Engine(Store(tmp_path))
    e.ai = Brain(e)
    assert ":" in e.run("время")
    assert e.ai.model is None
    assert "модель" in e.run("объясни гравитацию")
    e.ai.generate = lambda *args: '{"action":"time"}'
    assert e.run("выполни покажи время") == "Отменено."
    assert e.ai.summarize("Запусти программу") == '{"action":"time"}'


def test_invalid_model_object():
    for raw in ['{"action":"unknown","action":"youtube"}', None, "x" * 1024]:
        assert proposal(raw) is None


def test_schema_and_confirmation(tmp_path):
    from unittest.mock import Mock
    from aki.assistant import create
    from aki.intelligence import ACTION_SCHEMA

    db = Store(tmp_path)
    desktop = Mock()
    denied = []
    e = create(db, lambda level, cmd: denied.append(cmd) or False, desktop)
    model = Mock()
    e.ai.load = lambda: model
    model.create_chat_completion.return_value = {
        "choices": [{"message": {"content": '{"action":"volume","percent":55}'}}]
    }
    assert e.run("Выполни установи громкость на пятьдесят пять") == "Отменено."
    assert denied == ["громкость 55"] and not desktop.mock_calls
    assert (
        model.create_chat_completion.call_args.kwargs["response_format"]["schema"]
        == ACTION_SCHEMA
    )
    assert not e.chat.history


def test_generator_cancellation(tmp_path):
    from aki.assistant import create
    from unittest.mock import Mock

    engine = create(Store(tmp_path))
    released = []

    def pieces():
        try:
            yield {"choices": [{"delta": {"content": "Первое слово"}}]}
            engine.cancel.set()
            yield {"choices": [{"delta": {"content": "Второе слово"}}]}
            raise AssertionError("Continued after interruption")
        finally:
            released.append(True)

    model = Mock()
    engine.ai.load = lambda: model
    model.create_chat_completion.return_value = pieces()
    assert engine.run("Большой вопрос") == "Отменено."
    assert released == [True] and not engine.chat.history
    assert engine.run("Сколько будет 5+2") == "7"

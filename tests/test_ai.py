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

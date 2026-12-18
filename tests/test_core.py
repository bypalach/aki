from aki.core import Engine, activate
from aki.storage import Store
import pytest


@pytest.fixture
def engine(tmp_path):
    return Engine(Store(tmp_path))


@pytest.mark.parametrize("prefix", ["Эй, Аки, ", "Слушай Аки ", "AKI ", "аки! "])
def test_wake(prefix):
    assert activate(prefix + "время") == "время"
    assert not activate("какие новости")


def test_permission(engine):
    calls = []
    engine.register("power", "стоп", lambda m: calls.append(True), "стоп", 2)
    assert engine.run("стоп") == "Отменено."
    engine.confirm = lambda *_: True
    engine.run("стоп", "phone")
    engine.run("стоп", "model")
    assert not calls
    engine.run("стоп")
    assert calls == [True]


def test_store(engine):
    db = engine.db
    db.set("a", "Палач")
    db.close()
    assert Store(db.root).get("a") == "Палач"


def test_sleep(engine):
    engine.run("усни")
    assert not engine.run("время")
    assert engine.run("Аки, проснись")
    assert ":" in engine.run("время")


def test_sleep_stops_sequence(engine):
    calls = []
    engine.register(
        "app", "открой блокнот", lambda _: calls.append(True), "Открой блокнот"
    )
    assert engine.run("Усни и открой блокнот") == "Спящий режим."
    assert engine.sleeping and not calls

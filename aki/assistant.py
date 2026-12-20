"""Composition root for both interactive and headless use."""

from .core import Engine
from . import (
    files,
    basic,
    web,
    productivity,
    memory,
    control,
    vision,
    mail,
    places,
    catalog,
    channels,
    window_actions,
    listening,
    utilities,
)
from .intelligence import Brain
from .scenarios import Scenarios


def create(db, confirm=lambda *_: False, desktop=None, plugins=()):
    e = Engine(db, confirm)
    e.ai = Brain(e)
    for plugin in (
        places,
        catalog,
        channels,
        window_actions,
        listening,
        utilities,
        control,
        vision,
        files,
        memory,
        productivity,
        web,
        mail,
    ):
        plugin.install(e)
    for plugin in plugins:
        plugin.install(e)
    basic.install(e, desktop)
    e.scenarios = Scenarios(e)
    return e

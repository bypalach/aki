"""Local audio endpoints and Windows media session intents."""

from contextlib import contextmanager
import re
from . import media, windows
from .core import Clarify
from .basic import NUM, number

COMMANDS = {
    "stop": "останови воспроизведение|останови плеер",
    "shuffle": "включи перемешивание|включи случайный порядок",
    "ordered": "выключи перемешивание|включи по порядку|выключи перемешивания",
    "start": "включи трек сначала|перемотай в начало|начни трек заново",
    "position": "сколько осталось до конца трека|позиция воспроизведения",
    "status": "статус плеера|музыка играет",
    "player": "какой плеер активен|кто играет музыку",
    "album": "назови альбом|какой альбом играет",
    "players": "покажи открытые плееры|покажи открытые плеере|покажи медиасеансы|покажи медиа сеансы",
}
SPEED = {
    "вдвое медленнее": 0.5,
    "обычная": 1.0,
    "один и четверть": 1.25,
    "полтора": 1.5,
    "1,5": 1.5,
    "1.5": 1.5,
    "вдвое быстрее": 2.0,
    "два": 2.0,
}
KINDS = {
    "наушники": (
        "наушники",
        "головные телефоны",
        "headphones",
        "headset",
        "гарнитура",
        "earbuds",
    ),
    "колонки": ("динамики", "колонки", "speakers"),
    "динамики": ("динамики", "колонки", "speakers"),
}


@contextmanager
def endpoint():
    windows.windows()
    import pythoncom

    pythoncom.CoInitialize()
    try:
        from pycaw.utils import AudioUtilities, ERole

        yield AudioUtilities, ERole
    finally:
        pythoncom.CoUninitialize()


def output_id(devices, name):
    keys = KINDS.get(name, (name,))
    matches = [
        d
        for d in devices
        if any(
            re.search(
                r"(?<!\w)" + re.escape(k) + r"(?!\w)", (d.FriendlyName or "").lower()
            )
            for k in keys
        )
    ]
    if not matches:
        raise Clarify("Выход не найден. Скажите «Устройства вывода».")
    if len(matches) > 1:
        raise Clarify(
            "Несколько выходов. Скажите «Переключи звук на устройство» и номер.\n"
            + "\n".join(
                f"{i}. {d.FriendlyName}"
                for i, d in enumerate(devices, 1)
                if d in matches
            )
        )
    return matches[0]


def prepare_output(m):
    with endpoint() as (api, _):
        d = output_id(api.GetAllDevices(data_flow=0, device_state=1), m[1])
        return "Изменить вывод Windows • " + d.FriendlyName, d.id


def set_output(identifier):
    with endpoint() as (api, role):
        if not any(
            d.id == identifier for d in api.GetAllDevices(data_flow=0, device_state=1)
        ):
            raise Clarify("Аудиовыход отключён. Повторите выбор.")
        api.SetDefaultDevice(identifier, [role.eConsole, role.eMultimedia])
        d = api.GetSpeakers()
        if not d or d.id != identifier:
            raise Clarify("Windows не подтвердила смену аудиовыхода.")
        return "Вывод Windows • " + d.FriendlyName


def audio_info(key):
    with endpoint() as (api, _):
        if key == "inputs":
            names = [
                d.FriendlyName for d in api.GetAllDevices(data_flow=1, device_state=1)
            ]
            return (
                "Микрофоны • " + ", ".join(names)
                if names
                else "Нет активных микрофонов."
            )
        d = api.GetMicrophone() if key == "mic" else api.GetSpeakers()
        if not d:
            raise Clarify("Нет активного устройства.")
        if key == "volume":
            v = d.EndpointVolume
            return f"Громкость {round(v.GetMasterVolumeLevelScalar() * 100)}%." + (
                " Звук отключён." if v.GetMute() else ""
            )
        return "По умолчанию в Windows • " + d.FriendlyName


def install(e):
    # Provide an explicit hardware-key fallback for players without WinRT.
    e.register(
        "media_key",
        r"(?:нажми|нажмите) (?:медиаклавишу|клавишу) (следующий|предыдущий) трек",
        lambda m: e.desktop.keys(176 if m[1] == "следующий" else 177),
        "Нажми медиаклавишу следующий трек",
        2,
    )
    for action, phrase in COMMANDS.items():
        e.register(
            "player_" + action,
            phrase,
            lambda m, k=action: media.session_command(k),
            phrase.split("|")[0].capitalize(),
            remote=False,
        )

    def seek(m):
        seconds = int(m[2]) if m[2].isdigit() else number(m[2])
        return media.session_command("seek", seconds if m[1] == "вперед" else -seconds)

    e.register(
        "player_seek",
        r"перемотай (?:трек |видео )?(вперед|назад) на (\d{1,3}|[а-я]+(?: [а-я]+)?) секунд(?:[ыу]|[- ]то)?",
        seek,
        "Перемотай вперед на десять секунд",
        remote=False,
    )
    e.register(
        "player_rate",
        r"скорость воспроизведения (" + "|".join(map(re.escape, SPEED)) + ")",
        lambda m: media.session_command("speed", SPEED[m[1]]),
        "Скорость воспроизведения полтора",
        remote=False,
    )
    targets = {
        "спотифай": "spotify",
        "spotify": "spotify",
        "влс": "vlc",
        "vlc": "vlc",
        "медиаплеере": "медиаплеере",
    }

    def named(m):
        if m[1] not in targets:
            raise Clarify("Для этого приложения нет проверенного медиасеанса.")
        return media.session_command(windows.MEDIA[m[2]], player=targets[m[1]])

    e.register(
        "target_player",
        r"в ([\w .-]{1,35}?) ("
        + "|".join(windows.MEDIA.keys() - {"переключи воспроизведение"})
        + ")",
        named,
        "В Spotify поставь на паузу",
        remote=False,
    )
    e.register(
        "named_output",
        r"(?:переключи|переведи|выведи) звук на (?!устройств[ао] (?:\d|(?:"
        + "|".join(NUM)
        + r")\b))(.{2,80})",
        set_output,
        "Переключи звук на наушники",
        2,
        prepare=prepare_output,
    )
    for key, phrase in {
        "inputs": "покажи микрофоны|список микрофонов",
        "mic": "какой микрофон выбран|микрофон по умолчанию",
        "out": "куда идет звук|текущий аудиовыход",
        "volume": "какая сейчас громкость|уровень громкости",
    }.items():
        e.register(
            "audio_" + key,
            phrase,
            lambda m, k=key: audio_info(k),
            phrase.split("|")[0].capitalize(),
            remote=False,
        )

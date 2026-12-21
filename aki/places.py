"""Local Windows 11 destinations. Only table constants reach ShellExecute."""

import ctypes
import os
import re
import subprocess
from pathlib import Path
from uuid import UUID

from .windows import windows

# Keep complete labels only. Russian examples come first so offline speech
# synthesis and recognition do not silently drop a Latin product name.
# Microsoft Learn: /windows/apps/develop/launch/launch-settings
SETTINGS = {
    "privacy-microphone": "настройки микрофона|доступ к микрофону|разрешения микрофона",
    "privacy-webcam": "доступ к камере|разрешения камеры",
    "bluetooth": "блютуз|bluetooth|блютус|настройки блютуза|настройки блютуса|настройки bluetooth",
    "sound": "настройки звука|параметры звука",
    "sound-devices": "звуковые устройства|аудиоустройства",
    "sound-defaultinputproperties": "свойства микрофона",
    "sound-defaultoutputproperties": "свойства динамиков",
    "apps-volume": "микшер громкости|микшер",
    "display": "настройки экрана|экран|параметры дисплея",
    "display-advanced": "частоту обновления экрана|дополнительные параметры дисплея",
    "display-advancedgraphics": "настройки графики",
    "nightlight": "ночной свет",
    "powersleep": "параметры питания|настройки питания|питание и батарею",
    "batterysaver-usagedetails": "использование батареи",
    "notifications": "настройки уведомлений|уведомления",
    "multitasking": "многозадачность|настройки многозадачности",
    "clipboard": "настройки буфера обмена",
    "storagesense": "параметры хранилища|хранилище|параметры хранилище|настройки хранилища",
    "disksandvolumes": "диски и тома",
    "about": "сведения о компьютере|сведения о системе|информацию о системе",
    "network-status": "параметры сети|настройки сети",
    "network-wifi": "вай фай|вайфай|wi-fi|wifi|настройки вайфая",
    "network-wifisettings": "известные сети",
    "network-ethernet": "проводную сеть|ethernet|параметры проводной сети|проводной сети|настройки проводной сети",
    "network-vpn": "ви пи эн|vpn|впн|вэ пэ эн|настройки vpn|настройки ви пи эн",
    "network-proxy": "настройки прокси",
    "network-mobilehotspot": "мобильную точку доступа|мобильный хот спот|мобильный хот-спот|мобильный хотспот",
    "network-advancedsettings": "дополнительные параметры сети",
    "printers": "принтеры|принтеры и сканеры",
    "mousetouchpad": "настройки мыши|параметры мыши",
    "devices-touchpad": "настройки тачпада|сенсорную панель",
    "camera": "настройки камеры|камеры",
    "usb": "настройки ю эс би|настройки usb|настройки юэсби|параметры ю эс би|параметры usb",
    "typing": "настройки ввода|параметры ввода|настройки ввода текста",
    "regionlanguage": "язык и регион|настройки языка",
    "dateandtime": "дату и время|настройки времени",
    "startupapps": "автозагрузку|автозагрузка|авто загрузку|авто загрузка|настройки автозагрузки",
    "appsfeatures": "установленные приложения|список установленных приложений|установленные приложение",
    "defaultapps": "приложения по умолчанию|приложение по умолчанию|приложение по-умолчанию|приложения по-умолчанию",
    "gaming-gamemode": "настройки игрового режима",
    "gaming-gamedvr": "настройки записи игр|настройки записи игры",
    "personalization": "персонализацию|персонализация|персонализации|настройки персонализации",
    "personalization-background": "настройки фона|обои",
    "themes": "темы оформления|тему оформления|тема оформления|тема оформление|темы оформление",
    "taskbar": "настройки панели задач",
    "lockscreen": "настройки экрана блокировки",
    "fonts": "шрифты",
    "easeofaccess-magnifier": "настройки лупы",
    "easeofaccess-visualeffects": "визуальные эффекты",
    "easeofaccess-keyboard": "настройки клавиатуры",
    "privacy": "конфиденциальность",
    "windowsupdate": "центр обновления виндовс|центр обновления windows|центр обновления виндоус|центр обновлений виндовс",
    "windowsupdate-history": "журнал обновлений|историю обновлений",
    "troubleshoot": "устранение неполадок|устранения неполадок|средства устранения неполадок",
}
TOOLS = {
    "Taskmgr.exe": (
        "диспетчер задач|диспетчер задач виндовс|диспечер задач|диспетчера задач|диспечера задач|диспетчер задач windows|диспетчер задач виндоус"
    ),
    "control.exe": "панель управления|панели управления",
    "resmon.exe": "монитор ресурсов|мониторы ресурсов|монитора ресурсов",
    "msinfo32.exe": "системную информацию",
    "devmgmt.msc": "диспетчер устройств|диспетчера устройств|диспечер устройств",
    "diskmgmt.msc": "управление дисками|управления дисками",
    "eventvwr.msc": "просмотр событий",
    "services.msc": "службы виндовс|службы windows|службы виндоус|системные службы",
    "taskschd.msc": "планировщик заданий",
    "charmap.exe": "таблицу символов",
    "winver.exe": "версию виндовс|версию windows|версию виндоус|версия виндовс|версия windows",
}
# FOLDERID constants, not assumed English names or guessed paths under USERPROFILE.
FOLDERS = {
    "374DE290-123F-4565-9164-39C4925E467B": "загрузки|папку загрузок|папку загрузки",
    "FDD39AD0-238F-46AF-ADB4-6C85480369C7": "документы|мои документы|папку документы",
    "B4BFCC3A-DB2C-424C-B029-7FE99A87C641": "рабочий стол|папку рабочего стола",
    "33E28130-4E1E-4676-835A-98395C3BC3BB": "изображения|папку изображений",
    "4BD8D571-6D19-48D3-BE97-422220080E43": "папку музыка|папку музыки",
    "18989B1D-99B5-455B-841C-AB7C74E4DDFC": "видеозаписи|папку видео|папку видеозаписей",
    "B7BEDE81-DF94-4682-A7D8-57A52620B86F": "папку скриншотов|снимки экрана",
    "5E6C858F-0E22-4760-9AFE-EA3317B67173": "папку пользователя|домашнюю папку",
}
PLACES = {**SETTINGS, **TOOLS, **FOLDERS}
OPEN = (
    r"(?:открой|открыть|покажи|запусти|(?:зайди|перейди|войди) (?:в|во|на)) (?:мне )?"
)


def known_folder(key):
    if key not in FOLDERS:
        raise ValueError("Нет такой папки.")
    ptr = ctypes.c_wchar_p()
    guid = ctypes.create_string_buffer(UUID(key).bytes_le)
    try:
        hr = ctypes.windll.shell32.SHGetKnownFolderPath(
            ctypes.byref(guid), 0, None, ctypes.byref(ptr)
        )
        if hr or not ptr.value:
            raise ValueError("Windows не нашла эту папку.")
        path = Path(ptr.value)
        if not path.is_absolute() or not path.is_dir():
            raise ValueError("Папка недоступна.")
        return path
    finally:
        if ptr:
            ctypes.windll.ole32.CoTaskMemFree(ptr)


def launch(key):
    windows()
    if key in SETTINGS:
        os.startfile("ms-settings:" + key)
    elif key in TOOLS:
        root = Path(os.environ["SystemRoot"]) / "System32"
        if key.endswith(".msc"):
            subprocess.Popen([str(root / "mmc.exe"), str(root / key)])
        else:
            os.startfile(root / key)
    elif key in FOLDERS:
        os.startfile(known_folder(key))
    else:
        raise ValueError("Нет такого раздела.")
    return "Запрос передан Windows • " + PLACES[key].split("|")[0]


def install(e):
    for key, names in PLACES.items():
        pattern = OPEN + "(?:" + "|".join(map(re.escape, names.split("|"))) + ")"
        e.register(
            "place_" + key,
            pattern,
            lambda m, k=key: launch(k),
            "Открой " + names.split("|")[0],
            remote=False,
        )

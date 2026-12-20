"""Local Windows 11 destinations. Only table constants reach ShellExecute."""

import ctypes
import os
import re
import subprocess
from pathlib import Path
from uuid import UUID

from .windows import windows

# Microsoft Learn: /windows/apps/develop/launch/launch-settings
SETTINGS = {
    "privacy-microphone": "настройки микрофона|доступ к микрофону|разрешения микрофона",
    "privacy-webcam": "доступ к камере|разрешения камеры",
    "bluetooth": "bluetooth|блютуз|блютус|настройки блютуза",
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
    "storagesense": "параметры хранилища|хранилище",
    "disksandvolumes": "диски и тома",
    "about": "сведения о компьютере|сведения о системе|информацию о системе",
    "network-status": "параметры сети|настройки сети",
    "network-wifi": "вай фай|вайфай|wi-fi|wifi|настройки вайфая",
    "network-wifisettings": "известные сети",
    "network-ethernet": "ethernet|проводную сеть",
    "network-vpn": "vpn|впн|ви пи эн",
    "network-proxy": "настройки прокси",
    "network-mobilehotspot": "мобильный хот спот",
    "network-advancedsettings": "дополнительные параметры сети",
    "printers": "принтеры|принтеры и сканеры",
    "mousetouchpad": "настройки мыши|параметры мыши",
    "devices-touchpad": "настройки тачпада|сенсорную панель",
    "camera": "настройки камеры|камеры",
    "usb": "настройки usb",
    "typing": "параметры ввода|настройки ввода",
    "regionlanguage": "язык и регион|настройки языка",
    "dateandtime": "дату и время|настройки времени",
    "startupapps": "автозагрузку|автозагрузка",
    "appsfeatures": "установленные приложения|список установленных приложений",
    "defaultapps": "приложения по умолчанию",
    "gaming-gamemode": "настройки игрового режима",
    "gaming-gamedvr": "настройки записи игр",
    "personalization": "персонализацию|персонализация",
    "personalization-background": "настройки фона|обои",
    "themes": "темы оформления",
    "taskbar": "настройки панели задач",
    "lockscreen": "настройки экрана блокировки",
    "fonts": "шрифты",
    "easeofaccess-magnifier": "настройки лупы",
    "easeofaccess-visualeffects": "визуальные эффекты",
    "easeofaccess-keyboard": "настройки клавиатуры",
    "privacy": "конфиденциальность",
    "windowsupdate": "центр обновления windows|центр обновления виндовс",
    "windowsupdate-history": "журнал обновлений|историю обновлений",
    "troubleshoot": "устранение неполадок",
}
TOOLS = {
    "Taskmgr.exe": (
        "диспетчер задач|диспетчер задач виндовс|диспечер задач|диспетчера задач|диспечера задач"
    ),
    "control.exe": "панель управления",
    "resmon.exe": "монитор ресурсов",
    "msinfo32.exe": "системную информацию",
    "devmgmt.msc": "диспетчер устройств",
    "diskmgmt.msc": "управление дисками",
    "eventvwr.msc": "просмотр событий",
    "services.msc": "службы windows|службы виндовс",
    "taskschd.msc": "планировщик заданий",
    "charmap.exe": "таблицу символов",
    "winver.exe": "версию windows|версию виндовс",
}
# FOLDERID constants, not assumed English names or guessed paths under USERPROFILE.
FOLDERS = {
    "374DE290-123F-4565-9164-39C4925E467B": "загрузки|папку загрузок|папку загрузки",
    "FDD39AD0-238F-46AF-ADB4-6C85480369C7": "документы|мои документы|папку документы",
    "B4BFCC3A-DB2C-424C-B029-7FE99A87C641": "рабочий стол|папку рабочего стола",
    "33E28130-4E1E-4676-835A-98395C3BC3BB": "изображения|папку изображений",
    "4BD8D571-6D19-48D3-BE97-422220080E43": "папку музыка|папку музыки",
    "18989B1D-99B5-455B-841C-AB7C74E4DDFC": "папку видео|видеозаписи",
    "B7BEDE81-DF94-4682-A7D8-57A52620B86F": "папку скриншотов|снимки экрана",
    "5E6C858F-0E22-4760-9AFE-EA3317B67173": "папку пользователя|домашнюю папку",
}
PLACES = {**SETTINGS, **TOOLS, **FOLDERS}
OPEN = r"(?:открой|открыть|покажи|запусти|(?:зайди|перейди|войди) (?:в|во|на)) (?:мне )?"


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

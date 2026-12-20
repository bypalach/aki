from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics as fonts
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.colors import HexColor as rgb
from pathlib import Path
from PIL import Image

W, H = A4
for face, weight in (("normal", "Regular"), ("bold", "Bold")):
    fonts.registerFont(
        TTFont(face, "/usr/share/fonts/truetype/noto/NotoSans-" + weight + ".ttf")
    )
pdf = Canvas("docs/AKI-guide-ru.pdf", pagesize=A4, pageCompression=1)
pdf.setTitle("AKI • Установка и голосовое управление")
pdf.setSubject("Краткое руководство для Windows 11 x64")
pdf.setAuthor("AKI")
black = "#101116"
dark = "#292c34"
muted = "#575d6b"
pale = "#edf0f3"
red = "#bd0c2b"
white = "#ffffff"
glow = "#ff304f"


def box(x, y, w, h, color, rad=0):
    pdf.setFillColor(rgb(color))
    pdf.roundRect(x, H - y - h, w, h, rad, fill=1, stroke=0)


def txt(x, y, s, size=10, face="normal", color=dark, align="left", end=W - 34):
    width = fonts.stringWidth(s, face, size)
    if align == "right":
        x -= width
    if x + width > end + 0.01:
        print("OVERFLOW", s, x + width, ">", end)
    pdf.setFillColor(rgb(color))
    pdf.setFont(face, size)
    pdf.drawString(x, H - y, s)


def lines(x, y, s, width, size=10, step=15, color=dark):
    content = ""
    for word in s.split():
        piece = (content + " " + word).strip()
        if content and fonts.stringWidth(piece, "normal", size) > width:
            txt(x, y, content, size, "normal", color, end=x + width)
            y += step
            content = word
        else:
            content = piece
    if content:
        txt(x, y, content, size, "normal", color, end=x + width)
        y += step
    return y


def img(path, x, top, width):
    with Image.open(path) as im:
        h = width * im.height / im.width
    pdf.drawImage(path, x, H - top - h, width, h, mask="auto")
    return top + h


def header(page, title, subtitle):
    box(0, 0, W, 69, black)
    pdf.setStrokeColor(rgb(glow))
    pdf.setLineWidth(1.8)
    pdf.setLineJoin(1)
    points = [(39, 46), (51, 22), (63, 46), (51, 40), (39, 46)]
    for (x, y), (xx, yy) in zip(points, points[1:]):
        pdf.line(x, H - y, xx, H - yy)
    pdf.line(51, H - 40, 51, H - 33)
    txt(74, 43, "A K I", 21, "bold", white)
    txt(
        W - 40,
        38,
        "WINDOWS 11   /   x64     •     0.1.11   БЕТА",
        9,
        "bold",
        "#d9dbe2",
        "right",
    )
    txt(40, 118, title, 26, "bold", black)
    txt(40, 143, subtitle, 11, "normal", muted)
    box(40, H - 53, W - 80, 0.8, "#d8dce3")
    txt(40, H - 31, "AKI    /    Краткое руководство", 9, "bold", muted)
    txt(W - 40, H - 31, f"{page:02d}    /    04", 9, "bold", red, "right")


def num(x, y, n, title, desc, width=475):
    box(x, y - 16, 23, 23, "#fbe5ea", 6)
    txt(x + 6, y, str(n).zfill(2), 10, "bold", red)
    txt(x + 35, y, title, 12, "bold", black)
    return lines(x + 35, y + 19, desc, width, 10.2, 15)


header(
    1,
    "Первый запуск",
    "Для быстрых команд достаточно установить AKI. Остальное можно добавить позже.",
)
box(40, 169, 515, 236, black, 12)
img("docs/home.png", 49, 181, 309)
txt(381, 211, "ПРОВЕРКА БЕЗ СЕТИ", 9, "bold", glow)
txt(381, 243, "Который час?", 13, "bold", white)
txt(381, 267, "Посчитай 6 * 7", 13, "bold", white)
lines(
    381,
    303,
    "Введите фразы по очереди. Первая покажет время на ПК, вторая вернёт 42.",
    151,
    10,
    15,
    "#ced1d8",
)
txt(40, 442, "УСТАНОВКА", 10, "bold", red)
print(
    "step ends",
    num(
        40,
        474,
        1,
        "Проверьте файл",
        "Сравните SHA-256 файла AKI-Setup.exe со строкой в SHA256SUMS.txt. Сборка без цифровой подписи. Если Windows блокирует её, оставьте защиту включённой.",
    ),
)
box(75, 522, 480, 28, pale, 5)
txt(86, 540, r"Get-FileHash .\AKI-Setup.exe -Algorithm SHA256", 10, "bold", dark)
print(
    num(
        40,
        582,
        2,
        "Установите от обычного пользователя",
        "Запустите AKI-Setup.exe. Для переносимой версии распакуйте весь архив AKI-portable-x64.zip. Откройте AKI.exe рядом с папкой _internal.",
    )
)
print(
    num(
        40,
        658,
        3,
        "Пройдите мастер или пропустите настройку",
        "Мастер доступен повторно в «Настройках». В «Моделях ИИ» можно скачать одну Qwen3 или установить её из файла GGUF. Для диалога без сети см. стр. 3.",
    )
)
box(40, 718, 515, 55, "#f4f5f7", 8)
lines(
    54,
    740,
    "Волна на главной движется в такт голосу Аки. Чтобы отключить движение волны и переходы между страницами, снимите флажок «Анимация» в «Настройках».",
    488,
    10,
    15,
)
pdf.showPage()
header(
    2,
    "Голос и управление",
    "Распознавание речи и проверка диктора выполняются на вашем компьютере.",
)
print(
    num(
        40,
        189,
        1,
        "Для голосовых команд установите набор речи",
        "В «Моделях ИИ» нажмите «Скачать голосовой набор». Для установки без сети нажмите «Из архива» и выберите AKI-voice-ru.zip целиком. Дождитесь проверки SHA-256.",
    )
)
print(
    num(
        40,
        270,
        2,
        "Настройте проверку владельца",
        "В «Голосе» выберите микрофон. Запишите три фразы по 4–7 секунд. Можно включить «Принимать команды от любого голоса». Тогда команды смогут давать и окружающие.",
    )
)
print(
    num(
        40,
        356,
        3,
        "Попробуйте голосовую команду",
        "На главной нажмите «По имени в фоне». Скажите «Аки, который час?» или «Аки», затем команду за 6 секунд. При сбое откройте «Журнал событий» и нажмите «Сохранить диагностику».",
    )
)
box(40, 426, 515, 1, "#d8dce3")
txt(40, 459, "ПОЛЕЗНЫЕ КОМАНДЫ", 10, "bold", red)
rows = [
    ("Аки, замолчи", "Прервать озвучивание"),
    ("Аки, усни", "Ждать команды пробуждения"),
    ("Аки, проснись", "Вернуться к работе"),
    ("Аки, не беспокоить", "Отложить уведомления"),
    ("Отключи микрофон", "Полностью прекратить захват"),
]
for i, (left, right) in enumerate(rows):
    y = 489 + 24 * i
    txt(40, y, left, 9.1, "bold", black)
    txt(175, y, right, 9.1, "normal", muted, end=365)
    box(40, y + 9, 307, 0.55, "#d8dce3")
txt(40, 630, "ПУЛЬТ ДЛЯ ТЕЛЕФОНА", 10, "bold", red)
print(
    lines(
        40,
        652,
        "В доверенной домашней сети откройте «Устройства», выберите адрес и включите HTTPS. Отсканируйте QR-код. Проверьте сертификат, затем введите восемь цифр с ПК. Для микрофона нужен доверенный HTTPS.",
        310,
        9.9,
        15,
    )
)
bottom = img("docs/phone.png", 405, 445, 129)
print("phone end", bottom)
box(40, 733, 321, 40, "#fbe5ea", 7)
lines(
    50,
    749,
    "Голос можно воспроизвести с записи. Важные операции подтверждайте на самом компьютере.",
    301,
    9,
    13,
    red,
)
pdf.showPage()
header(
    3,
    "Диалог без интернета",
    "Qwen3 понадобится для свободного общения, перевода и работы с текстом.",
)
box(40, 168, 515, 235, black, 12)
img("docs/gguf.png", 50, 181, 306)
txt(373, 210, "ДЛЯ КОМПЬЮТЕРА", 9, "bold", glow)
txt(373, 232, "С 8 ГБ ПАМЯТИ", 9, "bold", glow)
txt(373, 262, "Qwen3 1.7B", 16, "bold", white)
txt(373, 289, "Q8_0    /    1,83 ГБ", 10, "normal", "#ced1d8")
lines(
    373,
    325,
    "Нужен запас места для копии на диске моделей. Вычисления идут на процессоре.",
    158,
    9.7,
    14,
    "#ced1d8",
)
txt(40, 435, "УСТАНОВКА ИЗ ФАЙЛА", 10, "bold", red)
print(
    num(
        40,
        469,
        1,
        "Перенесите модель на компьютер",
        "Для диалога подходит Qwen3-1.7B-Q8_0.gguf. Для голосовых команд отдельно нужен AKI-voice-ru.zip. Перед переносом сверьте хеши файлов с SHA256SUMS.txt.",
    )
)
print(
    num(
        40,
        543,
        2,
        "В «Моделях ИИ» нажмите «Из GGUF»",
        "Укажите файл. Дождитесь проверки SHA-256. Нажмите «Выбрать Qwen3 1.7B для диалога». Можно выбрать другую модель из каталога AKI, если она соответствует объёму ОЗУ.",
    )
)
print(
    num(
        40,
        621,
        3,
        "Задайте вопрос в диалоге",
        "Попробуйте «Переведи на английский слово радуга». При первом обращении AKI загружает модель. Ответ появляется постепенно. Нажмите «Стоп», чтобы прервать генерацию.",
    )
)
box(40, 696, 515, 77, "#f4f5f7", 8)
txt(54, 717, "ЕСЛИ НА ДИСКЕ МАЛО МЕСТА", 9.1, "bold", red)
lines(
    54,
    738,
    "Внизу раздела «Модели ИИ» нажмите «Другая папка». Выберите диск, выйдите из AKI через трей и снова запустите приложение. Ранее установленные файлы останутся в прежней папке.",
    482,
    10,
    15,
)
pdf.showPage()
header(4, "Диктовка и запись WAV", "Текст сначала открывается для проверки. AKI не отправляет его автоматически.")
num(40, 188, 1, "Выберите распознаватель",
    "По умолчанию работает Vosk из голосового набора. Для GigaAM v4 откройте «Модели ИИ» → «Из архива», укажите tar.bz2 и дождитесь проверки. Выберите GigaAM v4 для диктовки и WAV. Голосовые команды продолжит обрабатывать Vosk.")
num(40, 282, 2, "Откройте «Диалоги»",
    "Остановите прослушивание и нажмите «Диктовать» для одной фразы. Для файла выберите «Открыть WAV» (PCM16, моно или стерео, 8–96 кГц). «Стоп» отменяет обработку.")
img("docs/draft-small.png", 92, 345, 411)
num(40, 640, 3, "Проверьте и отредактируйте текст",
    "«В строку ввода» добавит выделенный фрагмент или весь текст. Проверьте строку перед отправкой. Если текст похож на команду, отправка может запустить действие.")
box(40, 698, 515, 73, "#f4f5f7", 8)
txt(54, 720, "КАК СОХРАНИТЬ РЕЗУЛЬТАТ", 9.1, "bold", red)
lines(54, 741, "«Сохранить TXT» создаёт новый файл UTF-8 в %LOCALAPPDATA%\\AKI\\Documents. Если имя занято, выберите другое. При закрытии несохранённые изменения пропадут.", 480, 10, 15)
pdf.showPage()
pdf.save()

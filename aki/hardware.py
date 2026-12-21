"""Best-effort hardware discovery, safe on CPU-only hosts."""

import os, platform, shutil, subprocess, sys, time, re
from .windows_info import query
from pathlib import Path
import psutil
from .voice import devices

GB = 1024**3
MODES = ["Экономичный", "Сбалансированный", "Максимальное качество"]


def recommend(ram, free):
    return MODES[2 if ram >= 23 and free > 8 else 1 if ram >= 11 and free > 5 else 0]


def suggest_model(ram, free):
    for n, minimum, space in (
        ("Qwen3 8B", 16, 6),
        ("Qwen3 4B", 11, 4),
        ("Qwen3 1.7B", 7, 3),
    ):
        if ram >= minimum and free >= space:
            return n
    return "Пока использовать быстрые команды без модели"


def discover(root):
    ram = psutil.virtual_memory().total / GB
    free = shutil.disk_usage(root).free / GB
    summary = {
        "Процессор": platform.processor() or platform.machine(),
        "Потоки": os.cpu_count(),
        "ОЗУ": f"{ram:.1f} ГБ",
        "Свободно": f"{free:.1f} ГБ",
        "Рекомендация": recommend(ram, free),
        "Для диалога": suggest_model(ram, free),
        "Вычисления": "CPU",
        "Видео": "Нет данных",
    }
    inventory = query("hardware")
    if isinstance(inventory, dict):
        summary["Процессор"] = inventory.get("cpu") or summary["Процессор"]
        if inventory.get("gpu"):
            summary["Видео"] = ", ".join(
                f"{d['Name']} (~{(d['AdapterRAM'] or 0) / GB:.1f} ГБ WMI)"
                for d in inventory["gpu"]
            )
    # Packaged Windows builds are CPU-only. Never run the native engine
    # in the main process merely to display hardware information.
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        summary["Выгрузка слоёв на GPU"] = "Недоступна в этой сборке"
    else:
        try:
            from llama_cpp import llama_supports_gpu_offload

            summary["Выгрузка слоёв на GPU"] = (
                "Поддерживается"
                if llama_supports_gpu_offload()
                else "Недоступна в этой сборке"
            )
        except Exception:
            summary["Выгрузка слоёв на GPU"] = "Нет данных"
    gpu = nvidia()
    if gpu:
        summary["Видео"] = gpu
    try:
        audio = devices()
    except Exception:
        audio = []
    return summary, audio


def nvidia():
    exe = (
        Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/nvidia-smi.exe"
        if os.name == "nt"
        else Path("/usr/bin/nvidia-smi")
    )
    if exe.is_file():
        try:
            return (
                subprocess.check_output(
                    [
                        str(exe),
                        "--query-gpu=name,memory.total,utilization.gpu,temperature.gpu",
                        "--format=csv,noheader",
                    ],
                    timeout=3,
                    creationflags=0x08000000 if os.name == "nt" else 0,
                )
                .decode()
                .strip()
                + " °C"
            )
        except Exception:
            pass
    return ""


def status(root):
    return f"ЦП {psutil.cpu_percent(0.15):.0f}% · ОЗУ {psutil.virtual_memory().percent:.0f}% · свободно {shutil.disk_usage(root).free / GB:.1f} ГБ"


def readings(data):
    if not isinstance(data, dict):
        return []
    temperatures = []
    for sensor in data.get("temps") or []:
        value = sensor.get("Value")
        if type(value) in (int, float) and -50 < value < 175:
            temperatures.append(f"{sensor['Name']} {value:.0f} °C")
    engines = {}
    for sample in data.get("engines") or []:
        name = re.sub(r"^pid_\d+_", "", sample.get("Name", ""))
        value = sample.get("UtilizationPercentage")
        if name and type(value) in (int, float) and 0 < value <= 100:
            engines[name] = engines.get(name, 0) + value
    if engines:
        temperatures.append(
            f"Загрузка GPU (самый занятый движок) {min(100, max(engines.values())):.0f}%"
        )
    return temperatures


def disks():
    items = []
    for partition in psutil.disk_partitions(all=False):
        if os.name == "nt" and "fixed" not in partition.opts.split(","):
            continue
        try:
            info = shutil.disk_usage(partition.mountpoint)
            items.append(
                f"{partition.mountpoint}  свободно {info.free / GB:.1f} из {info.total / GB:.1f} ГБ"
            )
        except OSError:
            continue
    return items


def detailed(root):
    start = psutil.net_io_counters()
    before = time.monotonic()
    s = status(root)
    end = psutil.net_io_counters()
    elapsed = max(0.001, time.monotonic() - before)
    if start and end:
        up = max(0, end.bytes_sent - start.bytes_sent) / (elapsed * 1024)
        down = max(0, end.bytes_recv - start.bytes_recv) / (elapsed * 1024)
        s += f"\nСеть ↓ {down:.1f} КБ/с  ↑ {up:.1f} КБ/с"
    procs = sorted(
        (
            (p.info["memory_info"].rss, p.info["name"] or "?")
            for p in psutil.process_iter(["name", "memory_info"])
            if p.info["memory_info"]
        ),
        reverse=True,
    )[:5]
    return (
        s
        + "\n"
        + "\n".join(filter(None, [nvidia(), *readings(query("sensors")), *disks()]))
        + "\nЛидеры по ОЗУ\n"
        + "\n".join(f"{name}   {size // 1048576} МБ" for size, name in procs)
    )


def poll(root):
    full = False
    if os.name == "nt":
        try:
            import win32gui as g, win32api as a

            h = g.GetForegroundWindow()
            if h and g.GetClassName(h) not in ("Progman", "WorkerW", "Shell_TrayWnd"):
                full = (
                    g.GetWindowRect(h)
                    == a.GetMonitorInfo(a.MonitorFromWindow(h))["Monitor"]
                )
        except Exception:
            pass
    return psutil.cpu_percent(0.3), shutil.disk_usage(root).free / GB, full

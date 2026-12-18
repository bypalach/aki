"""Best-effort hardware discovery, safe on CPU-only hosts."""

import json, os, platform, shutil, subprocess
from pathlib import Path
import psutil
from .voice import devices

GB = 1024**3
MODES = ["Экономичный", "Сбалансированный", "Максимальное качество"]


def recommend(ram, free):
    return MODES[2 if ram >= 23 and free > 8 else 1 if ram >= 11 and free > 5 else 0]


def discover(root):
    ram = psutil.virtual_memory().total / GB
    free = shutil.disk_usage(root).free / GB
    summary = {
        "Процессор": platform.processor() or platform.machine(),
        "Потоки": os.cpu_count(),
        "ОЗУ": f"{ram:.1f} ГБ",
        "Свободно": f"{free:.1f} ГБ",
        "Рекомендация": recommend(ram, free),
        "Вычисления": "CPU",
        "Видео": "Нет данных",
    }
    if os.name == "nt":
        try:
            cmd = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM | ConvertTo-Json -Compress"
            data = json.loads(
                subprocess.check_output(
                    [
                        str(
                            Path(os.environ["SystemRoot"])
                            / "System32/WindowsPowerShell/v1.0/powershell.exe"
                        ),
                        "-NoProfile",
                        "-NonInteractive",
                        "-Command",
                        cmd,
                    ],
                    timeout=10,
                    creationflags=0x08000000,
                ).decode("utf-8-sig")
            )
            summary["Видео"] = ", ".join(
                f"{d['Name']} (~{(d['AdapterRAM'] or 0) / GB:.1f} ГБ WMI)"
                for d in (data if isinstance(data, list) else [data])
            )
        except Exception:
            pass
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


def detailed(root):
    start = psutil.net_io_counters()
    s = status(root)
    end = psutil.net_io_counters()
    if start and end:
        s += f"\nСеть ↓ {(end.bytes_recv - start.bytes_recv) / 153.6:.1f} КБ/с  ↑ {(end.bytes_sent - start.bytes_sent) / 153.6:.1f} КБ/с"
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
        + nvidia()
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

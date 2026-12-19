"""Optional private LAN firewall rule. Invoked only by a local desktop button."""

from pathlib import Path
import ipaddress
import os
import subprocess
import sys

PORT = 8743


def rule_args(executable, ip, remove=False):
    from .mobile import private

    if not private(ip) or ipaddress.ip_address(ip).is_loopback:
        raise ValueError("Выберите адрес домашней сети.")
    if executable.name.lower() != "aki.exe" or not executable.is_absolute():
        raise ValueError("Правило доступно только для установленного AKI.exe.")
    args = [
        "advfirewall",
        "firewall",
        "delete" if remove else "add",
        "rule",
        f"name=AKI HTTPS {ip} {PORT}",
        "dir=in",
        f"program={executable}",
        "protocol=TCP",
        f"localport={PORT}",
        f"localip={ip}",
        "remoteip=LocalSubnet",
        "profile=private",
    ]
    if not remove:
        args.extend(["action=allow", "edge=no"])
    return args


def firewall(ip, remove):
    """Elevate only the system netsh executable, never AKI or a shell."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        raise ValueError("Доступно только в сборке для Windows.")
    import win32api
    import win32event
    import win32process
    from win32com.shell import shell, shellcon

    args = rule_args(Path(sys.executable), ip, remove)
    exe = Path(win32api.GetSystemDirectory()) / "netsh.exe"
    try:
        info = shell.ShellExecuteEx(
            lpVerb="runas",
            lpFile=str(exe),
            lpDirectory=str(exe.parent),
            lpParameters=subprocess.list2cmdline(args),
            fMask=shellcon.SEE_MASK_NOCLOSEPROCESS,
            nShow=1,
        )
    except win32api.error as exc:
        raise ValueError("Изменение правила отменено или запрещено Windows.") from exc
    handle = info["hProcess"]
    try:
        if win32event.WaitForSingleObject(handle, 30000) != win32event.WAIT_OBJECT_0:
            raise ValueError("Проверьте правило в брандмауэре Windows.")
        if win32process.GetExitCodeProcess(handle) != 0:
            raise ValueError(
                "Windows не изменила правило. Проверьте брандмауэр и профиль сети."
            )
    finally:
        handle.Close()

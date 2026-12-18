"""Read-only, fixed Windows inventory queries. No interpolation of voice or web input."""

import json
import os
import subprocess
from pathlib import Path

QUERIES = {
    "hardware": r"""
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1 -ExpandProperty Name
$gpu = @(Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM)
[pscustomobject]@{cpu=$cpu;gpu=$gpu} | ConvertTo-Json -Compress
""",
    "apps": r"""
Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress
""",
    "sensors": r"""
$ErrorActionPreference = 'SilentlyContinue'
$temps = @()
foreach ($ns in @('root/LibreHardwareMonitor','root/OpenHardwareMonitor')) {
    $temps = @(Get-CimInstance -Namespace $ns -ClassName Sensor -Filter "SensorType='Temperature'" |
        Where-Object { $_.Name -match 'CPU Package|CPU Core #1$|GPU Core|CPU Total' } |
        Select-Object -First 8 Name,Value)
    if ($temps.Count) {break}
}
$engines = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine |
    Where-Object {$_.UtilizationPercentage -gt 0} | Select-Object Name,UtilizationPercentage)
[pscustomobject]@{temps=$temps;engines=$engines} | ConvertTo-Json -Compress
""",
}


def query(key):
    if os.name != "nt" or key not in QUERIES:
        return None
    ps = (
        Path(os.environ["SystemRoot"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    if not ps.is_file():
        return None
    try:
        command = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + QUERIES[key]
        result = subprocess.run(
            [str(ps), "-NoProfile", "-NonInteractive", "-Command", command],
            creationflags=0x08000000,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=8,
            check=True,
        )
        return json.loads(result.stdout.decode("utf-8-sig"))
    except (ValueError, OSError, subprocess.SubprocessError):
        return None

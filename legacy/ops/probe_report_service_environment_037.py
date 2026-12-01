"""Record the installed report-service and isolated Windows-host options without touching a business endpoint."""
from datetime import datetime,timezone
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-037/node-work/named-targets"
SELF=Path(__file__).resolve()
PROBE=r"""
$ErrorActionPreference='Stop'
$features=@('Containers-DisposableClientVM','Microsoft-Hyper-V-All','Microsoft-Hyper-V-Management-PowerShell','Containers')
$values=@(foreach($name in $features){$f=Get-WindowsOptionalFeature -Online -FeatureName $name;@{name=$name;state=[string]$f.State}})
$services=@(Get-Service | Where-Object {$_.Name -match '^(MSSQL|ReportServer|SQLServerReportingServices|PowerBIReportServer|vmms|vmcompute)'} | ForEach-Object {@{name=$_.Name;state=[string]$_.Status}})
$fixed=@(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object {@{volume=$_.DeviceID;free_bytes=$_.FreeSpace}})
[pscustomobject]@{features=$values;matching_services=$services;fixed_storage=$fixed;virtual_machine_management_command=[bool](Get-Command Get-VM -ErrorAction SilentlyContinue)}|ConvertTo-Json -Depth 5 -Compress
"""


def capture():
    target=AREA/"report-service-host.json"
    if target.exists():
        stored=read(target);checked(stored["program"]);checked(stored["raw"])
        return ref(target)
    start=datetime.now(timezone.utc).isoformat()
    run=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",PROBE],capture_output=True,check=True,timeout=90)
    raw=AREA/"report-service-host-observation.json"
    with raw.open("xb") as f:f.write(run.stdout)
    data=read(raw)
    services=[s["name"] for s in data["matching_services"]]
    ssrs=[s for s in services if s.lower().startswith(("reportserver","sqlserverreportingservices","powerbireportserver"))]
    return immutable(target,dict(program=ref(SELF),raw=ref(raw),started=start,ended=datetime.now(timezone.utc).isoformat(),
        installed_reporting_services=ssrs,enabled_windows_features=[x["name"] for x in data["features"] if x["state"]=="Enabled"],
        native_vm_management=bool(data["virtual_machine_management_command"]),fixed_volume_free_bytes=data["fixed_storage"],
        scope="Current host services, Windows Sandbox/Hyper-V/container feature state, and fixed local storage. No service, OS feature, remote tenant, or business database was changed.",
        native_ssrs_components="https://learn.microsoft.com/en-us/sql/reporting-services/report-server/reporting-services-report-server-native-mode",
        server_host_requirements="https://learn.microsoft.com/en-us/windows-server/get-started/hardware-requirements"))


if __name__=="__main__":print(capture())

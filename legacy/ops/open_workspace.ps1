[CmdletBinding()]
param(
    [string]$Actor,
    [string]$View,
    [string]$SessionFile,
    [string]$RuntimeConfig,
    [switch]$IsolatedDevelopment
)
$ErrorActionPreference = 'Stop'
$servicePython = Join-Path $env:TEMP 'e3q11a/service/python.exe'
if ($RuntimeConfig) {
    $RuntimeConfig = (Resolve-Path -LiteralPath $RuntimeConfig).Path
    $runtime = Get-Content -LiteralPath $RuntimeConfig -Encoding UTF8 -Raw | ConvertFrom-Json
    if (-not $runtime.service_python) { throw 'RuntimeConfig requires service_python.' }
    $folder = Split-Path -Parent $RuntimeConfig
    $servicePython = [string]$runtime.service_python
    if (-not [IO.Path]::IsPathRooted($servicePython)) { $servicePython = Join-Path $folder $servicePython }
    $systemPython = $servicePython
} else {
    $systemPython = (Get-Command python -CommandType Application | Select-Object -First 1).Source
}
$launcherArgs = @((Join-Path $PSScriptRoot 'open_workspace.py'), '--validator-python', $systemPython)
if ($RuntimeConfig) { $launcherArgs += @('--runtime-config', $RuntimeConfig) }
if ($Actor) { $launcherArgs += @('--actor', $Actor) }
if ($View) { $launcherArgs += @('--view', $View) }
if ($SessionFile) { $launcherArgs += @('--session-file', $SessionFile) }
if ($IsolatedDevelopment) { $launcherArgs += '--isolated-development' }
# ProcessStartInfo on Windows PowerShell takes one native command line.
$quoted = foreach ($value in (@('-I','-B','-X','utf8') + $launcherArgs)) {
    $escaped = ([string]$value -replace '(\\*)"', '$1$1\"') -replace '(\\+)$', '$1$1'
    '"' + $escaped + '"'
}
$start = New-Object System.Diagnostics.ProcessStartInfo
$start.FileName = $servicePython
$start.Arguments = $quoted -join ' '
$start.UseShellExecute = $false
# Handle Ctrl+C in the supervisor. Keep the calling shell alive while it waits for cleanup.
if (-not ('Eaief.WorkspaceConsole' -as [type])) {
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
namespace Eaief {
    public static class WorkspaceConsole {
        private delegate bool Handler(uint signal);
        private static readonly Handler IgnoreInterrupt = signal => signal == 0;
        [DllImport("kernel32.dll", SetLastError=true)]
        private static extern bool SetConsoleCtrlHandler(Handler handler, bool add);
        public static bool Guard() { return SetConsoleCtrlHandler(IgnoreInterrupt, true); }
        public static void Restore() { SetConsoleCtrlHandler(IgnoreInterrupt, false); }
    }
}
"@
}
$guarded = [Eaief.WorkspaceConsole]::Guard()
$child = $null
try {
    $child = [Diagnostics.Process]::Start($start)
    $child.WaitForExit()
    $code = $child.ExitCode
} finally {
    if ($child) { $child.Dispose() }
    if ($guarded) { [Eaief.WorkspaceConsole]::Restore() }
}
exit $code

param(
    [Parameter(Mandatory)][ValidateSet('X-A01','X-A02','X-A07','X-A10','X-A12')][string]$Task,
    [Parameter(Mandatory)][string]$Inputs,
    [Parameter(Mandatory)][string]$Out
)
$ErrorActionPreference='Stop'
if (Test-Path -LiteralPath $Out) {throw "Use a fresh output directory"}
$Inputs=(Resolve-Path -LiteralPath $Inputs).Path
$Out=(New-Item -ItemType Directory -Path $Out).FullName
$lab=$PSScriptRoot
$core314="$env:TEMP/e3q11a/core/python.exe"
$service314="$env:TEMP/e3q11a/service/python.exe"
$info314="$env:TEMP/e3q11b/info/python.exe"
$service312="$env:TEMP/eaief_e2_service/venv/Scripts/python.exe"
$archive="$env:TEMP/eaief_e2_cpython_supply/python-3.14.10-embed-amd64.zip"
function Run([string]$Interpreter,[array]$Arguments,[string]$Name) {
    & $Interpreter -B -X utf8 @Arguments 2>&1 | Out-File -Encoding utf8NoBOM (Join-Path $Out ($Name+'.log'))
    $code=$LASTEXITCODE
    [pscustomobject]@{name=$Name; executable=$Interpreter; arguments=$Arguments; exit=$code} | ConvertTo-Json -Compress | Add-Content -Encoding utf8NoBOM (Join-Path $Out 'commands.jsonl')
    if($code -ne 0){throw "$Name exited $code"}
}
Run 'python' @("$lab/verify_runtime.py",$Task,$Inputs) 'preflight'
function Archived([string]$Interpreter,[string]$Name,[string]$Folder){
    Run $Interpreter @("$lab/replay.py",$Inputs,$Name,(Join-Path $Out $Folder)) $Folder
}
function Local([string]$Interpreter,[string]$Script,[string]$Folder){
    Run $Interpreter @("$lab/$Script.py",$Inputs,(Join-Path $Out $Folder)) $Folder
}
switch ($Task) {
    'X-A01' {
        Run 'python' @("$lab/process_boundary.py",$archive,(Join-Path $Out 'boundary')) 'boundary'
        Local $core314 'load' 'load'
    }
    'X-A02' {
        Archived $service314 'postgres_trial' 'pg16'
        Archived $info314 'graph_keyed' 'graph'
        Local $info314 'tenants' 'tiers'
        Local $info314 'storage_restore' 'restore'
    }
    'X-A07' {
        Archived $service314 'policy_delivery' 'policy'
        Archived $service314 'audit_holdout' 'audit'
        Local $service314 'policy_probe' 'compare'
        Local $service314 'policy_roles' 'roles'
        $runner='import pathlib,runpy,sys; p=pathlib.Path(sys.argv.pop(1));sys.path.insert(0,str(p.parent));runpy.run_path(str(p),run_name="__main__")'
        Run $service314 @('-c',$runner,"$Inputs/F11/f1/p04/run.py",'--out',(Join-Path $Out 'prerequisites')) 'prerequisites'
    }
    'X-A10' {
        Archived $service314 'transport' 'r3-current'
        Archived $service312 'transport' 'r3-previous'
        Local $service314 'sdk_read' 'sdk'
    }
    'X-A12' {
        Archived $core314 'batch' 'batch'
        Archived $service314 'queue_trial' 'queue-current'
        Archived $service312 'queue_trial' 'queue-previous'
    }
}

param(
    [Parameter(Mandatory)] [ValidateSet('X-A06','X-A08','X-A09')] [string]$Task,
    [Parameter(Mandatory)] [string]$Inputs,
    [Parameter(Mandatory)] [string]$Out,
    [string]$Cache=$env:TEMP
)
$ErrorActionPreference='Stop'
if(Test-Path -LiteralPath $Out){throw 'Supply a fresh output directory'}
$Inputs=(Resolve-Path -LiteralPath $Inputs).Path
$repo=Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$packet=Get-Content -Raw -Encoding utf8 "$repo/evidence/$Task/subject.json" | ConvertFrom-Json
foreach($item in $packet.baseline_sources.PSObject.Properties){
    if((Get-FileHash -LiteralPath (Join-Path $Inputs $item.Name)).Hash.ToLowerInvariant() -ne $item.Value){throw "Different input $($item.Name)"}
}
function Trial([string]$Exe,[array]$Argv){
    & $Exe @Argv
    if($LASTEXITCODE -ne 0){throw "Experiment exited $LASTEXITCODE"}
}
$e1="$Inputs/E1"
$e2="$Inputs/E2"
$e3="$Inputs/E3"
$f1="$Inputs/F11"
$pg="C:/Program Files/PostgreSQL/16/bin"
if($Task -eq 'X-A06'){
    $archive="$Cache/eaief_e2_cpython_supply/python-3.14.10-embed-amd64.zip"
    if((Get-FileHash $archive).Hash.ToLowerInvariant() -ne "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"){throw 'Runtime digest mismatch'}
    $rt=Join-Path $Cache ("eaief-signed-"+[guid]::NewGuid())
    Expand-Archive -LiteralPath $archive -DestinationPath $rt
    Trial "$rt/python.exe" @('-I','-B','-X','utf8',"$repo/labs/X-A06/trial.py",$Inputs,$archive,"$Out/adapter")
}
if($Task -eq 'X-A08'){
    $scheduler="$Cache/eaief_e2_service/venv/Scripts/python.exe"
    Trial $scheduler @('-B','-X','utf8',"$e2/service/code/matched_workflows.py",'--work',"$Cache/eaief_e2_service",'--e1',$e1,'--f1',$f1,'--out',"$Out/scheduler")
    Trial $scheduler @('-B','-X','utf8',"$e1/labs/service/code/p09.py",'--f1',$f1,'--out',"$Out/p09",'--bins',"$Cache/eaief_e2_service/bins",'--pg',$pg)
    Trial "$Cache/e3q11a/service/python.exe" @('-B','-X','utf8',"$e3/integration/core_path.py",'--f1',$f1,'--e1',$e1,'--e2',$e2,'--out',"$Out/process",'--pg',$pg,'--llm',"$Cache/eaief_f2_public_assets_v1",'--vector-python',"$Cache/e3q11a/vector/python.exe",'--vector-model',"$Cache/eaief_f2_minilm_v1",'--readback','--retry','fixed','--crash-port','--server-bin',"$Cache/e3q11-llama/llama-server.exe",'--candidate',"$e3/p05/engine_v8.py")
}
if($Task -eq 'X-A09'){
    $legacy="$Cache/ei2integration-r2/Scripts/python.exe"
    $current="$Cache/e3q11c/dbt/python.exe"
    foreach($entry in @(@('legacy',$legacy),@('new',$current))){
        Trial $entry[1] @('-B','-X','utf8',"$e3/integration/report_path.py",'--e1',$e1,'--e2',$e2,'--f1',$f1,'--out',"$Out/$($entry[0])",'--cache',"$Cache/eaief_e2_reportviewer_packages")
    }
    Trial python @('-B','-X','utf8',"$e3/schema/trial.py","$Cache/eaief-e3-rdl-schema-1125",$e2,"$Cache/eaief-e2-scriptdom-rdl/ReportDefinition.xsd","$Out/schema.json")
    foreach($trial in @('p08','p13')){
        Trial $legacy @('-B','-X','utf8',"$e1/labs/integration/$trial.py",'--f1',$f1,'--out',"$Out/$trial")
    }
}

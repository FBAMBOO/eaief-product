$ErrorActionPreference = 'Stop'
$started = [DateTimeOffset]::UtcNow.ToString('o')
$repoRoot = (Get-Item -LiteralPath (Join-Path $PSScriptRoot '..')).FullName
$evidenceRoot = Join-Path $repoRoot 'evidence/system-revision/005'
$dest = Join-Path $evidenceRoot 'remediation-037/node-work/named-targets'
[void][IO.Directory]::CreateDirectory($dest)
$receipt = Join-Path $dest 'observations.json'
if ([IO.File]::Exists($receipt)) {
    Get-FileHash -LiteralPath $receipt -Algorithm SHA256 | Select-Object -ExpandProperty Hash
    return
}
$toolsFound = [ordered]@{}
foreach ($name in @('az','fab','gh','rs','rsconfig','sqlcmd','docker','git','node','codex','claude','act','gitea','forgejo')) {
    $toolsFound[$name] = [bool](Get-Command -Name $name -ErrorAction SilentlyContinue | Select-Object -First 1)
}
$targetVarNames = @([Environment]::GetEnvironmentVariables().Keys | Where-Object { $_ -match '^EAIEF_.*(FABRIC|ONELAKE|SSRS|WAREHOUSE|HOSTED_CI|MANAGED_HOST|CHATGPT|MANAGED_PROVIDER)' } | Sort-Object)
$services = @(Get-Service | Where-Object { $_.Name -match 'EAIEF|ReportServer|SQLServerReportingServices|PowerBIReportServer' } | Select-Object Name,@{Name='Status';Expression={$_.Status.ToString()}})
$dsn = @()
foreach ($key in @('HKCU:\Software\ODBC\ODBC.INI','HKLM:\Software\ODBC\ODBC.INI','HKLM:\Software\WOW6432Node\ODBC\ODBC.INI')) {
    if (Test-Path -LiteralPath $key) {
        $dsn += @(Get-ChildItem -LiteralPath $key | Where-Object {$_.PSChildName -match 'EAIEF'} | Select-Object -ExpandProperty PSChildName)
    }
}
$dedicated = @()
$dockerStatus = 'no_local_client'
if ($toolsFound['docker']) {
    $dockerLines = @(& docker --host 'npipe:////./pipe/docker_engine' ps --all --filter 'name=eaief' --format '{{.Names}}' 2>$null)
    if ($LASTEXITCODE -eq 0) {
        $dockerStatus = 'queried_local_engine'
        $dedicated = @($dockerLines | Where-Object { $_ -match '(?i)eaief' } | Sort-Object)
    } else {
        $dockerStatus = 'local_engine_unavailable'
    }
}
$profileNames = @('fabric','onelake','warehouse','ssrs','hosted-ci','chatgpt-mcp','managed-provider')
$profiles = [ordered]@{}
foreach ($name in $profileNames) {
    $profiles[$name] = [bool]((Test-Path -LiteralPath (Join-Path $repoRoot ".runtime/reference-targets/$name.json")) -or
        (Test-Path -LiteralPath (Join-Path $repoRoot ".runtime/isolated-targets/$name.json")))
}
$scopeFiles = @('evidence/reference-revision/20261130/admission/w08-platform-004/W08-T03.json',
    'evidence/reference-revision/20261130/admission/w11-host-004/W11-T03.json',
    'evidence/system-revision/005/remediation-036/review/open-node-inventory.json')
$scopePins = @($scopeFiles | ForEach-Object { [ordered]@{path=$_;sha256=(Get-FileHash -LiteralPath (Join-Path $repoRoot $_)).Hash.ToLowerInvariant()} })
$summary = [ordered]@{
    started_at=$started
    ended_at=[DateTimeOffset]::UtcNow.ToString('o')
    probe_sha256=(Get-FileHash -LiteralPath $PSCommandPath).Hash.ToLowerInvariant()
    scope='Local executable presence, EAIEF-prefixed indicator names, dedicated Windows services/DSNs and explicitly local Docker engine. No credential values or shared endpoints read.'
    commands=$toolsFound
    dedicated_environment_indicator_names=$targetVarNames
    related_windows_services=$services
    eaief_user_or_machine_odbc_dsn_names=$dsn
    local_docker_status=$dockerStatus
    eaief_named_local_containers=$dedicated
    known_fixture_target_profile_paths=$profiles
    approved_source_records=$scopePins
}
$json = $summary | ConvertTo-Json -Depth 7
[IO.File]::WriteAllText($receipt, $json, [Text.UTF8Encoding]::new($false))
Get-FileHash -LiteralPath $receipt | Select-Object -ExpandProperty Hash

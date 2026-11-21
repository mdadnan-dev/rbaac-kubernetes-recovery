param(
    [string]$Context = 'net470-v3',
    [string]$Namespace = 'default',
    [string]$HpaName = '',
    [string]$ServiceName = 'processing',
    [string]$OutputDirectory = ''
)
$ErrorActionPreference = 'Stop'
if (-not (Get-Command kubectl -ErrorAction SilentlyContinue)) { throw 'kubectl is not available.' }
if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path (Get-Location) 'data\read-only-snapshots'
}
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
# Get commands only. This script NEVER applies, patches, or deletes resources.
$hpasText = (& kubectl --context $Context -n $Namespace get hpa -o json | Out-String)
if ($LASTEXITCODE -ne 0) { throw 'kubectl get hpa failed' }
$hpas = $hpasText | ConvertFrom-Json
if ($HpaName) {
    $selected = @($hpas.items | Where-Object { $_.metadata.name -eq $HpaName })
} else {
    $selected = @($hpas.items)
}
if ($selected.Count -ne 1) {
    $names = ($hpas.items | ForEach-Object { $_.metadata.name }) -join ', '
    throw "Expected one HPA (or specify -HpaName). Available: $names"
}
$epsText = (& kubectl --context $Context -n $Namespace get endpointslices.discovery.k8s.io -o json | Out-String)
if ($LASTEXITCODE -ne 0) { throw 'kubectl get endpointslices failed' }
$eps = $epsText | ConvertFrom-Json
$snapshot = [ordered]@{
    captured_utc = (Get-Date).ToUniversalTime().ToString('o')
    context = $Context
    namespace = $Namespace
    service_name = $ServiceName
    hpa = $selected[0]
    endpointslices = $eps
}
$path = Join-Path $OutputDirectory 'k8s_snapshot.json'
$snapshot | ConvertTo-Json -Depth 60 | Set-Content -LiteralPath $path -Encoding utf8
Write-Host "READ_ONLY_SNAPSHOT=$path"
Write-Host 'KUBERNETES_MUTATIONS=NONE'

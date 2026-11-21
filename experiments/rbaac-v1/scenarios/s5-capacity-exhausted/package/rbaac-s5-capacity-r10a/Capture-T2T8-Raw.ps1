[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$OutputDirectory,
    [string]$Context='net470-v3',
    [string]$Namespace='net470-v3',
    [int]$IntervalSeconds=5,
    [int]$MaxMinutes=15
)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
if ($IntervalSeconds -lt 1 -or $MaxMinutes -lt 1) {throw 'INVALID_CAPTURE_DURATION'}
if (-not (Get-Command kubectl -ErrorAction SilentlyContinue)) {throw 'KUBECTL_MISSING'}
if ((kubectl config current-context).Trim() -ne $Context) {throw 'INCORRECT_KUBERNETES_CONTEXT'}
if (Test-Path -LiteralPath $OutputDirectory) {throw 'CAPTURE_OUTPUT_EXISTS'}
New-Item -ItemType Directory -Path $OutputDirectory -ErrorAction Stop | Out-Null
$deadline=(Get-Date).AddMinutes($MaxMinutes)
$i=0
while ((Get-Date) -lt $deadline) {
    $at=(Get-Date).ToUniversalTime().ToString('o')
    $sample=Join-Path $OutputDirectory ('sample-{0:D5}' -f $i)
    New-Item -ItemType Directory -Path $sample -ErrorAction Stop | Out-Null
    # Native event/pod fields are retained. Poll receipt is separate from native time.
    foreach ($resource in @('events','pods','hpa','endpointslices.discovery.k8s.io')) {
        $raw=(& kubectl --context $Context -n $Namespace get $resource -o json 2>&1 | Out-String)
        if ($LASTEXITCODE -ne 0) {throw "KUBECTL_GET_FAILED_${resource}: $raw"}
        $filename=($resource -replace '[^a-zA-Z0-9]','_')+'.json'
        [IO.File]::WriteAllText((Join-Path $sample $filename),$raw,[Text.Encoding]::UTF8)
    }
    @{captured_at_utc=$at;context=$Context;namespace=$Namespace;sample_index=$i} |
        ConvertTo-Json | Set-Content -LiteralPath (Join-Path $sample 'receipt.json') -Encoding UTF8
    if ($i -eq 0) {'READY' | Set-Content -LiteralPath (Join-Path $OutputDirectory 'ready.txt')}
    $i++
    Start-Sleep -Seconds $IntervalSeconds
}
Write-Host "RAW_SAMPLES=$i"
Write-Host 'KUBERNETES_MUTATIONS=NONE'

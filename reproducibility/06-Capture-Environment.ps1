[CmdletBinding()]
param(
    [string]$RepoRoot = (Split-Path $PSScriptRoot -Parent),
    [string]$OutputDirectory = ''
)

$ErrorActionPreference = 'Stop'
$repo = [IO.Path]::GetFullPath($RepoRoot)
if ([string]::IsNullOrWhiteSpace($OutputDirectory)) {
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
    $OutputDirectory = Join-Path $repo "reproduction-receipts\environment-$stamp"
}
$output = [IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Path $output -Force | Out-Null

function Invoke-Version([string]$Command, [string[]]$Arguments) {
    $found = Get-Command $Command -ErrorAction SilentlyContinue
    if ($null -eq $found) { return $null }
    try { return ((& $found.Source @Arguments 2>&1 | Out-String).Trim()) }
    catch { return "ERROR: $($_.Exception.Message)" }
}

$gitCommit = $null
$gitStatus = @()
if (Test-Path -LiteralPath (Join-Path $repo '.git')) {
    Push-Location $repo
    try {
        $gitCommit = (git rev-parse HEAD).Trim()
        $gitStatus = @(git status --porcelain)
    } finally { Pop-Location }
}

$receipt = [ordered]@{
    schema = 'NET470-RBAAC-REPRODUCTION-ENVIRONMENT-R01'
    captured_at_utc = (Get-Date).ToUniversalTime().ToString('o')
    repository = $repo
    git_commit = $gitCommit
    git_working_tree_clean = $gitStatus.Count -eq 0
    operating_system = [Environment]::OSVersion.VersionString
    powershell = $PSVersionTable.PSVersion.ToString()
    tools = [ordered]@{
        git = Invoke-Version 'git' @('--version')
        python = Invoke-Version 'python' @('--version')
        docker = Invoke-Version 'docker' @('--version')
        kubectl = Invoke-Version 'kubectl' @('version','--client','--output=json')
        minikube = Invoke-Version 'minikube' @('version','--output=json')
    }
    kubernetes = $null
}

$kubectl = Get-Command kubectl -ErrorAction SilentlyContinue
if ($null -ne $kubectl) {
    try {
        $hpaText = & $kubectl.Source --context net470-v3 -n net470-v3 get hpa processing-hpa -o json 2>$null | Out-String
        if ($LASTEXITCODE -eq 0 -and -not [string]::IsNullOrWhiteSpace($hpaText)) {
            $hpa = $hpaText | ConvertFrom-Json
            $receipt.kubernetes = [ordered]@{
                context = 'net470-v3'
                namespace = 'net470-v3'
                hpa_min = $hpa.spec.minReplicas
                hpa_max = $hpa.spec.maxReplicas
                current_replicas = $hpa.status.currentReplicas
                desired_replicas = $hpa.status.desiredReplicas
                hpa_uid = $hpa.metadata.uid
            }
        }
    } catch { $receipt.kubernetes = @{ error=$_.Exception.Message } }
}

$receiptPath = Join-Path $output 'environment-receipt.json'
$receipt | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $receiptPath -Encoding UTF8
Get-FileHash -LiteralPath $receiptPath -Algorithm SHA256 |
    Select-Object Path, Hash |
    Export-Csv -LiteralPath (Join-Path $output 'SHA256.csv') -NoTypeInformation -Encoding UTF8

Write-Host 'REPRODUCTION_ENVIRONMENT_CAPTURED=TRUE'
Write-Host "OUTPUT_DIRECTORY=$output"
Write-Host 'KUBERNETES_MUTATIONS=0'


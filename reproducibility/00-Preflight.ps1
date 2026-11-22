[CmdletBinding()]
param(
    [string]$RepoRoot = (Split-Path $PSScriptRoot -Parent),
    [switch]$RequireRuntime
)

$ErrorActionPreference = 'Stop'
$repo = [IO.Path]::GetFullPath($RepoRoot)
$results = [System.Collections.Generic.List[object]]::new()

function Add-Check([string]$Area, [string]$Name, [bool]$Passed, [string]$Detail) {
    $script:results.Add([PSCustomObject]@{
        area = $Area
        check = $Name
        status = if ($Passed) { 'PASS' } else { 'FAIL' }
        detail = $Detail
    })
}

function Get-CommandVersion([string]$Name, [string[]]$Arguments) {
    $command = Get-Command $Name -ErrorAction SilentlyContinue
    if ($null -eq $command) { return $null }
    try {
        $text = (& $command.Source @Arguments 2>&1 | Select-Object -First 1 | Out-String).Trim()
        return $text
    } catch { return 'present; version query failed' }
}

if (-not (Test-Path -LiteralPath $repo)) {
    throw "REPOSITORY_NOT_FOUND: $repo"
}

$requiredPaths = @(
    'README.md',
    '.gitignore',
    'application\docker-compose.yml',
    'application\k8s\base\kustomization.yaml',
    'application\k8s\hpa\processing-hpa.template.yaml',
    'application\requirements\runtime.txt',
    'application\requirements\runtime-lock.txt',
    'analysis\requirements-analysis.txt',
    'results\rbaac-balanced-72\master-episode-table.csv',
    'results\rbaac-balanced-72\paired-differences.csv',
    'results\rbaac-balanced-72\validation-report.json',
    'results\rbaac-violation-area\violation-area-episodes.csv',
    'docs\ENVIRONMENT.md',
    'docs\REPRODUCIBILITY.md'
)

foreach ($relative in $requiredPaths) {
    $path = Join-Path $repo $relative
    Add-Check 'Repository' $relative (Test-Path -LiteralPath $path) $path
}

$toolQueries = [ordered]@{
    git = @('--version')
    python = @('--version')
    docker = @('--version')
    kubectl = @('version','--client')
    minikube = @('version','--short')
}

foreach ($entry in $toolQueries.GetEnumerator()) {
    $version = Get-CommandVersion $entry.Key $entry.Value
    $required = $RequireRuntime -or $entry.Key -in @('git','python')
    Add-Check 'Tool' $entry.Key (($null -ne $version) -or -not $required) $(
        if ($null -eq $version) { if ($required) { 'not found' } else { 'not found; required only for runtime reproduction' } }
        else { $version }
    )
}

$jsonFiles = @(Get-ChildItem -LiteralPath $repo -Recurse -File -Filter '*.json' -ErrorAction SilentlyContinue)
$invalidJson = @()
foreach ($file in $jsonFiles) {
    try { Get-Content -LiteralPath $file.FullName -Raw | ConvertFrom-Json | Out-Null }
    catch { $invalidJson += $file.FullName }
}
Add-Check 'Syntax' 'JSON' ($invalidJson.Count -eq 0) "files=$($jsonFiles.Count); invalid=$($invalidJson.Count)"

$pythonFiles = @(Get-ChildItem -LiteralPath $repo -Recurse -File -Filter '*.py' -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notmatch '\\(\.venv|venv|__pycache__)\\' })
$pythonCommand = Get-Command python -ErrorAction SilentlyContinue
if ($null -ne $pythonCommand) {
    $invalidPython = @()
    foreach ($file in $pythonFiles) {
        & $pythonCommand.Source -c "import ast,pathlib,sys; p=pathlib.Path(sys.argv[1]); ast.parse(p.read_text(encoding='utf-8-sig'), filename=str(p))" $file.FullName 2>$null
        if ($LASTEXITCODE -ne 0) { $invalidPython += $file.FullName }
    }
    Add-Check 'Syntax' 'Python' ($invalidPython.Count -eq 0) "files=$($pythonFiles.Count); invalid=$($invalidPython.Count)"
} else {
    Add-Check 'Syntax' 'Python' $false 'python command not found'
}

$psFiles = @(Get-ChildItem -LiteralPath $repo -Recurse -File -Filter '*.ps1' -ErrorAction SilentlyContinue)
$parseErrors = @()
foreach ($file in $psFiles) {
    $tokens = $null
    $errors = $null
    [System.Management.Automation.Language.Parser]::ParseFile($file.FullName, [ref]$tokens, [ref]$errors) | Out-Null
    if (@($errors).Count -gt 0) { $parseErrors += $file.FullName }
}
Add-Check 'Syntax' 'PowerShell' ($parseErrors.Count -eq 0) "files=$($psFiles.Count); invalid=$($parseErrors.Count)"

if (Test-Path -LiteralPath (Join-Path $repo '.git')) {
    Push-Location $repo
    try {
        $commit = (git rev-parse HEAD).Trim()
        $status = @(git status --porcelain)
        Add-Check 'Git' 'repository' $true "commit=$commit"
        Add-Check 'Git' 'working-tree-clean' ($status.Count -eq 0) "changes=$($status.Count)"
    } finally { Pop-Location }
} else {
    Add-Check 'Git' 'repository' $false '.git not found'
}

$results | Format-Table area, status, check, detail -AutoSize
$failed = @($results | Where-Object status -eq 'FAIL')
$passed = @($results | Where-Object status -eq 'PASS')
Write-Host "PREFLIGHT_PASS_CHECKS=$($passed.Count)"
Write-Host "PREFLIGHT_FAIL_CHECKS=$($failed.Count)"
Write-Host 'FILES_WRITTEN=0'
Write-Host 'KUBERNETES_MUTATIONS=0'

if ($failed.Count -gt 0) { throw 'REPRODUCIBILITY_PREFLIGHT_FAILED' }
Write-Host 'REPRODUCIBILITY_PREFLIGHT=PASS'


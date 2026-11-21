param(
 [Parameter(Mandatory=$true)][string]$Output,
 [string]$Context='net470-v3',
 [string]$Namespace='net470-v3'
)
$ErrorActionPreference='Stop'
if ($Context -ne 'net470-v3' -or $Namespace -ne 'net470-v3'){throw 'Unexpected Kubernetes context or namespace'}
if (Test-Path -LiteralPath $Output){throw "Output already exists: $Output"}
$current=(& kubectl config current-context)
if ($LASTEXITCODE -ne 0 -or $current.Trim() -ne $Context){throw 'Kubectl context mismatch'}
$json=& kubectl --context $Context -n $Namespace get hpa processing-hpa -o json
if ($LASTEXITCODE -ne 0){throw 'Kubernetes read-only query failed'}
$obj=($json -join "`n") | ConvertFrom-Json
if ($obj.metadata.name -ne 'processing-hpa' -or $obj.metadata.namespace -ne $Namespace){throw 'HPA identity mismatch'}
$parent=Split-Path -Parent $Output
New-Item -ItemType Directory -Force -Path $parent|Out-Null
# CreateNew prevents a race that could overwrite existing evidence.
$bytes=[Text.Encoding]::UTF8.GetBytes(($json -join "`n"))
$stream=[System.IO.File]::Open($Output,[System.IO.FileMode]::CreateNew,[System.IO.FileAccess]::Write,[System.IO.FileShare]::None)
try{$stream.Write($bytes,0,$bytes.Length)}finally{$stream.Dispose()}
Write-Host "HPA_READ_ONLY_CAPTURE=PASS"
Write-Host "OUTPUT=$Output"
Write-Host 'KUBERNETES_MUTATIONS=NONE'

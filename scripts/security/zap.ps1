<#
.SYNOPSIS
  OWASP ZAP baseline against a Nightshift started here, on loopback only.
.DESCRIPTION
  The same work as ZAP's packaged baseline scan: crawl, wait for the passive rules, report. No active
  attacks. The packaged script needs Docker or Python bindings, so this uses ZAP's own automation plan. It
  also requests every route in docs/api/openapi.json, because a crawler finds few links in a web app that
  is drawn by JavaScript.

  The application runs in development mode with a model address where nothing listens, no users and a new
  audit log in -WorkDir. ZAP runs with its own home folder there, without add-on updates or call-home.
  Exit status: 0 when no alert is Medium or High, 1 when one is, 2 when the scan did not work.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/security/zap.ps1 -JavaPath C:\jdk\bin\java.exe `
    -ZapJar .tools\zap-2.17.1\ZAP_2.17.1\zap-2.17.1.jar -WorkDir C:\Temp\zap-run
#>
param(
    [Parameter(Mandatory = $true)][string]$JavaPath,
    [Parameter(Mandatory = $true)][string]$ZapJar,
    [Parameter(Mandatory = $true)][string]$WorkDir,
    [string]$WebDist = '',
    [ValidateRange(1024, 65535)][int]$Port = 8110,
    [ValidateRange(1024, 65535)][int]$ZapPort = 8111
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not $WebDist) { $WebDist = Join-Path $root 'web\dist\nightshift-web\browser' }
foreach ($file in @($JavaPath, $ZapJar, $python, (Join-Path $WebDist 'index.html'))) {
    if (-not (Test-Path -LiteralPath $file)) { Write-Error "Not found: $file" -ErrorAction Continue; exit 2 }
}
foreach ($number in @($Port, $ZapPort)) {
    if (Get-NetTCPConnection -LocalPort $number -State Listen -ErrorAction SilentlyContinue) {
        Write-Error "Port $number is in use; nothing was scanned." -ErrorAction Continue; exit 2
    }
}
$JavaPath = (Resolve-Path -LiteralPath $JavaPath).Path
$ZapJar = (Resolve-Path -LiteralPath $ZapJar).Path
$WebDist = (Resolve-Path -LiteralPath $WebDist).Path
$work = (New-Item -ItemType Directory -Force -Path (Join-Path $WorkDir (Get-Date -Format 'yyyyMMdd-HHmmss'))).FullName
$target = "http://127.0.0.1:$Port"

# Single quotes in YAML: a quote inside a path is doubled, a backslash stays as it is.
function ConvertTo-YamlText([string]$text) { "'" + $text.Replace("'", "''") + "'" }
$plan = Join-Path $work 'plan.yaml'
@"
env:
  contexts:
    - name: nightshift
      urls: [ $(ConvertTo-YamlText $target) ]
      includePaths: [ $(ConvertTo-YamlText "$([regex]::Escape($target)).*") ]
  parameters: { failOnError: true, failOnWarning: false, progressToStdout: true }
jobs:
  - type: passiveScan-config
    parameters: { maxAlertsPerRule: 0, scanOnlyInScope: true, enableTags: false }
  - type: openapi
    parameters:
      apiFile: $(ConvertTo-YamlText (Join-Path $root 'docs\api\openapi.json'))
      targetUrl: $(ConvertTo-YamlText $target)
      context: nightshift
  - type: spider
    parameters: { context: nightshift, url: $(ConvertTo-YamlText "$target/"), maxDuration: 2 }
  - type: passiveScan-wait
    parameters: { maxDuration: 5 }
  - type: report
    parameters: { template: traditional-json, reportDir: $(ConvertTo-YamlText $work), reportFile: zap.json }
  - type: report
    parameters: { template: traditional-html, reportDir: $(ConvertTo-YamlText $work), reportFile: zap.html }
"@ | ForEach-Object { [IO.File]::WriteAllText($plan, $_) }

$settings = @{
    NIGHTSHIFT_ENV = 'development'; NIGHTSHIFT_HOST = '127.0.0.1'; NIGHTSHIFT_PORT = "$Port"
    NIGHTSHIFT_ALLOWED_HOSTS = ''; NIGHTSHIFT_WEB_DIST = $WebDist; NIGHTSHIFT_AUDIT_LOG = (Join-Path $work 'audit.jsonl')
    NIGHTSHIFT_USERS_FILE = ''; NIGHTSHIFT_MCP_KEYS_FILE = ''; NIGHTSHIFT_DEV_USERS = 'false'
    OLLAMA_URL = 'http://127.0.0.1:9'
    # A ZAP add-on looks for browsers through Selenium Manager, which may otherwise download or phone home.
    SE_OFFLINE = 'true'; SE_AVOID_STATS = 'true'; SE_CACHE_PATH = (Join-Path $work 'selenium')
}
$before = @{}
$app = $null
$status = 2
try {
    foreach ($name in $settings.Keys) {
        $before[$name] = [Environment]::GetEnvironmentVariable($name)
        [Environment]::SetEnvironmentVariable($name, $settings[$name])
    }
    $app = Start-Process -FilePath $python -ArgumentList '-m', 'nightshift.api' -WorkingDirectory $work -PassThru `
        -WindowStyle Hidden -RedirectStandardOutput (Join-Path $work 'app.log') -RedirectStandardError (Join-Path $work 'app.err')
    $up = $false
    foreach ($attempt in 1..60) {
        if ($app.HasExited) { break }
        try { $up = (Invoke-RestMethod "$target/api/v1/health" -TimeoutSec 3).status -eq 'ok' } catch { $up = $false }
        if ($up) { break }
        Start-Sleep -Seconds 1
    }
    if (-not $up) { throw "The application did not start; see $work" }

    # -silent: no update checks and no call-home. ZAP's exit status is about the plan, so read the report.
    & $JavaPath -Xmx1g -jar $ZapJar -cmd -silent -dir (Join-Path $work 'zap-home') -host 127.0.0.1 -port $ZapPort -autorun $plan
    $json = Join-Path $work 'zap.json'
    if (-not (Test-Path -LiteralPath $json)) { throw 'ZAP wrote no report' }
    $report = Get-Content -LiteralPath $json -Raw -Encoding UTF8 | ConvertFrom-Json
    $alerts = @($report.site | Where-Object { $_.'@port' -eq "$Port" } | ForEach-Object { $_.alerts } | Where-Object { $_ })
    Write-Host "`nZAP $($report.'@version'): $($alerts.Count) alert types for $target"
    $alerts | Sort-Object { [int]$_.riskcode } -Descending |
        ForEach-Object { Write-Host ("{0,-28} {1,4}x  {2} [{3}]" -f $_.riskdesc, $_.count, $_.name, $_.pluginid) }
    Write-Host "Reports: $work"
    $status = [int](@($alerts | Where-Object { [int]$_.riskcode -ge 2 }).Count -gt 0)
} catch {
    Write-Error $_ -ErrorAction Continue
} finally {
    if ($app -and -not $app.HasExited) {
        # The venv's python.exe starts the real interpreter as a child, so stop the tree we started.
        & taskkill.exe /T /F /PID $app.Id | Out-Null
    }
    foreach ($name in $before.Keys) { [Environment]::SetEnvironmentVariable($name, $before[$name]) }
}
exit $status

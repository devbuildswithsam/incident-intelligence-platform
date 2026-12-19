# Create an incident, upload a log, run an investigation and print the cited report.
#
# Windows PowerShell 5.1 or PowerShell 7. With Incident Intelligence running (Docker Compose):
#
#   $env:INCIDENT_INTEL_TOKEN = "opk_..."     # Account page, My API tokens (engineer or admin)
#   .\investigate.ps1
#   .\investigate.ps1 -Url http://localhost:8000 -Log .\my.log -Title "Checkout errors"
#
# If scripts are blocked: powershell -ExecutionPolicy Bypass -File .\investigate.ps1
# Everything it sends is sample data (a fictional incident, a synthetic log).

param(
    [string]$Url = $(if ($env:INCIDENT_INTEL_URL) { $env:INCIDENT_INTEL_URL } else { "http://localhost:8080" }),
    [string]$Log = (Join-Path $PSScriptRoot "sample.log"),
    [string]$Title = "Checkout API returning 503 errors (example)",
    [string]$System = "checkout-api",
    [string]$StartedAt = "2026-11-03T01:00:40Z",
    [int]$TimeoutSeconds = 180
)

$ErrorActionPreference = "Stop"
if (-not $env:INCIDENT_INTEL_TOKEN) {
    Write-Host "Set INCIDENT_INTEL_TOKEN to a personal API token (Account page, My API tokens)."
    exit 2
}
$Url = $Url.TrimEnd("/")
$headers = @{ Authorization = "Bearer $($env:INCIDENT_INTEL_TOKEN)" }

function Invoke-IncidentIntel([string]$Method, [string]$Path, $Body = $null) {
    $request = @{ Method = $Method; Uri = "$Url$Path"; Headers = $headers }
    if ($null -ne $Body) {
        $request.Body = [Text.Encoding]::UTF8.GetBytes(($Body | ConvertTo-Json -Depth 5))
        $request.ContentType = "application/json"
    }
    Invoke-RestMethod @request
}

function Wait-Until([scriptblock]$Check, [string]$What) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $result = & $Check
        if ($result) { return $result }
        Start-Sleep -Seconds 1
    }
    throw "Timed out after $TimeoutSeconds s waiting for $What."
}

$health = Invoke-IncidentIntel GET "/api/health"
Write-Host "Incident Intelligence $($health.version) at $Url"

# 1. Create the incident. Times need a time zone ("Z" is UTC).
$incident = Invoke-IncidentIntel POST "/api/incidents" @{
    title           = $Title
    description     = "Customers see intermittent 503 errors at checkout. (fictional)"
    priority        = "P2"
    category        = "application"
    affected_system = $System
    started_at      = $StartedAt
}
Write-Host "Created $($incident.external_ref) (id $($incident.id))"

# 2. Upload the log (multipart form field "file"). PowerShell 5.1 has no -Form,
#    so this uses .NET's HttpClient, which works in 5.1 and 7.
Add-Type -AssemblyName System.Net.Http
$client = New-Object System.Net.Http.HttpClient
$client.DefaultRequestHeaders.Authorization =
    New-Object System.Net.Http.Headers.AuthenticationHeaderValue("Bearer", $env:INCIDENT_INTEL_TOKEN)
$form = New-Object System.Net.Http.MultipartFormDataContent
$file = New-Object System.Net.Http.ByteArrayContent(, [IO.File]::ReadAllBytes((Resolve-Path $Log)))
$form.Add($file, "file", (Split-Path $Log -Leaf))
$response = $client.PostAsync("$Url/api/incidents/$($incident.id)/logs", $form).Result
$text = $response.Content.ReadAsStringAsync().Result
$client.Dispose()
if (-not $response.IsSuccessStatusCode) { throw "Upload failed: HTTP $([int]$response.StatusCode) $text" }
$logFile = $text | ConvertFrom-Json
Write-Host "Uploaded $(Split-Path $Log -Leaf) (log file $($logFile.id)), waiting for it to be parsed..."

$logFile = Wait-Until {
    $files = Invoke-IncidentIntel GET "/api/incidents/$($incident.id)/logs"
    $mine = $files | Where-Object { $_.id -eq $logFile.id }
    if ($mine.status -ne "uploaded") { $mine }
} "the log to be parsed"
if ($logFile.status -ne "parsed") { throw "Parsing failed: $($logFile.parse_error)" }
Write-Host "Parsed: $($logFile.entry_count) entries, format $($logFile.format)"

# 3. Investigate, and follow it until it has a report.
$investigation = Invoke-IncidentIntel POST "/api/incidents/$($incident.id)/investigations"
Write-Host "Investigation $($investigation.id) started"
$investigation = Wait-Until {
    $current = Invoke-IncidentIntel GET "/api/investigations/$($investigation.id)"
    if ($current.status -eq "waiting") {
        # It asks about missing evidence; this example has no more logs.
        Write-Host "  It asks about missing evidence -> continuing without"
        Invoke-IncidentIntel POST "/api/investigations/$($investigation.id)/answer" @{ option = "continue" } | Out-Null
    }
    elseif ($current.status -in @("succeeded", "failed")) { $current }
} "the investigation"
foreach ($step in $investigation.steps) { Write-Host ("  {0,-9} {1}" -f $step.status, $step.name) }
if ($investigation.status -ne "succeeded") { throw "The investigation failed: $($investigation.error)" }

$report = $investigation.report
$content = $report.content
Write-Host ""
Write-Host "Model: $($report.provider) / $($report.model)  (prompt $($report.prompt_version))"
if ($report.citation_check) {
    Write-Host "Citations: $($report.citation_check.valid_citations) of $($report.citation_check.total_citations) valid"
}
Write-Host "`nSummary`n  $($content.summary)"
if ($content.findings) {
    Write-Host "`nFindings"
    foreach ($f in $content.findings) { Write-Host "  - $($f.statement)  [$($f.evidence_ids -join ', ')]" }
}
if ($content.suspected_causes) {
    Write-Host "`nSuspected causes (an engineer confirms or rejects them)"
    foreach ($c in $content.suspected_causes) {
        Write-Host "  - $($c.title) ($($c.status), confidence $($c.confidence))"
        Write-Host "    $($c.explanation)  [$($c.evidence_ids -join ', ')]"
    }
}
if ($content.recommended_checks) {
    Write-Host "`nRecommended checks"
    foreach ($r in $content.recommended_checks) { Write-Host "  - $($r.action)  [$($r.evidence_ids -join ', ')]" }
}
Write-Host "`nOpen it: $Url/incidents/$($incident.id)?tab=investigations"

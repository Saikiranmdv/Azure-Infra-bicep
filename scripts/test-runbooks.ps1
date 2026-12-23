# Syntax-check every registered PowerShell source without executing it. Then run
# only the known harmless example locally; remediation scripts are never invoked.
[CmdletBinding()]
param ()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$manifest = Get-Content (Join-Path $root 'runbooks/manifest.json') -Raw | ConvertFrom-Json

foreach ($entry in $manifest.runbooks) {
    if ($entry.source.EndsWith('.ps1')) {
        $tokens = $null
        $parseErrors = $null
        $path = Join-Path $root ('runbooks/' + $entry.source)
        $null = [System.Management.Automation.Language.Parser]::ParseFile($path, [ref] $tokens, [ref] $parseErrors)
        if ($parseErrors.Count -gt 0) {
            throw "PowerShell syntax validation failed for $($entry.source): $($parseErrors -join '; ')"
        }
        Write-Output "PowerShell syntax passed: $($entry.source)"
    }
}

$sample = Join-Path $root 'runbooks/powershell/Get-AutomationDeploymentInfo.ps1'
foreach ($environment in @('dev', 'test', 'prod')) {
    $result = & $sample -Environment $environment | ConvertFrom-Json
    if ($result.Environment -ne $environment -or $result.Runbook -ne 'Get-AutomationDeploymentInfo') {
        throw "Example runbook returned incorrect output for $environment."
    }
    if ([string]::IsNullOrEmpty($result.PowerShellVersion)) {
        throw 'Example runbook did not return a PowerShell version.'
    }
    # ConvertFrom-Json may materialize ISO dates as DateTime on newer PowerShell.
    $null = [DateTimeOffset] $result.TimestampUtc
}
Write-Output 'Harmless example passed for dev, test and prod. No Azure job was started.'

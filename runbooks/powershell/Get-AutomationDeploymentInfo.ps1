[CmdletBinding()]
param (
    [Parameter()]
    [ValidateSet('dev', 'test', 'prod')]
    [string] $Environment = 'dev'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

[pscustomobject]@{
    Environment = $Environment
    Runbook = 'Get-AutomationDeploymentInfo'
    PowerShellVersion = $PSVersionTable.PSVersion.ToString()
    TimestampUtc = [DateTime]::UtcNow.ToString('o')
} | ConvertTo-Json -Compress

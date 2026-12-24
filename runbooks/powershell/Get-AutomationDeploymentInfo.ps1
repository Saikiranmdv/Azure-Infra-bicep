<#
.SYNOPSIS
Returns runtime information to verify runbook source promotion.
.DESCRIPTION
Requires no external modules, credentials, network access or Azure permissions.
The deployment pipeline publishes this script but does not execute it in Azure.
#>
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

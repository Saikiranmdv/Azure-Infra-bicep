targetScope = 'resourceGroup'

type runtimeDefinition = {
  name: string
  language: 'PowerShell' | 'Python'
  version: string
  defaultPackages: object
}

@description('Existing account created by the account module.')
param automationAccountName string

@description('Account region.')
param location string

@description('Governance tags inherited from the environment.')
param tags object

@description('Versioned runtimes from runbooks/manifest.json. Pin additional package versions here.')
param definitions runtimeDefinition[]

resource account 'Microsoft.Automation/automationAccounts@2024-10-23' existing = {
  name: automationAccountName
}

resource runtimes 'Microsoft.Automation/automationAccounts/runtimeEnvironments@2024-10-23' = [for definition in definitions: {
  parent: account
  name: definition.name
  location: location
  tags: tags
  properties: {
    description: 'Runtime managed from the repository runbook manifest.'
    runtime: {
      language: definition.language
      version: definition.version
    }
    defaultPackages: definition.defaultPackages
  }
}]

output names array = [for definition in definitions: definition.name]

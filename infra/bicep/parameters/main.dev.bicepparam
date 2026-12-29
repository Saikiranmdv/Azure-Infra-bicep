using '../main.bicep'

param environment = 'dev'
param resourceGroups = [
  {
    name: 'rg-security-automation-dev-bicep'
    location: 'eastus'
  }
]
param automationAccountName = 'aa-security-automation-dev'
param tags = {}

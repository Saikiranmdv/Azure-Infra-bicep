using '../main.bicep'

param environment = 'test'
param resourceGroups = [
  {
    name: 'rg-security-automation-test-bicep'
    location: 'eastus'
  }
]
param automationAccountName = 'aa-security-automation-test'
param tags = {}

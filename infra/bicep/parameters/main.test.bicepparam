using '../main.bicep'

param environment = 'test'
param resourceGroups = [
  {
    name: 'rg-security-automation-test-bicep'
    location: 'eastus'
  }
]
param automationAccountName = 'aa-security-automation-test'
// East US is at its account quota; keep the existing RG metadata location above.
param automationAccountLocation = 'eastus2'
param tags = {}

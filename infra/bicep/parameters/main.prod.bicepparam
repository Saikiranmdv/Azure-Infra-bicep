using '../main.bicep'

param environment = 'prod'

param automationAccountName = 'aa-security-automation-prod'

// Keep the original name to manage the existing resource group in place.
param resourceGroups = [
  {
    name: 'rg-security-automation-prod-bicep'
    location: 'eastus'
  }
]

// Add Owner / CostCenter tags here if required by your Azure Policy.
param tags = {}

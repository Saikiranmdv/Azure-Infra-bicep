using '../main.bicep'

param environment = 'prod'

param automationAccountName = 'aa-security-automation-prod'
// Use West US to avoid the observed East US Automation Account quota issue.
// Preserve the existing resource group's East US metadata location below.
param automationAccountLocation = 'westus'

// Keep the original name to manage the existing resource group in place.
param resourceGroups = [
  {
    name: 'rg-security-automation-prod-bicep'
    location: 'eastus'
  }
]

// Add Owner / CostCenter tags here if required by your Azure Policy.
param tags = {}

using '../main.bicep'

// Isolated, empty resource group for an end-to-end GitHub Actions deployment test.
param environment = 'test'

param resourceGroups = [
  {
    name: 'rg-security-automation-cicd-smoke'
    location: 'eastus'
  }
]

param tags = {
  TestType: 'PipelineSmokeTest'
}

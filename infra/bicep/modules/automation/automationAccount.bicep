targetScope = 'resourceGroup'

@description('Automation Account name for this environment.')
@minLength(6)
@maxLength(50)
param name string

@description('Region for the account.')
param location string

@description('Governance tags inherited from the environment.')
param tags object

resource account 'Microsoft.Automation/automationAccounts@2024-10-23' = {
  name: name
  location: location
  tags: tags
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    sku: {
      name: 'Basic'
    }
    disableLocalAuth: true
    // Private endpoints and DNS must be added before using hybrid workers/webhooks.
    publicNetworkAccess: false
  }
}

output id string = account.id
output name string = account.name
output principalId string = account.identity.principalId
output location string = account.location

// Module: Create a resource group at subscription scope
targetScope = 'subscription'

@description('Name of the resource group')
@minLength(1)
@maxLength(90)
param name string

@description('Location of the resource group')
param location string

@description('Tags to apply to the resource group')
param tags object

resource rg 'Microsoft.Resources/resourceGroups@2021-04-01' = {
  name: name
  location: location
  tags: tags
}

output name string = rg.name

@description('Fully qualified resource group ID for downstream scope and RBAC configuration.')
output id string = rg.id
output location string = rg.location
output tags object = tags

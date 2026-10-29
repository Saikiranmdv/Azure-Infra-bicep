// Subscription orchestration. Resource-group-scoped services belong in child modules.
targetScope = 'subscription'

type resourceGroupConfiguration = {
  @minLength(1)
  @maxLength(90)
  name: string
  location: string
  tags: object?
}

@description('Environment recorded in mandatory governance tags.')
@allowed(['dev', 'test', 'prod'])
param environment string

@description('Resource groups to manage. Names must be unique within the subscription.')
@minLength(1)
param resourceGroups resourceGroupConfiguration[]

@description('Additional organization tags. Mandatory governance tags take precedence.')
param tags object = {}

var governanceTags = {
  Environment: environment
  ManagedBy: 'bicep'
  Purpose: 'SecurityAutomation'
}

module groups './modules/resourceGroup.bicep' = [for (group, index) in resourceGroups: {
  name: '${deployment().name}-rg-${index}'
  params: {
    name: group.name
    location: group.location
    tags: union(tags, group.?tags ?? {}, governanceTags)
  }
}]

@description('Stable contracts for resource-group-scoped Phase 2 orchestrators.')
output resourceGroupDetails array = [for (group, index) in resourceGroups: {
  name: groups[index].outputs.name
  id: groups[index].outputs.id
  location: groups[index].outputs.location
  tags: groups[index].outputs.tags
}]

// Convenience outputs for the first (primary) resource group.
output resourceGroupName string = groups[0].outputs.name
output resourceGroupId string = groups[0].outputs.id
output location string = groups[0].outputs.location

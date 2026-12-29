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

@description('Name of the Automation Account created in the first resource group.')
@minLength(6)
@maxLength(50)
param automationAccountName string

@description('Automation Account and runtime region. May differ from the resource group metadata location.')
@minLength(1)
param automationAccountLocation string = resourceGroups[0].location

var governanceTags = {
  Environment: environment
  ManagedBy: 'bicep'
  Purpose: 'SecurityAutomation'
}

// One manifest controls runtime infrastructure and the code publisher. Source files
// are uploaded through authenticated ARM calls; Azure never fetches a GitHub URL.
var runbookManifest = loadJsonContent('../../runbooks/manifest.json')

module groups './modules/resourceGroup.bicep' = [for (group, index) in resourceGroups: {
  name: '${deployment().name}-rg-${index}'
  params: {
    name: group.name
    location: group.location
    tags: union(tags, group.?tags ?? {}, governanceTags)
  }
}]

// The scope uses a name known before deployment, which also helps what-if expand it.
// The explicit dependency creates/updates the group before its child deployment.
module automationAccount './modules/automation/automationAccount.bicep' = {
  name: '${deployment().name}-automation'
  scope: resourceGroup(resourceGroups[0].name)
  params: {
    name: automationAccountName
    location: automationAccountLocation
    tags: union(tags, resourceGroups[0].?tags ?? {}, governanceTags)
  }
  dependsOn: [groups[0]]
}

module runbookRuntimes './modules/runbookAssets/runtimeEnvironments.bicep' = {
  name: '${deployment().name}-runtimes'
  scope: resourceGroup(resourceGroups[0].name)
  params: {
    automationAccountName: automationAccountName
    location: automationAccountLocation
    tags: union(tags, resourceGroups[0].?tags ?? {}, governanceTags)
    definitions: runbookManifest.runtimeEnvironments
  }
  dependsOn: [automationAccount]
}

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

output automationAccountId string = automationAccount.outputs.id
output automationAccountName string = automationAccount.outputs.name
output automationAccountPrincipalId string = automationAccount.outputs.principalId
output automationAccountRegion string = automationAccount.outputs.location
output runbookRuntimeNames array = runbookRuntimes.outputs.names

// doc2json on Azure Container Apps
//
//  Client ──HTTPS──▶ Container App "api" (sync /v1/convert, async /v1/jobs)
//                          │ uploads large files
//                          ▼
//  Storage: doc2json-in ──BlobCreated──▶ Event Grid ──▶ Storage Queue ──KEDA──▶ Container Apps Job "worker"
//  Storage: doc2json-out ◀───────────────── <file>.json / <file>.error.json ─────────────┘
//
// Two-phase deployment (see scripts/deploy.sh): deployApps=false creates registry, storage and environment,
// then the image is built into the registry, then deployApps=true creates the app and the job.

targetScope = 'resourceGroup'

@description('Short prefix for resource names (lower case letters, digits, hyphen).')
@minLength(3)
@maxLength(12)
param prefix string = 'doc2json'

param location string = resourceGroup().location

@description('false = only base resources (registry, storage, environment) so the image can be built first.')
param deployApps bool = true

@description('Image tag in the registry, e.g. the git commit.')
param imageTag string = 'latest'

@secure()
@description('One or more API keys, comma separated. Clients send one of them in the X-API-Key header.')
param apiKeys string

@description('CPU cores per replica (Consumption profile allows up to 4).')
param cpu string = '4.0'

@description('Memory per replica (2 GiB per core on the Consumption profile).')
param memory string = '8Gi'

@description('Replicas kept warm. 1 avoids cold starts (image and models are several GB).')
@minValue(0)
param apiMinReplicas int = 1

@minValue(1)
param apiMaxReplicas int = 5

@description('Parallel worker executions for the drop-folder pipeline.')
@minValue(1)
param workerMaxExecutions int = 10

@description('OCR languages (Tesseract codes).')
param ocrLang string = 'deu,eng'

@description('Days after which input and output blobs are deleted automatically (0 = keep).')
@minValue(0)
param retentionDays int = 30

@description('Allow the API from these IP ranges only (CIDR). Empty = open to the internet (API key still required).')
param allowedIpRanges array = []

var tags = { app: 'doc2json' }
var clean = toLower(replace(prefix, '-', ''))
var suffix = uniqueString(resourceGroup().id)
var acrName = take('acr${clean}${suffix}', 50)
var storageName = take('st${clean}${suffix}', 24)
var inputContainer = 'doc2json-in'
var outputContainer = 'doc2json-out'
var queueName = 'doc2json-events'
var image = '${acr.properties.loginServer}/doc2json:${imageTag}'

var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  blobDataContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  queueDataContributor: '974c5e8b-45b9-4653-ba55-5f855dd0fb88'
  queueMessageSender: 'c6a89b2d-59bc-44d0-9896-0f6e12d7b80a'
}

// ---------------------------------------------------------------- base
resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${prefix}-logs'
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
  }
}

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${prefix}-identity'
  location: location
  tags: tags
}

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: acrName
  location: location
  tags: tags
  sku: { name: 'Basic' }
  properties: { adminUserEnabled: false }
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageName
  location: location
  tags: tags
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false // managed identity only
    defaultToOAuthAuthentication: true
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    deleteRetentionPolicy: { enabled: true, days: 7 }
  }
}

resource inContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: inputContainer
}

resource outContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: outputContainer
}

resource queueService 'Microsoft.Storage/storageAccounts/queueServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource queue 'Microsoft.Storage/storageAccounts/queueServices/queues@2023-05-01' = {
  parent: queueService
  name: queueName
}

resource lifecycle 'Microsoft.Storage/storageAccounts/managementPolicies@2023-05-01' = if (retentionDays > 0) {
  parent: storage
  name: 'default'
  properties: {
    policy: {
      rules: [
        {
          name: 'expire-doc2json'
          enabled: true
          type: 'Lifecycle'
          definition: {
            filters: {
              blobTypes: [ 'blockBlob' ]
              prefixMatch: [ '${inputContainer}/', '${outputContainer}/' ]
            }
            actions: {
              baseBlob: { delete: { daysAfterModificationGreaterThan: retentionDays } }
            }
          }
        }
      ]
    }
  }
}

// ---------------------------------------------------------------- role assignments for the app/job identity
resource acrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, identity.id, roles.acrPull)
  scope: acr
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull)
  }
}

resource blobContributor 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, identity.id, roles.blobDataContributor)
  scope: storage
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobDataContributor)
  }
}

resource queueContributor 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, identity.id, roles.queueDataContributor)
  scope: storage
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.queueDataContributor)
  }
}

// ---------------------------------------------------------------- Event Grid: new blobs in doc2json-in -> queue
resource blobEvents 'Microsoft.EventGrid/systemTopics@2022-06-15' = {
  name: '${prefix}-blob-events'
  location: location
  tags: tags
  identity: { type: 'SystemAssigned' }
  properties: {
    source: storage.id
    topicType: 'Microsoft.Storage.StorageAccounts'
  }
}

resource topicQueueSender 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, blobEvents.id, roles.queueMessageSender)
  scope: storage
  properties: {
    principalId: blobEvents.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.queueMessageSender)
  }
}

resource toQueue 'Microsoft.EventGrid/systemTopics/eventSubscriptions@2022-06-15' = {
  parent: blobEvents
  name: 'new-documents-to-queue'
  properties: {
    eventDeliverySchema: 'EventGridSchema'
    deliveryWithResourceIdentity: {
      identity: { type: 'SystemAssigned' }
      destination: {
        endpointType: 'StorageQueue'
        properties: {
          resourceId: storage.id
          queueName: queue.name
          queueMessageTimeToLiveInSeconds: 604800
        }
      }
    }
    filter: {
      includedEventTypes: [ 'Microsoft.Storage.BlobCreated' ]
      subjectBeginsWith: '/blobServices/default/containers/${inputContainer}/'
    }
    retryPolicy: {
      maxDeliveryAttempts: 30
      eventTimeToLiveInMinutes: 1440
    }
  }
  dependsOn: [ topicQueueSender, inContainer ]
}

// ---------------------------------------------------------------- Container Apps
resource env 'Microsoft.App/managedEnvironments@2025-01-01' = {
  name: '${prefix}-env'
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
    workloadProfiles: [
      { name: 'Consumption', workloadProfileType: 'Consumption' }
    ]
  }
}

var commonEnv = [
  { name: 'AZURE_CLIENT_ID', value: identity.properties.clientId }
  { name: 'DOC2JSON_BLOB_ACCOUNT_URL', value: storage.properties.primaryEndpoints.blob }
  { name: 'DOC2JSON_QUEUE_ACCOUNT_URL', value: storage.properties.primaryEndpoints.queue }
  { name: 'DOC2JSON_INPUT_CONTAINER', value: inputContainer }
  { name: 'DOC2JSON_OUTPUT_CONTAINER', value: outputContainer }
  { name: 'DOC2JSON_QUEUE_NAME', value: queueName }
  { name: 'DOC2JSON_OCR_LANG', value: ocrLang }
  { name: 'DOC2JSON_MAX_CONCURRENT', value: '1' }
]

var registries = [
  { server: acr.properties.loginServer, identity: identity.id }
]

resource api 'Microsoft.App/containerApps@2025-01-01' = if (deployApps) {
  name: '${prefix}-api'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8000
        transport: 'auto'
        allowInsecure: false
        traffic: [ { latestRevision: true, weight: 100 } ]
        ipSecurityRestrictions: [for (range, i) in allowedIpRanges: {
          name: 'allow-${i}'
          action: 'Allow'
          ipAddressRange: range
        }]
      }
      registries: registries
      secrets: [ { name: 'api-keys', value: apiKeys } ]
    }
    template: {
      containers: [
        {
          name: 'api'
          image: image
          resources: { cpu: json(cpu), memory: memory }
          env: concat(commonEnv, [
            { name: 'DOC2JSON_API_KEYS', secretRef: 'api-keys' }
            { name: 'DOC2JSON_DOCUMENT_TIMEOUT', value: '200' } // stays below the 240 s ingress limit
          ])
          probes: [
            { type: 'Startup', httpGet: { path: '/healthz', port: 8000 }, initialDelaySeconds: 10, periodSeconds: 10, failureThreshold: 10 }
            { type: 'Readiness', httpGet: { path: '/readyz', port: 8000 }, periodSeconds: 10, failureThreshold: 3 }
            { type: 'Liveness', httpGet: { path: '/healthz', port: 8000 }, periodSeconds: 30, timeoutSeconds: 5, failureThreshold: 5 }
          ]
        }
      ]
      scale: {
        minReplicas: apiMinReplicas
        maxReplicas: apiMaxReplicas
        rules: [
          { name: 'http', http: { metadata: { concurrentRequests: '1' } } }
        ]
      }
    }
  }
  dependsOn: [ acrPull, blobContributor, queueContributor ]
}

resource worker 'Microsoft.App/jobs@2025-01-01' = if (deployApps) {
  name: '${prefix}-worker'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Event'
      replicaTimeout: 3600
      replicaRetryLimit: 0 // retries are handled through the queue (dequeue count)
      registries: registries
      eventTriggerConfig: {
        parallelism: 1
        replicaCompletionCount: 1
        scale: {
          minExecutions: 0
          maxExecutions: workerMaxExecutions
          pollingInterval: 20
          rules: [
            {
              name: 'queue'
              type: 'azure-queue'
              metadata: {
                accountName: storage.name
                queueName: queueName
                queueLength: '1'
              }
              identity: identity.id
            }
          ]
        }
      }
    }
    template: {
      containers: [
        {
          name: 'worker'
          image: image
          command: [ 'doc2json' ]
          args: [ 'worker' ]
          resources: { cpu: json(cpu), memory: memory }
          env: concat(commonEnv, [
            { name: 'DOC2JSON_DOCUMENT_TIMEOUT', value: '3000' }
            { name: 'DOC2JSON_WORKER_MAX_MESSAGES', value: '1' }
            { name: 'DOC2JSON_WARMUP', value: 'false' }
          ])
        }
      ]
    }
  }
  dependsOn: [ acrPull, blobContributor, queueContributor ]
}

output acrName string = acr.name
output acrLoginServer string = acr.properties.loginServer
output storageAccount string = storage.name
output inputContainer string = inputContainer
output outputContainer string = outputContainer
output apiUrl string = deployApps ? 'https://${api!.properties.configuration.ingress.fqdn}' : ''
output identityClientId string = identity.properties.clientId

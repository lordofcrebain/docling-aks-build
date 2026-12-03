#!/usr/bin/env bash
# Deploys doc2json to Azure Container Apps.
#
#   export DOC2JSON_API_KEYS="$(openssl rand -hex 24)"
#   RG=rg-doc2json LOCATION=germanywestcentral ./scripts/deploy.sh
#
# Needs: Azure CLI (az login), permission to create role assignments (Owner or
# User Access Administrator on the resource group). No local Docker: the image
# is built in Azure Container Registry (ACR Tasks).
set -euo pipefail

RG="${RG:-rg-doc2json}"
LOCATION="${LOCATION:-germanywestcentral}"
PREFIX="${PREFIX:-doc2json}"
TAG="${IMAGE_TAG:-$(git rev-parse --short HEAD 2>/dev/null || date +%Y%m%d%H%M)}"
: "${DOC2JSON_API_KEYS:?Bitte DOC2JSON_API_KEYS setzen (ein oder mehrere Schlüssel, kommagetrennt)}"
EXTRA_PARAMS=("$@")   # e.g. apiMinReplicas=0 retentionDays=7

cd "$(dirname "$0")/.."

echo "==> Ressourcengruppe $RG ($LOCATION)"
az group create --name "$RG" --location "$LOCATION" --output none

echo "==> 1/3 Basis: Registry, Storage, Event Grid, Container-Apps-Umgebung"
ACR=$(az deployment group create --resource-group "$RG" --name doc2json-base \
  --template-file infra/main.bicep \
  --parameters prefix="$PREFIX" deployApps=false apiKeys="$DOC2JSON_API_KEYS" ${EXTRA_PARAMS[@]+"${EXTRA_PARAMS[@]}"} \
  --query properties.outputs.acrName.value --output tsv)

echo "==> 2/3 Image doc2json:$TAG in $ACR bauen (erster Build dauert ca. 15-25 Minuten)"
az acr build --registry "$ACR" --image "doc2json:$TAG" --image doc2json:latest \
  --platform linux/amd64 --timeout 7200 --file Dockerfile .

echo "==> 3/3 API (Container App) und Worker (Container Apps Job)"
az deployment group create --resource-group "$RG" --name doc2json-apps \
  --template-file infra/main.bicep \
  --parameters prefix="$PREFIX" deployApps=true imageTag="$TAG" apiKeys="$DOC2JSON_API_KEYS" ${EXTRA_PARAMS[@]+"${EXTRA_PARAMS[@]}"} \
  --query "properties.outputs.{api:apiUrl.value, storage:storageAccount.value, input:inputContainer.value, output:outputContainer.value}" \
  --output table

echo
echo "Fertig. Test: python scripts/smoke_test.py <api-url> \"\$DOC2JSON_API_KEYS\" tests/fixtures"

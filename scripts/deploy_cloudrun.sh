#!/usr/bin/env bash
set -euo pipefail

PROJECT_ID="${GCP_PROJECT_ID:-$(gcloud config get-value project)}"
REGION="${GCP_REGION:-us-east4}"
REPO="ezer-mcp-agent"
LLM_MODEL="${LLM_MODEL:-qwen3:4b}"
IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/ezer-mcp-agent:latest"

echo "==> Ensuring Artifact Registry repo ${REPO} exists in ${REGION}..."
gcloud artifacts repositories describe "${REPO}" \
  --project="${PROJECT_ID}" \
  --location="${REGION}" >/dev/null 2>&1 || \
gcloud artifacts repositories create "${REPO}" \
  --project="${PROJECT_ID}" \
  --location="${REGION}" \
  --repository-format=docker \
  --description="Ezer self-hosted MCP agent images"

echo "==> Building ${IMAGE} (pre-baking ${LLM_MODEL}) on Cloud Build..."
gcloud builds submit \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --config=cloudbuild.yaml \
  --substitutions="_IMAGE=${IMAGE},_LLM_MODEL=${LLM_MODEL}" \
  .

deploy_env() {
  local env_name="$1"
  local api_url="$2"
  local service="ezer-mcp-agent-${env_name}"

  echo "==> Deploying ${service} on Cloud Run L4 GPU in ${REGION} -> ${api_url}"
  gcloud run deploy "${service}" \
    --project="${PROJECT_ID}" \
    --region="${REGION}" \
    --image="${IMAGE}" \
    --gpu=1 \
    --gpu-type=nvidia-l4 \
    --no-gpu-zonal-redundancy \
    --cpu=4 \
    --memory=16Gi \
    --min-instances=0 \
    --max-instances=2 \
    --concurrency=4 \
    --no-cpu-throttling \
    --timeout=300 \
    --allow-unauthenticated \
    --set-env-vars="EZER_API_BASE_URL=${api_url},LLM_MODEL=${LLM_MODEL},AGENT_ENABLE_WRITE_TOOLS=false"
}

deploy_env dev "https://ezer-api-dev-334750274257.northamerica-northeast1.run.app"
deploy_env demo "https://ezer-api-demo-334750274257.northamerica-northeast1.run.app"

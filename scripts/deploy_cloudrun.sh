#!/usr/bin/env bash
set -euo pipefail

PROJECT_ID="${GCP_PROJECT_ID:-$(gcloud config get-value project)}"
USE_GPU="${USE_GPU:-false}"
LLM_MODEL="${LLM_MODEL:-qwen2.5:3b}"
SKIP_BUILD="${SKIP_BUILD:-false}"

if [ "${USE_GPU}" = "true" ]; then
  REGION="${GCP_REGION:-us-east4}"
else
  REGION="${GCP_REGION:-northamerica-northeast1}"
fi

# Reuse the pre-built Artifact Registry image (or build a fresh one)
IMAGE="${IMAGE:-us-east4-docker.pkg.dev/${PROJECT_ID}/ezer-mcp-agent/ezer-mcp-agent:latest}"

if [ "${SKIP_BUILD}" != "true" ]; then
  echo "==> Building ${IMAGE} (pre-baking ${LLM_MODEL}) on Cloud Build..."
  gcloud builds submit \
    --project="${PROJECT_ID}" \
    --region="us-east4" \
    --config=cloudbuild.yaml \
    --substitutions="_IMAGE=${IMAGE},_LLM_MODEL=${LLM_MODEL}" \
    .
fi

deploy_env() {
  local env_name="$1"
  local api_url="$2"
  local frontend_origin="$3"
  local service="ezer-mcp-agent-${env_name}"
  local cors_origins="${frontend_origin},http://localhost:5173,http://127.0.0.1:5173"
  local env_vars="^|^EZER_API_BASE_URL=${api_url}|LLM_MODEL=${LLM_MODEL}|AGENT_ENABLE_WRITE_TOOLS=true|CORS_ALLOW_ORIGINS=${cors_origins}"

  if [ "${USE_GPU}" = "true" ]; then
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
      --set-env-vars="${env_vars}"
  else
    echo "==> Deploying ${service} on Cloud Run CPU in ${REGION} -> ${api_url}"
    gcloud run deploy "${service}" \
      --project="${PROJECT_ID}" \
      --region="${REGION}" \
      --image="${IMAGE}" \
      --cpu=8 \
      --memory=16Gi \
      --cpu-boost \
      --min-instances=0 \
      --max-instances=2 \
      --concurrency=4 \
      --timeout=300 \
      --allow-unauthenticated \
      --set-env-vars="${env_vars}"
  fi
}

deploy_env dev "https://ezer-api-dev-334750274257.northamerica-northeast1.run.app" "https://dev.app.ezerplatform.com"
deploy_env demo "https://ezer-api-demo-334750274257.northamerica-northeast1.run.app" "https://demo.app.ezerplatform.com"

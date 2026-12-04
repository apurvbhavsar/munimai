#!/usr/bin/env bash
# Deploy MunimAI to Cloud Run (run in Google Cloud Shell or anywhere gcloud is logged in).
# Usage: ./deploy.sh [PROJECT_ID] [REGION]
set -euo pipefail
PROJECT="${1:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${2:-asia-south1}"          # Mumbai, close to Indian users
LIVE_LOCATION="${LIVE_LOCATION:-us-central1}"   # Vertex AI region that serves the Live model
MODEL="${MUNIM_MODEL:-gemini-3.8-live}"

echo "Project: $PROJECT  Cloud Run region: $REGION  Vertex location: $LIVE_LOCATION  Model: $MODEL"
gcloud config set project "$PROJECT"
gcloud services enable run.googleapis.com aiplatform.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com

# Cloud Run's default compute service account needs Vertex AI access
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
gcloud projects add-iam-policy-binding "$PROJECT" \
  --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
  --role="roles/aiplatform.user" --condition=None >/dev/null

gcloud run deploy munimai \
  --source . \
  --region "$REGION" \
  --allow-unauthenticated \
  --min-instances 1 --max-instances 1 \
  --timeout 3600 \
  --session-affinity \
  --memory 1Gi \
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=${PROJECT},GOOGLE_CLOUD_LOCATION=${LIVE_LOCATION},MUNIM_MODEL=${MODEL}"

echo
echo "Live URL: $(gcloud run services describe munimai --region "$REGION" --format='value(status.url)')"

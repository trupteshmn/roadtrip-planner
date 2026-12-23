variable "project_id" {
  description = "Target Google Cloud project ID (pass via terraform.tfvars or TF_VAR_project_id — never commit real IDs)."
  type        = string
}

variable "region" {
  description = "Primary GCP region for Cloud Run, Artifact Registry, Firestore, and Vertex AI."
  type        = string
  default     = "us-central1"
}

variable "service_name" {
  description = "Cloud Run service name for the Roadtrip Planner ADK agent."
  type        = string
  default     = "roadtrip-planner-agent"
}

variable "artifact_repo_name" {
  description = "Artifact Registry Docker repository name."
  type        = string
  default     = "roadtrip-planner"
}

variable "container_image" {
  description = "Full container image URI deployed to Cloud Run (e.g. us-central1-docker.pkg.dev/PROJECT/roadtrip-planner/agent:latest)."
  type        = string
  default     = ""
}

variable "deploy_cloud_run" {
  description = "Set true once the container image has been built and pushed to Artifact Registry."
  type        = bool
  default     = false
}

variable "firestore_database_id" {
  description = "Dedicated Firestore Native database ID storing PII-redacted traveler memories."
  type        = string
  default     = "roadtrip-memory"
}

variable "allow_unauthenticated" {
  description = "Grant roles/run.invoker to allUsers for public demos (leave false when org policies restrict public invokers)."
  type        = bool
  default     = false
}

variable "vertex_ai_location" {
  description = "Vertex AI endpoint location for Gemini models (use 'global' for Gemini 3 models)."
  type        = string
  default     = "global"
}

variable "fast_model" {
  description = "Gemini model used for fast routing, parallel research, and booking intake."
  type        = string
  default     = "gemini-3-flash-preview"
}

variable "reasoning_model" {
  description = "Gemini model used for itinerary architecture, budget optimization, and self-evaluation."
  type        = string
  default     = "gemini-3.1-pro-preview"
}

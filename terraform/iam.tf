resource "google_service_account" "agent_runtime" {
  account_id   = "roadtrip-agent-sa"
  display_name = "Roadtrip Planner ADK Agent Runtime Service Account"
  description  = "Least-privilege runtime identity for the Roadtrip Planner Cloud Run service."
  depends_on   = [google_project_service.enabled_apis]
}

locals {
  runtime_roles = toset([
    "roles/aiplatform.user",
    "roles/cloudtrace.agent",
    "roles/datastore.user",
    "roles/dlp.user",
    "roles/logging.logWriter",
    "roles/monitoring.metricWriter",
    "roles/secretmanager.secretAccessor",
  ])
}

resource "google_project_iam_member" "agent_runtime_roles" {
  for_each = local.runtime_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.agent_runtime.email}"
}

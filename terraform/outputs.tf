output "service_account_email" {
  description = "Least-privilege runtime service account email."
  value       = google_service_account.agent_runtime.email
}

output "artifact_registry_repo" {
  description = "Artifact Registry Docker repository URL."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.agent_images.repository_id}"
}

output "staging_bucket_uri" {
  description = "GCS staging bucket URI for ADK evals and Vertex AI Agent Engine."
  value       = "gs://${google_storage_bucket.eval_and_staging.name}"
}

output "firestore_database_name" {
  description = "Firestore Native database storing PII-redacted traveler memories."
  value       = google_firestore_database.traveler_memory.name
}

output "cloud_run_service_url" {
  description = "Live Cloud Run ADK Web UI URL (populated when deploy_cloud_run = true)."
  value       = var.deploy_cloud_run ? google_cloud_run_v2_service.roadtrip_planner[0].uri : "Not yet deployed (set deploy_cloud_run = true after image build)"
}

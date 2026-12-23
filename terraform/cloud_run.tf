resource "google_cloud_run_v2_service" "roadtrip_planner" {
  count = var.deploy_cloud_run ? 1 : 0

  name                = var.service_name
  location            = var.region
  deletion_protection = false

  template {
    service_account = google_service_account.agent_runtime.email

    scaling {
      min_instance_count = 0
      max_instance_count = 4
    }

    timeout = "300s"

    containers {
      image = var.container_image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "2"
          memory = "2Gi"
        }
      }

      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "true"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.vertex_ai_location
      }
      env {
        name  = "ROADTRIP_FAST_MODEL"
        value = var.fast_model
      }
      env {
        name  = "ROADTRIP_REASONING_MODEL"
        value = var.reasoning_model
      }
      env {
        name  = "SESSION_BACKEND"
        value = "sqlite"
      }
      env {
        name  = "SESSION_DB_URL"
        value = "sqlite+aiosqlite:////tmp/roadtrip_sessions.db"
      }
      env {
        name  = "MEMORY_BACKEND"
        value = "firestore"
      }
      env {
        name  = "FIRESTORE_DATABASE"
        value = var.firestore_database_id
      }
      env {
        name  = "ENABLE_CLOUD_TRACE"
        value = "true"
      }
      env {
        name  = "ENABLE_CLOUD_DLP"
        value = "true"
      }
      env {
        name  = "ENABLE_SECRET_MANAGER"
        value = "true"
      }
      env {
        name  = "OTEL_SERVICE_NAME"
        value = var.service_name
      }

      # Secure Secret Manager injection (zero hardcoded credentials)
      env {
        name = "ROADTRIP_WEATHER_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.weather_api_key.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "ROADTRIP_BOOKING_WEBHOOK_TOKEN"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.booking_webhook_token.secret_id
            version = "latest"
          }
        }
      }

      startup_probe {
        http_get {
          path = "/healthz"
        }
        initial_delay_seconds = 5
        period_seconds        = 5
        failure_threshold     = 12
      }

      liveness_probe {
        http_get {
          path = "/healthz"
        }
        period_seconds = 30
      }
    }
  }

  depends_on = [
    google_project_service.enabled_apis,
    google_project_iam_member.agent_runtime_roles,
    google_secret_manager_secret_version.weather_api_key_initial,
    google_secret_manager_secret_version.booking_webhook_token_initial,
    google_firestore_database.traveler_memory,
  ]
}

resource "google_cloud_run_v2_service_iam_member" "public_invoker" {
  count = var.deploy_cloud_run && var.allow_unauthenticated ? 1 : 0

  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.roadtrip_planner[0].name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_secret_manager_secret" "weather_api_key" {
  secret_id = "roadtrip-weather-api-key"

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_secret_manager_secret_version" "weather_api_key_initial" {
  secret      = google_secret_manager_secret.weather_api_key.id
  secret_data = "synthetic-demo-weather-key-replace-in-prod"

  lifecycle {
    ignore_changes = [secret_data]
  }
}

resource "google_secret_manager_secret" "booking_webhook_token" {
  secret_id = "roadtrip-booking-webhook-token"

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_secret_manager_secret_version" "booking_webhook_token_initial" {
  secret      = google_secret_manager_secret.booking_webhook_token.id
  secret_data = "synthetic-demo-booking-token-replace-in-prod"

  lifecycle {
    ignore_changes = [secret_data]
  }
}

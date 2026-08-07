# Cloud Run services and their identities.
#
# Two service accounts, not one. The gateway never touches the DLQ and the
# worker never verifies a token; giving them a shared identity means an
# exploited gateway inherits every permission the worker has, for no benefit.

resource "google_service_account" "gateway" {
  account_id   = "${local.service_name}-gateway-${var.environment}"
  display_name = "Coach gateway (${var.environment})"
}

resource "google_service_account" "worker" {
  account_id   = "${local.service_name}-worker-${var.environment}"
  display_name = "Coach worker (${var.environment})"
}

# ─── IAM: least privilege, granted per resource, never at project level ───

resource "google_pubsub_topic_iam_member" "gateway_publish" {
  topic  = google_pubsub_topic.turns.name
  role   = "roles/pubsub.publisher"
  member = "serviceAccount:${google_service_account.gateway.email}"
}

resource "google_pubsub_subscription_iam_member" "worker_subscribe" {
  subscription = google_pubsub_subscription.worker.name
  role         = "roles/pubsub.subscriber"
  member       = "serviceAccount:${google_service_account.worker.email}"
}

resource "google_project_iam_member" "cloudsql_client" {
  for_each = {
    gateway = google_service_account.gateway.email
    worker  = google_service_account.worker.email
  }

  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${each.value}"
}

# Secret access granted per SECRET. `roles/secretmanager.secretAccessor` at
# project level reads every secret in the project, including ones belonging to
# unrelated systems.
resource "google_secret_manager_secret_iam_member" "gateway" {
  for_each = {
    db    = google_secret_manager_secret.database_url.id
    redis = google_secret_manager_secret.redis_url.id
  }

  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.gateway.email}"
}

resource "google_secret_manager_secret_iam_member" "worker" {
  for_each = {
    db       = google_secret_manager_secret.database_url.id
    redis    = google_secret_manager_secret.redis_url.id
    provider = google_secret_manager_secret.provider_key.id
  }

  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.worker.email}"
}

# Note what is ABSENT: the gateway has no access to the provider API key. It
# never calls a model, so it cannot leak a key it was never given — and an
# exploited gateway cannot be turned into a free inference endpoint.

# ─────────────────────────────────────────────────────────────────────────
# Gateway — public, scales on request rate, drains in seconds
# ─────────────────────────────────────────────────────────────────────────
resource "google_cloud_run_v2_service" "gateway" {
  name     = "${local.service_name}-gateway-${var.environment}"
  location = var.region
  labels   = local.common_labels

  # Recreate-then-shift. Cloud Run keeps the old revision serving until the new
  # one passes its startup probe, which is what makes a bad deploy a non-event
  # rather than an outage.
  ingress = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.gateway.email

    scaling {
      min_instance_count = var.environment == "production" ? 2 : 0
      max_instance_count = 50
    }

    vpc_access {
      connector = google_vpc_access_connector.main.id
      egress    = "PRIVATE_RANGES_ONLY"
    }

    # Short, because no gateway request is long. The turn is queued, not served.
    max_instance_request_concurrency = 80
    timeout                          = "60s"

    containers {
      image = "${var.region}-docker.pkg.dev/${var.project_id}/${local.service_name}/gateway:${var.image_tag}"

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        cpu_idle = true
      }

      ports {
        container_port = 8000
      }

      env {
        name  = "ENVIRONMENT"
        value = var.environment
      }
      env {
        name  = "SERVICE_VERSION"
        value = var.image_tag
      }
      env {
        name  = "QUEUE_BACKEND"
        value = "pubsub"
      }
      env {
        name  = "GCP_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "PUBSUB_TOPIC"
        value = google_pubsub_topic.turns.name
      }
      env {
        name  = "AUTH_MODE"
        value = "oidc"
      }
      env {
        name  = "OIDC_ISSUER"
        value = var.oidc_issuer
      }
      env {
        name  = "OIDC_AUDIENCE"
        value = var.oidc_audience
      }
      env {
        name  = "OIDC_JWKS_URL"
        value = var.oidc_jwks_url
      }
      # Cloud Run puts exactly one proxy in front of the container.
      env {
        name  = "TRUSTED_PROXY_COUNT"
        value = "1"
      }

      dynamic "env" {
        for_each = {
          DATABASE_URL = google_secret_manager_secret.database_url.secret_id
          REDIS_URL    = google_secret_manager_secret.redis_url.secret_id
        }

        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = env.value
              version = "latest"
            }
          }
        }
      }

      # Liveness, not readiness. Cloud Run has no separate readiness concept, so
      # this must be the endpoint that stays 200 while draining — pointing it at
      # /readyz makes every rollout look like a failed deploy, because a draining
      # instance correctly answers 503.
      liveness_probe {
        http_get {
          path = "/healthz"
        }
        initial_delay_seconds = 10
        period_seconds        = 15
        timeout_seconds       = 3
        failure_threshold     = 3
      }

      startup_probe {
        http_get {
          path = "/readyz"
        }
        initial_delay_seconds = 5
        period_seconds        = 5
        timeout_seconds       = 3
        failure_threshold     = 12
      }
    }
  }

  traffic {
    type    = "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST"
    percent = 100
  }

  depends_on = [google_secret_manager_secret_version.database_url]
}

# ─────────────────────────────────────────────────────────────────────────
# Worker — private, scales on queue depth, drains slowly
# ─────────────────────────────────────────────────────────────────────────
resource "google_cloud_run_v2_service" "worker" {
  name     = "${local.service_name}-worker-${var.environment}"
  location = var.region
  labels   = local.common_labels

  # No public ingress. The worker has no reason to be reachable from the
  # internet, and it is the only service holding the provider API key.
  ingress = "INGRESS_TRAFFIC_INTERNAL_ONLY"

  template {
    service_account = google_service_account.worker.email

    scaling {
      min_instance_count = 1
      max_instance_count = 20
    }

    vpc_access {
      connector = google_vpc_access_connector.main.id
      egress    = "PRIVATE_RANGES_ONLY"
    }

    # THE OUTER LINK OF THE DEADLINE CHAIN:
    #   turn_deadline (120) < worker_drain (150) < this timeout (300)
    # Set below the drain window and Cloud Run kills a worker that is still
    # finishing a turn — the exact failure the drain exists to prevent.
    timeout                          = "${local.worker_request_timeout_s}s"
    max_instance_request_concurrency = 4

    containers {
      image = "${var.region}-docker.pkg.dev/${var.project_id}/${local.service_name}/worker:${var.image_tag}"

      resources {
        limits = {
          cpu    = "2"
          memory = "1Gi"
        }
        # CPU stays allocated between requests: a turn is mostly waiting on the
        # provider, and with cpu_idle the container is throttled precisely while
        # it should be parsing the response it just waited 40 seconds for.
        cpu_idle = false
      }

      ports {
        container_port = 8000
      }

      env {
        name  = "ENVIRONMENT"
        value = var.environment
      }
      env {
        name  = "SERVICE_VERSION"
        value = var.image_tag
      }
      env {
        name  = "QUEUE_BACKEND"
        value = "pubsub"
      }
      env {
        name  = "GCP_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "PUBSUB_SUBSCRIPTION"
        value = google_pubsub_subscription.worker.name
      }
      env {
        name  = "TURN_DEADLINE_S"
        value = tostring(local.turn_deadline_s)
      }
      env {
        name  = "DRAIN_TIMEOUT_S"
        value = tostring(local.worker_drain_timeout_s)
      }
      env {
        name  = "MODEL_PROVIDER"
        value = var.model_provider
      }

      dynamic "env" {
        for_each = {
          DATABASE_URL   = google_secret_manager_secret.database_url.secret_id
          REDIS_URL      = google_secret_manager_secret.redis_url.secret_id
          GOOGLE_API_KEY = google_secret_manager_secret.provider_key.secret_id
        }

        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = env.value
              version = "latest"
            }
          }
        }
      }

      liveness_probe {
        http_get {
          path = "/healthz"
        }
        initial_delay_seconds = 10
        period_seconds        = 15
        timeout_seconds       = 5
        failure_threshold     = 3
      }
    }
  }

  depends_on = [google_secret_manager_secret_version.redis_url]
}

# Public access to the gateway only. Authentication is the application's job
# (OIDC bearer tokens); Cloud Run IAM would authenticate service accounts, not
# end users, so gating here would lock out the actual clients.
resource "google_cloud_run_v2_service_iam_member" "gateway_public" {
  name     = google_cloud_run_v2_service.gateway.name
  location = google_cloud_run_v2_service.gateway.location
  role     = "roles/run.invoker"
  member   = "allUsers"
}

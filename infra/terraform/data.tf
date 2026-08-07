# Stateful backing services: Postgres, Redis, Pub/Sub, secrets.

# ─────────────────────────────────────────────────────────────────────────
# Cloud SQL — Postgres
# ─────────────────────────────────────────────────────────────────────────
resource "google_sql_database_instance" "main" {
  name             = "${local.service_name}-${var.environment}"
  database_version = "POSTGRES_16"
  region           = var.region

  # Guards against `terraform destroy` on production. Deleting an instance is
  # instantaneous and the data does not come back.
  deletion_protection = var.environment == "production"

  settings {
    tier              = var.db_tier
    availability_type = var.environment == "production" ? "REGIONAL" : "ZONAL"
    disk_type         = "PD_SSD"
    disk_size         = 20
    disk_autoresize   = true

    ip_configuration {
      # No public IP. The services reach it over the VPC connector, so the
      # database is not addressable from the internet at all — which removes a
      # whole category of exposure rather than trying to filter it.
      ipv4_enabled                                  = false
      private_network                               = google_compute_network.main.id
      enable_private_path_for_google_cloud_services = true
      require_ssl                                   = true
    }

    backup_configuration {
      enabled                        = true
      start_time                     = "17:00" # 00:00 ICT
      point_in_time_recovery_enabled = true
      transaction_log_retention_days = 7

      backup_retention_settings {
        retained_backups = var.environment == "production" ? 30 : 7
      }
    }

    maintenance_window {
      day          = 7 # Sunday
      hour         = 18
      update_track = "stable"
    }

    database_flags {
      name  = "log_min_duration_statement"
      value = "1000" # log statements over 1s
    }

    # The application never logs financial values; neither should Postgres.
    # pgaudit on DDL only keeps schema changes auditable without recording the
    # parameter values of every INSERT.
    database_flags {
      name  = "cloudsql.enable_pgaudit"
      value = "on"
    }
    database_flags {
      name  = "pgaudit.log"
      value = "ddl"
    }

    insights_config {
      query_insights_enabled  = true
      record_application_tags = true
      # Explicitly OFF. Query Insights would otherwise capture bind parameters,
      # which for this schema means a user's income and debts in a console that
      # is not treated as a store of sensitive data.
      record_client_address = false
    }
  }

  depends_on = [google_service_networking_connection.private_vpc]
}

resource "google_sql_database" "coach" {
  name     = local.service_name
  instance = google_sql_database_instance.main.name
}

resource "random_password" "db" {
  length  = 32
  special = true
}

resource "google_sql_user" "app" {
  name     = "coach_app"
  instance = google_sql_database_instance.main.name
  password = random_password.db.result
}

# ─────────────────────────────────────────────────────────────────────────
# Memorystore — Redis
# ─────────────────────────────────────────────────────────────────────────
resource "google_redis_instance" "main" {
  name           = "${local.service_name}-${var.environment}"
  tier           = var.environment == "production" ? "STANDARD_HA" : "BASIC"
  memory_size_gb = var.redis_memory_gb
  region         = var.region

  authorized_network = google_compute_network.main.id
  connect_mode       = "PRIVATE_SERVICE_ACCESS"

  auth_enabled            = true
  transit_encryption_mode = "SERVER_AUTHENTICATION"

  redis_version = "REDIS_7_2"

  # noeviction, deliberately. The default (allkeys-lru) would silently evict
  # rate-limit buckets and budget counters under memory pressure — turning the
  # spend controls off at exactly the moment traffic is highest. Failing writes
  # loudly is the correct behaviour for a limiter.
  redis_configs = {
    maxmemory-policy = "noeviction"
  }

  labels     = local.common_labels
  depends_on = [google_service_networking_connection.private_vpc]
}

# ─────────────────────────────────────────────────────────────────────────
# Pub/Sub — the turn queue
# ─────────────────────────────────────────────────────────────────────────
resource "google_pubsub_topic" "turns" {
  name       = "${local.service_name}-turns-${var.environment}"
  labels     = local.common_labels
  depends_on = [google_project_service.required]
}

resource "google_pubsub_topic" "turns_dlq" {
  name   = "${local.service_name}-turns-dlq-${var.environment}"
  labels = local.common_labels
}

resource "google_pubsub_subscription" "worker" {
  name  = "${local.service_name}-turns-worker-${var.environment}"
  topic = google_pubsub_topic.turns.id

  # Must exceed the turn deadline, or Pub/Sub redelivers a turn that is still
  # running and a second worker starts paying for the same work. The worker's
  # QUEUED→RUNNING claim catches that, but relying on the claim to paper over a
  # misconfigured ack deadline means every slow turn generates a duplicate.
  ack_deadline_seconds = 600

  message_retention_duration = "86400s" # 24h
  retain_acked_messages      = false

  expiration_policy {
    ttl = "" # never expire the subscription
  }

  retry_policy {
    minimum_backoff = "10s"
    maximum_backoff = "600s"
  }

  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.turns_dlq.id
    max_delivery_attempts = 5
  }

  labels = local.common_labels
}

resource "google_pubsub_subscription" "dlq_inspect" {
  # A DLQ with no subscription silently discards messages after the retention
  # window — the failures you most need to see, deleted on a timer.
  name                       = "${local.service_name}-turns-dlq-inspect-${var.environment}"
  topic                      = google_pubsub_topic.turns_dlq.id
  message_retention_duration = "604800s" # 7 days
  ack_deadline_seconds       = 60
  labels                     = local.common_labels
}

# ─────────────────────────────────────────────────────────────────────────
# Secrets
# ─────────────────────────────────────────────────────────────────────────
resource "google_secret_manager_secret" "provider_key" {
  secret_id = "${local.service_name}-provider-api-key-${var.environment}"
  labels    = local.common_labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}

# The VALUE is not in Terraform. Committing state that contains a live API key
# is the same mistake as committing the key, one indirection removed. Set it out
# of band:
#     gcloud secrets versions add coach-provider-api-key-production --data-file=-
resource "google_secret_manager_secret" "database_url" {
  secret_id = "${local.service_name}-database-url-${var.environment}"
  labels    = local.common_labels

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_version" "database_url" {
  secret      = google_secret_manager_secret.database_url.id
  secret_data = "postgresql+asyncpg://${google_sql_user.app.name}:${random_password.db.result}@${google_sql_database_instance.main.private_ip_address}:5432/${google_sql_database.coach.name}"
}

resource "google_secret_manager_secret" "redis_url" {
  secret_id = "${local.service_name}-redis-url-${var.environment}"
  labels    = local.common_labels

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_version" "redis_url" {
  secret      = google_secret_manager_secret.redis_url.id
  secret_data = "rediss://:${google_redis_instance.main.auth_string}@${google_redis_instance.main.host}:${google_redis_instance.main.port}/0"
}

# Google Cloud infrastructure for the financial coach.
#
# Cloud Run for both services, Cloud SQL for Postgres, Memorystore for Redis,
# Pub/Sub for the turn queue, Secret Manager for provider keys.
#
# WHY GCP: the services are already containers, and Cloud Run scales to zero and
# scales on concurrency without a cluster to operate. The AWS equivalent
# (ECS Fargate / RDS / ElastiCache / SQS) is a substitution at this layer only —
# nothing above infra/ names a cloud, which is the property that makes the swap
# a rewrite of this directory rather than of the application.

terraform {
  required_version = ">= 1.7"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }

  # State in GCS, versioned and locked. Local state means the first colleague to
  # apply overwrites whatever the second one did, silently.
  backend "gcs" {
    prefix = "coach/terraform"
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  service_name = "coach"

  common_labels = {
    app         = local.service_name
    environment = var.environment
    managed_by  = "terraform"
  }

  # THE OUTER LINK OF THE DEADLINE CHAIN.
  #
  #   turn_deadline (120) < worker_drain (150) < cloud_run_timeout
  #
  # Cloud Run kills a container this long after SIGTERM regardless of what it is
  # doing. Set below the drain window and the platform kills a worker that is
  # still politely finishing a turn — which is the exact failure the whole drain
  # mechanism exists to prevent. The inner links are validated in Python at
  # startup; this one lives out here, so CI asserts it against these values.
  worker_request_timeout_s = 300
  worker_drain_timeout_s   = 150
  turn_deadline_s          = 120
}

# ─────────────────────────────────────────────────────────────────────────
# APIs
# ─────────────────────────────────────────────────────────────────────────
resource "google_project_service" "required" {
  for_each = toset([
    "run.googleapis.com",
    "sqladmin.googleapis.com",
    "redis.googleapis.com",
    "pubsub.googleapis.com",
    "secretmanager.googleapis.com",
    "artifactregistry.googleapis.com",
    "vpcaccess.googleapis.com",
    "servicenetworking.googleapis.com",
  ])

  service = each.value
  # Leave them enabled on destroy. Disabling a project-level API because one
  # environment was torn down breaks every other environment in the project.
  disable_on_destroy = false
}

# ─────────────────────────────────────────────────────────────────────────
# Network — private egress to Cloud SQL and Memorystore
# ─────────────────────────────────────────────────────────────────────────
resource "google_compute_network" "main" {
  name                    = "${local.service_name}-${var.environment}"
  auto_create_subnetworks = false
  depends_on              = [google_project_service.required]
}

resource "google_compute_subnetwork" "main" {
  name          = "${local.service_name}-${var.environment}"
  network       = google_compute_network.main.id
  region        = var.region
  ip_cidr_range = "10.20.0.0/24"

  # Required for Cloud SQL over private IP without a public endpoint.
  private_ip_google_access = true
}

resource "google_vpc_access_connector" "main" {
  name          = "${local.service_name}-${var.environment}"
  region        = var.region
  network       = google_compute_network.main.name
  ip_cidr_range = "10.20.1.0/28"
  min_instances = 2
  max_instances = 3
}

# Private services access, so Cloud SQL and Memorystore have no public IP at all.
resource "google_compute_global_address" "private_ip" {
  name          = "${local.service_name}-${var.environment}-private-ip"
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  prefix_length = 16
  network       = google_compute_network.main.id
}

resource "google_service_networking_connection" "private_vpc" {
  network                 = google_compute_network.main.id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.private_ip.name]
}

# ─────────────────────────────────────────────────────────────────────────
# Artifact Registry
# ─────────────────────────────────────────────────────────────────────────
resource "google_artifact_registry_repository" "images" {
  location      = var.region
  repository_id = local.service_name
  format        = "DOCKER"
  labels        = local.common_labels

  depends_on = [google_project_service.required]
}

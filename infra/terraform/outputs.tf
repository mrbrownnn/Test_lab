output "gateway_url" {
  value       = google_cloud_run_v2_service.gateway.uri
  description = "Public base URL."
}

output "database_instance" {
  value       = google_sql_database_instance.main.connection_name
  description = "For the Cloud SQL Auth Proxy when running migrations from CI."
}

output "turns_topic" {
  value = google_pubsub_topic.turns.name
}

output "dlq_subscription" {
  value       = google_pubsub_subscription.dlq_inspect.name
  description = "Drain this to see turns that failed every delivery attempt."
}

output "deadline_chain" {
  description = "The chain CI asserts against the application's own settings. All four must stay in ascending order."
  value = {
    turn_deadline_s          = local.turn_deadline_s
    worker_drain_timeout_s   = local.worker_drain_timeout_s
    worker_request_timeout_s = local.worker_request_timeout_s
    pubsub_ack_deadline_s    = google_pubsub_subscription.worker.ack_deadline_seconds
  }
}

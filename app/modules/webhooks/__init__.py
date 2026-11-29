"""Webhooks (fitur umum Fase 6, K8): signed HTTP POSTs to a workspace's own systems (LIS, ERP,
clinic software) when a report is verified or a finding is opened. Events go to an outbox in the
transaction that made them; a cron delivers and retries."""

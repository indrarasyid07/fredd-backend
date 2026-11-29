from app.core.errors import AppError


class WebhookNotFound(AppError):
    status_code = 404
    code = "webhook_not_found"
    message = "Webhook tidak ditemukan."


class UnsafeWebhookUrl(AppError):
    status_code = 422
    code = "unsafe_webhook_url"
    message = (
        "Alamat webhook harus https dan dapat dijangkau dari internet (bukan jaringan privat)."
    )


class TooManyWebhooks(AppError):
    status_code = 409
    code = "too_many_webhooks"
    message = "Maksimal 5 webhook per workspace."

from app.core.errors import AppError, Conflict, Forbidden, NotFound


class ConversationNotFound(NotFound):
    code = "conversation_not_found"
    message = "Percakapan tidak ditemukan."


class ConversationTakenOver(Conflict):
    code = "conversation_taken_over"
    message = "Percakapan ini sudah ditangani admin lain."


class NotTakenOverByYou(Forbidden):
    code = "not_taken_over_by_you"
    message = "Ambil alih percakapan ini dulu sebelum membalas."


class ConversationNotTakenOver(Conflict):
    code = "conversation_not_taken_over"
    message = "Percakapan ini sedang ditangani Fluctuz."


class WhatsAppWindowClosed(Conflict):
    code = "whatsapp_window_closed"
    message = (
        "Sudah lewat 24 jam sejak pesan terakhir penyuluh. WhatsApp hanya mengizinkan pesan "
        "templat sampai penyuluh membalas."
    )


class ChannelMessageNotFound(NotFound):
    code = "channel_message_not_found"
    message = "Pesan tidak ditemukan."


class MessageNotResendable(Conflict):
    code = "message_not_resendable"
    message = "Hanya pesan keluar yang gagal terkirim yang bisa dikirim ulang."


class CannotMoveToItself(AppError):
    status_code = 422
    code = "cannot_move_to_itself"
    message = "Pilih penyuluh lain: akun baru harus berasal dari data penyuluh yang berbeda."


# --- Camera page (Telegram Mini App) ------------------------------------------------------------
# Shown on the camera page itself, so they speak to the worker like the bot does.


class CameraUnavailable(NotFound):
    code = "camera_unavailable"
    message = "Kamera ini belum aktif. Kirim fotonya lewat 📎 di chat ya."


class CameraNotFromTelegram(AppError):
    status_code = 401
    code = "camera_not_from_telegram"
    message = "Halaman ini harus dibuka dari tombol 📷 di chat Fluctuz."


class CameraNoTopic(Conflict):
    code = "camera_no_topic"
    message = "Belum ada topik di chat ini. Kirim kode dari admin di chat dulu ya."


class CameraTooMany(AppError):
    status_code = 429
    code = "camera_too_many"
    message = "Fotonya terlalu banyak dalam semenit. Tunggu sebentar, lalu coba lagi."


class CameraPhotoTooLarge(AppError):
    status_code = 413
    code = "camera_photo_too_large"
    message = "Fotonya terlalu besar. Coba ambil sekali lagi ya."


class CameraNotAPhoto(AppError):
    status_code = 415
    code = "camera_not_a_photo"
    message = "Yang terkirim bukan foto. Coba ambil sekali lagi ya."


class CameraStorageDown(AppError):
    status_code = 503
    code = "camera_storage_down"
    message = "Fotonya belum tersimpan. Coba kirim lagi sebentar lagi."

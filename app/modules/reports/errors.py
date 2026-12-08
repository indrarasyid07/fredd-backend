from app.core.errors import AppError, Conflict, NotFound


class ReportNotFound(NotFound):
    code = "report_not_found"
    message = "Laporan tidak ditemukan."


class ReportAlreadyVerified(Conflict):
    code = "report_already_verified"
    message = "Laporan ini sudah diverifikasi dan tidak bisa diubah lagi."


class ReportAlreadyRejected(Conflict):
    code = "report_already_rejected"
    message = "Laporan ini sudah ditolak dan tidak bisa diubah lagi."


class FieldNotCorrectable(AppError):
    status_code = 422
    code = "field_not_correctable"
    message = "Isian ini tidak bisa dikoreksi di sini."


class InvalidCorrection(AppError):
    status_code = 422
    code = "invalid_correction"
    message = "Nilai koreksi tidak terbaca."


class HumanFieldsMissing(AppError):
    status_code = 409
    code = "human_fields_missing"
    message = "Isi dulu isian yang harus diisi petugas sebelum memverifikasi."


class FindingsOpen(AppError):
    status_code = 409
    code = "findings_open"
    message = "Laporan ini masih punya temuan terbuka. Selesaikan temuannya sebelum memverifikasi."


class ApprovalRequired(AppError):
    status_code = 409
    code = "approval_required"
    message = "Laporan struktur ini disahkan berjenjang. Tanda tangani langkah pengesahannya."


class ApprovalNotSet(AppError):
    status_code = 409
    code = "approval_not_set"
    message = "Struktur ini tidak memakai pengesahan berjenjang. Gunakan Verifikasi."


class NotYourStep(AppError):
    status_code = 403
    code = "not_your_step"
    message = "Anda bukan penanda tangan langkah pengesahan ini."


class WrongPassword(AppError):
    status_code = 422
    code = "wrong_password"
    message = "Kata sandi salah."


class PasswordNotSet(AppError):
    status_code = 409
    code = "password_not_set"
    message = (
        "Akun ini belum punya kata sandi. Buat kata sandi lewat Lupa kata sandi untuk bisa "
        "menandatangani."
    )


class ReportSigned(AppError):
    status_code = 409
    code = "report_signed"
    message = "Laporan ini sudah ditandatangani, nilainya tidak bisa dikoreksi lagi."


class ExportTooLarge(AppError):
    status_code = 422
    code = "export_too_large"
    message = "Data terlalu banyak untuk diunduh sekaligus. Persempit rentang tanggal."


class InvalidExport(AppError):
    status_code = 422
    code = "invalid_export"
    message = "Pilihan unduhan tidak valid."


class ExportFormatUnavailable(AppError):
    status_code = 422
    code = "export_format_unavailable"
    message = "Format PDF belum tersedia. Pilih Excel atau CSV."


class TooManyExports(AppError):
    status_code = 429
    code = "too_many_exports"
    message = "Masih ada 3 unduhan yang sedang dibuat. Tunggu salah satunya selesai."


class ExportNotFound(NotFound):
    code = "export_not_found"
    message = "Unduhan tidak ditemukan."


class ExportNotReady(Conflict):
    code = "export_not_ready"
    message = "Berkas belum siap diunduh."


class ExportExpired(AppError):
    status_code = 410
    code = "export_expired"
    message = "Berkas sudah dihapus setelah 7 hari. Buat unduhan baru."


class AssigneeNotMember(AppError):
    """The follow-up officer must be an approved member of this workspace (D15)."""

    status_code = 422
    code = "assignee_not_member"
    message = "Petugas harus anggota aktif organisasi ini."

    def __init__(self) -> None:
        super().__init__(field="assignee_user_id")


class AssignmentMissing(Conflict):
    code = "assignment_missing"
    message = "Laporan ini belum ditugaskan ke petugas."


class AssignmentResolved(Conflict):
    code = "assignment_resolved"
    message = "Tindak lanjut laporan ini sudah ditandai ditangani."


class ReminderTooSoon(Conflict):
    code = "reminder_too_soon"
    message = "Pengingat baru saja dikirim. Coba lagi setelah satu jam."


class ExportScheduleNotFound(NotFound):
    code = "export_schedule_not_found"
    message = "Jadwal unduhan tidak ditemukan."


class TooManySchedules(AppError):
    status_code = 422
    code = "too_many_export_schedules"
    message = "Paling banyak 10 jadwal unduhan per organisasi."

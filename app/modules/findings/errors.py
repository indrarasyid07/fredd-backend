from app.core.errors import AppError


class FindingNotFound(AppError):
    status_code = 404
    code = "finding_not_found"
    message = "Temuan tidak ditemukan."


class InvalidFindingLink(AppError):
    status_code = 422
    code = "invalid_finding_link"
    message = "Laporan, subjek, atau penanggung jawab tidak ada di workspace ini."


class ResolutionRequired(AppError):
    status_code = 422
    code = "resolution_required"
    message = "Tulis penyelesaiannya sebelum menutup temuan."

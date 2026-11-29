from app.core.errors import AppError


class SubjectNotFound(AppError):
    status_code = 404
    code = "subject_not_found"
    message = "Subjek tidak ditemukan."


class SubjectCodeTaken(AppError):
    status_code = 409
    code = "subject_code_taken"
    message = "Kode ini sudah dipakai subjek lain dengan jenis yang sama."

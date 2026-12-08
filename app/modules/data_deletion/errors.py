from app.core.errors import AppError, Conflict, NotFound


class DeletionNameMismatch(AppError):
    status_code = 422
    code = "deletion_name_mismatch"
    message = "Nama organisasi tidak cocok."


class DeletionAlreadyScheduled(Conflict):
    code = "deletion_already_scheduled"
    message = "Penghapusan data sudah dijadwalkan."


class DeletionNotScheduled(NotFound):
    code = "deletion_not_scheduled"
    message = "Tidak ada penghapusan data yang terjadwal."


class DeletionPersonalWorkspace(AppError):
    status_code = 422
    code = "deletion_personal_workspace"
    message = "Penghapusan data hanya untuk workspace organisasi."

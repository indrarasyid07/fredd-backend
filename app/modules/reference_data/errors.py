from app.core.errors import AppError, Conflict, Forbidden, NotFound


class ReferenceItemNotFound(NotFound):
    """Unknown id, or a row of another workspace (404, never 403)."""

    code = "reference_item_not_found"
    message = "Data rujukan tidak ditemukan."


class GeometryLimitTooHigh(AppError):
    status_code = 422
    code = "geometry_limit_too_high"
    message = "Batas wilayah hanya bisa dimuat paling banyak 50 baris per halaman."

    def __init__(self) -> None:
        super().__init__(field="limit")


class GeometryOnlyForRegions(AppError):
    status_code = 422
    code = "geometry_only_for_regions"
    message = "Batas wilayah hanya tersedia untuk data rujukan wilayah."

    def __init__(self) -> None:
        super().__init__(field="geometry")


class UnknownRegion(AppError):
    """A region id that is not a platform province / a regency of the chosen province."""

    status_code = 422
    code = "unknown_region"
    message = "Wilayah tidak dikenal atau tidak berada di provinsi yang dipilih."


class PlatformItemReadOnly(Forbidden):
    """Kemendagri regions and the standard commodity and unit lists are shared by everyone."""

    code = "reference_item_read_only"
    message = "Data rujukan bawaan platform tidak bisa diubah. Tambahkan entri milik workspace."


class DuplicateReferenceItem(Conflict):
    code = "reference_item_duplicate"
    message = "Nama atau kode ini sudah ada di data rujukan."

    def __init__(self, field: str = "value") -> None:
        super().__init__(field=field)


class ImportFileInvalid(AppError):
    """A CSV the import cannot read at all (size, no header, no name column, too many rows)."""

    status_code = 422
    code = "reference_import_invalid"

    def __init__(self, message: str) -> None:
        super().__init__(message, field="csv")

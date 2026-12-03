"""Emails to the follow-up officer (roadmap 5.6). The officer is a member of the workspace (D15),
so they get an email, not a chat message: members have no chat binding."""

from app.core.config import settings
from app.core.mail import Email


def _link(report_id: str) -> str:
    return f"{settings.app_base_url.rstrip('/')}/app/reports/{report_id}"


def assigned(*, report_id: str, code: str, by: str, note: str | None) -> Email:
    paragraphs = [f"{by} menugaskan Anda menindaklanjuti laporan {code} di Fluctuz."]
    if note:
        paragraphs.append(f"Catatan: {note}")
    paragraphs.append("Buka laporan untuk melihat lokasi, foto, dan jawaban penyuluh.")
    return Email(
        subject=f"Tugas tindak lanjut: laporan {code}",
        paragraphs=paragraphs,
        button_label="Buka laporan",
        button_url=_link(report_id),
        notes=["Tandai ditangani di halaman laporan setelah selesai."],
    )


def reminder(*, report_id: str, code: str, by: str) -> Email:
    return Email(
        subject=f"Pengingat tindak lanjut: laporan {code}",
        paragraphs=[f"{by} mengingatkan tindak lanjut laporan {code} yang ditugaskan kepada Anda."],
        button_label="Buka laporan",
        button_url=_link(report_id),
    )

"""Every message Fluctuz sends to extension workers: one question per message, progress "3/5",
recorded values in *bold*, errors say what the bot did not understand plus a correct example.

The wording follows docs/06-domain-guides/agent-persona.md: everyday Indonesian, "saya" for the
bot, no "Anda" / "mohon" / machine words. Button labels, command words and the consent text are
matched or approved elsewhere and stay as they are."""

import datetime as dt
from decimal import Decimal

from app.modules.conversations.engine.types import AgentStyle

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]

JOIN_FIRST = "Halo! Kirim kode dari admin dulu ya untuk mulai melapor, contohnya K7M2-9QXA."
CHOOSE_TOPIC = "Mau lapor yang mana?"
TOPIC_UNKNOWN = "Pilih topiknya dari tombol di bawah ya."
OPTIONAL_HINT = "(boleh dilewati)"
SKIP = "Lewati"
HELP = "Minta bantuan admin"
YES = "Ya"
CHANGE = "Ubah"
NOT_THIS = "Bukan"
SUBMIT = "Kirim sekarang"
EDIT = "Ubah jawaban"
DONE = "Selesai"
REQUIRED = "Yang ini harus diisi, belum bisa dilewati."
EDIT_WHICH = "Jawaban mana yang mau diubah?"
HELP_SENT = "Siap, admin sudah saya kabari. Nanti dibalas di sini ya."
# Takeover ended (roadmap 6.4): the admin handed the chat back, or it came back on its own.
BACK_FROM_ADMIN = "Terima kasih sudah menunggu. Saya lanjutkan laporannya ya."
BACK_FROM_ADMIN_IDLE = "Terima kasih sudah menunggu. Kalau mau kirim laporan, ketik *mulai*."
BACK_TO_SUMMARY = "Ketik *lanjut* untuk lihat ringkasan laporannya."
# Jeda agent (roadmap 6.6): sent once per worker per pause.
AGENT_PAUSED = (
    "Saya sedang dijeda admin dulu. Pesannya tetap tersimpan, nanti kita lanjut dari "
    "pertanyaan terakhir."
)
THREE_FAILS = "Saya masih belum paham jawabannya. Pilih salah satu di bawah ya."
TYPE_INSTEAD = "Untuk yang ini, tolong diketik saja jawabannya ya."
VOICE_LATER = "Pesan suaranya belum bisa saya baca untuk yang ini. Tolong diketik saja ya."
# Why a spoken answer was not read (roadmap 12.7): voice off for the topic, provider failure,
# or a recording without speech. VOICE_LATER stays for chats that do not say why.
VOICE_OFF = (
    "Maaf, fitur pesan suara belum aktif untuk topik ini, jadi rekaman Anda belum bisa saya "
    "dengar. Tolong ketik jawabannya ya."
)
VOICE_FAILED = (
    "Maaf, rekaman suaranya gagal saya proses. Coba kirim ulang, atau ketik jawabannya ya."
)
VOICE_EMPTY = (
    "Saya tidak menangkap ucapan apa pun di rekaman itu. Coba rekam ulang lebih dekat ke "
    "mikrofon, atau ketik jawabannya ya."
)
# Put on a thank-you after a report as a reaction, not sent as a message (Outbound.reaction).
THUMBS_UP = "👍"
ALREADY_SAVED = (
    "Laporannya sudah tersimpan. Ketik *mulai* untuk lapor lagi, atau *bantuan* untuk lihat "
    "menunya."
)
SUBMIT_FIRST = "Laporannya sudah siap dikirim. Tekan *Kirim sekarang* atau *Ubah jawaban*."
CONFIRM_FIRST = "Jawab *Ya* atau *Ubah* dulu ya."
# --- Joining with a code (join-codes.md) ---
CODE_UNKNOWN = "Kodenya belum cocok. Coba cek lagi kode dari admin, contohnya K7M2-9QXA."
RATE_LIMITED = (
    "Pesannya terlalu banyak dalam satu menit, jadi yang setelah ini belum saya terima. "
    "Tunggu sebentar, lalu kirim ulang ya."
)
CODE_CLOSED = "Kode ini sudah tidak bisa dipakai. Coba minta kode yang baru ke admin ya."
KEEP = "Ya, betul"
NOT_MINE = "Bukan"
CANCEL = "Batal"
_START_TYPED = "Kalau sudah siap, ketik *mulai*."
# Voice-mode topics (Voice Lab): the first voice note already carries the results.
_START_VOICE = "Kirim saja *pesan suara* berisi hasilnya, atau ketik *mulai*."


def default_greeting(name: str, style: AgentStyle, voice_mode: bool = False) -> str:
    """The greeting when the organization wrote none (Pengaturan agent "Sapaan pembuka")."""
    work = "hasil kerjanya" if voice_mode else "laporannya"
    if style == "brief":
        return f"Siap, saya {name}."
    return f"Siap, sudah tersambung. Saya {name}, yang bantu catat {work} nanti."


def after_keep(
    name: str = "Fluctuz",
    style: AgentStyle = "friendly",
    greeting: str | None = None,
    voice_mode: bool = False,
) -> str:
    """Sent once the worker confirmed the topic: the organization's greeting, then how to start."""
    opening = greeting.strip() if greeting and greeting.strip() else None
    opening = opening or default_greeting(name, style, voice_mode)
    return f"{opening} {_START_VOICE if voice_mode else _START_TYPED}"


AFTER_KEEP = after_keep()
AFTER_KEEP_VOICE = after_keep(voice_mode=True)
AFTER_CHANGE = "Oke, tidak jadi. Kalau ada kode lain dari admin, kirim saja di sini."
CHOICE_EXPIRED = (
    "Tombol itu sudah lewat. Ketik *mulai* kalau mau lapor, atau *topik* untuk lihat topiknya."
)
CANCELLED = "Oke, topiknya tetap yang tadi."
EDITED = "Saya tidak bisa baca pesan yang diedit. Kirim ulang jawabannya sebagai pesan baru ya."

# Why an answer was not accepted, with an example (chat-ux.md moment 3).
NOT_A_NUMBER = "Angkanya belum kebaca. Tulis angkanya saja ya, misalnya 1,5"
NOT_A_DATE = "Tanggalnya belum saya tangkap. Bisa tulis: kemarin, 12/11, atau 12 Nov 2026."
NOT_A_CHOICE = "Yang itu belum ada di pilihan. Tekan salah satu tombol, atau ketik nomornya."
EMPTY_TEXT = "Jawabannya belum masuk. Tulis lagi ya."
NEED_LOCATION = "Tolong bagikan lokasinya lewat tombol lampiran (📎) → Lokasi."
NEED_MEDIA = {
    "photo": "Tolong kirim fotonya ya.",
    "video": "Tolong kirim videonya ya.",
    "voice": "Tolong kirim pesan suaranya ya.",
    "document": "Tolong kirim foto dokumen atau berkasnya ya.",
    "signature": "Tolong kirim foto tanda tangannya ya.",
}
# Other ways to say the same thing when the worker gets it wrong again on one question, so the
# bot does not repeat itself word for word. The first failure always gets the text above (the
# engine also compares against it); see `vary`.
_VARIANTS: dict[str, tuple[str, ...]] = {
    NOT_A_NUMBER: (
        "Saya belum tangkap angkanya. Cukup angkanya saja, misalnya 1,5",
        "Angkanya masih belum jelas buat saya. Coba tulis seperti ini: 1,5",
    ),
    NOT_A_DATE: (
        "Tanggalnya masih belum kebaca. Coba tulis seperti 12/11 atau kemarin.",
        "Saya belum paham tanggalnya. Tulis misalnya: 12 Nov 2026.",
    ),
    NOT_A_CHOICE: (
        "Itu belum cocok dengan pilihannya. Coba tekan tombolnya, atau ketik nomornya.",
        "Masih belum ketemu di pilihan. Pilih dari tombol di bawah ya, atau ketik nomornya.",
    ),
    EMPTY_TEXT: ("Belum ada jawabannya. Coba tulis sekali lagi ya.",),
}


def vary(text: str, attempt: int) -> str:
    """`text` on the first attempt (0), then its other wordings in turn; texts without other
    wordings come back unchanged. Depends only on the attempt number, so tests stay repeatable."""
    options = (text, *_VARIANTS.get(text, ()))
    return options[attempt % len(options)]


def ack(turn: int, shown: str | None = None, emoji: str = "") -> str:
    """A short "got it" before the next question, with the value as it was understood when that
    is worth showing (numbers, dates). `turn` rotates the wording; `emoji` is the worker's own,
    sent back."""
    if shown:
        options = (f"Siap, *{shown}*.", f"Oke, *{shown}* tercatat.", f"*{shown}*, tercatat.")
    else:
        options = ("Siap.", "Baik.", "Oke, tercatat.")
    chosen = options[turn % len(options)]
    return f"{chosen[:-1]} {emoji}" if emoji else chosen


MEDIA_WORD = {
    "photo": "foto",
    "video": "video",
    "voice": "pesan suara",
    "document": "berkas",
    "signature": "foto",
}


def greeting_back(
    hello: str, salutation: str, style: AgentStyle = "friendly", emoji: str = ""
) -> str:
    """The answer to a bare greeting once a report is in: greet back in kind ("Pagi", the reply
    to a salam), then how to report again. `emoji` is the worker's own, sent back."""
    if style == "brief":
        return f"{hello}. {_START_TYPED}"
    to = f", {salutation}" if salutation else ""
    return f"{hello}{to}{_with(emoji)}. Mau lapor lagi? Ketik *mulai* ya."


def greeting_mid(hello: str, emoji: str = "") -> str:
    """A greeting in the middle of a report: greet back, then the open question follows."""
    back = "Waalaikumsalam" if hello == "Waalaikumsalam" else f"{hello} juga"
    return f"{back} {emoji} Kita lanjut ya." if emoji else f"{back}. Kita lanjut ya."


def _with(emoji: str) -> str:
    return f" {emoji}" if emoji else ""


# The worker asked the bot to wait ("bentar ya"): no question again, no error.
WAIT_OK = "Siap, saya tunggu. Kalau sudah, langsung kirim jawabannya saja."
NOT_AN_ANSWER = "Oke. Biar laporannya lengkap, jawab yang ini dulu ya."


def not_this_answer(said: str, label: str) -> str:
    """A reply that cannot be the answer ("parfum" for the kind of livestock): named once, and
    sent again it is kept, so an unusual but real answer still goes through."""
    shown = said if len(said) <= 40 else said[:39].rstrip() + "…"
    what = label[:1].lower() + label[1:] if label[1:2].islower() else label
    return (
        f'Hmm, "{shown}" sepertinya bukan {what}. Coba cek lagi ya. '
        "Kalau memang itu jawabannya, kirim lagi saja."
    )


# A question the bot cannot answer itself (no language model, or it had no answer).
QUESTION_FALLBACK = (
    "Itu belum bisa saya jawab di sini. Kalau perlu, ketik *bantuan* untuk tanya admin."
)
SAME_WORDS = "Sama"


def same_button(value: str) -> str:
    """Label of the button that repeats the last report's answer."""
    shown = value
    if len(value) > 24:
        cut = value[:23].rsplit(" ", 1)[0] if " " in value[:23] else value[:23]
        shown = cut.rstrip(" ,.") + "…"
    return f"{SAME_WORDS}: {shown}"


def progress(week: int, today: int, waiting: int, open_topic: str | None) -> str:
    """The worker's own progress ("rekap"): reports this week and today, how many still wait
    for a reviewer, and the open draft."""
    if week == 0:
        lines = ["Minggu ini belum ada laporan masuk."]
    else:
        lines = [f"Minggu ini sudah *{week}* laporan masuk, *{today}* di antaranya hari ini."]
    if waiting:
        lines.append(f"{waiting} masih menunggu dicek petugas.")
    if open_topic:
        lines.append(
            f"Ada laporan *{open_topic}* yang belum selesai. Ketik *lanjut* untuk meneruskan."
        )
    elif week == 0:
        lines.append("Ketik *mulai* untuk melapor.")
    return "\n".join(lines)


def greet(
    salutation: str,
    topic: str,
    first: str,
    style: AgentStyle = "friendly",
    hello: str | None = None,
) -> str:
    """The first message of a report, in the agent's style (Pengaturan agent). `hello` is the
    greeting to answer with when the worker opened with one ("Pagi"); "Halo" otherwise."""
    if style == "brief":
        return f"Laporan *{topic}*.\n\n{first}"
    opening = f"{hello or 'Halo'} {salutation}!" if salutation else f"{hello or 'Halo'}!"
    return f"{opening} Kita isi laporan *{topic}* ya.\n\n{first}"


def wrong_unit(unit: str) -> str:
    return f"Tulis dalam {unit} ya, misalnya 1,5 {unit}"


def out_of_range(low: float | None, high: float | None, unit: str | None) -> str:
    suffix = f" {unit}" if unit else ""
    shown = [number(Decimal(str(x))) if x is not None else None for x in (low, high)]
    if shown[0] is not None and shown[1] is not None:
        return f"Angkanya harus antara {shown[0]} dan {shown[1]}{suffix}."
    if shown[0] is not None:
        return f"Angkanya paling kecil {shown[0]}{suffix}."
    return f"Angkanya paling besar {shown[1]}{suffix}."


def unknown_choices(parts: list[str]) -> str:
    return f"Belum ada di pilihan: {', '.join(parts)}. Pilih dari daftar, pisahkan dengan koma."


def choice_count(low: float | None, high: float | None) -> str:
    if low and high:
        return f"Pilih {int(low)} sampai {int(high)} jawaban ya."
    return (
        f"Pilih minimal {int(low)} jawaban ya."
        if low
        else f"Pilih paling banyak {int(high or 0)} jawaban ya."
    )


def location_inaccurate(limit: int) -> str:
    return (
        f"Lokasinya kurang pas (meleset lebih dari {limit} m). Coba bagikan lagi di tempat terbuka."
    )


def media_received(kind: str, count: int, more_allowed: bool) -> str:
    word = MEDIA_WORD.get(kind, "berkas")
    options = (
        f"{word.capitalize()} ke-{count} sudah masuk.",
        f"{word.capitalize()} ke-{count} sudah saya terima.",
        f"Oke, {word} ke-{count} dapat.",
    )
    received = options[(count - 1) % len(options)]
    return f"{received} Kirim lagi, atau ketik *selesai*." if more_allowed else received


def media_too_few(kind: str, low: int) -> str:
    return f"Kirim minimal {low} {MEDIA_WORD.get(kind, 'berkas')} ya."


def confirm_value(display: str, turn: int = 0) -> str:
    """Ask the worker to confirm a value the bot is not sure of; `turn` rotates the wording."""
    options = (
        f"Saya catat *{display}* ya, betul?",
        f"*{display}*, betul ya?",
        f"Jadi *{display}*. Sudah pas?",
    )
    return options[turn % len(options)]


def did_you_mean(label: str) -> str:
    return f"Maksudnya *{label}*, ya?"


HUMAN_ONLY_PENDING = "diisi petugas"
OUT_OF_SPEC_MARK = "(di luar batas)"


def out_of_spec(
    label: str, shown: str, low: float | None, high: float | None, unit: str | None
) -> str:
    """The answer is kept but flagged for review: say so once, with the limits."""
    u = f" {unit}" if unit else ""
    if low is not None and high is not None:
        limits = f"{number(Decimal(str(low)))}–{number(Decimal(str(high)))}{u}"
    elif low is not None:
        limits = f"minimal {number(Decimal(str(low)))}{u}"
    else:
        limits = f"maksimal {number(Decimal(str(high)))}{u}"
    return (
        f"Catatan: {label} *{shown}* di luar batas {limits}. Tetap saya catat, nanti dicek petugas."
    )


def summary(lines: list[tuple[str, str]]) -> str:
    body = "\n".join(f"• {label}: *{value}*" for label, value in lines)
    return f"Ini laporannya:\n{body}\n\nSudah betul? Kalau sudah, saya kirim."


def report_saved(code: str, salutation: str, style: AgentStyle = "friendly") -> str:
    if style == "brief":
        return f"Tersimpan: *{code}*."
    to = f", {salutation}" if salutation else ""
    return f"Sudah masuk{to}. Nomor laporannya *{code}*. Terima kasih ya."


def number(value: Decimal) -> str:
    """1.5 → "1,5"; 1250000 → "1.250.000" (Indonesian notation)."""
    sign = "-" if value < 0 else ""
    whole, _, frac = f"{abs(value).normalize():f}".partition(".")
    grouped = f"{int(whole):,}".replace(",", ".")
    return f"{sign}{grouped},{frac}" if frac else f"{sign}{grouped}"


def date(value: dt.date) -> str:
    return f"{value.day} {_MONTHS[value.month - 1]} {value.year}"


def topic_title(organization: str, topic: str) -> str:
    return f"{organization} · {topic}"


def consent(organization: str, privacy_url: str) -> str:
    """UU PDP No. 27/2022: who controls the data. Draft wording, to be approved (roadmap 3.0)."""
    text = (
        f"Data laporan Anda dikelola oleh {organization} sebagai pengendali data, "
        "dengan Fluctuz sebagai pemroses data."
    )
    return f"{text} Kebijakan privasi: {privacy_url}" if privacy_url else text


# Words a name may already start with ("Pak Slamet" typed by an admin): kept, not given "Kak".
_HONORIFICS = {
    "pak": "Pak", "bapak": "Pak", "bu": "Bu", "ibu": "Bu", "kak": "Kak", "kakak": "Kak",
    "mas": "Mas", "mbak": "Mbak", "mba": "Mbak", "bang": "Bang", "teh": "Teh", "dik": "Dik",
}  # fmt: skip


_NAME_PREFIXES = {"muhammad", "mohammad", "mohamad", "muhamad", "moh", "muh", "mochamad", "m"}


def address(name: str | None) -> str:
    """How the bot addresses the worker: "Kak" + the first name from their Telegram profile or
    the admin's records ("Kak Budi"); an honorific already in the name is kept ("Pak Slamet").
    "" for no usable name (an emoji, a long handle): then the bot greets without one."""
    words = (name or "").replace(".", " ").split()
    if not words:
        return ""
    title = _HONORIFICS.get(words[0].lower())
    if title:
        words = words[1:]
    while len(words) > 1 and words[0].lower() in _NAME_PREFIXES:
        words = words[1:]  # "Muhammad Rizky" goes by Rizky
    first = words[0] if words else None
    if first is None or len(first) > 20 or not any(ch.isalpha() for ch in first):
        return ""
    if first.islower():
        first = first[0].upper() + first[1:]
    return f"{title or 'Kak'} {first}"


def joined(name: str | None, organization: str, topic: str, privacy_url: str) -> str:
    hello = f"Halo {name}!" if name else "Halo!"
    return (
        f"{hello} Ini kode untuk laporan *{topic}* dari {organization}. Sudah pas?\n\n"
        + consent(organization, privacy_url)
    )


def topic_not_open(topic: str) -> str:
    return f"{topic} belum dibuka admin. Coba lagi nanti ya."


def waiting_approval(organization: str) -> str:
    return (
        f"Sudah saya teruskan ke admin {organization}. "
        "Nanti saya kabari di sini kalau sudah disetujui."
    )


def approved(name: str | None, organization: str, topic: str, privacy_url: str) -> str:
    """Sent by the admin's approval (roadmap 4.6), with the usual Ya, betul / Bukan."""
    hello = f"Halo {name}!" if name else "Halo!"
    return (
        f"{hello} Admin {organization} sudah setuju. "
        f"Ini untuk laporan *{topic}*, sudah pas?\n\n" + consent(organization, privacy_url)
    )


def already_joined(topic: str) -> str:
    return f"Ini sudah tersambung ke *{topic}*. Ketik *mulai* kalau mau lapor."


def back_to_topic(topic: str) -> str:
    return f"Oke, kita pindah ke *{topic}*."


def topic_added(topic: str) -> str:
    """A code from a chat that has topics: the new one is added and becomes the active one."""
    return (
        f"Oke, *{topic}* sudah masuk dan jadi topik yang aktif. "
        "Ketik *mulai* untuk lapor, atau *topik* untuk pindah ke yang lain."
    )


def topic_left(topic: str) -> str:
    return f"Oke, sudah keluar. Laporan berikutnya masuk ke *{topic}*."


def leave_confirm(topic: str) -> str:
    return f"Keluar dari *{topic}*? Laporan yang belum terkirim di situ ikut terhapus."


LEAVE_TOPIC = "Keluar dari topik ini"
YES_LEAVE = "Ya, keluar"
TOPIC_RELEASED = "Oke, sudah keluar. Kalau nanti mau lapor lagi, kirim kode dari admin ya."


# --- Report flow in the service (roadmap 3.7) ---------------------------------------------------


def confirm_topic_first(organization: str, topic: str) -> str:
    """Asked again until the worker answers Ya, betul / Bukan for this topic."""
    return f"Sebelum lapor, saya pastikan dulu ya: ini untuk *{topic}* dari {organization}, betul?"


UNSUPPORTED = (
    "Pesan jenis ini belum bisa saya baca. Kirim teks, foto, atau lokasi sesuai pertanyaannya ya."
)
MEDIA_TOO_LARGE = (
    "Berkasnya terlalu besar (maksimal 20 MB). Tolong kirim ulang yang lebih kecil ya."
)
MEDIA_WRONG_TYPE = "Berkas ini belum bisa saya terima. Tolong kirim sebagai foto biasa ya."
# A blurry photo is asked again once; the next one is kept whatever it looks like (roadmap 5.1).
PHOTO_BLURRY = (
    "Fotonya agak buram. Coba foto sekali lagi, tahan HP-nya sebentar dan cari tempat yang "
    "terang. Kalau memang susah, kirim saja, tetap saya simpan."
)
NO_PHOTO_FIELD = "Topik ini tidak perlu foto, jadi fotonya tidak saya simpan."
PHOTO_RESEND = "Fotonya belum tersimpan untuk topik ini. Tolong kirim ulang nanti ya."


def photo_first_saved(count: int) -> str:
    return f"{count} foto sudah masuk." if count > 1 else "Fotonya sudah masuk."


def draft_reminder(name: str, form: str) -> str:
    """Draft reminder (roadmap 7.1): friendly, one line, the two ways on."""
    greeting = f"Halo {name}, " if name else "Halo, "
    topic = f" *{form}*" if form else ""
    return f"{greeting}laporan{topic} masih belum selesai. Mau dilanjut sekarang?"


REPORT_NOW = "Lapor sekarang"


def schedule_reminder(name: str, form: str) -> str:
    """Reminder on a reporting schedule (B-XXX): friendly, one line, one way on."""
    greeting = f"Halo {name}, " if name else "Halo, "
    topic = f" *{form}*" if form else ""
    return f"{greeting}sudah waktunya kirim laporan{topic} lagi. Bisa dikirim sekarang?"


def media_extra_ignored(high: int) -> str:
    return f"Cukup {high} foto saja ya, sisanya tidak saya simpan."


VOICE_UNREAD = "Suaranya belum kedengaran jelas. Coba kirim sekali lagi, atau ketik saja hasilnya."


def voice_prompt(example: str) -> str:
    return f"Ucapkan atau ketik hasilnya dalam satu pesan, misalnya: _{example}_"


def voice_nothing(example: str) -> str:
    return (
        "Belum ada isian yang saya tangkap. Sebutkan nama isiannya lalu nilainya, "
        f"misalnya: _{example}_"
    )


def voice_heard(
    sure: list[tuple[str, str]],
    unsure: list[tuple[str, str]],
    suggested: list[tuple[str, str]] | None = None,
) -> str:
    """What one sentence filled, what a language model read and the worker will confirm next,
    and what still needs a word (asked next, one at a time)."""
    lines = []
    if sure:
        lines.append("Tercatat: " + " · ".join(f"{label} *{value}*" for label, value in sure) + ".")
    if suggested:
        listed = " · ".join(f"{label} *{value}*" for label, value in suggested)
        lines.append(f"Sepertinya juga: {listed}. Saya pastikan satu-satu ya.")
    if unsure:
        lines.append(
            "Perlu dipastikan: "
            + ", ".join(f'{label} ("{heard}")' for label, heard in unsure)
            + "."
        )
    return "\n".join(lines)


# "Jawab sekaligus" (multi-answer-chat.md): one message answered several fields.
BATCH_YES = "Ya, betul"
BATCH_FIX = "Ada yang salah"
BATCH_WHICH = "Yang mana yang salah?"
BATCH_CONFIRM_FIRST = "Tekan *Ya, betul* atau *Ada yang salah* dulu ya."


def batch_confirm(lines: list[tuple[str, str]], style: AgentStyle = "friendly") -> str:
    """Every value one message gave, to confirm with one tap. Values stay bold and exact."""
    if style == "brief":
        return (
            "Tercatat: " + " · ".join(f"{label} *{value}*" for label, value in lines) + ". Betul?"
        )
    listed = "\n".join(f"• {label}: *{value}*" for label, value in lines)
    return f"Saya catat:\n{listed}\nBetul?"


def multi_hint(example: str) -> str:
    """Under the first question that can be answered together with others, once per report."""
    return f"Bisa juga dijawab sekaligus, misalnya: *{example}*"


def photo_read(suggested: list[tuple[str, str]]) -> str:
    """What a language model read from a receipt or document photo (confirmed next)."""
    listed = " · ".join(f"{label} *{value}*" for label, value in suggested)
    return f"Dari fotonya, sepertinya: {listed}. Saya pastikan satu-satu ya."


def summary_changed(lines: list[tuple[str, str]], style: AgentStyle = "friendly") -> str:
    """The answers a sentence at the summary changed ("luasnya 3 ha bukan 2")."""
    listed = " · ".join(f"{label} *{value}*" for label, value in lines)
    if style == "brief":
        return f"Diubah: {listed}."
    return f"Sudah saya ubah: {listed}."


SUMMARY_SAME = "Itu sudah sama dengan yang tercatat. Kirim sekarang, atau ada yang mau diubah?"


def caption_read(suggested: list[tuple[str, str]]) -> str:
    """What the text sent with a photo gave for other questions (confirmed next)."""
    listed = " · ".join(f"{label} *{value}*" for label, value in suggested)
    return f"Dari keterangan fotonya: {listed}. Saya pastikan satu-satu ya."


PHOTO_VALUES_UNREAD = "Isi fotonya belum bisa saya baca, jadi saya tanya satu-satu ya."

RESUME = "Lanjutkan"
RESTART = "Mulai ulang"
DRAFT_EXISTS = "Ada laporan yang belum selesai. Mau dilanjut, atau mulai ulang dari awal?"
RESTART_CONFIRM = "Mulai ulang dari awal? Jawaban yang sudah diisi akan terhapus."
YES_RESTART = "Ya, mulai ulang"
CANCEL_CONFIRM = "Batalkan laporan yang ini? Jawaban yang sudah diisi ikut terhapus."
YES_CANCEL = "Ya, batalkan"
DRAFT_CANCELLED = "Laporannya dibatalkan. Kalau mau lapor lagi, ketik *mulai*."
NO_DRAFT = "Belum ada laporan yang sedang diisi. Ketik *mulai* kalau mau lapor."
KEEP_GOING = "Baik, kita lanjut."
STOP_CONFIRM = (
    "Mau berhenti dari semua topik di sini? Saya tidak akan kirim pesan lagi, "
    "dan laporan yang belum terkirim ikut terhapus."
)
YES_STOP = "Ya, berhenti"
STOPPED = "Baik, saya tidak akan kirim pesan lagi. Kalau berubah pikiran, ketik *mulai* saja."
# "stop" with no report open: it is not the opt-out, so say what is.
STOP_HINT = (
    "Tidak ada laporan yang sedang diisi. "
    "Kalau mau berhenti menerima pesan dari saya, ketik *berhenti*."
)
STOP_CANCELLED = "Oke, tidak jadi."
HELP_TEXT = (
    "Yang bisa diketik:\n"
    "• *mulai*: mulai laporan baru\n"
    "• *lanjut*: ulangi pertanyaan terakhir\n"
    "• *mulai ulang*: isi ulang dari awal\n"
    "• *topik*: pindah atau keluar dari topik\n"
    "• *rekap*: lihat laporan minggu ini\n"
    "• *batal*: batalkan laporan yang sedang diisi\n"
    "• *berhenti*: berhenti menerima pesan\n"
    "Atau tekan tombol *Menu* di samping kolom ketik."
)


def only_topic(topic: str) -> str:
    return f"Untuk sekarang topiknya baru satu: *{topic}*."


def topic_closed(topic: str) -> str:
    return (
        f"*{topic}* sedang ditutup, jadi belum bisa terima laporan. "
        "Kalau seharusnya masih buka, kabari admin ya."
    )

from datetime import datetime, timezone
from sqlalchemy import (Column, String, Text, Integer, DateTime,
                        ForeignKey, ForeignKeyConstraint, UniqueConstraint)
from sqlalchemy.dialects.postgresql import JSONB
from .database import Base


def now():
    return datetime.now(timezone.utc)


class Tenant(Base):
    """Şirketler (demo + bir test şirketi)."""
    __tablename__ = "tenants"
    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)


class Recording(Base):
    """Her ses kaydı ve işlenme durumu."""
    __tablename__ = "recordings"
    # Anahtar: şirket + kayıt no (iki şirketin aynı kayıt no'su karışmasın)
    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    id = Column(String, primary_key=True)
    file_path = Column(String, nullable=False)
    language = Column(String, default="tr")
    recorded_at = Column(DateTime(timezone=True))

    # Durum: queued (sırada), running (işleniyor), completed (bitti), failed (hata)
    status = Column(String, nullable=False, default="queued")
    # Sıradaki adım: transcribe, mask, analyze, crm, done
    step = Column(String, nullable=False, default="transcribe")
    failed_step = Column(String)          # hangi adımda patladı
    last_error = Column(Text)             # neden patladı
    attempts = Column(Integer, nullable=False, default=0)   # kaç kez denendi
    next_attempt_at = Column(DateTime(timezone=True), default=now)  # ne zaman tekrar denensin

    # "Kiralama": hangi işçi aldı, ne zamana kadar onun
    locked_by = Column(String)
    lease_expires_at = Column(DateTime(timezone=True))

    masked_transcript = Column(Text)      # kişisel bilgisi gizlenmiş metin
    analysis = Column(JSONB)              # arayan ne istedi (toplantı/şikayet)

    created_at = Column(DateTime(timezone=True), default=now)
    updated_at = Column(DateTime(timezone=True), default=now, onupdate=now)


class RawTranscript(Base):
    """Maskelenmemiş metin. Ayrı tabloda, maskeleme bitince silinecek."""
    __tablename__ = "raw_transcripts"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "recording_id"],
                             ["recordings.tenant_id", "recordings.id"]),
    )
    tenant_id = Column(String, primary_key=True)
    recording_id = Column(String, primary_key=True)
    text = Column(Text, nullable=False)


class Meeting(Base):
    __tablename__ = "meetings"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "recording_id"],
                             ["recordings.tenant_id", "recordings.id"]),
        # Bir kayıttan en fazla bir toplantı
        UniqueConstraint("tenant_id", "recording_id", name="one_meeting_per_recording"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(String, nullable=False)
    recording_id = Column(String, nullable=False)
    requested_text = Column(Text)                       # arayan ne dedi ("cuma öğleden sonra")
    requested_start = Column(DateTime(timezone=True))   # istediği saat
    booked_start = Column(DateTime(timezone=True))      # bizim ayırdığımız saat
    status = Column(String, default="pending")         # pending, booked, needs_followup
    idempotency_key = Column(String)                    # CRM'e gönderilen kimlik anahtarı
    crm_response = Column(Text)


class Complaint(Base):
    __tablename__ = "complaints"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "recording_id"],
                             ["recordings.tenant_id", "recordings.id"]),
        # Bir kayıttan en fazla bir şikayet
        UniqueConstraint("tenant_id", "recording_id", name="one_complaint_per_recording"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(String, nullable=False)
    recording_id = Column(String, nullable=False)
    summary = Column(Text, nullable=False)              # kişisel bilgi içermeyen kısa özet
    idempotency_key = Column(String)
    crm_response = Column(Text)
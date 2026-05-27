from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy import String, Integer, TIMESTAMP, JSON, ForeignKey, Boolean, Text, Time
from datetime import datetime, time
from typing import Optional

class Base(DeclarativeBase):
    pass

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    login: Mapped[str] = mapped_column(String(50))
    password: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(50), default='operator')
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP, default=datetime.utcnow)

class Document(Base):
    __tablename__ = "documents"
    doc_id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    filename: Mapped[str] = mapped_column(Text)
    storage_path: Mapped[str] = mapped_column(Text)
    total_pages: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(50), default='uploaded')
    uploaded_at: Mapped[datetime] = mapped_column(TIMESTAMP, default=datetime.utcnow)
    completed_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)     # timestamp with time zone
    processing_sec: Mapped[Optional[time]] = mapped_column(Time, nullable=True)            # time without time zone


# === СТРОГОЕ СООТВЕТСТВИЕ С ВАШИМ СЦЕНАРИЕМ ТАБЛИЦЫ public.pages ===
class Page(Base):
    __tablename__ = "pages"
    page_id: Mapped[int] = mapped_column(primary_key=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey("documents.doc_id"))
    page_num: Mapped[int] = mapped_column(Integer)
    image_path: Mapped[str] = mapped_column(Text)
    ocr_payload: Mapped[dict] = mapped_column(JSON)  # NOT NULL jsonb
    ner_payload: Mapped[dict] = mapped_column(JSON)  # NOT NULL jsonb

class ValidationReport(Base):
    __tablename__ = "validation_report"
    report_id: Mapped[int] = mapped_column(primary_key=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey("documents.doc_id"), unique=True)
    report_payload: Mapped[dict] = mapped_column(JSON)  # NOT NULL jsonb
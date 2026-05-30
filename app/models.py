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
    completed_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)
    processing_sec: Mapped[Optional[time]] = mapped_column(Time, nullable=True)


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


class ErrorDefinition(Base):
    __tablename__ = "error_definitions"
    error_type: Mapped[str] = mapped_column(String(50), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(100))
    default_severity: Mapped[int] = mapped_column(Integer, default=1)
    category: Mapped[str] = mapped_column(String(100))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class AnomalyIndex(Base):
    __tablename__ = "anomaly_index"
    anomaly_id: Mapped[int] = mapped_column(primary_key=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey("documents.doc_id"))
    page_num: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    anomaly_type: Mapped[Optional[str]] = mapped_column(ForeignKey("error_definitions.error_type"), nullable=True)
    applied_field_rule_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    applied_formula_rule_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    entity_ref: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    short_desc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class FormulaRule(Base):
    __tablename__ = "formula_rules"
    rule_id: Mapped[int] = mapped_column(primary_key=True)
    table_type: Mapped[str] = mapped_column(String(50), default='unknown')
    max_cols: Mapped[int] = mapped_column(Integer)
    target_col: Mapped[int] = mapped_column(Integer)
    formula_expr: Mapped[str] = mapped_column(Text)

# models.py (Добавьте в самый конец файла)

class FieldValidationRule(Base):
    __tablename__ = "field_validation_rules"
    rule_id: Mapped[int] = mapped_column(primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(50))
    required_fields: Mapped[dict] = mapped_column(JSON)  # JSONB автоматически маппится в JSON
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
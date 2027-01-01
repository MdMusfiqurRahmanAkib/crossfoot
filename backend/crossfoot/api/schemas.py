from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator

from ..extract.values import CODES
from ..keys import plain

# strings in JSON, so no client turns 0.1 into 0.1000000000000000055
Money = Annotated[Decimal | None, PlainSerializer(lambda v: None if v is None else plain(v), return_type=str | None)]


class Uploaded(BaseModel):
    filename: str
    document_id: UUID | None = None
    accepted: bool
    already_uploaded: bool = False
    error: str | None = None


class UploadResult(BaseModel):
    batch_id: UUID
    files: list[Uploaded]


class DocumentOut(BaseModel):
    id: UUID
    batch_id: UUID
    filename: str
    media: str | None
    size_bytes: int
    status: str
    run: int
    page_count: int | None
    pages_read: int
    records: int
    to_review: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    finished_at: datetime | None
    seconds: float | None = None


class DocumentList(BaseModel):
    total: int
    items: list[DocumentOut]


class EventOut(BaseModel):
    run: int
    stage: str
    outcome: str
    detail: str | None
    ms: int | None
    at: datetime


class PageSummary(BaseModel):
    number: int
    status: str
    source: str | None
    label: str | None
    confidence: float | None
    notes: list[str]
    error: str | None
    read_ms: int | None


class DocumentDetail(DocumentOut):
    pages: list[PageSummary]
    history: list[EventOut]


class PageOut(PageSummary):
    width: float | None
    height: float | None
    text: str
    rows: list[list[str]] | None = None
    first_row: int | None = None


class Evidence(BaseModel):
    confidence: float = 0
    raw: str | None = None
    page: int | None = None
    box: list[float] | None = None
    cell: list[int] | None = None
    source: str = "none"
    note: str | None = None
    guess: str | None = None


class ItemOut(BaseModel):
    position: int
    description: str
    quantity: Money
    unit_price: Money
    amount: Money
    page: int | None
    box: list[float] | None


class IssueOut(BaseModel):
    rule: str
    severity: str
    field: str | None
    message: str
    expected: str | None
    found: str | None
    line: int | None
    related_record: UUID | None


class CorrectionOut(BaseModel):
    field: str
    old_value: str | None
    new_value: str | None
    reviewer: str
    note: str | None
    at: datetime


class RecordSummary(BaseModel):
    id: UUID
    document_id: UUID
    filename: str
    position: int
    kind: str
    page_from: int
    page_to: int
    invoice_number: str | None
    invoice_date: date | None
    supplier_name: str | None
    customer_name: str | None
    subtotal: Money
    tax: Money
    total: Money
    currency: str | None
    status: str
    version: int
    errors: int
    warnings: int
    top_issue: str | None


class RecordList(BaseModel):
    total: int
    items: list[RecordSummary]


class RecordOut(RecordSummary):
    evidence: dict[str, Evidence]
    extras: dict[str, str]
    notes: list[str]
    line_items: list[ItemOut]
    issues: list[IssueOut]
    corrections: list[CorrectionOut]
    approved_by: str | None
    approved_at: datetime | None


class ItemIn(BaseModel):
    description: str = Field("", max_length=1000)
    quantity: Money = None
    unit_price: Money = None
    amount: Money = None


class FieldChanges(BaseModel):
    """Only the fields that are present are touched. null clears a field."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    invoice_number: str | None = Field(None, max_length=100)
    invoice_date: date | None = None
    supplier_name: str | None = Field(None, max_length=300)
    customer_name: str | None = Field(None, max_length=300)
    subtotal: Decimal | None = Field(None, max_digits=18, decimal_places=4)
    tax: Decimal | None = Field(None, max_digits=18, decimal_places=4)
    total: Decimal | None = Field(None, max_digits=18, decimal_places=4)
    currency: str | None = None

    @field_validator("invoice_number", "supplier_name", "customer_name", "currency")
    @classmethod
    def _blank_is_null(cls, v):
        return v or None

    @field_validator("currency")
    @classmethod
    def _known_currency(cls, v):
        if v is not None and v.upper() not in CODES:
            raise ValueError(f"{v} is not a supported ISO 4217 currency code")
        return v.upper() if v else v


class CorrectionIn(BaseModel):
    version: int
    fields: FieldChanges = FieldChanges()
    line_items: list[ItemIn] | None = None
    note: str | None = Field(None, max_length=1000)


class ApproveIn(BaseModel):
    version: int
    acknowledge_errors: bool = False


class ReprocessIn(BaseModel):
    scope: Literal["all", "failed_pages"] = "all"
    discard_corrections: bool = False


class JobOut(BaseModel):
    id: int
    kind: str
    document_id: UUID | None
    filename: str | None
    status: str
    attempts: int
    last_error: str | None
    created_at: datetime
    finished_at: datetime | None


class ReconcileIn(BaseModel):
    name: str = Field("", max_length=200)
    left_documents: list[UUID] = Field(min_length=1, max_length=5000)
    right_documents: list[UUID] = Field(min_length=1, max_length=5000)
    tolerance: Decimal = Field(Decimal("0.02"), ge=0)


class ReconciliationOut(BaseModel):
    id: UUID
    name: str
    status: str
    summary: dict | None
    left_files: list[str]
    right_files: list[str]
    tolerance: Decimal
    created_at: datetime


class ReconciliationRow(BaseModel):
    position: int
    status: str
    score: float | None
    differences: list[dict]
    note: str | None
    left: dict | None
    right: dict | None


class ReconciliationDetail(ReconciliationOut):
    total_rows: int
    rows: list[ReconciliationRow]


class SearchHit(BaseModel):
    document_id: UUID
    filename: str | None
    page: int
    score: float
    matched: list[str]
    snippet: str | None
    record: dict | None


class SearchResult(BaseModel):
    query: str
    mode: str
    hits: list[SearchHit]


class Stats(BaseModel):
    documents: int
    in_progress: int
    failed: int
    records: int
    to_review: int
    approved: int

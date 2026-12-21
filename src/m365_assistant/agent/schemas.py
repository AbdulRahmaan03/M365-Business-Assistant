"""Structured outputs that feed code (03 §7). The model returns JSON matching these; code validates it."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Intent = Literal[
    "briefing",
    "meeting_prep",
    "find",
    "ask",
    "summarise",
    "draft_email",
    "meeting_create",
    "meeting_update",
    "meeting_cancel",
    "invite_response",
    "chat_message",
    "task",
    "followups",
    "memory",
    "help",
    "other",
]
INTENTS: tuple[str, ...] = Intent.__args__  # type: ignore[attr-defined]
Source = Literal["mail", "files", "chats", "calendar"]


class RequestPlan(BaseModel):
    """What the user wants, in their own words. Code resolves names, times and items; the model never outputs IDs."""

    model_config = ConfigDict(extra="forbid")

    intent: Intent
    language: Literal["en", "ar"]
    people: list[str] = Field(default_factory=list, max_length=10)
    time_phrase: str | None = None
    sources: list[Source] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list, max_length=8)
    target: str | None = None
    confidence: float = Field(ge=0, le=1)


class FindPlan(BaseModel):
    """What to search for, once code has recognised a find request (03 §3, the find fast path). Three of
    RequestPlan's fields, so the model writes about a third as much: code supplies the intent, language and
    sources. Every field is required, so Ollama's schema makes the model write each one: when they were optional,
    it wrote only "{}" for 6 of 16 requests (evals/reports/find-igpu-ministral-3-8b-optional-fields.md)."""

    model_config = ConfigDict(extra="forbid")

    people: list[str] = Field(max_length=10)
    time_phrase: str | None
    keywords: list[str] = Field(max_length=8)


class EmailDraft(BaseModel):
    """An email body. Recipients and subject are set by code, never by the model."""

    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=6000)
    missing: list[str] = Field(default_factory=list, max_length=10)
    tone: Literal["formal", "neutral", "friendly"]


class BriefingItem(BaseModel):
    """One email in the briefing, as one line. `ref` must be one the workflow gave the model."""

    model_config = ConfigDict(extra="forbid")

    ref: str = Field(pattern=r"^E\d{1,4}$")
    summary: str = Field(min_length=1, max_length=200)
    why: str = Field(default="", max_length=150)


class BriefingSummary(BaseModel):
    """The daily briefing's one model call: a line for each important email (03 §7)."""

    model_config = ConfigDict(extra="forbid")

    top_items: list[BriefingItem] = Field(default_factory=list, max_length=8)

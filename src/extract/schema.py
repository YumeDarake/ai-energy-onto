"""Pydantic schema for knowledge-graph triples extracted from SEC filings."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

# ---------------------------------------------------------------------------
# Allowed vocabulary (LLM is instructed to use ONLY these values)
# ---------------------------------------------------------------------------

EntityType = Literal["Company", "Technology", "Sector", "Catalyst", "Counterparty", "Location"]

RelationType = Literal[
    "HAS_CATALYST",    # Company has a specific catalyst event (contract, approval, announcement)
    "BENEFITS_FROM",   # Entity benefits from technology, policy, or market trend
    "SUPPLIES_TO",     # One entity supplies products / services to another
    "PARTNERS_WITH",   # Two entities have a formal partnership or agreement
    "EXPOSED_TO",      # Company has risk or opportunity exposure to a sector or entity
    "OPERATES_IN",     # Company operates in a specific sector or geography
]


# ---------------------------------------------------------------------------
# Triple — one extracted relationship
# ---------------------------------------------------------------------------

class Triple(BaseModel):
    """A single knowledge-graph triple extracted from a filing."""

    subject: str = Field(..., description="Name of the subject entity")
    subject_type: EntityType = Field(..., description="Entity type of the subject")
    relation: RelationType = Field(..., description="Relationship type")
    object: str = Field(..., description="Name of the object entity or concept")
    object_type: EntityType = Field(..., description="Entity type of the object")
    evidence: str = Field(
        ...,
        description="Verbatim or near-verbatim sentence from the filing that supports this triple",
    )
    source_file: str = Field(..., description="Filename of the source document")
    confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Confidence score: 1.0 = explicitly stated, 0.5 = clearly implied",
    )

    @field_validator("evidence")
    @classmethod
    def evidence_not_empty(cls, v: str) -> str:
        """Reject triples with blank evidence strings."""
        if not v.strip():
            raise ValueError("evidence must not be empty")
        return v.strip()

    @field_validator("subject", "object")
    @classmethod
    def entity_not_empty(cls, v: str) -> str:
        """Reject triples where subject or object is an empty string."""
        if not v.strip():
            raise ValueError("subject and object must not be empty")
        return v.strip()


# ---------------------------------------------------------------------------
# Extraction result — all triples from one source file
# ---------------------------------------------------------------------------

class ExtractionResult(BaseModel):
    """Container for all triples extracted from a single filing."""

    ticker: str = Field(..., description="Ticker symbol of the company")
    source_file: str = Field(..., description="Filename of the source document")
    triples: list[Triple] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# LLM response envelope — what the model must return as JSON
# ---------------------------------------------------------------------------

class LLMResponse(BaseModel):
    """The exact JSON structure the LLM must produce."""

    triples: list[Triple] = Field(
        default_factory=list,
        description="List of extracted knowledge-graph triples",
    )

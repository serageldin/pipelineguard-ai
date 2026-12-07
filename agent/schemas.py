from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

RootCause = Literal[
    "SCHEMA_CHANGE",
    "MISSING_DATA",
    "DUPLICATE_DATA",
    "DATA_TYPE_ERROR",
    "TRANSFORMATION_ERROR",
    "LOADING_FAILURE",
    "REFERENTIAL_INTEGRITY",
    "MULTIPLE_FAULTS",
    "HEALTHY",
    "INSUFFICIENT_EVIDENCE",
    "OTHER",
]

EvidenceSource = Literal[
    "pipeline_log",
    "pipeline_config",
    "source_schema",
    "target_schema",
    "source_data",
    "target_data",
    "row_counts",
]


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: EvidenceSource = Field(
        description="Which kind of evidence this came from."
    )
    detail: str = Field(
        min_length=10, max_length=800,
        description="What you actually observed. Be specific - name columns, "
                    "counts and values.",
    )


class DiagnosticReport(BaseModel):
    """The structured diagnosis. This is what gets scored."""
    model_config = ConfigDict(extra="forbid")

    status: Literal["diagnosed", "healthy", "insufficient_evidence"] = Field(
        description="diagnosed: you identified a fault. healthy: the pipeline is "
                    "working correctly. insufficient_evidence: something is wrong "
                    "but the available evidence cannot establish what.",
    )
    root_cause: RootCause = Field(
        description="The category of fault. Use OTHER only if genuinely none fit.",
    )
    sub_causes: list[RootCause] = Field(
        default_factory=list, max_length=4,
        description="Only when root_cause is MULTIPLE_FAULTS: the individual "
                    "faults you found.",
    )
    affected_stage: Literal["extract", "transform", "load", "none", "unknown"] = Field(
        description="The stage whose own behaviour produced the incorrect output - "
                    "that is, the stage that would need to change to fix this. A "
                    "stage that faithfully passes through bad input is not the "
                    "affected stage. Use 'none' if the pipeline is working "
                    "correctly, 'unknown' if you genuinely cannot tell.",
    )
    evidence: list[EvidenceItem] = Field(
        min_length=1, max_length=8,
        description="The specific observations your conclusion rests on.",
    )
    recommendation: str = Field(
        min_length=20, max_length=1500,
        description="What a human should do. You cannot act yourself.",
    )
    confidence: Literal["high", "medium", "low"] = Field(
        description="How certain you are. Use low when you are inferring beyond "
                    "what the evidence directly shows.",
    )
    unverified: list[str] = Field(
        default_factory=list, max_length=6,
        description="Things you could not establish with the tools available.",
    )

    @field_validator("unverified", "sub_causes", mode="before")
    @classmethod
    def _accept_a_bare_string(cls, value):
        """
        Models sometimes send a single string where a list is expected.
        That is a formatting slip, not a wrong answer, so we coerce rather
        than score the whole diagnosis zero.
        """
        if value is None:
            return []
        if isinstance(value, str):
            return [value] if value.strip() else []
        return value
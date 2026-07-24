"""Self-contained excerpt of the response schemas used with the Bedrock
structured-output wrapper in bedrock_integration.py.

The wrapper itself is generic (`with_structured_output(schema: Type[BaseModel])`)
and works with any Pydantic model; the full pipeline passes it several dozen
task-specific schemas. This excerpt keeps the base validation class, the
enums, and three representative response models that between them show every
validator pattern the pipeline relies on: uniqueness, cross-field equal-length
checks, and non-empty-field enforcement. The remaining task-specific schemas
(theme generation/condensation/refinement/clustering) are omitted as they
describe proprietary analysis logic rather than the structured-output
mechanism this exhibit demonstrates.
"""

from typing import List, Optional
from enum import Enum
from pydantic import BaseModel, Field, model_validator


class Position(str, Enum):
    """Enum for valid position values (used by sentiment analysis)"""

    OPP = "OPP"
    NONE = "NONE"
    SUPP_Q = "SUPP (q.)"
    OPP_Q = "OPP (q.)"
    SUPP = "SUPP"


class Stance(str, Enum):
    """Enum for valid stance values"""

    AGREE = "AGREE"
    DISAGREE = "DISAGREE"
    MIXED = "MIXED"


class EvidenceRich(str, Enum):
    """Enum for valid evidence_rich values"""

    YES = "YES"
    NO = "NO"


class ValidatedModel(BaseModel):
    """Base model with common validation methods"""

    def validate_non_empty_fields(self) -> "ValidatedModel":
        """
        Validate that all string fields are non-empty and all list fields are not empty.
        """
        for field_name, value in self.__dict__.items():
            if isinstance(value, str) and not value.strip():
                raise ValueError(f"{field_name} cannot be empty or only whitespace")
            if isinstance(value, list) and not value:
                raise ValueError(f"{field_name} cannot be an empty list")
            if isinstance(value, list):
                for i, item in enumerate(value):
                    if isinstance(item, str) and not item.strip():
                        raise ValueError(
                            f"Item {i} in {field_name} cannot be empty or only whitespace"
                        )
        return self

    def validate_unique_items(
        self, field_name: str, transform_func: Optional[callable] = None
    ) -> "ValidatedModel":
        """
        Validate that a field contains unique values.

        Args:
            field_name: The name of the field to check for uniqueness
            transform_func: Optional function to transform items before checking uniqueness
                           (e.g., lowercasing strings)
        """
        if not hasattr(self, field_name):
            raise ValueError(f"Field '{field_name}' does not exist")
        items = getattr(self, field_name)
        if not isinstance(items, list):
            raise ValueError(f"Field '{field_name}' is not a list")
        if transform_func:
            transformed_items = [transform_func(item) for item in items]
        else:
            transformed_items = items
        if len(transformed_items) != len(set(transformed_items)):
            raise ValueError(f"'{field_name}' must contain unique values")
        return self

    def validate_equal_lengths(self, *field_names) -> "ValidatedModel":
        """
        Validate that multiple list fields have the same length.

        Args:
            *field_names: Variable number of field names to check for equal lengths
        """
        if len(field_names) < 2:
            return self
        lengths = []
        for field_name in field_names:
            if not hasattr(self, field_name):
                raise ValueError(f"Field '{field_name}' does not exist")

            items = getattr(self, field_name)
            if not isinstance(items, list):
                raise ValueError(f"Field '{field_name}' is not a list")

            lengths.append(len(items))
        if len(set(lengths)) > 1:
            raise ValueError(
                f"Fields {', '.join(field_names)} must all have the same length"
            )
        return self

    @model_validator(mode="after")
    def run_validations(self) -> "ValidatedModel":
        """
        Run common validations. Override in subclasses to add specific validations.
        """
        return self.validate_non_empty_fields()


class SentimentAnalysisOutput(ValidatedModel):
    """Model for sentiment analysis output"""

    response_id: int = Field(gt=0)
    position: Position


class SentimentAnalysisResponses(ValidatedModel):
    """Container for all sentiment analysis responses"""

    responses: List[SentimentAnalysisOutput]

    @model_validator(mode="after")
    def run_validations(self) -> "SentimentAnalysisResponses":
        """Validate that response_ids are unique"""
        self.validate_non_empty_fields()
        response_ids = [resp.response_id for resp in self.responses]
        if len(response_ids) != len(set(response_ids)):
            raise ValueError("Response IDs must be unique")
        return self


class ThemeMappingOutput(ValidatedModel):
    """Model for theme mapping output"""

    response_id: int = Field(gt=0, description="Response ID, must be greater than 0")
    labels: List[str] = Field(..., description="List of theme labels")
    reasons: List[str] = Field(..., description="List of reasons for mapping")
    stances: List[Stance] = Field(
        ..., description="List of stances (AGREE, DISAGREE, or MIXED)"
    )

    @model_validator(mode="after")
    def run_validations(self) -> "ThemeMappingOutput":
        """
        Run all validations for ThemeMappingOutput.
        """
        # Allow empty lists for theme mapping (responses that can't be labeled)
        for field_name, value in self.__dict__.items():
            if isinstance(value, str) and not value.strip():
                raise ValueError(f"{field_name} cannot be empty or only whitespace")
            if isinstance(value, list):
                for i, item in enumerate(value):
                    if isinstance(item, str) and not item.strip():
                        raise ValueError(
                            f"Item {i} in {field_name} cannot be empty or only whitespace"
                        )
        self.validate_equal_lengths("stances", "labels", "reasons")
        self.validate_unique_items("labels")
        return self


class ThemeMappingResponses(ValidatedModel):
    """Container for all theme mapping responses"""

    responses: List[ThemeMappingOutput] = Field(
        ..., description="List of theme mapping outputs"
    )

    @model_validator(mode="after")
    def run_validations(self) -> "ThemeMappingResponses":
        """
        Validate that response_ids are unique.
        """
        self.validate_non_empty_fields()
        response_ids = [resp.response_id for resp in self.responses]
        if len(response_ids) != len(set(response_ids)):
            raise ValueError("Response IDs must be unique")
        return self


class DetailDetectionOutput(ValidatedModel):
    """Model for detail detection output"""

    response_id: int = Field(gt=0, description="Response ID, must be greater than 0")
    evidence_rich: EvidenceRich = Field(
        ..., description="Whether the response is evidence-rich (YES or NO)"
    )


class DetailDetectionResponses(ValidatedModel):
    """Container for all detail detection responses"""

    responses: List[DetailDetectionOutput] = Field(
        ..., description="List of detail detection outputs"
    )

    @model_validator(mode="after")
    def run_validations(self) -> "DetailDetectionResponses":
        """
        Validate that response_ids are unique.
        """
        self.validate_non_empty_fields()
        response_ids = [resp.response_id for resp in self.responses]
        if len(response_ids) != len(set(response_ids)):
            raise ValueError("Response IDs must be unique")
        return self


from pydantic import BaseModel, Field, ConfigDict
from typing import Literal


class ShirtMeasurements(BaseModel):

    model_config = ConfigDict(
        str_strip_whitespace=True,
        extra="forbid"
    )

    customer_name: str = Field(
        min_length=2,
        max_length=100,
        description="Customer's full name"
    )

    unit: Literal["cm", "inch"] = Field(
        default="cm",
        description="Measurement unit"
    )

    neck: float = Field(gt=0, le=100)
    chest: float = Field(gt=0, le=250)
    waist: float = Field(gt=0, le=250)
    hip: float = Field(gt=0, le=250)

    shoulder: float = Field(gt=0, le=100)
    sleeve_length: float = Field(gt=0, le=150)
    bicep: float = Field(gt=0, le=100)
    wrist: float = Field(gt=0, le=60)

    shirt_length: float = Field(gt=0, le=200)
    armhole_depth: float = Field(gt=0, le=100)
    front_length: float = Field(gt=0, le=200)
    back_length: float = Field(gt=0, le=200)

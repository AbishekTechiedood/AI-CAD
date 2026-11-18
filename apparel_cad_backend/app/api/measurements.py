
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Any

from app.schemas.measurement import ShirtMeasurements

router = APIRouter(
    prefix="/api/measurements",
    tags=["Measurements"]
)


class MeasurementResponse(BaseModel):
    status: str
    message: str
    data: dict[str, Any]


class ValidationResponse(BaseModel):
    status: str
    message: str
    customer_name: str
    unit: str
    ready_for_pattern_generation: bool


@router.post(
    "/shirt",
    response_model=MeasurementResponse
)
def create_shirt_measurements(
    measurements: ShirtMeasurements
):
    return {
        "status": "success",
        "message": "Shirt measurements received successfully",
        "data": measurements.model_dump()
    }


@router.get(
    "/sample",
    response_model=ShirtMeasurements
)
def get_sample_measurements():
    return {
        "customer_name": "Sample Customer",
        "unit": "cm",
        "neck": 40,
        "chest": 100,
        "waist": 90,
        "hip": 102,
        "shoulder": 45,
        "sleeve_length": 60,
        "bicep": 35,
        "wrist": 20,
        "shirt_length": 75,
        "armhole_depth": 24,
        "front_length": 72,
        "back_length": 75
    }


@router.post(
    "/validate",
    response_model=ValidationResponse
)
def validate_measurements(
    measurements: ShirtMeasurements
):
    return {
        "status": "success",
        "message": "Measurements passed basic validation",
        "customer_name": measurements.customer_name,
        "unit": measurements.unit,
        "ready_for_pattern_generation": True
    }




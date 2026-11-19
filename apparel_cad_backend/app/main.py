
import os

os.environ["TESSDATA_PREFIX"] = r"C:\Program Files\Tesseract-OCR\tessdata"

import pytesseract

pytesseract.pytesseract.tesseract_cmd = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)

from fastapi import FastAPI

from app.api.measurements import router as measurement_router
from app.api.measurement_upload import router as upload_router


app = FastAPI(
    title="AI Apparel CAD",
    description="AI-powered garment measurement and pattern generation system",
    version="1.0.0"
)


@app.get("/")
def home():
    return {
        "status": "success",
        "message": "AI Apparel CAD Backend is running"
    }


@app.get("/health")
def health_check():
    return {
        "status": "healthy"
    }


app.include_router(measurement_router)
app.include_router(upload_router)

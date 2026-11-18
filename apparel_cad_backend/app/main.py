import pytesseract
from fastapi import FastAPI
from app.api.measurements import router as measurement_router

pytesseract.pytesseract.tesseract_cmd = r'C:\Program Files\Tesseract-OCR\tesseract.exe'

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

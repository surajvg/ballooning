import os
import re
import fitz  # PyMuPDF
from fastapi import FastAPI, UploadFile, File, Form, Depends, HTTPException
from sqlalchemy import create_engine, Column, Integer, String, Float, Boolean
from sqlalchemy.engine import URL
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from pydantic import BaseModel
from typing import List

# --- Database Setup (PostgreSQL) ---
db_url = URL.create(
    drivername="postgresql",
    username="postgres",
    password="bel123", 
    host="localhost",
    database="INDUSTRY4.0BEL"
)

engine = create_engine(db_url)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class DimensionRecord(Base):
    __tablename__ = "dimensions"
    id = Column(Integer, primary_key=True, index=True)
    filename = Column(String)
    zone = Column(String)
    dimension_value = Column(String)
    is_manual = Column(Boolean, default=False)
    coord_x = Column(Float)
    coord_y = Column(Float)

# Create table in PostgreSQL
Base.metadata.create_all(bind=engine)

app = FastAPI(title="Industry 4.0 Dimension Extractor")

# Dependency to get DB session
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# --- Helper Functions ---

def calculate_zone(x: float, y: float, width: float, height: float, num_cols: int, num_rows: int) -> str:
    """Calculates the alphanumeric zone (e.g., C4) based on coordinates."""
    col_width = width / num_cols
    row_height = height / num_rows
    
    # Calculate column (1 to num_cols)
    col_idx = int(x / col_width) + 1 
    col_idx = min(max(col_idx, 1), num_cols)
    
    # Calculate row (A, B, C...)
    row_idx = int(y / row_height)
    row_idx = min(max(row_idx, 0), num_rows - 1)
    row_letter = chr(65 + row_idx) # 65 is 'A'
    
    return f"{row_letter}{col_idx}"

def is_dimension(text: str) -> bool:
    """Regex for CAD dimensions like 14.7±0.2, Ø3.05±0.03, R8.32±0.2"""
    pattern = r"([RØ∅]?\d+\.?\d*\s*[±\+/-]\s*\d+\.?\d*)|([RØ∅]\d+\.?\d*)|(\d+\s*x\s*[a-zA-Z0-9-]+)"
    return bool(re.search(pattern, text, re.IGNORECASE))

# --- API Endpoints ---

@app.post("/upload/")
async def upload_pdf(
    file: UploadFile = File(...),
    num_rows: int = Form(4), # Rows A-D
    num_cols: int = Form(8), # Cols 1-8
    db: Session = Depends(get_db)
):
    temp_path = f"temp_{file.filename}"
    doc = None # Initialize to prevent UnboundLocalError
    extracted_data = []

    try:
        # Save uploaded file
        with open(temp_path, "wb") as f:
            f.write(await file.read())

        # Open PDF
        doc = fitz.open(temp_path)
        for page_num in range(len(doc)):
            page = doc[page_num]
            rect = page.rect
            width, height = rect.width, rect.height
            
            # Use 'words' extraction for better coordinate accuracy
            words = page.get_text("words")
            
            for w in words:
                text = w[4].strip()
                if is_dimension(text):
                    # w[0]-w[3] are coordinates (x0, y0, x1, y1)
                    cx = (w[0] + w[2]) / 2
                    cy = (w[1] + w[3]) / 2
                    
                    zone = calculate_zone(cx, cy, width, height, num_cols, num_rows)
                    
                    db_record = DimensionRecord(
                        filename=file.filename,
                        zone=zone,
                        dimension_value=text,
                        is_manual=False,
                        coord_x=cx,
                        coord_y=cy
                    )
                    db.add(db_record)
                    extracted_data.append({"zone": zone, "value": text})
        
        db.commit()
        return {"filename": file.filename, "count": len(extracted_data), "data": extracted_data}

    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Processing Error: {str(e)}")
    
    finally:
        if doc:
            doc.close()
        if os.path.exists(temp_path):
            os.remove(temp_path)

class ManualEntry(BaseModel):
    filename: str
    dimension_value: str
    coord_x: float
    coord_y: float
    page_width: float
    page_height: float
    num_rows: int
    num_cols: int

@app.post("/manual-entry/")
async def add_manual_entry(entry: ManualEntry, db: Session = Depends(get_db)):
    zone = calculate_zone(entry.coord_x, entry.coord_y, entry.page_width, entry.page_height, entry.num_cols, entry.num_rows)
    
    db_record = DimensionRecord(
        filename=entry.filename,
        zone=zone,
        dimension_value=entry.dimension_value,
        is_manual=True,
        coord_x=entry.coord_x,
        coord_y=entry.coord_y
    )
    db.add(db_record)
    db.commit()
    return {"message": "Saved", "zone": zone}

from typing import Optional

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.company import Company


def get_company(request: Request, db: Session = Depends(get_db)) -> Company:
    """Resolve company from X-API-Key. Never trust client-provided company_id."""
    api_key = (
        request.headers.get("X-API-Key")
        or (request.headers.get("Authorization") or "").replace("Bearer ", "").strip()
    )
    if not api_key:
        raise HTTPException(status_code=401, detail="Missing X-API-Key header")
    company = db.query(Company).filter(Company.api_key == api_key).first()
    if not company:
        raise HTTPException(status_code=401, detail="Invalid API key")
    return company

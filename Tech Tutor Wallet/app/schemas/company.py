from pydantic import BaseModel, Field
from datetime import datetime


class CompanyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)


class CompanyResponse(BaseModel):
    id: int
    name: str
    api_key: str
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True

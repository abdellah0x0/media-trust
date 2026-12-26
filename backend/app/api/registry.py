from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import admin_user
from app.db.session import get_db
from app.models import User
from app.services.manifests import check_registry_integrity

router = APIRouter(prefix="/registry", tags=["registre"])


@router.get("/integrity")
def registry_integrity(_: User = Depends(admin_user), db: Session = Depends(get_db)):
    return check_registry_integrity(db)

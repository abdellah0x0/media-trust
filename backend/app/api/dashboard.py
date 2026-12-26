from sqlalchemy import func, select
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import admin_user, current_user
from app.db.session import get_db
from app.models import Content, User, Verification
from app.services.manifests import check_registry_integrity

router = APIRouter(tags=["tableau de bord"])


@router.get("/dashboard/stats")
def dashboard_stats(user: User = Depends(current_user), db: Session = Depends(get_db)):
    contents = db.scalar(select(func.count()).select_from(Content).where(Content.owner_id == user.id)) or 0
    verifications = db.scalar(select(func.count()).select_from(Verification).where(Verification.user_id == user.id)) or 0
    return {"contents": contents, "verifications": verifications}


@router.get("/admin/overview")
def admin_overview(_: User = Depends(admin_user), db: Session = Depends(get_db)):
    return {
        "users": db.scalar(select(func.count()).select_from(User)) or 0,
        "contents": db.scalar(select(func.count()).select_from(Content)) or 0,
        "verifications": db.scalar(select(func.count()).select_from(Verification)) or 0,
        "registry": check_registry_integrity(db),
    }

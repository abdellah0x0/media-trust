from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth import router as auth_router
from app.api.contents import router as contents_router
from app.api.registry import router as registry_router
from app.api.verifications import router as verifications_router
from app.api.dashboard import router as dashboard_router
from app.core.config import settings
from app.services.vision import create_embedding_service
from app.services.keys import load_keys


@asynccontextmanager
async def lifespan(application: FastAPI):
    if len(settings.jwt_secret_key) < 32:
        raise RuntimeError("JWT_SECRET_KEY doit contenir au moins 32 caractères")
    # Load pretrained weights once and share the eval-only model across requests.
    try:
        application.state.embedding_service = create_embedding_service(settings.model_device)
    except Exception as exc:
        raise RuntimeError(
            "Impossible de charger ResNet50. Vérifiez torch/torchvision et l'accès initial "
            "aux poids préentraînés (volume TORCH_HOME persistant)."
        ) from exc
    try:
        application.state.security_keys = load_keys(settings)
    except Exception as exc:
        raise RuntimeError("Impossible de charger les clés (KEY_BACKEND)") from exc
    yield


app = FastAPI(title="MediaTrust API", description="API de traçabilité et vérification des images", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",")], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    return response
app.include_router(auth_router, prefix="/api")
app.include_router(contents_router, prefix="/api")
app.include_router(registry_router, prefix="/api")
app.include_router(verifications_router, prefix="/api")
app.include_router(dashboard_router, prefix="/api")


@app.get("/api/health", tags=["santé"])
def health():
    return {"status": "ok"}

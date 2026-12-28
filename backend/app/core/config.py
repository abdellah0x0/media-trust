from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = "postgresql+psycopg://mediatrust:mediatrust@localhost:5432/mediatrust"
    jwt_secret_key: str = ""
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    admin_email: str = ""
    cors_origins: str = "http://localhost:5173"
    storage_root: str = "./storage"
    max_upload_bytes: int = 15728640
    model_device: str = "auto"
    embedding_similarity_threshold: float = 0.82
    phash_hamming_threshold: int = 16
    dhash_hamming_threshold: int = 16
    embedding_candidate_pool: int = 100
    key_storage_root: str = "./secrets"
    key_backend: str = "local"
    vault_addr: str = "http://vault:8200"
    vault_token_file: str = "/run/secrets/vault_token"
    vault_transit_key: str = "app-signature"
    vault_watermark_path: str = "media-trust/watermark"
    trusted_public_keys: str = ""
    revoked_public_keys: str = ""
    ssim_transformed_threshold: float = 0.72
    # Copy-detection calibration. Weights of the fused similarity score.
    fusion_weight_cosine: float = 0.70
    fusion_weight_phash: float = 0.15
    fusion_weight_dhash: float = 0.15
    # "any": one signal above its threshold is enough (historical rule).
    # "fused": the fused score must reach fused_score_threshold.
    perceptual_rule: str = "any"
    fused_score_threshold: float = 0.90
    # Set to true only with the calibration produced by scripts/evaluate_detection.py.
    thresholds_calibrated: bool = False
    # HNSW search breadth; never below the candidate pool.
    hnsw_ef_search: int = 100


settings = Settings()

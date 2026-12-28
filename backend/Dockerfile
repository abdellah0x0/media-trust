FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --default-timeout=300 --retries 10 torch torchvision --index-url https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir --default-timeout=300 --retries 10 -r requirements.txt
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir --upgrade "setuptools>=84" "wheel>=0.46.2"
COPY . .
RUN useradd --uid 10001 --create-home app \
    && mkdir -p /app/storage /app/secrets /models \
    && chown app:app /app/storage /app/secrets /models \
    && chmod 700 /app/storage /app/secrets
USER 10001
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

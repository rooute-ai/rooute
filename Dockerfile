FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ROUUTE_DATA_DIR=/data \
    ROUUTE_SEED_DIR=/srv/rooute/seed

WORKDIR /srv/rooute

# Install exactly the versions pinned in uv.lock, so the image matches what the tests ran against.
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv \
 && uv export --frozen --no-dev --no-hashes --no-emit-project -o requirements.txt \
 && pip install --no-cache-dir -r requirements.txt \
 && pip uninstall -y uv

COPY app ./app
COPY seed ./seed

VOLUME ["/data"]
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]

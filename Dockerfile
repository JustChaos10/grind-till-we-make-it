FROM python:3.12-slim

# APP_ENV defaults to production so a container started without configuration
# refuses to run open. Override with -e APP_ENV=development for a local demo.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    APP_ENV=production

WORKDIR /app

COPY requirements.txt ./
RUN python -m pip install --upgrade pip \
    && python -m pip install -r requirements.txt

COPY . ./
RUN adduser --disabled-password --gecos "" --uid 10001 indoflow \
    && chown -R indoflow:indoflow /app

USER indoflow
EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]

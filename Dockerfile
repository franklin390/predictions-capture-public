# One reproducible runtime for the API, capture, detection, evidence generation
# and tests. Commands are selected by Docker Compose or overridden with
# `docker compose run --rm app <command>`.
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . ./

EXPOSE 8000

# The local Compose stack mounts /app/evidence as a persistent volume. This
# default starts the read-only dashboard; batch pipeline stages override it.
CMD ["python", "run_api.py", "--host", "0.0.0.0"]

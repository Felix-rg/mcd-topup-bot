FROM python:3.12-slim-trixie AS web
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /srv/lixafa
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt && python -m pip check \
    && useradd --system --uid 10001 --create-home storefront
COPY app ./app
COPY main.py catalog_schema.py ./
COPY web ./web
RUN install -d -m 700 -o storefront -g storefront /srv/connections && chown -R storefront:storefront web/uploads/admin
USER storefront
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log", "--forwarded-allow-ips", "172.29.86.2"]

FROM web AS operations
USER root
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client-17 \
    && rm -rf /var/lib/apt/lists/* && install -d -o storefront -g storefront -m 700 /backups
COPY scripts/vps.py ./scripts/vps.py
USER storefront
ENTRYPOINT ["python", "-m", "scripts.vps"]

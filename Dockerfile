# Nightshift: the API with the built web app. Three stages; only the last one ships.
# Base images are pinned by digest (Dependabot proposes updates).

# 1. Web app ---------------------------------------------------------------------------------------
FROM node:24-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS web
ENV NG_CLI_ANALYTICS=false
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY web/ ./
RUN ./node_modules/.bin/ng build

# 2. Python dependencies ---------------------------------------------------------------------------
# --require-hashes refuses any file that is not in the lock, --only-binary never runs a setup script.
# The environment is made without pip, so the shipped one has no installer.
FROM python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76 AS deps
COPY requirements/runtime.txt /build/runtime.txt
RUN python -m venv --without-pip /opt/venv \
 && python -m pip --python /opt/venv/bin/python install --no-cache-dir --disable-pip-version-check \
      --require-hashes --only-binary :all: -r /build/runtime.txt

# 3. Runtime ---------------------------------------------------------------------------------------
FROM python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76 AS runtime

# config.py finds runbooks/, data/, scenarios/ and web/dist from its own location (two folders above
# the package), so the image keeps the repository layout under /app and imports the package from
# /app/src. Installed into site-packages it would look for them under /opt/venv/lib/python3.14.
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app/src \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NIGHTSHIFT_ENV=production \
    NIGHTSHIFT_HOST=0.0.0.0 \
    NIGHTSHIFT_PORT=8000 \
    NIGHTSHIFT_USERS_FILE=/var/lib/nightshift/users.json \
    NIGHTSHIFT_MCP_KEYS_FILE=/var/lib/nightshift/mcp-keys.json \
    NIGHTSHIFT_AUDIT_LOG=/var/lib/nightshift/audit.jsonl

# The base image's own pip is not needed at run time, and the libraries bundled inside it age with the
# base image (scanners report them), so the shipped image has no installer at all.
RUN python -m pip uninstall --yes --quiet --root-user-action=ignore pip \
 && rm -rf /usr/local/lib/python3.14/ensurepip

# The only folder the application user can write to. A new named volume copies this owner and mode.
RUN groupadd --gid 10001 nightshift \
 && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin nightshift \
 && install -d -o 10001 -g 10001 -m 0700 /var/lib/nightshift

# COPY writes files as root, so the application user can read but not change them.
COPY --from=deps /opt/venv /opt/venv
COPY src/nightshift /app/src/nightshift
COPY runbooks /app/runbooks
COPY data /app/data
COPY scenarios /app/scenarios
COPY scripts/container_health.py /app/scripts/container_health.py
COPY LICENSE /app/LICENSE
COPY --from=web /build/web/dist/nightshift-web /app/web/dist/nightshift-web

WORKDIR /app
VOLUME ["/var/lib/nightshift"]
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD ["python", "/app/scripts/container_health.py"]
# Exec form: Python is process 1 and gets SIGTERM itself, which starts the graceful shutdown.
CMD ["python", "-m", "nightshift.api"]

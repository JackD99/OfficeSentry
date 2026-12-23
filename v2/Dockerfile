# One image for both the portal ("web") and the background worker.
# The base is pinned by digest, so a rebuild of the same commit starts from the same bytes; Dependabot
# moves the digest (and patch releases of Python) in its weekly Docker pull request. It comes from AWS's
# mirror of Docker Hub's official images (same image, same digest), since CI's anonymous pulls from Docker
# Hub hit its rate limit.
FROM public.ecr.aws/docker/library/python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    OFFICESENTRY_DATA_DIR=/data
# Debian's security updates published since the base image was made (it's rebuilt every few weeks, and the
# release's image scan stops on a fixed vulnerability), then Pango and a font for PDF reports, and tzdata for
# schedule timezones.
RUN apt-get update && apt-get upgrade -y --no-install-recommends && apt-get install -y --no-install-recommends \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core tzdata \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
# Dependencies first, from the hash-pinned lock alone, so a code change doesn't reinstall them and the
# image holds exactly what CI tested and pip-audit checked (CONTRIBUTING.md, "Dependencies").
COPY requirements.txt ./
RUN pip install --no-cache-dir --require-hashes --no-deps -r requirements.txt \
    && useradd --system --uid 10001 --home-dir /nonexistent sentry \
    && mkdir -m 700 /data /keys /tenant-keys && chown sentry /data /keys /tenant-keys
# No home folder: Python runs start-up files from ~/.local and other libraries read settings from ~, so a home in
# /data, which the portal writes, would let someone in the portal run code in the worker, beside its keys.
ENV HOME=/nonexistent PYTHONNOUSERSITE=1 XDG_CACHE_HOME=/tmp
# docker-compose.yml mounts a volume of its own on /keys and points OFFICESENTRY_SECRETS_FILE there, so the data
# volume and its backups never hold the key that decrypts them. The worker's own keys go on /tenant-keys, which the
# portal isn't given (tenant_keys.py). A new volume takes its folder's owner from here.
COPY pyproject.toml ./
COPY officesentry ./officesentry
# The files this release is installed with, so the image's signature covers them (updater.py reads them here).
COPY docker-compose.yml Caddyfile ./release/
# Built with the locked setuptools rather than whatever is newest; `pip check` fails the build if the
# lock no longer satisfies pyproject.toml. pip itself then goes: nothing runs it once the image is built, and the
# copy the base image ships is older than pip's own security fixes, which every image scan would list.
RUN pip install --no-cache-dir --no-deps --no-build-isolation . && pip check \
    && rm -rf build officesentry.egg-info \
    && python -m pip uninstall --yes --quiet pip
USER sentry
VOLUME /data
EXPOSE 8000
LABEL org.opencontainers.image.title="Office Sentry" \
      org.opencontainers.image.description="Read-only Microsoft 365 reporting for MSPs" \
      org.opencontainers.image.licenses="AGPL-3.0-only"
# The worker runs the same image with: python -m officesentry worker
# --preload builds the app (and applies database upgrades) once, before the
# workers fork, so two workers never upgrade the database at the same moment.
# The access log keeps the path, never the query string (search terms, filter values, the setup link) or the
# referer, which carry what people looked at, and access_log.py takes the secret out of an auditor link's path;
# serve.py uses the same without Docker.
CMD ["gunicorn", "--preload", "--no-control-socket", "--workers", "2", "--threads", "4", "--bind", "0.0.0.0:8000", "--timeout", "120", \
     "--access-logfile", "-", "--access-logformat", "%(h)s %(t)s \"%(m)s %(U)s %(H)s\" %(s)s %(b)s %(M)sms \"%(a)s\"", \
     "--logger-class", "officesentry.access_log.Logger", \
     "officesentry.web:create_app()"]

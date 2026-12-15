FROM python:3.12-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build

# LICENSE: pyproject.toml declares it (license-files, decision I-27).
COPY pyproject.toml README.md LICENSE ./
COPY app ./app

RUN python -m pip install --upgrade pip build \
 && python -m build --wheel --outdir /wheels


FROM python:3.12-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    SILENE_HOME=/var/lib/silene \
    SILENE_ENV=production

RUN groupadd --system --gid 1000 silene \
 && useradd --system --uid 1000 --gid 1000 --home-dir /var/lib/silene --shell /usr/sbin/nologin silene \
 && mkdir -p /var/lib/silene/data /var/lib/silene/config \
 && chown -R silene:silene /var/lib/silene

COPY --from=builder /wheels /tmp/wheels
# Apache-2.0 §4(a): a copy of the license with the image (decision I-27).
COPY LICENSE /usr/share/doc/silene/LICENSE
COPY requirements.txt /tmp/requirements.txt
# Install the hash-locked runtime dependencies first, then the project
# wheel without resolving anything else: the image is reproducible and
# every third-party artefact is verified against requirements.txt.
RUN python -m pip install --require-hashes -r /tmp/requirements.txt \
 && python -m pip install --no-deps /tmp/wheels/*.whl \
 && rm -rf /tmp/wheels /tmp/requirements.txt

USER silene
WORKDIR /var/lib/silene

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request, sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/v1/livez', timeout=2).status == 200 else 1)"

# `silene run`: at the first start of a new image the data is backed up
# before any schema migration, and restored if it fails (decision I-12);
# X-Forwarded-* is believed only from network.trusted_proxies.
CMD ["silene", "run", "--host", "0.0.0.0", "--port", "8000"]

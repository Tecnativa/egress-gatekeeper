FROM ghcr.io/astral-sh/uv:python3.12-alpine AS base

RUN apk add --no-cache \
        curl \
        dumb-init \
        iproute2 \
        ipset \
        iptables \
        libcurl \
        nftables

FROM base AS builder
WORKDIR /opt
RUN apk add --no-cache \
        build-base \
        curl-dev

COPY pyproject.toml uv.lock ./
ENV UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --no-python-downloads --no-dev


FROM base AS target

ENV PATH="/opt/venv/bin:$PATH" \
    ALLOWED_HOSTS="" \
    REFRESH_INTERVAL="60" \
    FAILURE_INTERVAL="5" \
    RETRY_INTERVAL_ANY="15" \
    IP_TTL="900" \
    ENABLE_IPV4="1" \
    ENABLE_IPV6="0" \
    ONESHOT="0" \
    LOG_LEVEL="INFO"

COPY --from=builder /opt/venv /opt/venv
COPY src/ /

RUN chmod +x /usr/local/bin/ -R

ENTRYPOINT ["dumb-init", "--", "/usr/local/bin/entrypoint.sh"]
HEALTHCHECK \
  --start-period=30s \
  --start-interval=1s \
  --interval=30s \
  --timeout=5s \
  --retries=3 \
  CMD ["healthcheck.py"]

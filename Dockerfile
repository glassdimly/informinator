# Informinator - Signal message relay bot
FROM debian:trixie-slim AS signal-cli-builder

RUN apt-get update && apt-get install -y \
    wget \
    openjdk-21-jre-headless \
    && rm -rf /var/lib/apt/lists/*

ARG SIGNAL_CLI_VERSION=0.13.21
RUN wget https://github.com/AsamK/signal-cli/releases/download/v${SIGNAL_CLI_VERSION}/signal-cli-${SIGNAL_CLI_VERSION}-Linux-native.tar.gz \
    && tar xf signal-cli-${SIGNAL_CLI_VERSION}-Linux-native.tar.gz -C /opt

FROM python:3.11-slim

RUN apt-get update && apt-get install -y \
    openjdk-21-jre-headless \
    libsqlite3-0 \
    libsqlcipher-dev \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=signal-cli-builder /opt/signal-cli/ /opt/signal-cli/
RUN ln -sf /opt/signal-cli/signal-cli /usr/local/bin/signal-cli

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY config/ ./config/

RUN mkdir -p /data /signal-cli-config

ENV PYTHONUNBUFFERED=1
ENV SIGNAL_CLI_CONFIG_DIR=/signal-cli-config

CMD ["python", "-m", "src.main"]

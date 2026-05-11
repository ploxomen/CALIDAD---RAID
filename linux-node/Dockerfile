FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y \
    bash \
    curl \
    rsync \
    postgresql-client \
    python3 \
    python3-pip \
    openssh-client \
    cron \
    && rm -rf /var/lib/apt/lists/*

RUN pip3 install psycopg2-binary --break-system-packages 2>/dev/null || pip3 install psycopg2-binary

WORKDIR /app

COPY register.py /app/register.py
COPY entrypoint.sh /app/entrypoint.sh
RUN chmod +x /app/entrypoint.sh

# Crear datos de ejemplo para replicar
RUN mkdir -p /node_data && \
    for i in $(seq 1 20); do \
        dd if=/dev/urandom bs=1K count=$((RANDOM % 100 + 10)) 2>/dev/null | base64 > /node_data/file_$i.dat; \
    done

ENTRYPOINT ["/app/entrypoint.sh"]

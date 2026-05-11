FROM python:3.11-slim

RUN apt-get update && apt-get install -y \
    docker.io \
    postgresql-client \
    curl \
    && rm -rf /var/lib/apt/lists/*

RUN pip install \
    psycopg2-binary \
    docker \
    schedule \
    flask \
    flask-cors \
    gunicorn

WORKDIR /app

COPY orchestrator.py /app/orchestrator.py

EXPOSE 4000

CMD ["gunicorn", "-w", "4", "-b", "0.0.0.0:4000", "orchestrator:app"]
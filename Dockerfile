FROM postgres:16-alpine

RUN apk add --no-cache python3 py3-psycopg2 su-exec

WORKDIR /app
COPY entrypoint.sh tools.py http_mcp.py ./
RUN chmod +x /app/entrypoint.sh

ENV PGDATA=/data/pgdata POSTGRES_DB=vokrix POSTGRES_USER=postgres \
    POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=5432 \
    POSTGRES_HTTP_HOST=0.0.0.0 POSTGRES_HTTP_PORT=7342 \
    PYTHONUNBUFFERED=1

RUN mkdir -p /data && chown postgres:postgres /data
VOLUME /data
EXPOSE 7342 5432

ENTRYPOINT ["/app/entrypoint.sh"]

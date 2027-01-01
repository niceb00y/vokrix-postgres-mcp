# vokrix-postgres-mcp

The per-account Postgres database and its SQL MCP server, in one container: the
postgres:16 image plus http_mcp.py on port 7342. Two tools over HTTP JSON-RPC -
execute_sql and search_objects - against the database in the same container.

Endpoints: GET /health -> {ok, db, tools} and POST /<token>/mcp.

Fail-safe defaults: PGDATA=/data/pgdata on the volume (survives redeploys),
listen_addresses=0.0.0.0 inside the container (5432 is never published on the
host - only the MCP port is), scram-sha-256 on TCP and trust on the unix socket.

pg_hba.conf lives on the volume and is written once by initdb, so the entrypoint
appends `host all all 0.0.0.0/0 scram-sha-256` and `::/0` on every start when they
are missing - a database created by an older image gets them on its next restart.

5432 on the account network: hostd puts every container of an account on the
docker network vkx-<uid8>-net, so a service in the same account reaches this
database at postgres://postgres:<POSTGRES_PASSWORD>@vkx-<uid8>-postgres:5432/vokrix
- the engine sets DATABASE_URL on those services itself, so the worker never
needs a password typed into its prompt.

Env: POSTGRES_PASSWORD (required, minted by the engine), POSTGRES_TOKEN (minted
by the engine, the URL path segment), POSTGRES_DB (vokrix), POSTGRES_USER
(postgres), POSTGRES_HTTP_PORT (7342).

Deploy: deploy_service(name="postgres",
repo="https://github.com/niceb00y/vokrix-postgres-mcp.git", port=7342,
vcpu=0.5, mem_mb=512, volume_gb=2) - the engine mints POSTGRES_PASSWORD and
POSTGRES_TOKEN, floors the size and prints the add_mcp line.

#!/bin/bash
# Single-host lab. Production agents use tokens issued from the web UI.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
mkdir -p server/data probe/data
(cd server && docker compose up -d)
for i in {1..30}; do
  if curl --cacert server/data/cert.pem -fs https://localhost:8080/ >/dev/null; then break; fi
  sleep 1
done
curl --cacert server/data/cert.pem -fsS https://localhost:8080/ >/dev/null
if [[ ! -s probe/data/token.txt ]]; then
  token=$(cd server && docker compose exec -T server python -m app.main local)
  printf '%s\n' "$token" > probe/data/token.txt
fi
if [[ ! -f probe/data/cert.pem ]]; then cp server/data/cert.pem probe/data/cert.pem; fi
(cd probe && docker compose up -d)

#!/bin/bash
# Python 3.12 Linux cloud builder with trusted host CA and rootless Docker
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m pip download --only-binary=:all: -d server/wheels fastapi==0.115.12 uvicorn==0.34.3 websockets==15.0.1
cp server/wheels/websockets*.whl probe/wheels/
for service in server probe; do
 (
  cd "$service"
  mkdir -p data
  docker compose build
  if [[ ! -e .env ]]; then
   owner=$(docker compose run --rm --no-deps --user 0 --entrypoint stat "$service" -c '%u:%g' /app/data)
   printf 'APP_USER=%s\n' "$owner" > .env
  fi
 )
done

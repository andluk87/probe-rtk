#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
curl --retry-all-errors --retry 8 --retry-delay 1 --cacert server/data/cert.pem -fsS https://localhost:8080/ | grep -q 'IPTV Monitor'
test "$(curl --cacert server/data/cert.pem -s -o /dev/null -w '%{http_code}' https://localhost:8080/api/me)" = 401
docker compose -f probe/docker-compose.yml exec -T probe python - <<'PY'
import os,json,pathlib,time,ssl,urllib.request
ctx=ssl.create_default_context(cafile='data/cert.pem')
token=pathlib.Path(os.environ['PROBE_TOKEN_FILE']).read_text().strip()
req=urllib.request.Request(os.environ['SERVER_URL'].rstrip('/')+'/api/ready',headers={'Authorization':'Bearer '+token})
for _ in range(25):
 try:
  with urllib.request.urlopen(req,context=ctx,timeout=3) as r:
   info=json.load(r)
  if info['ready'] and info['rev']==json.loads(pathlib.Path('data/config.json').read_text())['rev']:
   print('HTTPS, protected API, fresh heartbeat and configuration ACK OK')
   break
 except OSError:pass
 time.sleep(1)
else:raise SystemExit('Probe is not ready')
PY

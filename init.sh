#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
mkdir -p state
cd state
site=${1:-local}
host=${2:-localhost}
[[ $site =~ ^[a-zA-Z0-9_-]+$ && $site != central && $site != ca && $host =~ ^[a-zA-Z0-9.-]+$ ]]
issue(){
  mkdir "$1"
  cp ca/root.pem "$1/"
  openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$1/key.pem" -subj "/CN=$1" -out "$1/request"
  openssl x509 -req -in "$1/request" -CA ca/root.pem -CAkey ca/key.pem -CAcreateserial -days 365 -extfile <(printf '%s\n' "basicConstraints=critical,CA:FALSE" "$2") -out "$1/cert.pem"
}
if [[ ! -e ca ]]; then
  mkdir ca
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout ca/key.pem -out ca/root.pem -days 3650 -subj /CN=DIPMS -addext basicConstraints=critical,CA:TRUE
  san=DNS:$host
  if [[ $host =~ ^[0-9.]+$ ]]; then san=IP:$host; fi
  issue central "extendedKeyUsage=serverAuth
subjectAltName=DNS:localhost,IP:127.0.0.1,$san"
  openssl rand -hex 18 > central/password
fi
if [[ ! -e $site ]]; then issue "$site" extendedKeyUsage=clientAuth; fi
openssl verify -CAfile ca/root.pem central/cert.pem "$site/cert.pem"

#!/bin/bash
set -eu
cd "$(dirname "$0")/../probe"
for url in 'udp://127.0.0.1:32341?pkt_size=1316' 'rtp://239.22.1.1:32342?pkt_size=1316'; do
  format=mpegts
  [[ $url == rtp* ]] && format=rtp_mpegts
  docker compose exec -d probe ffmpeg -loglevel error -re -f lavfi -i testsrc2=size=480x360:rate=25 -t "${1:-30}" -threads 1 -c:v mpeg2video -g 10 -muxrate 1500000 -f "$format" "$url"
done

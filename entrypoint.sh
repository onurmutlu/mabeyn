#!/bin/sh
# Volumes are mounted owned by root (e.g. on Railway). Hand the data folder to the app user, then drop root.
set -e
if [ "$(id -u)" = "0" ]; then
    chown -R shop:shop /srv/data
    export HOME=/home/shop
    exec setpriv --reuid=shop --regid=shop --init-groups "$@"
fi
exec "$@"

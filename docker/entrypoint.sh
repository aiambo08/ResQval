#!/bin/sh
# Arranque del contenedor.
#
# Railway (y docker con volúmenes con nombre) monta el volumen como root. El proceso arranca
# como root solo para dar /data al usuario sin privilegios y después baja a ese usuario:
# la aplicación nunca corre como root.
set -eu

DATA_DIR="$(dirname "${RESQVAL_DB_PATH:-/data/resqval.sqlite}")"

if [ "$(id -u)" = "0" ]; then
    mkdir -p "$DATA_DIR"
    chown -R resqval:resqval "$DATA_DIR"
    exec setpriv --reuid=resqval --regid=resqval --init-groups "$@"
fi

exec "$@"

#!/bin/sh
# Abre o site no seu computador, em http://localhost:8123, sem tocar no .env nem
# no banco de produção. Usa a amostra do banco do bot quando ela existe.
#
#   sh scripts/site-local.sh          # só neste computador
#   sh scripts/site-local.sh celular  # também no celular da mesma rede
set -eu
cd "$(dirname "$0")/.."

banco=data/promos-amostra.db
[ -f "$banco" ] || banco=data/promos.db
export DJANGO_DEBUG=1 DB_PATH="${DB_PATH:-$banco}"
export DJANGO_DB_PATH="${DJANGO_DB_PATH:-data/site-local.db}"
export DJANGO_CACHE_DIR="${DJANGO_CACHE_DIR:-data/cache-local}"

onde=127.0.0.1
if [ "${1:-}" = celular ]; then
  ip=$(ipconfig getifaddr en0 2>/dev/null || hostname -I | cut -d' ' -f1)
  onde=0.0.0.0
  export DJANGO_ALLOWED_HOSTS="localhost,127.0.0.1,$ip"
  echo "No celular, na mesma rede: http://$ip:8123"
fi

python=.venv/bin/python
[ -x "$python" ] || python=python3
cd web
[ -x "../$python" ] && python="../$python"
"$python" manage.py migrate --noinput -v 0
echo "Abra http://localhost:8123 (Ctrl+C para parar)"
exec "$python" manage.py runserver "$onde:8123" --noreload

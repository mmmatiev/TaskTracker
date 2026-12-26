#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname "$0")/../../.." && pwd)"
. ./defense/ha/scripts/guard.sh
guard_project
case "${1:-readmit}" in quarantine|readmit) action=${1:-readmit} ;; *) exit 2 ;; esac

compose() {
  docker compose -p axis-defense -f compose.yaml -f defense/base/compose.yaml \
    -f defense/ha/compose.yaml -f defense/ha/recovery.yaml "$@"
}
for n in pg1 pg2; do
  if ! status=$(compose exec -T "$n" python3 /opt/axis/admit.py status </dev/null); then continue; fi
  guard_container "$(compose ps -q "$n")" "$n"
  set -- $status
  test "$#" -eq 4 && test "$1" = primary && test "$2" = "$n" || exit 1
  case "$3:$4" in *[!0-9:]*|:*|*:) exit 1 ;; esac
  approved=$(compose exec -T "$n" cat /admit/current </dev/null)
  if [ "$approved" = "$4 $3 $2" ]; then
    echo "Этот primary уже допущен. Для восстановления копии сначала изолируйте БД." >&2
    exit 1
  fi
  # The one-shot process uses hostaddr for routing and verifies the postgres SAN.
  marker="$4 $3 $2"
  if [ "$action" = readmit ]; then
    test "$(compose exec -T "$n" cat /admit/quarantined)" = "$marker" || {
      echo "Требуется карантин для текущего primary." >&2
      exit 1
    }
  fi
  compose run --rm --no-deps core python -c '
import os, socket, sys
from axis_core.recovery import main
os.environ["PGHOSTADDR"] = socket.gethostbyname(sys.argv.pop(1))
main()
' "$n" "$action"
  if [ "$action" = quarantine ]; then
    compose exec -T "$n" sh -c 'printf "%s\n" "$1" > /admit/quarantined' sh "$marker"
    echo "После сверки выполните admit.sh readmit"
  else
    compose exec -T "$n" python3 /opt/axis/admit.py force "$marker"
  fi
  exit 0
done
echo "Нет primary. Допуск не записан." >&2
exit 1

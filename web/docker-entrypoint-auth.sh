#!/bin/sh
set -eu
config=/etc/nginx/web-auth.conf
if [ -n "${WEB_AUTH_PASSWORD:-}" ]; then
  username="${WEB_AUTH_USER:-admin}"
  case "$username" in *[!a-zA-Z0-9_.-]*|'') echo "Invalid WEB_AUTH_USER" >&2; exit 1;; esac
  umask 027
  printf '%s\n' "$WEB_AUTH_PASSWORD" | htpasswd -i -B -c /etc/nginx/web.htpasswd "$username" >/dev/null
  chown root:nginx /etc/nginx/web.htpasswd
  printf '%s\n' 'auth_basic "Trend Observatory";' 'auth_basic_user_file /etc/nginx/web.htpasswd;' > "$config"
elif [ "${WEB_AUTH_REQUIRED:-false}" = "true" ]; then
  echo "WEB_AUTH_PASSWORD required" >&2; exit 1
else
  printf '%s\n' 'auth_basic off;' > "$config"
fi

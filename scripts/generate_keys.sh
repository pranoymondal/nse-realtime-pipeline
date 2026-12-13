#!/usr/bin/env sh
# One RSA key pair per Snowflake service user, written to ./keys
set -e
cd "$(dirname "$0")/.."
mkdir -p keys
for svc in svc_kafka svc_dbt svc_app; do
  if [ -f "keys/${svc}_rsa_key.p8" ]; then
    echo "keys/${svc}_rsa_key.p8 already exists - skipping"
  else
    openssl genrsa 2048 | openssl pkcs8 -topk8 -inform PEM -out "keys/${svc}_rsa_key.p8" -nocrypt
    openssl rsa -in "keys/${svc}_rsa_key.p8" -pubout -out "keys/${svc}_rsa_key.pub"
  fi
  echo
  echo "===== $(echo $svc | tr a-z A-Z) public key ===="
  grep -v -- "-----" "keys/${svc}_rsa_key.pub" | tr -d '\n'
  echo
done
chmod 600 keys/*.p8
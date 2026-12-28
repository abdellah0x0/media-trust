#!/bin/sh
set -eu
export VAULT_ADDR="${VAULT_ADDR:-http://vault:8200}"
INIT="${INIT_FILE:-/vault-init/init.txt}"
TOKEN_FILE="${TOKEN_FILE:-/vault-token/token}"
LEGACY="${LEGACY_KEY:-/legacy/watermark-dct.key}"

# Codes de "vault status" : 0 ouvert, 2 verrouille, autre = pas encore pret.
i=0
while :; do
  code=0; vault status >/dev/null 2>&1 || code=$?
  if [ "$code" = 0 ] || [ "$code" = 2 ]; then break; fi
  i=$((i+1)); [ "$i" -lt 60 ] || { echo "Vault injoignable"; exit 1; }
  sleep 1
done

if ! vault status 2>/dev/null | grep -Eq '^Initialized +true'; then
  umask 077
  vault operator init -key-shares=1 -key-threshold=1 > "$INIT"
fi
vault operator unseal "$(awk '/^Unseal Key 1:/ {print $4}' "$INIT")" >/dev/null
VAULT_TOKEN="$(awk '/^Initial Root Token:/ {print $4}' "$INIT")"
export VAULT_TOKEN

vault secrets list | grep -q '^transit/' || vault secrets enable transit
vault secrets list | grep -q '^secret/' || vault secrets enable -path=secret kv-v2
vault read transit/keys/app-signature >/dev/null 2>&1 || vault write -f transit/keys/app-signature type=ed25519

if ! vault kv get secret/media-trust/watermark >/dev/null 2>&1; then
  if [ -f "$LEGACY" ]; then KEY=$(base64 < "$LEGACY" | tr -d '\n')
  else KEY=$(head -c 32 /dev/urandom | base64 | tr -d '\n'); fi
  vault kv put secret/media-trust/watermark key="$KEY" >/dev/null
fi

vault policy write media-trust-api - <<POLICY
path "transit/keys/app-signature"        { capabilities = ["read"] }
path "transit/sign/app-signature"        { capabilities = ["update"] }
path "secret/data/media-trust/watermark" { capabilities = ["read"] }
POLICY
vault token create -policy=media-trust-api -period=768h -field=token > "$TOKEN_FILE"
chmod 444 "$TOKEN_FILE"
echo "Vault pret"

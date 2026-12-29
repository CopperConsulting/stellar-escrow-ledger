#!/usr/bin/env bash
# One-command testnet demo: fund -> deliver -> approve, printing tx hashes.
# Requires: stellar CLI, a funded testnet identity (see README).
set -euo pipefail

NETWORK="${NETWORK:-testnet}"
CLIENT="${CLIENT:-escrow-client}"
FREELANCER="${FREELANCER:-escrow-freelancer}"
CONTRACT_ID="${CONTRACT_ID:?set CONTRACT_ID to the deployed escrow contract}"
# Native XLM SAC on testnet
TOKEN="${TOKEN:-CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC}"
AMOUNT="${AMOUNT:-10000000}" # 1 XLM in stroops

CLIENT_ADDR=$(stellar keys address "$CLIENT")
FREELANCER_ADDR=$(stellar keys address "$FREELANCER")
NOW=$(date +%s)
RELEASE_AFTER=$((NOW + 3600))
REFUND_AFTER=$((NOW + 7200))

echo "== create escrow: $AMOUNT stroops, client=$CLIENT_ADDR freelancer=$FREELANCER_ADDR"
ID=$(stellar contract invoke --id "$CONTRACT_ID" --source "$CLIENT" --network "$NETWORK" -- \
  create --client "$CLIENT_ADDR" --freelancer "$FREELANCER_ADDR" \
  --token "$TOKEN" --amount "$AMOUNT" \
  --release_after "$RELEASE_AFTER" --refund_after "$REFUND_AFTER")
echo "escrow id: $ID"

HASH=$(printf 'deliverable-v1' | sha256sum | cut -d' ' -f1)
echo "== deliver evidence hash $HASH"
stellar contract invoke --id "$CONTRACT_ID" --source "$FREELANCER" --network "$NETWORK" -- \
  deliver --id "$ID" --deliverable_hash "$HASH"

echo "== client approves, funds release"
stellar contract invoke --id "$CONTRACT_ID" --source "$CLIENT" --network "$NETWORK" -- \
  approve --id "$ID"

echo "== final state"
stellar contract invoke --id "$CONTRACT_ID" --source "$CLIENT" --network "$NETWORK" -- \
  get --id "$ID"

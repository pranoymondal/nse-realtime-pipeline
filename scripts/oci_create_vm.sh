#!/usr/bin/env bash
# Retry creating an Always Free A1 VM on Oracle Cloud until capacity is available.
# Run from WSL on your laptop (OCI CLI must already work: `oci iam region list`).
#
#   chmod +x scripts/oci_create_vm.sh
#   tmux new -s oci
#   ./scripts/oci_create_vm.sh
#   (Ctrl+B then D to detach;  tmux attach -t oci  to come back)
#
# Optional overrides:  OCPUS=1 MEMORY_GB=6 ./scripts/oci_create_vm.sh
# Phone alert when done: NOTIFY_URL=https://ntfy.sh/<your-secret-topic> ./scripts/oci_create_vm.sh
set -u

# ---------- settings (change if needed) ----------
VM_NAME="${VM_NAME:-nse-pipeline}"
SHAPE="VM.Standard.A1.Flex"
OCPUS="${OCPUS:-2}"                 # Always Free A1 total: 2 OCPU / 12 GB
MEMORY_GB="${MEMORY_GB:-12}"
BOOT_GB="${BOOT_GB:-50}"            # free block storage total: 200 GB
SSH_KEY="${SSH_KEY:-$HOME/.ssh/oci_vm}"
SLEEP_MIN=300                       # 5 min between tries (+ up to 2 min random)
SLEEP_429=600                       # 10 min after "Too many requests"
LOG="${LOG:-$HOME/oci_create_vm.log}"
# --------------------------------------------------

log() { echo "$(date '+%d-%b %H:%M:%S') $*" | tee -a "$LOG"; }

# 1. Compartment = tenancy (root compartment)
C="${COMPARTMENT_ID:-$(grep '^tenancy' ~/.oci/config | head -1 | cut -d= -f2 | tr -d ' ')}"
[ -n "$C" ] || { echo "Could not read tenancy from ~/.oci/config"; exit 1; }

# 2. Availability domain (Hyderabad has one)
AD="${AD:-$(oci iam availability-domain list -c "$C" --query 'data[0].name' --raw-output)}"
[ -n "$AD" ] || { echo "Could not read availability domain (check OCI CLI auth)"; exit 1; }

# 3. Latest Ubuntu 24.04 image built for Arm (A1)
IMAGE_ID="${IMAGE_ID:-$(oci compute image list -c "$C" \
  --operating-system "Canonical Ubuntu" --operating-system-version "24.04" \
  --shape "$SHAPE" --sort-by TIMECREATED --sort-order DESC \
  --query 'data[0].id' --raw-output)}"
[ -n "$IMAGE_ID" ] || { echo "Could not find an Ubuntu 24.04 Arm image"; exit 1; }

# 4. A public subnet (one that allows public IPs)
SUBNET_ID="${SUBNET_ID:-$(oci network subnet list -c "$C" \
  --query 'data[?"prohibit-public-ip-on-vnic"==`false`] | [0].id' --raw-output 2>/dev/null)}"
if [[ "$SUBNET_ID" != ocid1.subnet* ]]; then
  cat <<'EOF'
No public subnet found. Create one once in the console:
  Networking -> Virtual cloud networks -> Start VCN Wizard
  -> "Create VCN with Internet Connectivity" -> name it nse-vcn -> Create
Then run this script again.
EOF
  exit 1
fi

# 5. SSH key (created once if missing)
if [ ! -f "$SSH_KEY.pub" ]; then
  ssh-keygen -t ed25519 -N "" -f "$SSH_KEY" -C "$VM_NAME" >/dev/null
  echo "Created SSH key $SSH_KEY"
fi

existing_vm() {
  oci compute instance list -c "$C" \
    --query "data[?\"lifecycle-state\"!='TERMINATED' && \"lifecycle-state\"!='TERMINATING' && shape=='$SHAPE'] | [0].id" \
    --raw-output 2>/dev/null
}

show_vm() {
  local id="$1"
  log "VM exists: $id  - waiting for public IP..."
  for _ in $(seq 1 30); do
    IP=$(oci compute instance list-vnics --instance-id "$id" \
         --query 'data[0]."public-ip"' --raw-output 2>/dev/null)
    [[ "$IP" =~ ^[0-9.]+$ ]] && break
    sleep 10
  done
  log "DONE. Public IP: ${IP:-unknown}"
  if [ -n "${NOTIFY_URL:-}" ]; then   # e.g. https://ntfy.sh/<your-secret-topic>
    curl -s -d "Oracle A1 VM created. Public IP: ${IP:-unknown}" "$NOTIFY_URL" >/dev/null || true
  fi
  echo
  echo "Connect with:  ssh -i $SSH_KEY ubuntu@${IP:-<public-ip>}"
  printf '\a'
}

log "Start: $SHAPE ${OCPUS} OCPU / ${MEMORY_GB} GB, boot ${BOOT_GB} GB, AD $AD"
log "Image: $IMAGE_ID"
log "Subnet: $SUBNET_ID"

TRY=0
while true; do
  # Always check first: a "timed out" launch may have created the VM anyway
  ID=$(existing_vm)
  if [[ "$ID" == ocid1.instance* ]]; then show_vm "$ID"; exit 0; fi

  TRY=$((TRY + 1))
  OUT=$(oci compute instance launch \
      --compartment-id "$C" \
      --availability-domain "$AD" \
      --display-name "$VM_NAME" \
      --shape "$SHAPE" \
      --shape-config "{\"ocpus\": $OCPUS, \"memoryInGBs\": $MEMORY_GB}" \
      --image-id "$IMAGE_ID" \
      --subnet-id "$SUBNET_ID" \
      --assign-public-ip true \
      --boot-volume-size-in-gbs "$BOOT_GB" \
      --ssh-authorized-keys-file "$SSH_KEY.pub" \
      --query 'data.id' --raw-output 2>&1)

  if [[ "$OUT" == *ocid1.instance* ]]; then
    show_vm "$(grep -o 'ocid1\.instance[^" ]*' <<<"$OUT" | head -1)"
    exit 0
  fi

  MSG=$(grep -o '"message": "[^"]*"' <<<"$OUT" | head -1 | cut -d'"' -f4)
  [ -n "$MSG" ] || MSG=$(head -c 150 <<<"$OUT" | tr '\n' ' ')
  log "try $TRY: $MSG"

  case "$MSG" in
    *"Too many requests"*) sleep "$SLEEP_429" ;;
    *"LimitExceeded"*|*"limit"*|*"NotAuthorized"*|*"NotAuthenticated"*|*"InvalidParameter"*)
      log "This error will not fix itself by retrying - stopping."; exit 1 ;;
    *) sleep $((SLEEP_MIN + RANDOM % 120)) ;;
  esac
done
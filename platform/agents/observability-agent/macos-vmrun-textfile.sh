#!/bin/bash
# Writes which VMware Fusion VMs are running to Alloy's textfile collector
# directory. Run every minute by launchd (install-macos-vmrun.sh).
set -euo pipefail

dir=${1:?usage: macos-vmrun-textfile.sh <textfile-dir>}
vmrun="/Applications/VMware Fusion.app/Contents/Library/vmrun"
out="$dir/vmware.prom"
tmp=$(mktemp "$dir/.vmware.XXXXXX")
trap 'rm -f "$tmp"' EXIT

{
    echo "# HELP homelab_vmware_vm_running 1 for each VM vmrun lists as running."
    echo "# TYPE homelab_vmware_vm_running gauge"
    if list=$("$vmrun" list 2>/dev/null); then
        tail -n +2 <<<"$list" | while IFS= read -r vmx; do
            [ -n "$vmx" ] || continue
            bundle=$(basename "$(dirname "$vmx")" .vmwarevm)
            printf 'homelab_vmware_vm_running{vm="%s",bundle="%s"} 1\n' "$bundle" "$bundle"
        done
        ok=1
    else
        ok=0
    fi
    echo "# HELP homelab_vmware_vmrun_success 1 if the last vmrun list succeeded."
    echo "# TYPE homelab_vmware_vmrun_success gauge"
    echo "homelab_vmware_vmrun_success $ok"
} > "$tmp"

chmod 0644 "$tmp"
mv -f "$tmp" "$out"
trap - EXIT

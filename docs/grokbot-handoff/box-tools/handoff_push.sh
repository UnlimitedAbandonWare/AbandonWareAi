#!/usr/bin/env bash
# Step 1 (box side) of the Grok Bot handoff sync. Packs skills + box tools into one tar.
# Step 2: CopyFromBox /workspace/handoff_push.tar -> C:\Users\nninn\grokbot-tools\handoff\handoff_push.tar,
#         then on PC: tar -xf handoff_push.tar -C C:\AbandonWare\demo-1\demo-1\src\docs\grokbot-handoff
set -euo pipefail
S=$(mktemp -d); mkdir -p "$S/skills" "$S/box-tools"
cp -r /home/box/agent-data/workflows/. "$S/skills/"
find /workspace/tools -maxdepth 1 -type f -exec cp {} "$S/box-tools/" \;
tar -cf /workspace/handoff_push.tar -C "$S" skills box-tools
rm -rf "$S"; echo "OK /workspace/handoff_push.tar $(stat -c%s /workspace/handoff_push.tar)B"


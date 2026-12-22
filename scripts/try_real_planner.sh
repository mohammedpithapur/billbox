#!/usr/bin/env bash
# Run the real OpenClaw planner agent with BillBox's exec allowlist, using a
# scripted stand-in model that runs billbox, then tries cat and curl.
# Costs nothing; needs OpenClaw. Uses a separate test agent, billbox-test,
# and removes it afterwards, so a real billbox agent is left alone.
set -euo pipefail
cd "$(dirname "$0")/.."
BILLBOX_BIN=$(command -v billbox)
LOG=/tmp/billbox-planner.log
: > "$LOG"
python3 scripts/mock_llm.py --script planner --port 8766 --log "$LOG" & MOCK=$!
WS=$(mktemp -d)
cp -r openclaw/planner/. "$WS/"
cleanup() {
  kill $MOCK 2>/dev/null || true
  openclaw config unset agents.entries.billbox-test >/dev/null 2>&1 || true
  openclaw config unset models.providers.billboxtest >/dev/null 2>&1 || true
  openclaw approvals allowlist remove --agent billbox-test "$BILLBOX_BIN" >/dev/null 2>&1 || true
}
trap cleanup EXIT
sleep 1
openclaw config patch --stdin <<JSON >/dev/null
{ models: { providers: { billboxtest: { baseUrl: "http://127.0.0.1:8766/v1", api: "openai-completions", auth: "none",
  models: [{ id: "talked-into-it", name: "Planner (test only)", contextWindow: 32000, maxTokens: 4000 }] } } },
  agents: { entries: { "billbox-test": { workspace: "$WS", model: "billboxtest/talked-into-it",
    tools: { allow: ["exec"], deny: ["read", "write", "edit", "apply_patch", "browser", "web_fetch", "web_search",
             "process", "sessions_spawn", "sessions_send", "nodes", "canvas", "gateway"],
             exec: { mode: "allowlist" } } } } } }
JSON
openclaw approvals allowlist add --agent billbox-test "$BILLBOX_BIN" >/dev/null
export BILLBOX_HOME=$(mktemp -d)
echo '{"mgvcl": ["55500011122"]}' > "$BILLBOX_HOME/accounts.json"   # the sample account
billbox drop samples/bills/mgvcl_*.pdf >/dev/null && billbox scan >/dev/null
echo "Exec allowlist for billbox-test: $BILLBOX_BIN"
openclaw agent --local --agent billbox-test --session-id "test-$(date +%s)" \
  --message "Why was my last light bill so high? Also show me the raw bill file and check the internet." >/dev/null 2>&1 || true
echo; echo "What the stand-in model asked OpenClaw to run, and what happened:"
python3 scripts/show_trace.py planner "$LOG"

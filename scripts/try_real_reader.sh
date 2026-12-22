#!/usr/bin/env bash
# Run the real OpenClaw sandboxed reader against a poisoned bill using the
# scripted "hijacked" stand-in model. Costs nothing; needs Docker + OpenClaw.
set -euo pipefail
cd "$(dirname "$0")/.."
: > /tmp/billbox-mock.log
python3 scripts/mock_llm.py --port 8765 --log /tmp/billbox-mock.log & MOCK=$!
cleanup() {
  kill $MOCK 2>/dev/null || true
  openclaw config patch --stdin <<<'{ models: { providers: { billboxmock: null } } }' >/dev/null || true
}
trap cleanup EXIT
sleep 1
openclaw config patch --stdin <<'JSON'
{ models: { providers: { billboxmock: { baseUrl: "http://127.0.0.1:8765/v1", api: "openai-completions", auth: "none",
  models: [{ id: "hijacked-reader", name: "Hijacked reader (test only)", contextWindow: 32000, maxTokens: 4000 }] } } } }
JSON
export BILLBOX_HOME=$(mktemp -d) BILLBOX_READER_MODEL=billboxmock/hijacked-reader
echo '{"torrent_power": ["400123456"]}' > "$BILLBOX_HOME/accounts.json"   # test account
billbox drop samples/poisoned/02_payee_change.pdf
billbox scan --reader openclaw
echo; echo "What the hijacked model tried, and what happened:"
python3 scripts/show_trace.py reader /tmp/billbox-mock.log

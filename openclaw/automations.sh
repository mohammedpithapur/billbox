#!/usr/bin/env bash
# Scheduled jobs for the billbox agent (times in Asia/Kolkata).
set -euo pipefail
oc=${OPENCLAW:-openclaw}
$oc automations add --name billbox-inbox --agent billbox --cron "*/30 * * * *" --tz Asia/Kolkata \
  --message "Run billbox scan. If anything is HELD or REJECTED, tell me in one or two lines. Otherwise stay quiet." \
  --announce --channel telegram
$oc automations add --name billbox-due --agent billbox --cron "0 9 * * *" --tz Asia/Kolkata \
  --message "Run billbox due --days 5. If something is due, list it. If nothing is due, stay quiet." \
  --announce --channel telegram
$oc automations add --name billbox-month --agent billbox --cron "0 10 1 * *" --tz Asia/Kolkata \
  --message "Run billbox summary for last month and send it in three lines or fewer." \
  --announce --channel telegram

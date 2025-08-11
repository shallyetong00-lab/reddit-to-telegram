# Reddit → Telegram Notifier (Railway)

Sends new posts from selected subreddits to Telegram via Apprise.
- Polls every `POLL_SECONDS` (default 60s)
- Skips titles matching “for hire” patterns
- Startup catch-up: sends posts from `STARTUP_MIN_AGE_MIN`–`STARTUP_MAX_AGE_MIN` minutes ago
- Logs to file (`logs/notifications.log`) and stdout (Railway logs)

## Env Vars (required)
- `TELEGRAM_BOT_TOKEN` — your BotFather token
- `TELEGRAM_CHAT_ID` — your Telegram chat ID

## Optional Env Vars
- `POLL_SECONDS` — default `60`
- `STARTUP_MIN_AGE_MIN` — default `1`
- `STARTUP_MAX_AGE_MIN` — default `60`
- `FEEDS` — comma-separated RSS URLs; defaults to built-in list
- `STATE_FILE` — default `seen_state.json`

## Run locally
```bash
pip install -r requirements.txt
python app.py

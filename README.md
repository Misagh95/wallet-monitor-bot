# Ethereum Wallet Monitor Bot

A Telegram bot that monitors Ethereum addresses for incoming/outgoing transactions via Etherscan.

## Features

- `/watch <address> [label] [in|out|both]` — Watch a wallet
- `/unwatch <address>` — Stop watching
- `/wallets` — List watched wallets
- `/balance <address>` — Check ETH balance
- `/status` — Show status

## Environment Variables

```bash
TELEGRAM_BOT_TOKEN=your_bot_token
ADMIN_CHAT_ID=123456789
DATA_DIR=.
CHECK_INTERVAL=120
HTTP_TIMEOUT=15
ETHERSCAN_API_KEY=your_key  # Required
```

## Install & Run

```bash
pip install -r requirements.txt
python bot.py
```

## Deploy

This project includes a `Dockerfile` and `render.yaml` for quick deployment on Render.com or any Docker-compatible host.

See the root `DEPLOY.md` for detailed instructions.

"""
Blockchain Wallet Monitor Bot
Monitors Ethereum addresses for incoming/outgoing transactions via Etherscan.
Features: add addresses, label them, choose direction (in/out/both), alert on tx, admin controls.
"""
import os
import json
import asyncio
import logging
import re
from typing import Any, Dict, List, Optional, Set
from datetime import datetime

import httpx
from dotenv import load_dotenv
from telegram import Update, BotCommand
from telegram.ext import Application, CommandHandler, ContextTypes

load_dotenv()

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
DATA_DIR = os.getenv("DATA_DIR", ".")
os.makedirs(DATA_DIR, exist_ok=True)

ADMIN_IDS = [x.strip() for x in os.getenv("ADMIN_CHAT_ID", "").split(",") if x.strip()]
WATCH_FILE = os.path.join(DATA_DIR, "watched_wallets.json")
LAST_TX_FILE = os.path.join(DATA_DIR, "last_wallet_tx.json")

ETHERSCAN_API_KEY = os.getenv("ETHERSCAN_API_KEY", "")
CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", "120"))
HTTP_TIMEOUT = int(os.getenv("HTTP_TIMEOUT", "15"))

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

watched_wallets: Dict[str, Dict[str, Any]] = {}
last_tx_hashes: Dict[str, Set[str]] = {}


def load_json(path: str, default: Any) -> Any:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.warning(f"Failed to load {path}: {e}")
            return default
    return default


def save_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_state() -> None:
    global watched_wallets, last_tx_hashes
    watched_wallets = load_json(WATCH_FILE, {})
    last_tx_hashes = {
        k: set(v) for k, v in load_json(LAST_TX_FILE, {}).items()
    }


def save_state() -> None:
    save_json(WATCH_FILE, watched_wallets)
    save_json(LAST_TX_FILE, {k: list(v)[-500:] for k, v in last_tx_hashes.items()})


def is_admin(chat_id: Any) -> bool:
    if not ADMIN_IDS:
        return True
    return str(chat_id) in ADMIN_IDS


def to_chat_id(value: Any) -> Any:
    try:
        return int(value)
    except Exception:
        return value


def is_valid_eth_address(addr: str) -> bool:
    return bool(re.match(r"^0x[a-fA-F0-9]{40}$", addr or ""))


def to_wei_str(value: int) -> str:
    """Convert wei value to human readable ETH string."""
    return f"{value / 1e18:.6f}"


async def etherscan_request(module: str, action: str, **kwargs) -> Optional[Any]:
    if not ETHERSCAN_API_KEY:
        logger.warning("ETHERSCAN_API_KEY is missing")
        return None
    url = "https://api.etherscan.io/api"
    params = {"module": module, "action": action, "apikey": ETHERSCAN_API_KEY, **kwargs}
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            r = await client.get(url, params=params)
            data = r.json()
            if data.get("status") == "1" and "result" in data:
                return data["result"]
            logger.warning(f"Etherscan error: {data.get('message')}")
    except Exception as e:
        logger.warning(f"Etherscan request failed: {e}")
    return None


async def fetch_transactions(address: str) -> List[Dict[str, Any]]:
    result = await etherscan_request(
        "account",
        "txlist",
        address=address,
        startblock=0,
        endblock=99999999,
        sort="desc",
        page=1,
        offset=10,
    )
    if not result or not isinstance(result, list):
        return []
    return result


# =============================
# Commands
# =============================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.message:
        return
    chat_id = update.effective_chat.id
    my_wallets = [w for w in watched_wallets.values() if chat_id in w.get("chats", [])]
    text = (
        f"👛 <b>Ethereum Wallet Monitor Bot</b>\n\n"
        f"Watched wallets in this chat: {len(my_wallets)}\n\n"
        f"Commands:\n"
        f"/watch <address> [label] [in|out|both] - Watch a wallet\n"
        f"/unwatch <address> - Stop watching\n"
        f"/wallets - List watched wallets\n"
        f"/balance <address> - Check ETH balance\n"
        f"/status - Show status"
    )
    await update.message.reply_text(text, parse_mode="HTML")


async def cmd_watch(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.message:
        return
    chat_id = update.effective_chat.id
    if not is_admin(chat_id):
        return
    if not context.args:
        await update.message.reply_text(
            "❌ Usage: /watch <address> [label] [in|out|both]\nExample: /watch 0x... whale_wallet both"
        )
        return
    address = context.args[0].lower()
    if not is_valid_eth_address(address):
        await update.message.reply_text("❌ Invalid Ethereum address.")
        return
    label = "wallet"
    direction = "both"
    for arg in context.args[1:]:
        if arg.lower() in ("in", "out", "both"):
            direction = arg.lower()
        else:
            label = arg
    # Validate address by fetching balance
    balance = await etherscan_request("account", "balance", address=address, tag="latest")
    if balance is None:
        await update.message.reply_text("❌ Failed to validate address with Etherscan. Check API key.")
        return

    if address not in watched_wallets:
        watched_wallets[address] = {"label": label, "direction": direction, "chats": []}
    else:
        watched_wallets[address]["label"] = label
        watched_wallets[address]["direction"] = direction
    if chat_id not in watched_wallets[address]["chats"]:
        watched_wallets[address]["chats"].append(chat_id)
    save_state()
    await update.message.reply_text(
        f"✅ Watching <b>{label}</b>\n"
        f"Address: <code>{address}</code>\n"
        f"Direction: <b>{direction}</b>",
        parse_mode="HTML",
    )


async def cmd_unwatch(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.message:
        return
    chat_id = update.effective_chat.id
    if not is_admin(chat_id):
        return
    if not context.args:
        await update.message.reply_text("❌ Usage: /unwatch <address>")
        return
    address = context.args[0].lower()
    if address not in watched_wallets or chat_id not in watched_wallets[address].get("chats", []):
        await update.message.reply_text("❌ Address not watched in this chat.")
        return
    watched_wallets[address]["chats"].remove(chat_id)
    if not watched_wallets[address]["chats"]:
        del watched_wallets[address]
    save_state()
    await update.message.reply_text("✅ Stopped watching this address.")


async def cmd_wallets(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.message:
        return
    chat_id = update.effective_chat.id
    my = [w for w in watched_wallets.values() if chat_id in w.get("chats", [])]
    if not my:
        await update.message.reply_text("📭 No wallets watched in this chat.")
        return
    lines = ["👛 <b>Watched Wallets:</b>\n"]
    for addr, info in watched_wallets.items():
        if chat_id in info.get("chats", []):
            lines.append(
                f"• <b>{info['label']}</b> ({info['direction']})\n"
                f"  <code>{addr}</code>"
            )
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def cmd_balance(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.message:
        return
    if not context.args:
        await update.message.reply_text("❌ Usage: /balance <address>")
        return
    address = context.args[0].lower()
    if not is_valid_eth_address(address):
        await update.message.reply_text("❌ Invalid Ethereum address.")
        return
    balance = await etherscan_request("account", "balance", address=address, tag="latest")
    if balance is None:
        await update.message.reply_text("❌ Failed to fetch balance.")
        return
    eth = int(balance) / 1e18
    await update.message.reply_text(
        f"💰 Balance of <code>{address}</code>:\n<b>{eth:.6f} ETH</b>",
        parse_mode="HTML",
    )


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.message:
        return
    chat_id = update.effective_chat.id
    my = [w for w in watched_wallets.values() if chat_id in w.get("chats", [])]
    text = (
        f"📊 <b>Status</b>\n\n"
        f"Watched wallets: {len(my)}\n"
        f"Total unique addresses: {len(watched_wallets)}\n"
        f"Etherscan API: {'Configured' if ETHERSCAN_API_KEY else 'Missing'}"
    )
    await update.message.reply_text(text, parse_mode="HTML")


# =============================
# Background Monitoring
# =============================

async def send_tx_alert(app: Application, chat_id: Any, address: str, info: Dict[str, Any], tx: Dict[str, Any]) -> None:
    direction = info["direction"]
    from_addr = tx.get("from", "").lower()
    to_addr = tx.get("to", "").lower()
    address = address.lower()

    if direction == "in":
        if to_addr != address:
            return
        emoji = "📥"
        verb = "received"
    elif direction == "out":
        if from_addr != address:
            return
        emoji = "📤"
        verb = "sent"
    else:
        if from_addr == address:
            emoji = "📤"
            verb = "sent"
        elif to_addr == address:
            emoji = "📥"
            verb = "received"
        else:
            return

    value = int(tx.get("value", 0)) / 1e18
    tx_hash = tx.get("hash", "")
    text = (
        f"{emoji} <b>Wallet Alert: {info['label']}</b>\n\n"
        f"Address: <code>{address}</code>\n"
        f"Action: <b>{verb} {value:.6f} ETH</b>\n"
        f"From: <code>{tx.get('from', '')}</code>\n"
        f"To: <code>{tx.get('to', '')}</code>\n\n"
        f"<a href='https://etherscan.io/tx/{tx_hash}'>View on Etherscan</a>"
    )
    try:
        await app.bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML")
    except Exception as e:
        logger.warning(f"Wallet alert send failed {chat_id}: {e}")


async def wallet_monitor(app: Application) -> None:
    while True:
        try:
            for address, info in list(watched_wallets.items()):
                try:
                    txs = await fetch_transactions(address)
                    if not txs:
                        continue
                    known = last_tx_hashes.setdefault(address, set())
                    new_txs = [tx for tx in txs if tx.get("hash") not in known]
                    if not new_txs:
                        continue
                    # First run: don't alert, just cache
                    if not known:
                        for tx in txs[:20]:
                            known.add(tx.get("hash"))
                        save_state()
                        logger.info(f"Initial wallet cache for {address}: {len(known)} txs")
                        continue
                    for tx in new_txs:
                        for chat_id in info.get("chats", []):
                            await send_tx_alert(app, chat_id, address, info, tx)
                            await asyncio.sleep(0.3)
                        known.add(tx.get("hash"))
                    save_state()
                except Exception as e:
                    logger.warning(f"Wallet check failed {address}: {e}")
        except Exception as e:
            logger.error(f"Wallet monitor error: {e}")
        await asyncio.sleep(CHECK_INTERVAL)


async def post_init(application: Application) -> None:
    asyncio.create_task(wallet_monitor(application))
    commands = [
        BotCommand("start", "Start the bot"),
        BotCommand("watch", "Watch a wallet"),
        BotCommand("unwatch", "Stop watching"),
        BotCommand("wallets", "List watched wallets"),
        BotCommand("balance", "Check ETH balance"),
        BotCommand("status", "Show status"),
    ]
    await application.bot.set_my_commands(commands)
    logger.info("Wallet monitor bot initialized.")


def main() -> None:
    if not TOKEN:
        logger.error("TELEGRAM_BOT_TOKEN is missing!")
        return
    if not ETHERSCAN_API_KEY:
        logger.warning("ETHERSCAN_API_KEY is missing. /balance and wallet monitoring will not work.")
    load_state()

    application = Application.builder().token(TOKEN).post_init(post_init).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("watch", cmd_watch))
    application.add_handler(CommandHandler("unwatch", cmd_unwatch))
    application.add_handler(CommandHandler("wallets", cmd_wallets))
    application.add_handler(CommandHandler("balance", cmd_balance))
    application.add_handler(CommandHandler("status", cmd_status))

    application.run_polling()


if __name__ == "__main__":
    main()

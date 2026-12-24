import asyncio
import logging
import os
import threading
from flask import Flask
from telegram import ReactionTypeEmoji, Update
from telegram.ext import Application, ContextTypes, MessageHandler, filters

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

app_flask = Flask(__name__)


@app_flask.route("/")
def home():
    return "Bot is active"


def run_server():
    port = int(os.environ.get("PORT", 10000))
    app_flask.run(host="0.0.0.0", port=port)


BOTS_CONFIG = [
    ("913402976:AAEtkBbdXLxipfkUxxteUmu_29i_l20bGAs", "💘", 0),
    ("1325952496:AAEZ7GBEFzKFjmzDLPwiWroI_olGiNZfjyI", "❤️", 1),
    ("1260350398:AAHrrLwgPVino1KZVxgB7OnYRJ6zai_0Jt8", "⚡", 2),
    ("1062206114:AAGS2WP5jLtw22oxg4a2UDKoTABdkeeoZrW", "❤️", 3),
    ("1309152713:AAEqMooYXd-_H4UWO2A8bl8zS1i2MCGFL3U", "❤️", 4),
    ("1016199151:AAFKFCJIP5VEgliSDsKswxKCXtMR8dSiYmHM", "⚡", 5),
]


def make_reaction_handler(emoji: str, delay_seconds: int):
    async def react_to_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        if not message or not emoji:
            return
        if message.from_user and message.from_user.is_bot:
            return

        if delay_seconds > 0:
            await asyncio.sleep(delay_seconds)

        try:
            await context.bot.set_message_reaction(
                chat_id=message.chat_id,
                message_id=message.message_id,
                reaction=[ReactionTypeEmoji(emoji=emoji)],
            )
        except Exception as exc:
            logging.warning("Reaction failed (%s): %s", emoji, exc)

    return react_to_message


async def run_bot(token: str, emoji: str, delay_seconds: int) -> None:
    if not token or not emoji:
        return

    app = Application.builder().token(token).build()
    handler = make_reaction_handler(emoji, delay_seconds)

    # رسائل المجموعات والخاص
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, handler))
    # منشورات القنوات
    app.add_handler(MessageHandler(filters.ChatType.CHANNEL & ~filters.COMMAND, handler))

    async with app:
        await app.start()
        await app.updater.start_polling(
            drop_pending_updates=True,
            allowed_updates=Update.ALL_TYPES,
        )
        try:
            await asyncio.Event().wait()
        finally:
            await app.updater.stop()
            await app.stop()


async def main():
    threading.Thread(target=run_server, daemon=True).start()

    tasks = [
        run_bot(token, emoji, delay)
        for token, emoji, delay in BOTS_CONFIG
    ]
    await asyncio.gather(*tasks)


if __name__ == "__main__":
    asyncio.run(main())

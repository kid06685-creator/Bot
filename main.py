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

# ربط كل توكن بالإيموجي والتأخير الزمني الخاص به
BOTS_CONFIG = [
    ("913402976:AAEtkbBdXLxipfkUxXtEUmu_29i_l2ObGAs", "❤️", 0),
    ("1325952496:AAEZ7GBEfzKFjmZDLpWiWRoI_olGiNZfjYI", "💘", 1),
    ("1309152713:AAEqMooYXd-_H4UWO2A8bl8zS1i2MCGFL3U", "💘", 2),
    ("1062206114:AAGS2WP5jLtw22oxg4a2UDKoTABdkeeoZRw", "❤️", 3),
    ("1309152713:AAHaj7wwk1IFC1xkNMc7tWEoxM6wCo0YIxQ", "💘", 4),
    ("1016199151:AAFkFCJIP5vEGlISdKswxKCXtMR8dSiYmHM", "⚡", 5),
]

web_app = Flask(__name__)


@web_app.get("/")
def health_check():
    return "OK", 200


def start_health_server() -> None:
    port = int(os.getenv("PORT", "10000"))
    web_app.run(host="0.0.0.0", port=port, use_reloader=False, threaded=True)


def make_reaction_handler(emoji: str, delay_seconds: int):
    async def react_to_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        if not message or (message.from_user and message.from_user.is_bot):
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
            logging.warning("فشل التفاعل بالإيموجي %s: %s", emoji, exc)

    return react_to_message


async def run_bot(token: str, emoji: str, delay_seconds: int) -> None:
    app = Application.builder().token(token).build()
    app.add_handler(
        MessageHandler(filters.ALL & ~filters.COMMAND, make_reaction_handler(emoji, delay_seconds))
    )

    async with app:
        await app.start()
        await app.updater.start_polling(drop_pending_updates=True)
        logging.info("البوت بالإيموجي %s يعمل الآن (تأخير: %ds)", emoji, delay_seconds)
        try:
            await asyncio.Event().wait()
        finally:
            await app.updater.stop()
            await app.stop()


async def main() -> None:
    seen_bot_ids = set()
    tasks = []

    for token, emoji, delay in BOTS_CONFIG:
        token = token.strip()
        if not token or token.startswith("TOKEN_"):
            continue
        bot_id = token.split(":", 1)[0]
        if bot_id in seen_bot_ids:
            logging.warning("تم تجاوز توكن مكرر لنفس البوت (id=%s) لتفادي Conflict", bot_id)
            continue
        seen_bot_ids.add(bot_id)
        tasks.append(asyncio.create_task(run_bot(token, emoji, delay)))

    await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    threading.Thread(target=start_health_server, daemon=True).start()
    asyncio.run(main())

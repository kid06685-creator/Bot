import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
import os
import threading
import time
from flask import Flask, jsonify
from telegram import ReactionTypeEmoji, Update
from telegram.error import Conflict, Forbidden, RetryAfter, TelegramError
from telegram.ext import Application, ContextTypes, MessageHandler, filters

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)

# التوكنات الأربعة المعتمدة فقط مع الإيموجي والتأخير الزمني
BOTS_CONFIG = [
    ("913402976:AAEtkbBdXLxipfkUxXtEUmu_29i_l2ObGAs", "❤️", 0),
    ("1062206114:AAGS2WP5jLtw22oxg4a2UDKoTABdkeeoZRw", "❤️", 1),
    ("1016199151:AAFkFCJIP5vEGlISdKswxKCXtMR8dSiYmHM", "⚡", 2),
    ("1325952496:AAEZ7GBEfzKFjmZDLpWiWRoI_olGiNZfjYI", "💘", 3),
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class BotDiagnostics:
    bot_id: str
    emoji: str
    delay_seconds: int
    state: str = "STARTING"
    updater_running: bool = False
    restarts: int = 0
    updates_received: int = 0
    reactions_ok: int = 0
    reactions_failed: int = 0
    last_update_at: str | None = None
    last_reaction_ok_at: str | None = None
    last_error_code: str | None = None
    last_error: str | None = None
    last_error_at: str | None = None
    flood_wait_until_ts: float = 0.0
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        now = time.time()
        remaining_flood = max(0.0, round(self.flood_wait_until_ts - now, 1))
        return {
            "bot_id": self.bot_id,
            "emoji": self.emoji,
            "delay_seconds": self.delay_seconds,
            "state": self.state,
            "updater_running": self.updater_running,
            "restarts": self.restarts,
            "updates_received": self.updates_received,
            "reactions_ok": self.reactions_ok,
            "reactions_failed": self.reactions_failed,
            "last_update_at": self.last_update_at,
            "last_reaction_ok_at": self.last_reaction_ok_at,
            "flood_wait_remaining_sec": remaining_flood,
            "last_error_code": self.last_error_code,
            "last_error": self.last_error,
            "last_error_at": self.last_error_at,
            "extra": self.extra,
        }


STARTED_AT = utc_now_iso()
DIAGNOSTICS: dict[str, BotDiagnostics] = {}
DIAG_LOCK = threading.Lock()

web_app = Flask(__name__)


@web_app.get("/")
def health_check():
    return "OK", 200


@web_app.get("/status")
def status_check():
    with DIAG_LOCK:
        bots_data = {k: v.to_dict() for k, v in DIAGNOSTICS.items()}
    return jsonify(
        {
            "service": "telegram-reaction-bots",
            "started_at": STARTED_AT,
            "pid": os.getpid(),
            "bots": bots_data,
        }
    ), 200


def record_error(diag: BotDiagnostics, code: str, err: str, extra: dict | None = None) -> None:
    with DIAG_LOCK:
        diag.reactions_failed += 1
        diag.last_error_code = code
        diag.last_error = str(err)[:300]
        diag.last_error_at = utc_now_iso()
        if extra:
            diag.extra.update(extra)


def start_health_server() -> None:
    port = int(os.getenv("PORT", "10000"))
    web_app.run(host="0.0.0.0", port=port, use_reloader=False, threaded=True)


def make_reaction_handler(diag: BotDiagnostics):
    async def react_to_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        with DIAG_LOCK:
            diag.updates_received += 1
            diag.last_update_at = utc_now_iso()

        if not message:
            logging.debug("تحديث بدون رسالة | bot=%s", diag.bot_id)
            return

        if message.from_user and message.from_user.is_bot:
            logging.debug("تجاهل رسالة بوت | bot=%s msg=%s", diag.bot_id, message.message_id)
            return

        now = time.time()
        if diag.flood_wait_until_ts > now:
            rem = round(diag.flood_wait_until_ts - now, 1)
            logging.warning(
                "تخطي التفاعل بسبب FloodWait نشط | bot=%s متبقي %.1fs",
                diag.bot_id,
                rem,
            )
            return

        if diag.delay_seconds > 0:
            await asyncio.sleep(diag.delay_seconds)

        for attempt in range(2):
            try:
                await context.bot.set_message_reaction(
                    chat_id=message.chat_id,
                    message_id=message.message_id,
                    reaction=[ReactionTypeEmoji(emoji=diag.emoji)],
                )
                with DIAG_LOCK:
                    diag.reactions_ok += 1
                    diag.last_reaction_ok_at = utc_now_iso()
                    diag.state = "ACTIVE"
                    diag.last_error_code = None
                logging.info(
                    "نجح التفاعل | bot=%s emoji=%s chat=%s msg=%s",
                    diag.bot_id,
                    diag.emoji,
                    message.chat_id,
                    message.message_id,
                )
                return
            except RetryAfter as exc:
                wait_for = float(exc.retry_after) + 1.0
                with DIAG_LOCK:
                    diag.flood_wait_until_ts = time.time() + wait_for
                    diag.state = "FLOOD_WAIT"
                record_error(diag, "FLOOD_WAIT", f"retry_after={exc.retry_after}s")
                logging.warning(
                    "حظر مؤقت (FloodWait) | bot=%s emoji=%s انتظار %.1f ثانية",
                    diag.bot_id,
                    diag.emoji,
                    wait_for,
                )
                if attempt == 0:
                    await asyncio.sleep(wait_for)
                else:
                    return
            except Forbidden as exc:
                with DIAG_LOCK:
                    diag.state = "FORBIDDEN_403"
                record_error(diag, "FORBIDDEN_403", str(exc), {"chat_id": message.chat_id})
                logging.error(
                    "رفض صلاحيات (403) | bot=%s chat=%s: %s",
                    diag.bot_id,
                    message.chat_id,
                    exc,
                )
                return
            except Conflict as exc:
                with DIAG_LOCK:
                    diag.state = "CONFLICT_409"
                record_error(diag, "CONFLICT_409", str(exc))
                logging.error("تعارض Polling (409) | bot=%s: %s", diag.bot_id, exc)
                return
            except TelegramError as exc:
                with DIAG_LOCK:
                    diag.state = "TELEGRAM_ERROR"
                record_error(
                    diag,
                    "TELEGRAM_ERROR",
                    str(exc),
                    {"chat_id": message.chat_id, "msg_id": message.message_id},
                )
                logging.warning(
                    "خطأ Telegram | bot=%s emoji=%s msg=%s: %s",
                    diag.bot_id,
                    diag.emoji,
                    message.message_id,
                    exc,
                )
                return
            except Exception as exc:
                with DIAG_LOCK:
                    diag.state = "UNEXPECTED_ERROR"
                record_error(diag, "UNEXPECTED_ERROR", repr(exc))
                logging.exception(
                    "خطأ غير متوقع أثناء التفاعل | bot=%s emoji=%s: %s",
                    diag.bot_id,
                    diag.emoji,
                    exc,
                )
                return

    return react_to_message


async def run_bot_supervised(token: str, diag: BotDiagnostics) -> None:
    while True:
        app = Application.builder().token(token).build()
        app.add_handler(
            MessageHandler(
                filters.ALL & ~filters.COMMAND,
                make_reaction_handler(diag),
            )
        )

        try:
            async with app:
                await app.start()
                await app.updater.start_polling(
                    drop_pending_updates=True,
                    allowed_updates=Update.ALL_TYPES,
                )
                with DIAG_LOCK:
                    diag.state = "RUNNING"
                    diag.updater_running = True
                logging.info(
                    "البوت %s بالإيموجي %s يعمل الآن (تأخير: %ds)",
                    diag.bot_id,
                    diag.emoji,
                    diag.delay_seconds,
                )

                while True:
                    await asyncio.sleep(30)
                    running = bool(app.updater and app.updater.running)
                    with DIAG_LOCK:
                        diag.updater_running = running
                    if not running:
                        with DIAG_LOCK:
                            diag.state = "UPDATER_STOPPED"
                        record_error(diag, "UPDATER_STOPPED", "polling loop stopped unexpectedly")
                        logging.warning("إعادة تشغيل updater للبوت %s", diag.bot_id)
                        await app.updater.start_polling(
                            drop_pending_updates=True,
                            allowed_updates=Update.ALL_TYPES,
                        )
        except Exception as exc:
            with DIAG_LOCK:
                diag.state = "CRASHED_RESTARTING"
                diag.updater_running = False
                diag.restarts += 1
            record_error(diag, "BOT_LOOP_ERROR", repr(exc))
            logging.exception(
                "توقف البوت %s وسيُعاد تشغيله خلال 5 ثوانٍ: %s",
                diag.bot_id,
                exc,
            )
            await asyncio.sleep(5)


async def heartbeat_logger() -> None:
    while True:
        await asyncio.sleep(300)
        with DIAG_LOCK:
            summary = [
                f"{d.bot_id}:{d.state}(upd={d.updates_received},ok={d.reactions_ok},err={d.reactions_failed},last_err={d.last_error_code})"
                for d in DIAGNOSTICS.values()
            ]
        logging.info("تقرير الحالة الدوري | %s", " | ".join(summary))


async def main() -> None:
    loop = asyncio.get_running_loop()

    def handle_loop_exception(_loop, context):
        msg = context.get("message", "asyncio error")
        exc = context.get("exception")
        logging.error("خطأ في حلقة asyncio: %s | exc=%r", msg, exc)

    loop.set_exception_handler(handle_loop_exception)

    seen_bot_ids = set()
    tasks = [asyncio.create_task(heartbeat_logger())]

    for token, emoji, delay in BOTS_CONFIG:
        token = token.strip()
        if not token:
            continue
        bot_id = token.split(":", 1)[0]
        if bot_id in seen_bot_ids:
            logging.warning("تم تجاوز توكن مكرر (id=%s)", bot_id)
            continue
        seen_bot_ids.add(bot_id)

        diag = BotDiagnostics(bot_id=bot_id, emoji=emoji, delay_seconds=delay)
        with DIAG_LOCK:
            DIAGNOSTICS[bot_id] = diag

        tasks.append(asyncio.create_task(run_bot_supervised(token, diag)))

    await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    threading.Thread(target=start_health_server, daemon=True).start()
    asyncio.run(main())

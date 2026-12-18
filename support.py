"""Private operator inbox. Run in the bot's own Codespace."""
import argparse
import asyncio
import os

from main import Bot, db, save_backup


async def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("ticket", nargs="?", type=int)
    args = parser.parse_args()
    with db() as conn:
        if not args.ticket:
            for row in conn.execute("SELECT id, created, body FROM tickets WHERE reply IS NULL ORDER BY id"):
                print(row["id"], row["created"], repr(row["body"]))
            return
        row = conn.execute("SELECT * FROM tickets WHERE id=? AND reply IS NULL", (args.ticket,)).fetchone()
        if not row:
            raise SystemExit("Нет такого открытого обращения")
        print(repr(row["body"]))
        for date, refund in conn.execute("""SELECT datetime(paid,'unixepoch'),refunded FROM subscriptions
                WHERE uid=? ORDER BY paid DESC LIMIT 5""", (row["uid"],)):
            print(date, "UTC", "возврат" if refund else "99 Stars")
    reply = input("Ответ от имени бота (пусто — отменить): ").strip()
    if not reply or len(reply)>3000:
        return
    async with Bot(os.environ["BOT_TOKEN"]) as bot:
        await bot.send_message(row["uid"], f"Поддержка · №{args.ticket}\n{reply}")
    with db() as conn:
        conn.execute("UPDATE tickets SET reply=? WHERE id=?", (reply,args.ticket))
    save_backup()


if __name__ == "__main__":
    asyncio.run(run())

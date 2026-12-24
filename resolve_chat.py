"""Read-only check of the bot and the Telegram Web group ID candidates."""
from relay import telegram_call, EXPECTED_USER, GROUP_TITLE

me = telegram_call("getMe")
if me.get("username", "").lower() != EXPECTED_USER or not me.get("is_bot"):
    raise SystemExit("Token belongs to a different bot")
# Telegram Web shows -5097595904. Bot API distinguishes groups and supergroups.
for candidate in (-5097595904, -1005097595904):
    try:
        chat = telegram_call("getChat", {"chat_id": candidate})
        member = telegram_call("getChatMember", {"chat_id": candidate, "user_id": me["id"]})
    except RuntimeError:
        continue
    if chat.get("title") == GROUP_TITLE and member.get("status") in ("member","administrator","creator"):
        print("Set TG_CHAT_ID=" + str(chat["id"]))
        break
else:
    raise SystemExit("Group could not be verified. Obtain its Bot API chat_id from the existing bot integration.")

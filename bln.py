# main.py

import logging
import time
import sqlite3
import asyncio
import re
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, CallbackContext, CallbackQueryHandler
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden

# --- কনফিগারেশন ---
BOT_TOKEN = "8468174734:AAGzPOG8PUks2D81hgFyQTUysiS564KZqho"
ADMIN_ID = 7304865708
CHANNEL_ID = -1002722996826
GROUP_ID = -1002809460019
OTP_GROUP_LINK = "https://t.me/+KiL1tOUzzLE2NzE1"
DB_NAME = "numbers_bot.db"
COOLDOWN_SECONDS = 10
OTP_GROUP_ID = -1002757543570 # <<<--- আপনার OTP গ্রুপের আইডি এখানে দিন
REWARD_PER_OTP = 0.009

logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

# --- ডাটাবেস ফাংশন ---
def init_db():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('CREATE TABLE IF NOT EXISTS countries (name TEXT PRIMARY KEY, flag TEXT NOT NULL)')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS numbers (
            id INTEGER PRIMARY KEY AUTOINCREMENT, phone_number TEXT NOT NULL, country TEXT NOT NULL,
            service TEXT NOT NULL, is_used BOOLEAN NOT NULL DEFAULT 0, assigned_to_user_id INTEGER,
            FOREIGN KEY (country) REFERENCES countries(name), UNIQUE(phone_number, country, service)
        )
    ''')
    cursor.execute('CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, balance REAL NOT NULL DEFAULT 0.0)')
    conn.commit()
    conn.close()

def add_user_to_db(user_id):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("INSERT OR IGNORE INTO users (user_id, balance) VALUES (?, 0.0)", (user_id,))
    conn.commit()
    conn.close()

def get_user_balance(user_id):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,))
    result = cursor.fetchone()
    conn.close()
    return result[0] if result is not None else None

def add_balance(user_id, amount):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, user_id))
    conn.commit()
    conn.close()

def find_user_by_number(phone_number):
    """সম্পূর্ণ ফোন নম্বর দিয়ে ইউজার আইডি খুঁজে বের করে।"""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    # নম্বরের আগে বা পরে '+' বা অন্য চিহ্ন থাকতে পারে, তাই শুধু সংখ্যা মেলানো হচ্ছে
    clean_number = re.sub(r'\D', '', phone_number)
    cursor.execute("SELECT assigned_to_user_id FROM numbers WHERE REPLACE(phone_number, '+', '') = ? AND is_used = 1", (clean_number,))
    result = cursor.fetchone()
    conn.close()
    return result[0] if result else None

# (বাকি সকল ডাটাবেস ফাংশন অপরিবর্তিত)
def get_all_user_ids():
    conn = sqlite3.connect(DB_NAME); cursor = conn.cursor(); cursor.execute("SELECT user_id FROM users"); return [row[0] for row in cursor.fetchall()]
def get_total_user_count():
    conn = sqlite3.connect(DB_NAME); cursor = conn.cursor(); cursor.execute("SELECT COUNT(user_id) FROM users"); return cursor.fetchone()[0]
def get_number_stats():
    conn = sqlite3.connect(DB_NAME); cursor = conn.cursor(); cursor.execute("SELECT T2.flag, T1.country, T1.service, COUNT(T1.id) FROM numbers T1 JOIN countries T2 ON T1.country = T2.name WHERE T1.is_used = 0 GROUP BY T1.country, T1.service ORDER BY T1.country, T1.service"); return [{"flag": row[0], "country": row[1], "service": row[2], "count": row[3]} for row in cursor.fetchall()]
def add_or_update_country(name, flag="🌍"):
    conn = sqlite3.connect(DB_NAME); cursor = conn.cursor(); cursor.execute("INSERT OR REPLACE INTO countries (name, flag) VALUES (?, ?)", (name, flag)); conn.commit(); conn.close()
def add_numbers(country_name, service_name, numbers):
    conn = sqlite3.connect(DB_NAME); cursor = conn.cursor(); added_count = 0
    for number in numbers:
        number = number.strip()
        if number:
            try: cursor.execute("INSERT INTO numbers (phone_number, country, service) VALUES (?, ?, ?)", (number, country_name, service_name)); added_count += 1
            except sqlite3.IntegrityError: pass
    conn.commit(); conn.close(); return added_count
def get_all_number_groups():
    conn = sqlite3.connect(DB_NAME); cursor = conn.cursor(); cursor.execute("SELECT T2.name, T2.flag, T1.service, COUNT(T1.id) FROM numbers T1 JOIN countries T2 ON T1.country = T2.name GROUP BY T1.country, T1.service ORDER BY T1.country, T1.service"); return [{"country": row[0], "flag": row[1], "service": row[2], "count": row[3]} for row in cursor.fetchall()]
def delete_numbers_by_group(country, service):
    conn = sqlite3.connect(DB_NAME); cursor = conn.cursor(); cursor.execute("DELETE FROM numbers WHERE country = ? AND service = ?", (country, service)); deleted_count = cursor.rowcount; conn.commit(); conn.close(); return deleted_count
def get_all_services():
    conn = sqlite3.connect(DB_NAME); cursor = conn.cursor(); cursor.execute("SELECT DISTINCT service FROM numbers WHERE is_used = 0"); return [row[0] for row in cursor.fetchall()]
def get_countries_for_service(service_name):
    conn = sqlite3.connect(DB_NAME); cursor = conn.cursor(); cursor.execute("SELECT DISTINCT T1.name, T1.flag FROM countries T1 JOIN numbers T2 ON T1.name = T2.country WHERE T2.service = ? AND T2.is_used = 0 ORDER BY T1.name ASC", (service_name,)); return [{"name": row[0], "flag": row[1]} for row in cursor.fetchall()]
def get_available_number(country, service, user_id):
    conn = sqlite3.connect(DB_NAME); cursor = conn.cursor(); cursor.execute("SELECT id, phone_number FROM numbers WHERE country = ? AND service = ? AND is_used = 0 LIMIT 1", (country, service)); result = cursor.fetchone()
    if result: number_id, phone_number = result; cursor.execute("UPDATE numbers SET is_used = 1, assigned_to_user_id = ? WHERE id = ?", (user_id, number_id)); conn.commit(); conn.close(); return phone_number
    return None

# --- বট ফাংশন এবং হ্যান্ডলার ---
user_cooldowns = {}
main_menu_keyboard = ReplyKeyboardMarkup([["🎁 Get Number"], ["👤 Account", "💰 Balance"], ["💵 Withdraw"]], resize_keyboard=True)

async def is_user_member(user_id: int, context: CallbackContext) -> bool:
    try:
        channel_member = await context.bot.get_chat_member(chat_id=CHANNEL_ID, user_id=user_id)
        if channel_member.status in ['left', 'kicked']: return False
        group_member = await context.bot.get_chat_member(chat_id=GROUP_ID, user_id=user_id)
        if group_member.status in ['left', 'kicked']: return False
        return True
    except Exception as e:
        logger.error(f"সদস্যপদ পরীক্ষা করার সময় ত্রুটি: {e}")
        return False

# (start_command এবং অন্যান্য ফাংশন অপরিবর্তিত)
async def start_command(update: Update, context: CallbackContext) -> None:
    user = update.effective_user; add_user_to_db(user.id)
    if not await is_user_member(user.id, context):
        try:
            channel_info = await context.bot.get_chat(CHANNEL_ID); group_info = await context.bot.get_chat(GROUP_ID)
            keyboard = [[InlineKeyboardButton("🔗 Join Channel", url=channel_info.invite_link or f"https://t.me/{channel_info.username}")],[InlineKeyboardButton("🔗 Join Group", url=group_info.invite_link or f"https://t.me/{group_info.username}")],[InlineKeyboardButton("✅ Verify", callback_data="verify_join")]]
            await update.message.reply_text("❌ বটটি ব্যবহার করতে আমাদের **চ্যানেল** ও **গ্রুপে** যোগ দিন এবং **'Verify'** বাটনে ক্লিক করুন।", reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN)
        except Exception: await update.message.reply_text("বট সেটআপে সমস্যা হয়েছে। অ্যাডমিনের সাথে যোগাযোগ করুন।")
        return
    await update.message.reply_text("👋 **স্বাগতম!**\n\nঅনুগ্রহ করে নিচের মেন্যু থেকে একটি অপশন বেছে নিন:", reply_markup=main_menu_keyboard, parse_mode=ParseMode.MARKDOWN)

async def show_service_menu(message, context: CallbackContext):
    services = get_all_services()
    message_text = "🔧 **অনুগ্রহ করে আপনার প্রয়োজনীয় সার্ভিসটি নির্বাচন করুন:**"
    if not services: message_text = "😥 দুঃখিত, এই মুহূর্তে কোনো সার্ভিস উপলব্ধ নেই।"
    keyboard = [[InlineKeyboardButton(f"🔹 {service} 🔹", callback_data=f"service_{service}")] for service in services]
    await message.reply_text(message_text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN)

async def edit_to_service_menu(query, context: CallbackContext):
    services = get_all_services(); message_text = "🔧 **অনুগ্রহ করে আপনার প্রয়োজনীয় সার্ভিসটি নির্বাচন করুন:**"
    if not services: message_text = "😥 দুঃখিত, এই মুহূর্তে কোনো সার্ভিস উপলব্ধ নেই।"
    keyboard = [[InlineKeyboardButton(f"🔹 {service} 🔹", callback_data=f"service_{service}")] for service in services]
    try: await query.message.edit_text(message_text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN)
    except BadRequest: pass

async def show_country_menu_for_service(query, context: CallbackContext, service_name: str):
    countries = get_countries_for_service(service_name)
    if not countries: await query.message.edit_text(f"😥 দুঃখিত, '{service_name}' সার্ভিসের জন্য এই মুহূর্তে কোনো দেশের নম্বর উপলব্ধ নেই।"); return
    keyboard = [[InlineKeyboardButton(f"{c['flag']} {c['name']}", callback_data=f"getnum_{c['name']}")] for c in countries]
    keyboard.append([InlineKeyboardButton("« Go Back to Services", callback_data="back_services")])
    await query.message.edit_text(f"আপনি '{service_name}' নির্বাচন করেছেন।\n\n🌍 এবার আপনার দেশ নির্বাচন করুন:", reply_markup=InlineKeyboardMarkup(keyboard))

async def get_number_handler(update: Update, context: CallbackContext) -> None: await show_service_menu(update.message, context)
async def account_handler(update: Update, context: CallbackContext) -> None:
    user = update.effective_user
    await update.message.reply_text(f"👤 **আপনার অ্যাকাউন্ট তথ্য**\n\n**নাম:** {user.full_name}\n**ইউজারনেম:** @{user.username or 'N/A'}\n**ইউজার আইডি:** `{user.id}`", parse_mode=ParseMode.MARKDOWN)
async def balance_handler(update: Update, context: CallbackContext) -> None:
    balance = get_user_balance(update.effective_user.id)
    await update.message.reply_text(f"💰 আপনার বর্তমান ব্যালেন্স: **{balance:.2f}** টাকা।", parse_mode=ParseMode.MARKDOWN)
async def withdraw_handler(update: Update, context: CallbackContext) -> None:
    await update.message.reply_text("💵 উইথড্র সিস্টেমটি **শীঘ্রই আসছে**। আরও তথ্যের জন্য অপেক্ষা করুন।", parse_mode=ParseMode.MARKDOWN)

async def button_callback(update: Update, context: CallbackContext) -> None:
    query = update.callback_query; await query.answer(); user_id = query.from_user.id
    data = query.data.split('_', 1); action = data[0]; value = data[1] if len(data) > 1 else None
    if action == "verify":
        if await is_user_member(user_id, context):
            await query.message.edit_text("✅ **ভেরিফিকেশন সফল!**", parse_mode=ParseMode.MARKDOWN)
            await query.message.reply_text("👋 **স্বাগতম!**\n\nঅনুগ্রহ করে নিচের মেন্যু থেকে একটি অপশন বেছে নিন:", reply_markup=main_menu_keyboard, parse_mode=ParseMode.MARKDOWN)
        else: await query.message.reply_text("❌ আপনি এখনও যোগ দেননি।", parse_mode=ParseMode.MARKDOWN)
    elif action == "back": await edit_to_service_menu(query, context)
    elif action == "service": context.user_data['selected_service'] = value; await show_country_menu_for_service(query, context, value)
    elif action == "getnum":
        if user_id in user_cooldowns and time.time() - user_cooldowns[user_id] < COOLDOWN_SECONDS:
            await query.answer(f"⏳ অনুগ্রহ করে {COOLDOWN_SECONDS} সেকেন্ড অপেক্ষা করুন।", show_alert=True); return
        service_name = context.user_data.get('selected_service')
        if not service_name: await query.message.edit_text("❌ একটি সমস্যা হয়েছে। /start দিয়ে আবার শুরু করুন।"); return
        phone_number = get_available_number(value, service_name, user_id)
        if phone_number:
            user_cooldowns[user_id] = time.time()
            message_text = (f"🎉 আপনার '{service_name}' সার্ভিসের জন্য {value} এর নম্বর:\n\n📞 `{phone_number}`\n\n*(নম্বরে ক্লিক করলে কপি হয়ে যাবে)*\n\n"
                            f"OTP পেতে গ্রুপে নজর রাখুন:\n{OTP_GROUP_LINK}\n\n**🟢 Wait For OTP 🔄**")
            keyboard = [[InlineKeyboardButton("« Go Back to Countries", callback_data=f"service_{service_name}")]]
            await query.message.edit_text(text=message_text, parse_mode=ParseMode.MARKDOWN, reply_markup=InlineKeyboardMarkup(keyboard))
        else: await query.message.edit_text(f"😥 দুঃখিত, '{service_name}' এর জন্য {value} এর কোনো নম্বর উপলব্ধ নেই।")
    elif action == "delfile":
        country, service = value.rsplit('|', 1); keyboard = [[InlineKeyboardButton("✅ Yes, Delete", callback_data=f"delconfirm_{value}"), InlineKeyboardButton("❌ Cancel", callback_data="delcancel")]]; await query.message.edit_text(f"⚠️ আপনি কি সত্যিই '{country} - {service}' গ্রুপের সব নম্বর মুছে ফেলতে চান?", reply_markup=InlineKeyboardMarkup(keyboard))
    elif action == "delconfirm":
        country, service = value.rsplit('|', 1); deleted_count = delete_numbers_by_group(country, service); await query.message.edit_text(f"✅ সফল! '{country} - {service}' গ্রুপ থেকে {deleted_count} টি নম্বর মুছে ফেলা হয়েছে।")
    elif action == "delcancel": await query.message.edit_text("❌ মোছার প্রক্রিয়া বাতিল করা হয়েছে।")

# --- নতুন এবং উন্নত OTP হ্যান্ডলার ---
async def handle_otp_message(update: Update, context: CallbackContext) -> None:
    message_text = update.message.text
    logger.info(f"[OTP DEBUG] গ্রুপ থেকে মেসেজ পাওয়া গেছে।")

    # Regex দিয়ে নম্বর এবং OTP কোড খোঁজা
    phone_match = re.search(r"Number:\s*(\d+)", message_text, re.IGNORECASE)
    otp_match = re.search(r"OTP Code:\s*(\d+)", message_text, re.IGNORECASE)

    if not phone_match or not otp_match:
        logger.warning(f"[OTP DEBUG] মেসেজে 'Number:' বা 'OTP Code:' লেবেল খুঁজে পাওয়া যায়নি।")
        return

    phone_number_from_msg = phone_match.group(1)
    otp_code = otp_match.group(1)
    
    logger.info(f"[OTP DEBUG] নম্বর পাওয়া গেছে: {phone_number_from_msg}, OTP কোড: {otp_code}")

    # নম্বর দিয়ে ইউজার খোঁজা
    user_id = find_user_by_number(phone_number_from_msg)
    
    if user_id:
        logger.info(f"[OTP DEBUG] নম্বরটির জন্য ইউজার পাওয়া গেছে: {user_id}")
        try:
            add_balance(user_id, REWARD_PER_OTP)
            success_message = (f"✅ **OTP Received!**\n\n"
                               f"**নম্বর:** `{phone_number_from_msg}`\n"
                               f"**OTP কোড:** `{otp_code}`\n\n"
                               f"🎉 আপনি **{REWARD_PER_OTP:.2f} টাকা** আয় করেছেন!")
            await context.bot.send_message(chat_id=user_id, text=success_message, parse_mode=ParseMode.MARKDOWN)
            logger.info(f"User {user_id} এর জন্য OTP {otp_code} পাঠানো হয়েছে এবং ব্যালেন্স আপডেট করা হয়েছে।")
        except Exception as e:
            logger.error(f"OTP পাঠানোর সময় User ID {user_id} তে ত্রুটি: {e}")
    else:
        logger.warning(f"[OTP DEBUG] নম্বরটির ({phone_number_from_msg}) জন্য ডাটাবেসে কোনো ইউজার পাওয়া যায়নি।")

# --- অ্যাডমিন কমান্ড ---
async def handle_file_upload(update: Update, context: CallbackContext) -> None:
    try:
        country_name = update.message.document.file_name.replace('.txt', '').replace('_', ' ').strip()
        file = await context.bot.get_file(update.message.document.file_id); lines = (await file.download_as_bytearray()).decode('utf-8').splitlines()
        if len(lines) < 3: await update.message.reply_text("❌ ফাইল ফরম্যাট ভুল।"); return
        flag, service_name = lines[0].strip(), lines[1].strip(); numbers = [line.strip() for line in lines[2:] if line.strip()]
        if not service_name or not numbers: await update.message.reply_text("❌ ফাইলে সার্ভিস বা নম্বর পাওয়া যায়নি।"); return
        add_or_update_country(country_name, flag); added_count = add_numbers(country_name, service_name, numbers)
        await update.message.reply_text(f"✅ **সফল!**\n**দেশ:** {flag} {country_name}\n**সার্ভিস:** {service_name}\n**নতুন নম্বর:** {added_count} টি।", parse_mode=ParseMode.MARKDOWN)
    except Exception as e: logger.error(f"ফাইল আপলোড ত্রুটি: {e}"); await update.message.reply_text("❌ ফাইল প্রসেস করতে ত্রুটি হয়েছে।")

async def delete_command(update: Update, context: CallbackContext) -> None:
    groups = get_all_number_groups()
    if not groups: await update.message.reply_text("⚠️ মোছার জন্য কোনো নম্বর গ্রুপ পাওয়া যায়নি।"); return
    keyboard = [[InlineKeyboardButton(f"{g['flag']} {g['country']} - {g['service']} ({g['count']})", callback_data=f"delfile_{g['country']}|{g['service']}")] for g in groups]
    await update.message.reply_text("🗑️ **কোন গ্রুপের নম্বর মুছতে চান?**", reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN)

async def broadcast_command(update: Update, context: CallbackContext) -> None:
    if not context.args: await update.message.reply_text("❌ ব্যবহার: `/broadcast <মেসেজ>`"); return
    message_to_send = " ".join(context.args); user_ids = get_all_user_ids(); sent_count, failed_count = 0, 0
    await update.message.reply_text(f"📢 **ব্রডকাস্ট শুরু হচ্ছে...** মোট ইউজার: {len(user_ids)}", parse_mode=ParseMode.MARKDOWN)
    for user_id in user_ids:
        try: await context.bot.send_message(chat_id=user_id, text=message_to_send, parse_mode=ParseMode.MARKDOWN); sent_count += 1; await asyncio.sleep(0.05)
        except Exception: failed_count += 1
    await update.message.reply_text(f"✅ **ব্রডকাস্ট সম্পন্ন!**\n**সফল:** {sent_count}\n**ব্যর্থ:** {failed_count}", parse_mode=ParseMode.MARKDOWN)

async def users_command(update: Update, context: CallbackContext) -> None:
    count = get_total_user_count(); await update.message.reply_text(f"👥 মোট রেজিস্টার্ড ইউজার: **{count}** জন।", parse_mode=ParseMode.MARKDOWN)

async def stats_command(update: Update, context: CallbackContext) -> None:
    stats = get_number_stats()
    if not stats: await update.message.reply_text("⚠️ কোনো নম্বর অবশিষ্ট নেই।"); return
    message = "📊 **অবশিষ্ট নম্বরের পরিসংখ্যান:**\n\n"; total_remaining = sum(stat['count'] for stat in stats)
    for stat in stats: message += f"{stat['flag']} {stat['country']} - {stat['service']}: **{stat['count']}** টি\n"
    message += f"\n--------------------\n মোট **{total_remaining}** টি নম্বর অবশিষ্ট আছে।"
    await update.message.reply_text(message, parse_mode=ParseMode.MARKDOWN)

async def add_balance_command(update: Update, context: CallbackContext) -> None:
    try:
        if len(context.args) != 2: await update.message.reply_text("❌ ব্যবহার: `/addbalance <user_id> <amount>`"); return
        user_id, amount = int(context.args[0]), float(context.args[1]); add_balance(user_id, amount)
        await update.message.reply_text(f"✅ সফল! ইউজার আইডি `{user_id}`-এর অ্যাকাউন্টে **{amount:.2f}** টাকা যোগ করা হয়েছে।", parse_mode=ParseMode.MARKDOWN)
        await context.bot.send_message(chat_id=user_id, text=f"🎉 অভিনন্দন! আপনার অ্যাকাউন্টে অ্যাডমিন কর্তৃক **{amount:.2f}** টাকা যোগ করা হয়েছে।", parse_mode=ParseMode.MARKDOWN)
    except (ValueError, IndexError): await update.message.reply_text("❌ ফরম্যাট ভুল। ব্যবহার করুন: `/addbalance <user_id> <amount>`")
    except Exception as e: await update.message.reply_text(f"❌ একটি ত্রুটি ঘটেছে: {e}")

async def check_balance_command(update: Update, context: CallbackContext) -> None:
    try:
        if not context.args: await update.message.reply_text("❌ ব্যবহার: `/checkbalance <user_id>`"); return
        user_id_to_check = int(context.args[0]); balance = get_user_balance(user_id_to_check)
        if balance is not None: await update.message.reply_text(f"💰 ইউজার আইডি `{user_id_to_check}` এর বর্তমান ব্যালেন্স: **{balance:.2f}** টাকা।", parse_mode=ParseMode.MARKDOWN)
        else: await update.message.reply_text(f"⚠️ ইউজার আইডি `{user_id_to_check}` ডাটাবেসে পাওয়া যায়নি।")
    except ValueError: await update.message.reply_text("❌ ইউজার আইডি অবশ্যই একটি সংখ্যা হতে হবে।")
    except Exception as e: await update.message.reply_text(f"❌ একটি ত্রুটি ঘটেছে: {e}")

def main() -> None:
    init_db()
    application = Application.builder().token(BOT_TOKEN).build()
    admin_filter = filters.User(user_id=ADMIN_ID)
    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(CallbackQueryHandler(button_callback))
    application.add_handler(MessageHandler(filters.Regex("^🎁 Get Number$"), get_number_handler))
    application.add_handler(MessageHandler(filters.Regex("^👤 Account$"), account_handler))
    application.add_handler(MessageHandler(filters.Regex("^💰 Balance$"), balance_handler))
    application.add_handler(MessageHandler(filters.Regex("^💵 Withdraw$"), withdraw_handler))
    application.add_handler(MessageHandler(filters.Chat(chat_id=OTP_GROUP_ID) & filters.TEXT & ~filters.COMMAND, handle_otp_message))
    application.add_handler(MessageHandler(filters.Document.TXT & admin_filter, handle_file_upload))
    application.add_handler(CommandHandler("delete", delete_command, filters=admin_filter))
    application.add_handler(CommandHandler("broadcast", broadcast_command, filters=admin_filter))
    application.add_handler(CommandHandler("users", users_command, filters=admin_filter))
    application.add_handler(CommandHandler("stats", stats_command, filters=admin_filter))
    application.add_handler(CommandHandler("addbalance", add_balance_command, filters=admin_filter))
    application.add_handler(CommandHandler("checkbalance", check_balance_command, filters=admin_filter))
    print("বট চালু হচ্ছে...")
    application.run_polling()

if __name__ == '__main__':
    main()
# main.py

import logging
import time
import sqlite3
import asyncio
import re
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler, filters,
    CallbackContext, CallbackQueryHandler, ConversationHandler
)
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden

# --- কনফিগারেশন ---
BOT_TOKEN = "8468174734:AAGzPOG8PUks2D81hgFyQTUysiS564KZqho"
ADMIN_ID = 7304865708
CHANNEL_ID = -1002722996826
GROUP_ID = -1002757543570 # ইউজারদের জয়েন করার গ্রুপ
OTP_GROUP_ID = -1002757543570 # যে গ্রুপ থেকে OTP ডিটেক্ট করা হবে
OTP_GROUP_LINK = "https://t.me/+KiL1tOUzzLE2NzE1"
DB_NAME = "numbers_bot.db"
COOLDOWN_SECONDS = 10

# --- নতুন কনফিগারেশন ---
USD_TO_BDT_RATE = 118.00
OTP_CREDIT_USD = 0.005
WITHDRAWAL_THRESHOLD_BDT = 50.0

# --- লগিং সেটআপ ---
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

# --- Conversation Handler স্টেটস ---
ASKING_PAYMENT_INFO = 1

# --- ডাটাবেস ফাংশন ---

def init_db():
    conn = sqlite3.connect(DB_NAME, check_same_thread=False)
    cursor = conn.cursor()
    cursor.execute('CREATE TABLE IF NOT EXISTS countries (name TEXT PRIMARY KEY, flag TEXT NOT NULL)')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS numbers (
            id INTEGER PRIMARY KEY AUTOINCREMENT, phone_number TEXT NOT NULL, country TEXT NOT NULL,
            service TEXT NOT NULL, is_used BOOLEAN NOT NULL DEFAULT 0, assigned_to_user_id INTEGER,
            otp_code TEXT, message_id INTEGER, chat_id INTEGER,
            FOREIGN KEY (country) REFERENCES countries(name), UNIQUE(phone_number, country, service)
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY, balance_usd REAL NOT NULL DEFAULT 0.0, payment_info TEXT
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS withdrawals (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, amount_bdt REAL NOT NULL,
            payment_info TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            request_timestamp TEXT NOT NULL, FOREIGN KEY (user_id) REFERENCES users(user_id)
        )
    ''')
    # নতুন সেটিংস টেবিল
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS bot_settings (
            key TEXT PRIMARY KEY, value INTEGER
        )
    ''')
    # ডিফল্ট অ্যালার্ট লেভেল সেট করা
    cursor.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('last_stock_alert_level', 0)")
    conn.commit()
    conn.close()

# --- সেটিংস ফাংশন (নতুন) ---
def get_setting(key):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM bot_settings WHERE key = ?", (key,))
    result = cursor.fetchone()
    conn.close()
    return result[0] if result else 0

def update_setting(key, value):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("INSERT OR REPLACE INTO bot_settings (key, value) VALUES (?, ?)", (key, value))
    conn.commit()
    conn.close()

# --- অন্যান্য ডাটাবেস ফাংশন (অপরিবর্তিত) ---
def add_user_to_db(user_id):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
    conn.commit()
    conn.close()

def get_all_user_ids():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT user_id FROM users")
    return [row[0] for row in cursor.fetchall()]

def get_total_user_count():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(user_id) FROM users")
    return cursor.fetchone()[0]

def get_number_stats():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('''
        SELECT T2.flag, T1.country, T1.service, COUNT(T1.id)
        FROM numbers T1 JOIN countries T2 ON T1.country = T2.name
        WHERE T1.is_used = 0 GROUP BY T1.country, T1.service
        ORDER BY T1.country, T1.service
    ''')
    return [{"flag": row[0], "country": row[1], "service": row[2], "count": row[3]} for row in cursor.fetchall()]

def add_or_update_country(name, flag="🌍"):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("INSERT OR REPLACE INTO countries (name, flag) VALUES (?, ?)", (name, flag))
    conn.commit()
    conn.close()

def get_available_number_count():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(id) FROM numbers WHERE is_used = 0")
    count = cursor.fetchone()[0]
    conn.close()
    return count

def add_numbers(country_name, service_name, numbers):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    added_count = 0
    for number in numbers:
        number = number.strip()
        if number:
            try:
                cursor.execute("INSERT INTO numbers (phone_number, country, service) VALUES (?, ?, ?)", (number, country_name, service_name))
                added_count += 1
            except sqlite3.IntegrityError: pass
    conn.commit()
    conn.close()
    
    # স্টক অ্যালার্ট লেভেল আপডেট করা
    total_stock = get_available_number_count()
    new_alert_level = (total_stock // 100) * 100
    update_setting('last_stock_alert_level', new_alert_level)
    logger.info(f"নতুন স্টক {total_stock}। অ্যালার্ট লেভেল সেট করা হয়েছে: {new_alert_level}")
    
    return added_count

def get_all_number_groups():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('''
        SELECT T2.name, T2.flag, T1.service, COUNT(T1.id)
        FROM numbers T1 JOIN countries T2 ON T1.country = T2.name
        GROUP BY T1.country, T1.service ORDER BY T1.country, T1.service
    ''')
    return [{"country": row[0], "flag": row[1], "service": row[2], "count": row[3]} for row in cursor.fetchall()]

def delete_numbers_by_group(country, service):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM numbers WHERE country = ? AND service = ?", (country, service))
    deleted_count = cursor.rowcount
    conn.commit()
    conn.close()
    return deleted_count

def get_all_services():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT DISTINCT service FROM numbers WHERE is_used = 0")
    return [row[0] for row in cursor.fetchall()]

def get_countries_for_service(service_name):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('''
        SELECT DISTINCT T1.name, T1.flag FROM countries T1 JOIN numbers T2 ON T1.name = T2.country 
        WHERE T2.service = ? AND T2.is_used = 0 ORDER BY T1.name ASC
    ''', (service_name,))
    return [{"name": row[0], "flag": row[1]} for row in cursor.fetchall()]

def get_available_number(country, service, user_id):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT id, phone_number FROM numbers WHERE country = ? AND service = ? AND is_used = 0 LIMIT 1", (country, service))
    result = cursor.fetchone()
    if result:
        number_id, phone_number = result
        cursor.execute("UPDATE numbers SET is_used = 1, assigned_to_user_id = ? WHERE id = ?", (user_id, number_id))
        conn.commit()
        conn.close()
        # নম্বর দেওয়ার পরপরই স্টক চেক করা
        asyncio.create_task(check_and_send_stock_alert(Application.builder().token(BOT_TOKEN).build()))
        return phone_number
    conn.close()
    return None

# বাকি ডাটাবেস ফাংশনগুলো অপরিবর্তিত থাকবে...
def store_message_details_for_number(phone_number, chat_id, message_id):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("UPDATE numbers SET chat_id = ?, message_id = ? WHERE phone_number = ? AND is_used = 1", (chat_id, message_id, phone_number))
    conn.commit()
    conn.close()
def find_number_by_phone(phone_number):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    # নম্বরটি সম্পূর্ণ বা আংশিক মিললেও যেন কাজ করে
    cursor.execute("SELECT assigned_to_user_id, chat_id, message_id, country, service, otp_code FROM numbers WHERE ? LIKE '%' || phone_number || '%' AND is_used = 1", (phone_number,))
    result = cursor.fetchone()
    conn.close()
    if result and not result[5]:
        return {"user_id": result[0], "chat_id": result[1], "message_id": result[2], "country": result[3], "service": result[4]}
    return None
def update_otp_and_balance(phone_number, otp_code, user_id, credit_amount_usd):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("UPDATE numbers SET otp_code = ? WHERE ? LIKE '%' || phone_number || '%'", (otp_code, phone_number))
    cursor.execute("UPDATE users SET balance_usd = balance_usd + ? WHERE user_id = ?", (credit_amount_usd, user_id))
    conn.commit()
    conn.close()
def get_user_balance(user_id):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT balance_usd FROM users WHERE user_id = ?", (user_id,))
    result = cursor.fetchone()
    conn.close()
    return result[0] if result else 0.0
def create_withdrawal_request(user_id, amount_bdt, payment_info):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute("INSERT INTO withdrawals (user_id, amount_bdt, payment_info, request_timestamp) VALUES (?, ?, ?, ?)",
                   (user_id, amount_bdt, payment_info, timestamp))
    amount_usd_to_deduct = amount_bdt / USD_TO_BDT_RATE
    cursor.execute("UPDATE users SET balance_usd = balance_usd - ?, payment_info = ? WHERE user_id = ?",
                   (amount_usd_to_deduct, payment_info, user_id))
    conn.commit()
    conn.close()
def get_pending_withdrawals():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT id, user_id, amount_bdt, payment_info FROM withdrawals WHERE status = 'pending'")
    return cursor.fetchall()
def update_withdrawal_status(withdrawal_id, status):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("UPDATE withdrawals SET status = ? WHERE id = ?", (status, withdrawal_id))
    conn.commit()
    cursor.execute("SELECT user_id FROM withdrawals WHERE id = ?", (withdrawal_id,))
    result = cursor.fetchone()
    conn.close()
    return result[0] if result else None

# --- স্টক অ্যালার্ট ফাংশন (নতুন লজিক) ---
async def check_and_send_stock_alert(app: Application):
    current_count = get_available_number_count()
    last_alert_level = get_setting('last_stock_alert_level')

    if current_count < last_alert_level:
        message = f"🟢 বর্তমানে অবশিষ্ট নাম্বার সংখ্যা {current_count} 🔄"
        logger.info(f"স্টক অ্যালার্ট ট্রিগার হয়েছে! বর্তমান সংখ্যা: {current_count}, শেষ অ্যালার্ট লেভেল ছিল: {last_alert_level}")
        
        # অ্যাডমিনকে মেসেজ পাঠানো
        try:
            await app.bot.send_message(chat_id=ADMIN_ID, text=f"🔔 **স্টক অ্যালার্ট!**\n\n{message}", parse_mode=ParseMode.MARKDOWN)
        except Exception as e:
            logger.error(f"অ্যাডমিনকে স্টক অ্যালার্ট পাঠাতে ত্রুটি: {e}")

        # সকল ইউজারকে মেসেজ পাঠানো
        user_ids = get_all_user_ids()
        for user_id in user_ids:
            try:
                await app.bot.send_message(chat_id=user_id, text=message)
                await asyncio.sleep(0.1)
            except (Forbidden, BadRequest):
                pass
        
        # পরবর্তী অ্যালার্ট লেভেল সেট করা
        new_alert_level = (current_count // 100) * 100
        update_setting('last_stock_alert_level', new_alert_level)
        logger.info(f"নতুন অ্যালার্ট লেভেল সেট করা হয়েছে: {new_alert_level}")

# --- বট হ্যান্ডলার এবং অন্যান্য ফাংশন (কিছু পরিবর্তন সহ) ---
user_cooldowns = {}
async def is_user_member(user_id: int, context: CallbackContext) -> bool:
    try:
        channel_member = await context.bot.get_chat_member(chat_id=CHANNEL_ID, user_id=user_id)
        if channel_member.status in ['left', 'kicked']: return False
        group_member = await context.bot.get_chat_member(chat_id=GROUP_ID, user_id=user_id)
        if group_member.status in ['left', 'kicked']: return False
        return True
    except (BadRequest, Forbidden): return False
    except Exception as e:
        logger.error(f"সদস্যপদ পরীক্ষা করার সময় ত্রুটি: {e}")
        return False
async def start_command(update: Update, context: CallbackContext) -> None:
    user = update.effective_user
    add_user_to_db(user.id)
    if not await is_user_member(user.id, context):
        try:
            channel_info = await context.bot.get_chat(CHANNEL_ID)
            group_info = await context.bot.get_chat(GROUP_ID)
            keyboard = [[InlineKeyboardButton("🔗 Join Channel", url=channel_info.invite_link or f"https://t.me/{channel_info.username}")],[InlineKeyboardButton("🔗 Join Group", url=group_info.invite_link or f"https://t.me/{group_info.username}")],[InlineKeyboardButton("✅ Verify", callback_data="verify_join")]]
            await update.message.reply_text("❌ বটটি ব্যবহার করতে আমাদের চ্যানেল ও গ্রুপে যোগ দিন এবং 'Verify' বাটনে ক্লিক করুন।", reply_markup=InlineKeyboardMarkup(keyboard))
        except Exception:
            await update.message.reply_text("বট সেটআপে সমস্যা হয়েছে। অ্যাডমিনের সাথে যোগাযোগ করুন।")
        return
    await show_service_menu(update, context)
async def show_service_menu(update: Update, context: CallbackContext, message_id_to_edit=None):
    services = get_all_services()
    message_text = "✅ ভেরিফিকেশন সফল!\n\n🔧 অনুগ্রহ করে আপনার প্রয়োজনীয় সার্ভিসটি নির্বাচন করুন:"
    if not services:
        message_text = "দুঃখিত, এই মুহূর্তে কোনো সার্ভিস উপলব্ধ নেই 😥"
    
    keyboard_buttons = [[InlineKeyboardButton(f"🔹 {service} 🔹", callback_data=f"service_{service}")] for service in services]
    keyboard_buttons.append([
        InlineKeyboardButton("💰 Balance", callback_data="show_balance"),
        InlineKeyboardButton("💵 Withdraw", callback_data="start_withdraw")
    ])
    reply_markup = InlineKeyboardMarkup(keyboard_buttons)

    target_message = update.callback_query.message if update.callback_query else update.message
    if message_id_to_edit:
        try:
            await context.bot.edit_message_text(chat_id=target_message.chat_id, message_id=message_id_to_edit, text=message_text, reply_markup=reply_markup)
        except BadRequest: pass
    else:
        await target_message.reply_text(message_text, reply_markup=reply_markup)

# ... (show_country_menu_for_service, button_callback, ইত্যাদি আগের মতই থাকবে, শুধুমাত্র getnum এর মধ্যে থেকে স্টক অ্যালার্ট কলটি সরিয়ে দিয়েছি কারণ এটি এখন get_available_number থেকে কল হবে)
async def show_country_menu_for_service(update: Update, context: CallbackContext, service_name: str):
    countries = get_countries_for_service(service_name)
    if not countries:
        await update.callback_query.answer("এই সার্ভিসের জন্য কোনো দেশের নম্বর নেই।", show_alert=True)
        return

    keyboard = [[InlineKeyboardButton(f"{c['flag']} {c['name']}", callback_data=f"getnum_{c['name']}")] for c in countries]
    keyboard.append([InlineKeyboardButton("« Go Back", callback_data="back_services")])
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.callback_query.message.edit_text(f"আপনি '{service_name}' নির্বাচন করেছেন।\n\n🌍 এবার আপনার দেশ নির্বাচন করুন:", reply_markup=reply_markup)

async def button_callback(update: Update, context: CallbackContext) -> None:
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    
    parts = query.data.split('_', 1)
    action = parts[0]
    value = parts[1] if len(parts) > 1 else None

    if action == "verify":
        if await is_user_member(user_id, context):
            await show_service_menu(update, context, query.message.message_id)
        else:
            await query.message.reply_text("❌ আপনি এখনও যোগ দেননি 😥 যোগ দিয়ে আবার 'Verify' করুন 🟢")
    
    elif action == "back":
        await show_service_menu(update, context, query.message.message_id)

    elif action == "service":
        context.user_data['selected_service'] = value
        await show_country_menu_for_service(update, context, value)

    elif action == "getnum":
        current_time = time.time()
        if user_id in user_cooldowns and current_time - user_cooldowns[user_id] < COOLDOWN_SECONDS:
            await query.answer(f"⏳ অনুগ্রহ করে {COOLDOWN_SECONDS} সেকেন্ড অপেক্ষা করুন।", show_alert=True)
            return
        
        country_name = value
        service_name = context.user_data.get('selected_service')
        if not service_name:
            await query.message.edit_text("❌ একটি সমস্যা হয়েছে। অনুগ্রহ করে 처음 থেকে শুরু করুন। /start")
            return
            
        phone_number = get_available_number(country_name, service_name, user_id)
        if phone_number:
            user_cooldowns[user_id] = current_time
            message_text = (
                f"🎉 আপনার '{service_name}' সার্ভিসের জন্য {country_name} এর নম্বর:\n\n"
                f"📞 `{phone_number}`\n\n"
                f"*(নম্বরে ক্লিক করলে কপি হয়ে যাবে)*\n\n"
                f"⏳ Wait For Code 🔄\n\n"
                f"OTP পেতে গ্রুপে নজর রাখুন:\n{OTP_GROUP_LINK}"
            )
            keyboard = [[InlineKeyboardButton("« Go Back", callback_data=f"service_{service_name}")]]
            sent_message = await query.message.edit_text(text=message_text, parse_mode=ParseMode.MARKDOWN, reply_markup=InlineKeyboardMarkup(keyboard))
            store_message_details_for_number(phone_number, sent_message.chat.id, sent_message.message_id)
        else:
            await query.message.edit_text(f"দুঃখিত, '{service_name}' এর জন্য {country_name} এর কোনো নম্বর উপলব্ধ নেই।")
    
    # ... বাকি callback handler অপরিবর্তিত ...
    elif action == "show": # "show_balance"
        await balance_command(update, context, from_callback=True)

    elif action == "start": # "start_withdraw"
        await withdraw_command(update, context, from_callback=True)

    elif action == "delfile":
        country, service = value.rsplit('|', 1)
        keyboard = [[InlineKeyboardButton("✅ Yes, Delete", callback_data=f"delconfirm_{value}"), InlineKeyboardButton("❌ Cancel", callback_data="delcancel")]]
        await query.message.edit_text(f"⚠️ আপনি কি সত্যিই '{country} - {service}' গ্রুপের সব নম্বর মুছে ফেলতে চান?", reply_markup=InlineKeyboardMarkup(keyboard))
    
    elif action == "delconfirm":
        country, service = value.rsplit('|', 1)
        deleted_count = delete_numbers_by_group(country, service)
        await query.message.edit_text(f"✅ সফল! '{country} - {service}' গ্রুপ থেকে {deleted_count} টি নম্বর মুছে ফেলা হয়েছে।")

    elif action == "delcancel":
        await query.message.edit_text("❌ মোছার প্রক্রিয়া বাতিল করা হয়েছে।")
        
    elif action == "withdraw": # withdraw_confirm_{id} or withdraw_reject_{id}
        status, withdrawal_id = value.split('|')
        user_id_to_notify = update_withdrawal_status(int(withdrawal_id), status)
        if user_id_to_notify:
            message_to_user = f"✅ আপনার উইথড্রয়াল রিকোয়েস্ট অ্যাডমিন দ্বারা '{status}' করা হয়েছে।"
            try:
                await context.bot.send_message(chat_id=user_id_to_notify, text=message_to_user)
            except (Forbidden, BadRequest):
                pass
        await query.message.edit_text(f"✅ উইথড্রয়াল #{withdrawal_id} সফলভাবে '{status}' করা হয়েছে।")


async def otp_detector(update: Update, context: CallbackContext) -> None:
    message_text = update.message.text
    phone_match = re.search(r'(\+\d[\d\s-]{8,})', message_text)
    if not phone_match: return

    phone_number_raw = phone_match.group(1)
    # নম্বরের মধ্যে থাকা স্পেস, হাইফেন ইত্যাদি বাদ দেওয়া
    cleaned_phone_number = re.sub(r'[\s-]', '', phone_number_raw)

    otp_match = re.search(r'(?:otp|code|is:|is|код|কোড)[\s:]*(\b\d{4,8}\b)', message_text, re.IGNORECASE)
    if not otp_match: return
    
    otp_code = otp_match.group(1)
    
    number_info = find_number_by_phone(cleaned_phone_number)
    if number_info:
        update_otp_and_balance(cleaned_phone_number, otp_code, number_info['user_id'], OTP_CREDIT_USD)
        
        try:
            new_text = (
                f"🎉 আপনার '{number_info['service']}' সার্ভিসের জন্য {number_info['country']} এর নম্বর:\n\n"
                f"📞 `{cleaned_phone_number}`\n\n"
                f"✅ **OTP: `{otp_code}`**\n\n"
                f"💰 আপনার অ্যাকাউন্টে ${OTP_CREDIT_USD:.4f} (৳{(OTP_CREDIT_USD*USD_TO_BDT_RATE):.2f}) যোগ করা হয়েছে!"
            )
            await context.bot.edit_message_text(
                chat_id=number_info['chat_id'], message_id=number_info['message_id'],
                text=new_text, parse_mode=ParseMode.MARKDOWN
            )
        except BadRequest:
            logger.warning(f"Message ID {number_info['message_id']} এডিট করা যায়নি।")
        except Exception as e:
            logger.error(f"OTP মেসেজ এডিট করার সময় ত্রুটি: {e}")

# ... (বাকি সকল ইউজার ও অ্যাডমিন কমান্ড অপরিবর্তিত থাকবে)
async def balance_command(update: Update, context: CallbackContext, from_callback=False):
    user_id = update.effective_user.id
    balance_usd = get_user_balance(user_id)
    balance_bdt = balance_usd * USD_TO_BDT_RATE
    message_text = (f"💰 **আপনার বর্তমান ব্যালেন্স**\n\n"
                    f"💵 USD: `${balance_usd:.4f}`\n"
                    f"💴 BDT: `৳{balance_bdt:.2f}`")
    target = query.message if from_callback and (query := update.callback_query) else update.message
    if from_callback:
        await target.edit_text(message_text, parse_mode=ParseMode.MARKDOWN, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("« Go Back", callback_data="back_services")]]))
    else:
        await target.reply_text(message_text, parse_mode=ParseMode.MARKDOWN)
async def withdraw_command(update: Update, context: CallbackContext, from_callback=False):
    user_id = update.effective_user.id
    balance_bdt = get_user_balance(user_id) * USD_TO_BDT_RATE
    target = query.message if from_callback and (query := update.callback_query) else update.message
    if balance_bdt < WITHDRAWAL_THRESHOLD_BDT:
        message = f"❌ দুঃখিত! উইথড্র করার জন্য আপনার অ্যাকাউন্টে সর্বনিম্ন **৳{WITHDRAWAL_THRESHOLD_BDT:.2f}** থাকা প্রয়োজন।\n\nআপনার বর্তমান ব্যালেন্স: `৳{balance_bdt:.2f}`"
        if from_callback: await target.edit_text(message, parse_mode=ParseMode.MARKDOWN, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("« Go Back", callback_data="back_services")]]))
        else: await target.reply_text(message, parse_mode=ParseMode.MARKDOWN)
        return ConversationHandler.END
    await target.reply_text(f"আপনার বর্তমান ব্যালেন্স: `৳{balance_bdt:.2f}`\n\n"
                           "দয়া করে আপনার পেমেন্ট নম্বরটি (যেমন: বিকাশ, নগদ) পাঠান।\n\n"
                           "'/cancel' লিখে বাতিল করুন।", parse_mode=ParseMode.MARKDOWN)
    return ASKING_PAYMENT_INFO
async def receive_payment_info(update: Update, context: CallbackContext) -> int:
    user_id = update.effective_user.id
    payment_info = update.message.text
    balance_bdt = get_user_balance(user_id) * USD_TO_BDT_RATE
    create_withdrawal_request(user_id, balance_bdt, payment_info)
    await update.message.reply_text(f"✅ আপনার উইথড্রয়াল রিকোয়েস্ট সফলভাবে জমা হয়েছে!\n\n"
                                   f"Amount: `৳{balance_bdt:.2f}`\n"
                                   f"Payment Info: `{payment_info}`\n\n"
                                   "অ্যাডমিন আপনার রিকোয়েস্ট রিভিউ করে পেমেন্ট সম্পন্ন করবেন। ধন্যবাদ!")
    try:
        admin_message = (f"🔔 নতুন উইথড্রয়াল রিকোয়েস্ট!\n\n"
                         f"User ID: `{user_id}`\n"
                         f"User: @{update.effective_user.username or 'N/A'}\n"
                         f"Amount: `৳{balance_bdt:.2f}`\n"
                         f"Info: `{payment_info}`\n\n"
                         "দেখার জন্য /pending_withdrawals ব্যবহার করুন।")
        await context.bot.send_message(chat_id=ADMIN_ID, text=admin_message, parse_mode=ParseMode.MARKDOWN)
    except Exception as e:
        logger.error(f"অ্যাডমিনকে উইথড্রয়াল নোটিফিকেশন পাঠাতে ত্রুটি: {e}")
    return ConversationHandler.END
async def cancel_withdrawal(update: Update, context: CallbackContext) -> int:
    await update.message.reply_text("উইথড্রয়াল প্রক্রিয়া বাতিল করা হয়েছে।")
    return ConversationHandler.END
async def handle_file_upload(update: Update, context: CallbackContext) -> None:
    try:
        country_name = update.message.document.file_name.replace('.txt', '').replace('_', ' ').strip()
        file = await context.bot.get_file(update.message.document.file_id)
        lines = (await file.download_as_bytearray()).decode('utf-8').splitlines()
        if len(lines) < 3:
            await update.message.reply_text("❌ ফাইল ফরম্যাট ভুল।")
            return
        flag, service_name = lines[0].strip(), lines[1].strip()
        numbers = [line.strip() for line in lines[2:] if line.strip()]
        if not service_name or not numbers:
            await update.message.reply_text("❌ ফাইলে সার্ভিস বা নম্বর পাওয়া যায়নি।")
            return
        add_or_update_country(country_name, flag)
        added_count = add_numbers(country_name, service_name, numbers)
        await update.message.reply_text(f"✅ সফল!\nদেশ: {flag} {country_name}\nসার্ভিস: {service_name}\nনতুন নম্বর যোগ হয়েছে: {added_count} টি।")
    except Exception as e:
        logger.error(f"ফাইল আপলোড ত্রুটি: {e}")
        await update.message.reply_text("❌ ফাইল প্রসেস করতে ত্রুটি হয়েছে।")
async def delete_command(update: Update, context: CallbackContext) -> None:
    groups = get_all_number_groups()
    if not groups: await update.message.reply_text("⚠️ মোছার জন্য কোনো নম্বর গ্রুপ পাওয়া যায়নি।"); return
    keyboard = [[InlineKeyboardButton(f"{g['flag']} {g['country']} - {g['service']} ({g['count']})", callback_data=f"delfile_{g['country']}|{g['service']}")] for g in groups]
    await update.message.reply_text("🗑️ আপনি কোন গ্রুপের সমস্ত নম্বর মুছতে চান?", reply_markup=InlineKeyboardMarkup(keyboard))
async def broadcast_command(update: Update, context: CallbackContext) -> None:
    if not context.args: await update.message.reply_text("❌ ব্যবহার: /broadcast <মেসেজ>"); return
    message_to_send = " ".join(context.args)
    user_ids = get_all_user_ids()
    sent_count, failed_count = 0, 0
    await update.message.reply_text(f"📢 ব্রডকাস্ট শুরু হচ্ছে... মোট ইউজার: {len(user_ids)}")
    for user_id in user_ids:
        try:
            await context.bot.send_message(chat_id=user_id, text=message_to_send); sent_count += 1; await asyncio.sleep(0.1)
        except (BadRequest, Forbidden): failed_count += 1
        except Exception as e: failed_count += 1; logger.error(f"ব্রডকাস্ট ত্রুটি User ID {user_id}: {e}")
    await update.message.reply_text(f"✅ ব্রডকাস্ট সম্পন্ন!\nসফল: {sent_count}\nব্যর্থ: {failed_count}")
async def users_command(update: Update, context: CallbackContext) -> None:
    await update.message.reply_text(f"👥 মোট রেজিস্টার্ড ইউজার: **{get_total_user_count()}** জন।", parse_mode=ParseMode.MARKDOWN)
async def stats_command(update: Update, context: CallbackContext) -> None:
    stats = get_number_stats()
    if not stats: await update.message.reply_text("⚠️ কোনো নম্বর অবশিষ্ট নেই।"); return
    message = "📊 **অবশিষ্ট নম্বরের পরিসংখ্যান:**\n\n"
    total = sum(s['count'] for s in stats)
    for stat in stats: message += f"{stat['flag']} {stat['country']} - {stat['service']}: **{stat['count']}** টি\n"
    message += f"\n--------------------\n মোট **{total}** টি নম্বর অবশিষ্ট আছে।"
    await update.message.reply_text(message, parse_mode=ParseMode.MARKDOWN)
async def pending_withdrawals_command(update: Update, context: CallbackContext) -> None:
    requests = get_pending_withdrawals()
    if not requests: await update.message.reply_text("✅ কোনো পেন্ডিং উইথড্রয়াল রিকোয়েস্ট নেই।"); return
    await update.message.reply_text("🔔 **পেন্ডিং উইথড্রয়াল রিকোয়েস্টসমূহ:**")
    for req_id, user_id, amount_bdt, payment_info in requests:
        try:
            user = await context.bot.get_chat(user_id)
            message = (f"🆔 **ID: {req_id}**\n"
                       f"👤 User: @{user.username or 'N/A'} (`{user_id}`)\n"
                       f"💰 Amount: `৳{amount_bdt:.2f}`\n"
                       f"📞 Info: `{payment_info}`")
            keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("✅ Confirm", callback_data=f"withdraw_confirmed|{req_id}"), InlineKeyboardButton("❌ Reject", callback_data=f"withdraw_rejected|{req_id}")]])
            await update.message.reply_text(message, parse_mode=ParseMode.MARKDOWN, reply_markup=keyboard)
        except Exception as e:
            logger.error(f"পেন্ডিং রিকোয়েস্ট দেখাতে গিয়ে User ID {user_id} এর জন্য ত্রুটি: {e}")

def main() -> None:
    init_db()
    application = Application.builder().token(BOT_TOKEN).build()
    
    admin_filter = filters.User(user_id=ADMIN_ID)
    
    withdraw_handler = ConversationHandler(
        entry_points=[CommandHandler("withdraw", withdraw_command), CallbackQueryHandler(withdraw_command, pattern='^start_withdraw$')],
        states={ASKING_PAYMENT_INFO: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_payment_info)]},
        fallbacks=[CommandHandler("cancel", cancel_withdrawal)],
    )

    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(CommandHandler("balance", balance_command))
    application.add_handler(withdraw_handler)
    application.add_handler(CallbackQueryHandler(button_callback))
    application.add_handler(MessageHandler(filters.Chat(OTP_GROUP_ID) & filters.TEXT & ~filters.COMMAND, otp_detector))

    application.add_handler(MessageHandler(filters.Document.TXT & admin_filter, handle_file_upload))
    application.add_handler(CommandHandler("delete", delete_command, filters=admin_filter))
    application.add_handler(CommandHandler("broadcast", broadcast_command, filters=admin_filter))
    application.add_handler(CommandHandler("users", users_command, filters=admin_filter))
    application.add_handler(CommandHandler("stats", stats_command, filters=admin_filter))
    application.add_handler(CommandHandler("pending_withdrawals", pending_withdrawals_command, filters=admin_filter))

    print("বট চালু হচ্ছে...")
    application.run_polling()

if __name__ == '__main__':
    main()
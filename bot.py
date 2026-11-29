import os
import re
import sys
import subprocess
import telebot
from telebot import types

# ==================== CONFIG ====================
HOSTER_TOKEN = "9260618964:AAFNQyRl21UCzTo_xLVBxJpcECxpJJ6TwBY" # <--- PUT YOUR BOT TOKEN HERE
ADMIN_ID = 6566026385
CREDIT = "@ZYELEO"

bot = telebot.TeleBot(HOSTER_TOKEN)
WORK_DIR = "hosted_scripts"
os.makedirs(WORK_DIR, exist_ok=True)

# Track running processes
# format: { "bot.py": subprocess.Popen }
RUNNING_PROCESSES = {}

# ==================== UI MENUS ====================
def get_main_menu():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("📊 Bot Status", callback_data="status"),
        types.InlineKeyboardButton("🔄 Refresh", callback_data="status")
    )
    return markup

def get_bot_menu(filename):
    markup = types.InlineKeyboardMarkup(row_width=3)
    markup.add(
        types.InlineKeyboardButton("📄 Logs", callback_data=f"logs_{filename}"),
        types.InlineKeyboardButton("🔄 Restart", callback_data=f"restart_{filename}"),
        types.InlineKeyboardButton("🛑 Stop", callback_data=f"stop_{filename}")
    )
    markup.add(types.InlineKeyboardButton("🔙 Back to Menu", callback_data="status"))
    return markup

# ==================== HELPERS ====================
def build_status_text():
    if not RUNNING_PROCESSES:
        return "🤖 **Hoster Panel**\n\nNo bots are currently hosted.\nSend me a `.py` file to start!", get_main_menu()
    
    text = "🤖 **Hoster Panel - Active Bots**\n\n"
    markup = types.InlineKeyboardMarkup(row_width=1)
    
    for name, proc in list(RUNNING_PROCESSES.items()):
        is_alive = proc.poll() is None
        status_icon = "🟢 ALIVE" if is_alive else "🔴 STOPPED"
        
        text += f"📄 `{name}`\n"
        text += f"└ Status: {status_icon}\n"
        text += f"└ PID: `{proc.pid}`\n\n"
        
        # Add button to manage this specific bot
        markup.add(types.InlineKeyboardButton(f"⚙️ Manage {name}", callback_data=f"manage_{name}"))
        
    markup.add(types.InlineKeyboardButton("🔄 Refresh Status", callback_data="status"))
    return text, markup

# ==================== BOT COMMANDS ====================
@bot.message_handler(commands=['start'])
def start(message):
    if message.from_user.id != ADMIN_ID: return
    text, markup = build_status_text()
    bot.reply_to(message, text, reply_markup=markup, parse_mode='Markdown')

@bot.message_handler(content_types=['document'])
def handle_document(message):
    if message.from_user.id != ADMIN_ID: return
    
    doc = message.document
    if not doc.file_name.endswith('.py'):
        bot.reply_to(message, "❌ Please send a `.py` file.")
        return
        
    file_name = doc.file_name
    msg = bot.reply_to(message, f"⏳ Downloading `{file_name}`...", parse_mode='Markdown')
    
    try:
        file_info = bot.get_file(doc.file_id)
        downloaded = bot.download_file(file_info.file_path)
        
        file_path = os.path.join(WORK_DIR, file_name)
        with open(file_path, 'wb') as f:
            f.write(downloaded)
            
        bot.edit_message_text(f"✅ Downloaded `{file_name}`.\n🔍 Scanning for dependencies...", msg.chat.id, msg.message_id, parse_mode='Markdown')
        
        # Auto-detect imports
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            code = f.read()
            
        imports = re.findall(r'^(?:import|from)\s+([a-zA-Z0-9_]+)', code, re.MULTILINE)
        builtin_modules = {'os', 'sys', 'time', 're', 'json', 'math', 'random', 'threading', 'asyncio', 'subprocess', 'io', 'base64', 'hashlib', 'datetime', 'urllib', 'socket', 'typing', 'shutil', 'zipfile'}
        
        to_install = set()
        for imp in imports:
            if imp not in builtin_modules:
                if imp == 'telebot': to_install.add('pyTelegramBotAPI')
                elif imp == 'Crypto': to_install.add('pycryptodome')
                elif imp == 'cv2': to_install.add('opencv-python')
                elif imp == 'bs4': to_install.add('beautifulsoup4')
                else: to_install.add(imp)
                
        if to_install:
            bot.edit_message_text(f"📦 Installing dependencies: `{', '.join(to_install)}`...", msg.chat.id, msg.message_id, parse_mode='Markdown')
            subprocess.run([sys.executable, "-m", "pip", "install"] + list(to_install), capture_output=True)
            
        bot.edit_message_text(f"🚀 Starting `{file_name}`...", msg.chat.id, msg.message_id, parse_mode='Markdown')
        
        # Start the script
        log_file = os.path.join(WORK_DIR, f"{file_name}.log")
        with open(log_file, 'w') as f:
            process = subprocess.Popen([sys.executable, file_path], stdout=f, stderr=subprocess.STDOUT)
            
        RUNNING_PROCESSES[file_name] = process
        
        text, markup = build_status_text()
        bot.edit_message_text(
            f"✅ **Successfully Hosted!**\n\n" + text,
            msg.chat.id, msg.message_id, reply_markup=markup, parse_mode='Markdown'
        )
        
    except Exception as e:
        bot.edit_message_text(f"❌ Error: {e}", msg.chat.id, msg.message_id)

# ==================== CALLBACKS ====================
@bot.callback_query_handler(func=lambda call: True)
def callback_handler(call):
    if call.from_user.id != ADMIN_ID: return
    
    data = call.data
    
    if data == "status":
        text, markup = build_status_text()
        bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=markup, parse_mode='Markdown')
        
    elif data.startswith("manage_"):
        filename = data.replace("manage_", "")
        if filename in RUNNING_PROCESSES:
            proc = RUNNING_PROCESSES[filename]
            is_alive = proc.poll() is None
            status = "🟢 Running" if is_alive else "🔴 Stopped"
            
            text = (
                f"⚙️ **Manage Bot: `{filename}`**\n\n"
                f"Status: {status}\n"
                f"PID: `{proc.pid}`\n\n"
                "Select an action below:"
            )
            bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=get_bot_menu(filename), parse_mode='Markdown')
        else:
            bot.answer_callback_query(call.id, "❌ Bot not found.", show_alert=True)
            text, markup = build_status_text()
            bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=markup, parse_mode='Markdown')

    elif data.startswith("logs_"):
        filename = data.replace("logs_", "")
        log_path = os.path.join(WORK_DIR, f"{filename}.log")
        if os.path.exists(log_path):
            with open(log_path, 'r', encoding='utf-8', errors='ignore') as f:
                logs = f.readlines()[-15:] # Last 15 lines
            log_text = "".join(logs)
            # Escape markdown
            log_text = log_text.replace("_", "\\_").replace("*", "\\*").replace("`", "\\`")
            
            # Send as a new message so it doesn't break the menu
            bot.send_message(call.message.chat.id, f"📄 **Logs for `{filename}`:**\n```\n{log_text}\n```", parse_mode='Markdown')
            bot.answer_callback_query(call.id, "Logs sent!")
        else:
            bot.answer_callback_query(call.id, "❌ No logs found.", show_alert=True)

    elif data.startswith("restart_"):
        filename = data.replace("restart_", "")
        if filename in RUNNING_PROCESSES:
            proc = RUNNING_PROCESSES[filename]
            if proc.poll() is None:
                proc.terminate() # Stop it
                
            # Restart
            file_path = os.path.join(WORK_DIR, filename)
            log_file = os.path.join(WORK_DIR, f"{filename}.log")
            with open(log_file, 'a') as f:
                f.write("\n\n--- BOT RESTARTED BY ADMIN ---\n\n")
                new_proc = subprocess.Popen([sys.executable, file_path], stdout=f, stderr=subprocess.STDOUT)
                
            RUNNING_PROCESSES[filename] = new_proc
            bot.answer_callback_query(call.id, f"✅ {filename} restarted!")
            
            # Refresh manage menu
            text = (
                f"⚙️ **Manage Bot: `{filename}`**\n\n"
                f"Status: 🟢 Running\n"
                f"PID: `{new_proc.pid}`\n\n"
                "Select an action below:"
            )
            bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=get_bot_menu(filename), parse_mode='Markdown')
        else:
            bot.answer_callback_query(call.id, "❌ Bot not found.", show_alert=True)

    elif data.startswith("stop_"):
        filename = data.replace("stop_", "")
        if filename in RUNNING_PROCESSES:
            proc = RUNNING_PROCESSES[filename]
            if proc.poll() is None:
                proc.terminate()
            del RUNNING_PROCESSES[filename]
            bot.answer_callback_query(call.id, f"🛑 {filename} stopped and removed!")
            
            # Refresh main menu
            text, markup = build_status_text()
            bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=markup, parse_mode='Markdown')
        else:
            bot.answer_callback_query(call.id, "❌ Bot not found.", show_alert=True)

if __name__ == "__main__":
    print("Starting Hoster Bot...")
    bot.infinity_polling()
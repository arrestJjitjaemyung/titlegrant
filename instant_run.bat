@echo off
set DISCORD_TOKEN=[]
set ADMIN_ID=[]
set GUILD_ID=[]
set CLEAN_CHANNEL_IDS=1563641656929034270
set GAME_PACKAGE=com.aniplex.resu
set ADB_SERIAL=emulator-5554
set LAUNCH_DELAY=60
set WEB_INVITE=1
set WEB_TERMS_URL=/terms
set WEB_PRIVACY_URL=/privacy
set SLOW_NOTICE_SEC=25
set AUTO_SETUP=0
cd /d %~dp0 
python bot.py
pause
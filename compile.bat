@echo off
cd /d "%~dp0"
uv run --system-certs --no-project --python 3.11 --with numpy --with zstandard --with customtkinter --with pyinstaller pyinstaller --onefile --windowed --noconfirm --log-level WARN --collect-data customtkinter --add-binary "%~dp0wirehair.dll;." --specpath build cimbarsend.py

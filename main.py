"""
main.py — точка входа. Именно этот файл запускается командой `python main.py`
и именно его PyInstaller превращает в SCDownloader.exe.
"""
from app.ui import App

if __name__ == "__main__":
    App().mainloop()  # mainloop() — бесконечный цикл обработки событий окна (клики, ввод…)

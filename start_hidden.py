import sys
import os
import ctypes

# 隐藏控制台窗口（Windows）
if os.name == 'nt':
    try:
        console = ctypes.windll.user32.GetConsoleWindow()
        if console:
            ctypes.windll.user32.ShowWindow(console, 0)  # SW_HIDE
    except Exception as e:
        pass  # 忽略隐藏控制台失败

# 设置工作目录
os.chdir(r'E:\Test_project\test')
sys.path.insert(0, r'E:\Test_project\test')

# 运行主程序
if __name__ == "__main__":
    exec(open('main.py', encoding='utf-8').read())

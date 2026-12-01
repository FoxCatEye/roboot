import sys
import os

# 设置工作目录
os.chdir(r'E:\Test_project\test')
sys.path.insert(0, r'E:\Test_project\test')

from PySide6.QtWidgets import QApplication, QLabel, QWidget

def test_gui():
    app = QApplication(sys.argv)
    
    label = QLabel("测试GUI")
    label.setWindowTitle("测试窗口")
    label.resize(300, 200)
    label.show()
    
    print("GUI窗口已创建", flush=True)
    app.exec()

if __name__ == "__main__":
    test_gui()
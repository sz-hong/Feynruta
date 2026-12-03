"""PyInstaller 打包用的進入點（等同 python -m client.main）。"""
import sys

from client.main import main

if __name__ == "__main__":
    sys.exit(main())

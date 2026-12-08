"""Interactive local-only enrollment for the Sound Library backend."""
import getpass
import os
import sys
from pathlib import Path


def main():
    if not sys.stdin.isatty():
        sys.exit('请从交互式终端运行；不接受命令行参数或管道中的 Key。')
    folder = Path.home() / '.config' / 'sound-library'
    dest = folder / 'deepseek.key'
    if dest.exists():
        sys.exit('已有网页专用凭据，本次没有覆盖。')
    secret = getpass.getpass('请粘贴 DeepSeek API Key，再按回车（不回显）：').strip()
    if not secret or not secret.isascii() or any(not 33 <= ord(c) <= 126 for c in secret):
        sys.exit('输入为空或包含无效字符，未保存。')
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(dest, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), 'w') as f:
        f.write(secret)
    print('已保存到当前用户私有凭据文件，未发起 API 调用。')


if __name__ == '__main__':
    main()

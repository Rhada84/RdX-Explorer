#!/bin/bash
# RdX Explorer - extrai zip, 7z, rar, tar... (port para dArkOS / R36S)

DIR="$(cd "$(dirname "$0")" && pwd)/RdXExplorer"
cd "$DIR" || exit 1
chmod +x "$DIR/bin/7zz" 2>/dev/null

# limpa a tela do console antes de abrir
printf "\033c" > /dev/tty1 2>/dev/null

/usr/bin/python3 "$DIR/explorer.py" >> "$DIR/log.txt" 2>&1

printf "\033c" > /dev/tty1 2>/dev/null

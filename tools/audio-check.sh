#!/usr/bin/env bash
# Quick check of the analog audio path: lists cards, unmutes PCM and plays a
# 1 second 440 Hz tone through the onboard headphone jack.
set -euo pipefail

echo "== 声卡列表 =="
aplay -l || true

echo
echo "== ALSA 默认设备 =="
aplay -L 2>/dev/null | grep -A2 '^default' || true

echo
echo "== 取消静音并设置 PCM 音量 =="
amixer -c Headphones sset 'PCM' 100% unmute 2>/dev/null || \
    echo "（没有 Headphones 声卡或 PCM 控件，跳过）"

echo
echo "== 播放 440Hz 测试音（板载耳机口）=="
speaker-test -t sine -f 440 -c 2 -l 1 -D plughw:CARD=Headphones,DEV=0 || {
    echo "测试失败，尝试默认设备…"
    speaker-test -t sine -f 440 -c 2 -l 1
}

echo
echo "如果耳机无声:"
echo "  1. 确认已插入 3.5mm 耳机/音箱，且不是 HDMI 输出"
echo "  2. 检查 /etc/asound.conf 是否指向 Headphones"
echo "  3. 运行 sudo python3 tools/diagnose.py 查看声卡信息"

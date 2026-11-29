# 树莓派 3B 触摸音乐播放器

把闲置的 Raspberry Pi 3B + 一块 3.5 英寸 480×320 SPI 触摸屏（ILI9486 + XPT2046）
做成一台"插 U 盘就能放歌"的桌面播放器：板载 3.5mm 耳机口输出，全触摸操作，
无桌面、无网络、无键盘鼠标。

```
U 盘 ──► 自动只读挂载 ──► 目录浏览 ──► mpv 解码 ──► 板载耳机口
                              ▲
                    480×320 触摸界面（framebuffer + XPT2046）
```

## 功能

- **即插即用**：轮询 40pin 上的 U 盘，自动挂载（FAT32 / exFAT / NTFS / ext4），
  拔出后自动卸载并停止播放；U 盘始终以 **只读** 方式挂载，不会写坏。
- **目录浏览**：文件夹优先排序，音轨按 `track2 < track10` 自然排序；
  只读取当前屏幕可见条目的标签，几千首歌的 U 盘也能秒开。
- **标签显示**：读取 ID3 / Vorbis / MP4 / FLAC 标签（`mutagen`），
  没有标签时从 `01 - 歌手 - 歌名.mp3` 文件名推断；结果缓存到本地。
- **播放控制**：播放/暂停、上一首/下一首、拖动进度、音量、随机播放、
  列表循环/单曲循环；由 `mpv` 负责解码，格式覆盖 mp3 / flac / wav / ogg /
  opus / m4a / aac / ape / wv / dsf 等。
- **中文界面**：自动使用文泉驿正黑 / Noto CJK 字体，480×320 布局专为触摸设计，
  大按钮、可拖动列表、状态提示（Toast）。
- **触摸校准**：三点仿射校准，自动处理 X/Y 交换、旋转、缩放；
  校准数据保存在 `/var/lib/rpi-touch-player/touch.json`。
- **系统操作**：设置页可重新扫描 U 盘、校准触摸、关机、重启（二次确认）。
- **开箱即用的部署**：`install.sh` 安装依赖、编译显示 overlay、写入
  `config.txt`、配置 ALSA 默认输出为板载耳机口、安装并启用 systemd 服务。
- **可打包成镜像**：附带 pi-gen stage、Docker/原生构建脚本和 GitHub Actions，
  产出可直接刷写的 `.img.xz`（见 [image/README.md](image/README.md)）。

## 界面预览

列表页（正在播放的曲目高亮，底部是传输控制）：

![列表页](preview/library.png)

正在播放：

![正在播放](preview/now_playing.png)

设置页：

![设置](preview/settings.png)

存储设备根目录：

![存储设备](preview/root.png)

> 预览图由 `tools/preview.py` 在电脑上直接渲染，和屏幕上看到的一致。

## 硬件

| 部件 | 说明 |
| --- | --- |
| 树莓派 | 3B / 3B+（也兼容 2B、4B；3B 足够） |
| 屏幕 | 3.5" 480×320 SPI TFT，**ILI9486** 控制器 + **XPT2046/ADS7846** 电阻触摸，直接插满 40pin（Waveshare "3.5inch RPi LCD (A)" 及其兼容板） |
| 存储 | 8GB 以上 TF 卡（系统 + 程序约 1.2GB） |
| 音频 | 板载 3.5mm 耳机口，接有源音箱或耳机 |
| U 盘 | FAT32 / exFAT / NTFS 均可 |

这块屏幕的典型引脚（本项目 overlay 采用的就是这组）：

| 信号 | GPIO / 引脚 |
| --- | --- |
| LCD SPI | SPI0 MOSI/MISO/SCLK + CE0（GPIO8） |
| LCD DC | GPIO25 |
| LCD RESET | GPIO27 |
| 触摸 SPI | SPI0 CE1（GPIO7） |
| 触摸 PENIRQ | GPIO17 |

> 如果你的板子是 ILI9488 / ST7796 / 其他引脚定义，需要改
> `overlays/waveshare35a-overlay.dts` 里的 `compatible` 或 GPIO 编号后重新
> 编译，具体见「显示排错」。

## 系统要求

- **Raspberry Pi OS Lite（Bookworm 或 Bullseye，32 位推荐）**。
  本项目不依赖 X11 / Wayland，直接写 framebuffer，所以 Lite 版最合适。
- 需要 root 权限运行（挂载 U 盘、关机、写 framebuffer）。systemd 服务已经
  以 root 启动。
- 桌面版也能跑，但要注意桌面/合成器可能也会占用 framebuffer；建议 Lite。

> 本项目是运行在 Raspberry Pi OS 之上的**应用层播放器**，不是可烧录的系统镜像：
> 先用 Raspberry Pi Imager 装好系统、配置好 Wi-Fi/SSH（可选），再执行下面的安装脚本。
> 需要 Python 3.9+（Bullseye 自带 3.9，Bookworm 自带 3.11）。

## 安装

把整个目录拷到树莓派上（U 盘、`scp`、`git clone` 都行），然后：

```bash
cd rpi-touch-player
sudo bash install.sh
sudo reboot
```

安装脚本会做这些事：

1. `apt` 安装 `python3-pil`、`python3-mutagen`、`python3-numpy`、`mpv`、
   `alsa-utils`、`fonts-wqy-zenhei`、`device-tree-compiler`、`exfatprogs`、
   `ntfs-3g` 等；
2. 把程序复制到 `/opt/rpi-touch-player`；
3. 用 `dtc` 把 `overlays/waveshare35a-overlay.dts` 编译成
   `/boot/firmware/overlays/waveshare35a.dtbo`；
4. 备份并修改 `config.txt`：加入 `dtparam=audio=on`、`dtoverlay=waveshare35a`，
   并注释掉会与屏幕抢 CS 的 `dtparam=spi=on`；
5. 安装 `/etc/rpi-touch-player.conf`（已存在则保留，`--force` 覆盖）；
6. 如果检测到 `Headphones` 声卡，写入 `/etc/asound.conf` 把 ALSA 默认输出
   指到板载耳机口；
7. 安装并启用 `rpi-touch-player.service`。

常用参数：

```bash
sudo bash install.sh --overlay waveshare35a   # 指定 overlay 名称
sudo bash install.sh --no-apt                 # 跳过 apt
sudo bash install.sh --no-boot-config         # 不动 config.txt
sudo bash install.sh --force                  # 覆盖配置/重新编译 overlay
```

安装完 **必须重启**，让 overlay 生效。重启后屏幕会显示存储设备页面；
如果还没有校准数据，程序会**自动进入触摸校准向导**（evdev 触摸时），
按三个十字点一下即可。

## 打包成可刷写的 `.img` 镜像

本项目也可以用官方 `pi-gen` 打成一张"刷完即用"的 TF 卡镜像（Raspberry Pi OS Lite
+ 播放器 + 依赖 + overlay + 服务全部预装）：

```bash
# 方式 1：GitHub Actions（无需本地 Linux）
#   推送到 GitHub → Actions → Build Raspberry Pi image → Run workflow
#   下载 artifact，用 Raspberry Pi Imager「使用自定义镜像」刷写

# 方式 2：本地 Docker / WSL2（Windows 需在 WSL2 里执行；需要 qemu-user-static，>=20GB 空闲）
bash image/build-image.sh --docker

# 方式 3：在树莓派上原生构建
sudo bash image/build-image.sh --native
```

产物在 `dist/*.img.xz`（约 700MB，刷入后约 2.5GB，建议 8GB+ 卡）。
默认账号 `pi`，密码构建时指定（默认 `raspberry`，请登录后修改），时区
`Asia/Shanghai`；SSH 默认关闭（boot 分区放 `ssh` 空文件即可开启）。

完整的构建参数、耗时、Docker/WSL 配置和排错见
**[image/README.md](image/README.md)**。

## 使用

- **插 U 盘**：2 秒内自动挂载，提示"已挂载 XXX"，并进入 U 盘根目录。
- **浏览**：点文件夹进入，点左上角 `‹` 返回；上下拖动列表滚动。
- **播放**：点任意歌曲，从该曲开始播放当前文件夹的曲目（最多
  `playlist_limit` 首）；点底部大按钮暂停/继续。
- **进度**：点或拖动进度条跳转；时间显示在两侧。
- **音量**：点右上角喇叭/百分比进入设置，拖动音量条（也可点任意位置）。
- **随机 / 循环**：底部左右两个胶囊按钮，循环顺序为 关闭 → 列表循环 →
  单曲循环。
- **设置**：右上角菜单图标。可重新扫描 U 盘、校准触摸、关机、重启，
  关机/重启需要连点两次确认。
- **拔 U 盘**：自动停止播放并卸载；如果正在播放该 U 盘上的歌，会先停止再卸载。

## 配置

配置文件：`/etc/rpi-touch-player.conf`（完整示例见 `config.example.ini`）。
修改后 `sudo systemctl restart rpi-touch-player` 生效。所有选项都可以用
`RPI_PLAYER_<大写选项名>` 环境变量临时覆盖。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `fb_device` | `/dev/fb1` | fbtft 创建的 framebuffer |
| `width` / `height` | `480` / `320` | 界面分辨率，必须与 fb 实际分辨率一致 |
| `max_fps` | `8` | 刷新上限；SPI 屏建议 6~10 |
| `font_regular` / `font_bold` | 空 | 留空自动查找中文字体 |
| `touch_backend` | `auto` | `auto` / `evdev` / `spidev` / `none` |
| `touch_device` | 空 | 留空自动查找 `/dev/input/eventN` |
| `touch_spi_bus` / `_cs` | `0` / `1` | 仅 spidev 后端 |
| `touch_spi_threshold` | `200` | spidev 后端按下判定阈值 |
| `touch_calibration` | 空 | 校准文件路径 |
| `auto_calibrate` | `yes` | 没有校准数据时自动进入向导；触摸异常可设为 `no` |
| `ao` | `alsa` | 音频后端，桌面版 PulseAudio 可改 `pulse` |
| `audio_device` | `auto` | 例如 `alsa/plughw:CARD=Headphones,DEV=0` |
| `initial_volume` | `70` | 启动音量 0–100 |
| `playlist_limit` | `1000` | 单目录最多曲目数 |
| `mount_root` | `/media` | U 盘挂载根目录 |
| `mount_options` | `ro,nosuid,nodev,noexec` | 只读挂载参数 |
| `scan_extensions` | `mp3,flac,...` | 识别为音乐的扩展名 |
| `usb_poll_interval` | `2.0` | U 盘轮询间隔（秒） |
| `state_dir` | `/var/lib/rpi-touch-player` | 校准数据、mpv socket |
| `cache_dir` | `/var/cache/rpi-touch-player` | 标签缓存、mpv 日志 |

示例：把界面刷新降到 6fps、启动音量 50：

```ini
[display]
max_fps = 6

[audio]
initial_volume = 50
```

### 换成 HDMI 输出

板载耳机口只是默认值。想走 HDMI：

```bash
sudo mv /etc/asound.conf /etc/asound.conf.disabled
```

然后编辑配置：

```ini
[audio]
audio_device = alsa/plughw:CARD=HDMI,DEV=0
```

`aplay -L` 可以看到实际可用的 `CARD=...` 名称。若同时保留
`/etc/asound.conf`，把里面的 `Headphones` 改成对应 HDMI 声卡即可。

## 触摸校准

屏幕的方向、X/Y 是否交换、缩放比例因板而异，所以第一次使用（或换屏后）
需要校准。使用 evdev 触摸时，**没有校准数据会自动进入校准向导**；
也可以随时从菜单进入：

1. 点右上角菜单 → **校准触摸**；
2. 依次点击三个十字中心（左上、右上、左下）；
3. 程序用三个点解出仿射变换（可同时处理旋转、翻转、缩放），
   保存到 `/var/lib/rpi-touch-player/touch.json`；
4. 若点位太近或结果异常，会提示失败并保留原校准。

校准后如果发现边缘偏差 1~2mm，可以重新校准；电阻屏本身精度有限，
建议用指尖而不是指甲点击。

## 显示排错

屏幕不亮、白屏、花屏是最常见的安装问题，按顺序检查：

```bash
ls /dev/fb*
dmesg | grep -iE 'fbtft|ili9486|ads7846|spi'
lsmod | grep -E 'fb_ili9486|fbtft|ads7846'
cat /boot/firmware/config.txt | tail -20
```

1. **没有 `/dev/fb1`**
   - 确认 `/boot/firmware/overlays/waveshare35a.dtbo` 存在；
   - `config.txt` 末尾有 `dtoverlay=waveshare35a`，且没有被
     `[pi4]`、`[cm4]` 之类的过滤器"困住"（本项目会写 `[all]`）；
   - 确认没有同时启用 `dtparam=spi=on`（会和屏幕抢 CE0）；也不要用
     `raspi-config` 再开一次 SPI，否则会重新写入这一行；
   - 重启后看 `dmesg` 是否有 `fb_ili9486` 报错。

2. **分辨率是 320×480（竖屏）**
   说明 overlay 的 `rotate` 没生效。可直接在 `config.txt` 里覆盖参数：

   ```
   dtoverlay=waveshare35a,rotate=90
   ```

   或 `rotate=270` 试另一个方向。程序会拒绝启动并提示分辨率不符，
   `journalctl -u rpi-touch-player -e` 能看到具体信息。

3. **花屏 / 颜色错乱 / 偶发条纹**
   SPI 速度太高或排线接触不良。降低速度：

   ```
   dtoverlay=waveshare35a,speed=8000000
   ```

   也可以在 dts 里把 `spi-max-frequency` 改成 8MHz 后重新编译。
   确保屏幕插紧、没有杜邦线过长。

4. **控制器不是 ILI9486**
   如果屏幕是 ILI9488/ST7796，`compatible` 和初始化序列不同，需要换用
   对应驱动（例如 `ilitek,ili9488` + 对应 fbtft 驱动），否则会白屏或颜色异常。
   购买时确认是 "3.5 inch RPi LCD (A)" 兼容型号最省事。

5. **背光完全不亮**
   部分克隆板的背光由 GPIO18 控制（Waveshare A 版通常常亮）。可在
   `config.txt` 加一行 `gpio=18=op,dh` 打开背光；无效的话按卖家资料确认
   BL 引脚。注意 GPIO18 同时可能是 I2S/PWM 引脚，确认没有其他用途。

6. **屏幕有内核日志/文字覆盖界面**
   程序每次刷新都会整屏重绘，通常会把文字盖掉。若仍有残留，可把内核
   控制台换到别的 VT（`console=tty3`）或直接关闭该 VT 的 fbcon 绑定：
   `sudo sh -c 'echo 0 > /sys/class/vtconsole/vtcon1/bind'`。

## 触摸排错

```bash
cat /proc/bus/input/devices | grep -A6 -i touch
sudo python3 /opt/rpi-touch-player/tools/diagnose.py
```

- 有 `ADS7846 Touchscreen` 设备：程序会自动用 evdev 后端。
- 没有设备：检查 overlay 里的 `ads7846` 节点、`interrupts = <17 2>`、
  `pendown-gpio` 是否与板子一致（有的克隆板 IRQ 不是 GPIO17）；
  改 dts 后重新编译。
- 触摸能点但位置整体偏移：先校准。校准数据损坏时删掉
  `/var/lib/rpi-touch-player/touch.json` 重启即可回到默认映射。
- 某些板子的 PENIRQ 没接：可把 `touch_backend` 设为 `spidev` 做轮询后备，
  但它与屏幕共用 SPI 总线，可能引起轻微闪烁，且需要系统里有
  `spidev0.1` 节点（通常需要保留 `dtparam=spi=on`，这会与屏幕 CE0 冲突，
  所以**不推荐**；优先修好 ads7846）。

## 音频排错

```bash
bash /opt/rpi-touch-player/tools/audio-check.sh
aplay -l
aplay -L | grep -i headphone
sudo python3 /opt/rpi-touch-player/tools/diagnose.py
tail -50 /var/cache/rpi-touch-player/mpv.log
```

- 没有声音但进度条在走：多半是输出设备选错。确认 `/etc/asound.conf`
  指向 `CARD=Headphones`，或把 `audio_device` 显式写成
  `alsa/plughw:CARD=Headphones,DEV=0`。
- `amixer -c Headphones sget PCM` 显示 `[off]`：`install.sh` 已尝试解除
  静音；也可以手动 `amixer -c Headphones sset PCM 100% unmute`。
- 只有一边声道/杂音：检查耳机插头是否插到底；Pi 3B 的板载模拟输出底噪
  较大，属正常现象，接有源音箱会好很多。
- 桌面版若启用了 PulseAudio，把 `ao` 改成 `pulse` 试试。

## U 盘排错

```bash
lsblk -o NAME,PATH,TYPE,FSTYPE,LABEL,MOUNTPOINT,TRAN,RM,SIZE
mount | grep /media
```

- 只识别到 `/dev/sda` 没有分区：说明 U 盘没有分区表（superfloppy），
  程序支持直接挂载整盘文件系统。
- exFAT/NTFS 挂载失败：确认 `exfatprogs`、`ntfs-3g` 已安装。
- U 盘是只读挂载的，程序不会写入；如果 U 盘本身有坏块导致读取错误，
  界面会显示"读取失败"。
- 一个 U 盘有多个分区时，会分别挂载到 `/media/<卷标>`，在"存储设备"
  页面各自显示。

## 中文显示

界面需要 CJK 字体。`install.sh` 会装 `fonts-wqy-zenhei`；如果手动部署：

```bash
sudo apt install fonts-wqy-zenhei
fc-list :lang=zh | head
```

也可以在配置里指定字体文件：

```ini
[fonts]
font_regular = /usr/share/fonts/truetype/wqy/wqy-zenhei.ttc
font_bold = /usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc
```

## 性能与限制

- 480×320 RGB565 一整帧约 300KB，16MHz SPI 下写入约 80–150ms，
  所以界面按 8fps 设计：只改状态时重绘，进度条每 0.4 秒刷新。
  觉得卡可把 `max_fps` 降到 6，或把 overlay 速度提到 24–32MHz（可能花屏）。
- 单目录曲目数上限 `playlist_limit`（默认 1000），避免超大文件夹让
  mpv 载入过慢。
- 不显示专辑封面（只读文本标签），不做播放列表编辑、蓝牙、网络电台。
- 界面固定为 480×320 横屏；换其他分辨率需要调整 `app/ui.py` 的布局常量。

## 项目结构

```
rpi-touch-player/
├── app/
│   ├── main.py          启动入口、日志、信号
│   ├── app.py           状态机、主循环、输入分发
│   ├── ui.py            480×320 界面渲染与点击区域
│   ├── display.py       framebuffer 输出（RGB565/BGRX）
│   ├── touch.py         evdev / spidev 触摸、三点仿射校准
│   ├── player.py        mpv 子进程 + JSON IPC 控制
│   ├── library.py       目录浏览、标签读取与缓存
│   ├── usb.py           U 盘识别、只读挂载/卸载
│   ├── config.py        INI 配置加载
│   └── fonts.py         中文字体查找与缓存
├── overlays/
│   └── waveshare35a-overlay.dts   显示+触摸设备树 overlay
├── config/
│   └── asound.conf      ALSA 默认输出到板载耳机口
├── systemd/
│   └── rpi-touch-player.service
├── tools/
│   ├── preview.py       在电脑上渲染所有界面为 PNG
│   ├── diagnose.py      一键收集环境信息
│   └── audio-check.sh   声卡检查 + 测试音
├── tests/               单元/集成测试（无需树莓派）
├── image/
│   ├── build-image.sh   pi-gen 镜像构建入口（Docker/原生/dry-run）
│   ├── provision-rootfs.sh  在目标 rootfs 内安装程序与配置
│   ├── configure-boot.py    幂等的 config.txt 改写器
│   ├── pi-gen/stage-rpi-touch-player/   pi-gen 自定义 stage
│   └── README.md        镜像构建详细说明
├── .github/workflows/build-image.yml   一键构建镜像的 CI
├── install.sh / uninstall.sh
├── config.example.ini
└── README.md
```

## 开发

在电脑上（需要 Python 3 + Pillow）预览界面，不需要树莓派：

```bash
python3 tools/preview.py --out preview
```

跑单元测试：

```bash
python3 -m unittest discover -s tests -v
```

在树莓派上收集诊断信息：

```bash
sudo python3 /opt/rpi-touch-player/tools/diagnose.py
```

检查镜像构建环境（不真正构建）：

```bash
bash image/build-image.sh --dry-run
```

调试时可以不写屏幕、不接触摸：

```bash
sudo python3 -m app.main --no-display --no-touch --log-level DEBUG
```

> 说明：界面渲染、标签解析、配置解析和触摸校准数学都有单元测试/预览覆盖；
> 显示与触摸驱动部分按标准的 fbtft + ads7846 方式编写，首次上机请按上面的
> 排错章节确认 overlay 与引脚。

## 卸载

```bash
sudo bash uninstall.sh           # 保留配置和缓存
sudo bash uninstall.sh --purge   # 连配置、缓存、校准一起删除
```

卸载脚本会停服务、删除程序、清理 `config.txt` 中的托管配置块；
overlay 文件和 `dtparam=spi=on` 的注释需要手动恢复（脚本会提示）。

## 许可

MIT License，见 [LICENSE](LICENSE)。

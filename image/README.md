# 打包成可刷写的 `.img` 镜像

可以。镜像通过官方 **pi-gen** 构建：以 Raspberry Pi OS Lite (Bookworm, armhf) 为基础，
预装 mpv、中文字体、PIL 等依赖，并预置本播放器、显示 overlay、systemd 服务和 ALSA 配置，
最终产出可用 Raspberry Pi Imager 直接刷写的 `.img.xz`。

> **限制**：生成镜像需要 Linux 内核能力（loop 设备、ext4、armhf chroot）。
> Windows 原生无法完成，请使用下面的路线 A/B/C 之一。
> 本仓库**不附带预构建镜像**（约 700 MB，且本地无法验证启动），
> 但提供了完整、可复现的构建脚本。

产物：`dist/*.img.xz`，约 **650–800 MB**，刷入后占用约 **2.4–2.8 GB**（建议 8 GB 以上 TF 卡）。
构建耗时：GitHub Actions 约 50–90 分钟；本地 Docker 类似；树莓派原生 1–3 小时。

---

## 路线 A：GitHub Actions（推荐，不需要本地 Linux）

仓库已包含 `.github/workflows/build-image.yml`：

1. 把整个项目推送到 GitHub（公开/私有均可）；
2. 打开仓库的 **Actions → Build Raspberry Pi image → Run workflow**；
3. 等待完成（首次约 1 小时），在该次运行页面下载 artifact
   `rpi-touch-player-image`；
4. 解压得到 `*.img.xz`，用 **Raspberry Pi Imager → 使用自定义镜像** 选择它刷写。

工作流不再使用 pi-gen 的 Docker 模式，而是直接安装 `qemu-user-static` 后
运行原生 `pi-gen/build.sh`。这样 chroot 直接使用 runner 的 DNS/网络，避开
GitHub 上 Docker BuildKit 无法解析 `deb.debian.org` 的问题。若你的仓库可以使用
ARM runner（`ubuntu-24.04-arm`），把 `runs-on` 改过去会快很多。

---

## 路线 B：本地 Docker / WSL2

需要：Linux 内核、Docker、`qemu-user-static`、`git`，以及至少 **20 GB** 空闲磁盘。

### Windows（WSL2）

1. 安装 WSL2 + Ubuntu，安装并启动 Docker Desktop，在
   *Settings → Resources → WSL Integration* 中启用该发行版；
2. 在 Ubuntu 终端里：

```bash
sudo apt update
sudo apt install -y git qemu-user-static binfmt-support
cd /mnt/d/Steam/steamapps/common/rpi-touch-player   # 换成你的项目路径
bash image/build-image.sh --docker
```

> 项目路径不能包含空格（pi-gen/debootstrap 的限制）。

### Linux / macOS

```bash
sudo apt install -y git qemu-user-static binfmt-support   # Debian/Ubuntu
bash image/build-image.sh --docker
```

首次运行会克隆 pi-gen 到 `image/.pi-gen`，然后构建。产物在 `dist/`。

---

## 路线 C：在树莓派上原生构建

如果你已经有一台运行 Raspberry Pi OS 的 Pi，并且有 ≥ 20 GB 空闲空间
（SD 卡不够可把工程和 `image/.pi-gen` 放到 USB SSD）：

```bash
sudo apt install -y coreutils quilt parted qemu-user-static debootstrap zerofree \
  zip dosfstools e2fsprogs libcap2-bin grep rsync xz-utils file git curl bc gpg \
  pigz xxd arch-test bmap-tools kmod device-tree-compiler
sudo bash image/build-image.sh --native
```

原生构建不需要 QEMU（同架构），但会占用大量磁盘和数小时。

---

## 构建参数

```bash
bash image/build-image.sh [选项]
```

| 参数 | 说明 |
| --- | --- |
| `--docker` / `--native` | 构建方式；不指定则自动探测 Docker |
| `--release bookworm` | 基础系统，默认 bookworm（armhf）；也支持 bullseye/trixie |
| `--password PASS` | 默认用户 `pi` 的密码，默认 `raspberry`（至少 6 位，仅 `A-Za-z0-9._-`） |
| `--hostname NAME` | 主机名，默认 `rpi-touch-player` |
| `--ssh` | 启用 SSH；默认关闭（可在 boot 分区放 `ssh` 空文件开启） |
| `--pi-gen-dir DIR` | 指定 pi-gen 检出目录 |
| `--output DIR` | 输出目录，默认 `dist/` |
| `--clean` | 删除 `image/.pi-gen/work` 后重新全量构建 |
| `--dry-run` | 只准备 stage/config 并检查，不真正构建 |
| `--dry-run` | 只准备 stage/config 并检查，不真正构建 |

示例：

```bash
bash image/build-image.sh --docker --password MyPlayer2026 --hostname player --ssh
```

---

## 刷写与首次启动

1. 用 Raspberry Pi Imager 选择 `dist/*.img.xz`，刷到 TF 卡；
2. 插到 Pi 3B 上电；
3. 首次启动会自动扩展文件系统（可能重启一次）；
4. 屏幕出现界面，并自动进入**触摸校准**（三个十字点）；
5. 插入 U 盘即可播放。

默认账号 `pi` / 构建时的密码（默认 `raspberry`）。登录后请立刻
`passwd` 修改。SSH 默认关闭；需要时在 boot 分区放一个名为 `ssh` 的空文件，
或重新构建时加 `--ssh`。

时区固定为 `Asia/Shanghai`，主机名默认 `rpi-touch-player`。

---

## 镜像里包含什么

- Raspberry Pi OS Lite Bookworm **armhf**（32 位，兼容 Pi 3B/4B/5，但 5 没有 3.5mm 模拟口）；
- `python3-pil`、`python3-mutagen`、`python3-numpy`、`python3-spidev`、
  `mpv`、`alsa-utils`、`fonts-wqy-zenhei`、`exfatprogs`、`ntfs-3g`、
  `device-tree-compiler`；
- `/opt/rpi-touch-player`（程序、工具、README）；
- `/etc/rpi-touch-player.conf`；
- `/boot/firmware/overlays/waveshare35a.dtbo` 与 `config.txt` 中的托管配置块；
- `/etc/asound.conf`（ALSA 默认输出 = 板载耳机口）；
- 已启用的 `rpi-touch-player.service`（开机自启、崩溃自动重启）。

构建流程（`image/pi-gen/stage-rpi-touch-player`）：

| 文件 | 作用 |
| --- | --- |
| `00-packages` | 安装依赖包 |
| `00-run.sh` | 把项目源码复制进目标 rootfs |
| `00-run-chroot.sh` | 在 chroot 内调用 `image/provision-rootfs.sh` |
| `prerun.sh` | 复制上一 stage 的 rootfs |
| `EXPORT_IMAGE` | 让 pi-gen 为本 stage 导出镜像 |

`provision-rootfs.sh` 负责文件安装、overlay 编译、`config.txt` 修改、
`asound.conf`、systemd 使能，全程不依赖运行中的系统；`configure-boot.py`
是 `config.txt` 的幂等改写器（安装脚本与镜像构建共用）。

---

## 常见问题

**`armhf: not supported on this machine/kernel` / `Exec format error`**
宿主机没有启用 binfmt。安装 `qemu-user-static` 和 `binfmt-support`，然后：

```bash
sudo update-binfmts --enable
ls /proc/sys/fs/binfmt_misc | grep qemu-arm
```

WSL2 中还需要重启 WSL（`wsl --shutdown`）。

**Docker 报 `Cannot connect to the Docker daemon`**
Windows 先启动 Docker Desktop，并确认当前 WSL 发行版启用了 Docker 集成；
或在 WSL 里运行 `docker info` 自检。

**磁盘空间不足**
pi-gen 的 `work/` 会占用数十 GB。确保构建目录在 ext4（不要 NTFS），
清理时用 `--clean` 或手动删除 `image/.pi-gen/work`。

**构建失败**
查看 `image/.pi-gen/work/*/build.log` 和 `image/.pi-gen/deploy/build.log`。
常见原因：网络无法访问 Debian 源、`python3-spidev`/`exfatprogs` 在当前 release 不可用、
路径包含空格。

**镜像启动后黑屏**
与直接安装时相同：检查 `config.txt` 的 `dtoverlay=waveshare35a`、分辨率是否 480×320、
`dtparam=spi=on` 是否被注释。可 SSH 或接 HDMI 键盘运行：

```bash
sudo python3 /opt/rpi-touch-player/tools/diagnose.py
journalctl -u rpi-touch-player -e
```

**想改 Wi-Fi/静态 IP**
镜像不带 Wi-Fi 凭据。可在构建前编辑 `image/.pi-gen/config`，加入
`WPA_ESSID` / `WPA_PASSWORD` 后重新构建；或者用网线 + SSH 登录后
用 `nmtui` / `raspi-config` 配置。播放器本身不需要联网。

**镜像多大 / 支持哪些 Pi**
Bookworm armhf，约 2.5 GB 刷入后。Pi 3B/3B+ 完全支持；Pi 4 可用但板载音频
仍是 Headphones；Pi 5 没有 3.5mm 模拟口，需要改 `audio_device` 走 HDMI/USB 声卡。

# ar9311_artosyn_artlynk-p1 — BetaFPV P1 SKY (Artosyn PROXIMA 9311 / AR9311)

Air unit: quad Cortex-A53, 256 MiB DDR, 128 MiB SPI-NAND, AR8030 baseband on
SDIO (mmc0, reset GPIO23), NT99235 or SC231AI camera, dwc2 USB, no Ethernet PHY.

The same directory builds `ar9311_artosyn_artlynk-p1-aio`, the P1 SKY AIO
(BetaFPV's Matrix 1S AIO P1 HD VTX): this board on a SPI-NOR. See
"P1 SKY AIO" below.

## What the build produces

| | |
|---|---|
| Kernel | mainline 6.18.36 + MissingLynk's open BSP ([ml-kernel](https://github.com/Missing-Lynk/ml-kernel), board `betafpv-vr04-air` = P1_SKY), applied by `general/linux/linux-ext-ml-kernel.mk`; `board/ar9311/openipc.config` adds what the OpenIPC userland needs |
| Kernel image | `uImage.ar9311`: OTRA + LZ4 legacy uImage, the only format the stock U-Boot/SPL boot (`board/ar9311/post-image.sh`) |
| Modules | ml-kernel's out-of-tree Artosyn drivers (`package/ml-kernel-modules`) + `artosyn_drv` (ar8030-transport-tx); in-tree modules pruned to ml-kernel's own set |
| Userland | the Ascent (`hi3516cv6xx_artosyn_caddx-ascent-lite`) set minus everything HiSilicon-only; musl, built by Buildroot for Cortex-A53 |
| Rootfs | `rootfs.cpio.gz` for RAM boot; `rootfs.ubi` for the NAND install: a UBIFS `rootfs` volume and an empty `rootfs_data` overlay (`board/ar9311/ubinize.cfg`) |
| Update image | `P1_SKY_<release>_OpenIPC_<builder sha>.img`: BetaFPV's update format with the stock SPL, vendor partition and U-Boot, and `uImage.ar9311`, `proxima-9311-air.dtb` (flash boot command line) and `rootfs.ubi`; for `sysupgrade` / `ar9311-install.py` (see below). Sizes are checked against the partitions |
| AR8030 firmware | the **Caddx Ascent air** baseband image (`package/ascent-vendor-firmware`, from the Ascent vendor image), not the stock P1 one -- see "Radio link" below |
| Video | waybeam's `ar9311` backend (NT99235 or SC231AI camera through the MissingLynk V4L2 chain, the SC231AI from ml-kernel-patches/0007, H.265 on wave5, into `frame-shm://venc_frames` for `ar8030-transport-tx`), from waybeam_venc's `ar9311` branch, which `package/waybeam/waybeam.mk` pins separately from the cv610 backend |
| Vendor blobs | `package/artlynk-p1-vendor-firmware` extracts them from the stock release its `.mk` pins, `P1_SKY_v2.1.2_20260817_1c34cf1.img` (from `cache/vendor-images/`, downloaded there when missing, or `ARTLYNK_P1_VENDOR_IMG`): the P1 RF power/PA calibration (for the generated `p1_ascent_air.json`), Wave521C codec firmware, NT99235 and SC231AI ISP tuning, stock SPL/U-Boot/DDR firmware for USB boot |

## RAM boot (no flash needed)

```sh
devices/ar9311_artosyn_artlynk-p1/scripts/ar9311-usbboot.py linux
devices/ar9311_artosyn_artlynk-p1/scripts/ar9311-usbboot.py linux --serial /dev/ttyUSB0 --root-password <pw>
```

Board in mask-ROM USB mode (`5343:0200`): a board without NAND lands there
by itself; a board with NAND does when its SPI-NAND CLK line is held to
ground while it powers up (the boot ROM then finds no SPL). Start the script
within ~10 s of power-on. The script patches the stock SPL to
train DDR from a virtual flash in SRAM, re-enters the ROM's USB loader for a
second session into DDR, loads U-Boot, kernel, initramfs and DTB, and
patches U-Boot (skip its USB-upgrade loop, default env with a `bootm` of the
loaded images) so it autoboots -- no UART needed. `--serial` (1152000 baud,
nothing else holding the port) shows the boot log and, with
`--root-password`, claims the fresh system. How and why: see the script's
docstring. Networking: the USB port is a network adapter, board at
192.168.3.104; the computer gets an address by DHCP (192.168.3.30-40, no
router, a host route to the board). RNDIS for Windows, CDC Ethernet (a second
USB configuration) for macOS, Linux and Android phones; see `usb-gadget`.

## NAND install and updates

```sh
S=devices/ar9311_artosyn_artlynk-p1/scripts
$S/ar9311-usbboot.py linux                  # mask ROM -> RAM boot, the NAND untouched
ssh root@192.168.3.104                       # once per RAM boot: set the root password
$S/ar9311-install.py backup ~/p1-backup      # every partition + the whole chip, md5-checked
$S/ar9311-install.py install openipc/output/images/P1_SKY_<release>_OpenIPC_<sha>.img --backup ~/p1-backup
# then power-cycle (without the CLK short)
```

The build's update image, `P1_SKY_<release>_OpenIPC_<builder sha>.img`, is
BetaFPV's own update format (Artosyn "ARTO", `scripts/ar9311-image.py`):
built on the stock image `package/artlynk-p1-vendor-firmware` uses, with its
SPL, vendor partition and signed U-Boot, and this build's kernel, dtb and
rootfs. Its SHA-256 is its own and its RSA signature empty, so the stock
flasher refuses it; `sysupgrade` on the board takes it and BetaFPV's
`P1_SKY_*.img` alike:

```sh
sysupgrade --image=/tmp/P1_SKY_..._OpenIPC_<sha>.img      # OpenIPC, settings carried over
sysupgrade --image=/tmp/P1_SKY_v2.0.5_20260330_a22d901.img --set-password=PASS   # back to stock
```

The flash has two slots, the env/uboot/kernel/dtb/userapp pairs; the stock
SPL boots the one the GPT marks active (attribute bit 47; the GPT lives in
`gpt0` or `gpt1`, whichever the last update wrote,
`openipc-bsel`). `sysupgrade` writes the slot not running and then switches
to it, so the previous firmware stays one `openipc-bsel switch` away. It
refuses an image whose SPL or vendor partition differs from the unit's (both
slots share them: the stock flasher's job), and leaves `factory`, `usr_data`
and `usr_log` alone, so stock comes back with its own settings and pairing.
An OpenIPC image gets the running system's U-Boot variables and its overlay's
passwords, ssh keys, AR8030 pairing and `/etc/default` (`-n`: none of it).
`--set-password` sets root's password on what is flashed; for stock, whose
`/etc/passwd` is on a read-only squashfs, through stock's own
`/usrdata/run_dbg.sh` hook (see the script).

Without SSH: the stock U-Boot's USB upgrade takes these images too. It
checks BetaFPV's RSA signature but does not enforce it, writes the slot not
active (plus all four SPL copies and the GPT) and makes it the active one;
nothing carries over. From a unit running stock (or switched to a slot with
stock in it):

```sh
$S/ar9311-usbburn.py flash P1_SKY_<release>_OpenIPC_<sha>.img --from-stock   # ~7 min upload, then power-cycle
```

Windows: `ar9311-usbburn.py` and `ar9311-usbboot.py` run there too, with
`pip install pyusb pyserial libusb-package` and WinUSB bound once with Zadig
to the device each one talks to (U-Boot's upgrade gadget 1d6b:0100, the
mask ROM 5343:0200; see the scripts' `--help`). `--from-stock` finds the
stock serial gadget's COM port by its USB ID; the console is `--serial COMn`.
`ar9311-usbboot.py` wants a build's `output/images` (`--images`), including
`artlynk-p1/`.

`ar9311-install.py install` checks the backup is this unit's (its `factory`
partition, the unit's RF calibration), uploads the image and runs the board's
`sysupgrade`; it works from a RAM boot and from an installed system.
`ar9311-usbboot.py linux --nand-root` boots the RAM kernel against slot B's
rootfs.

### SinYine F1 TX

SinYine's F1 TX is the P1 SKY's board (byte-identical kernel dtb and vendor
partition, the same AR8030 front-end pin setup) with Artosyn's reference
firmware instead of BetaFPV's, so it runs this build as it is. The build
writes the update image a second time as
`SinYine_F1_TX_99991231_OpenIPC_<sha>.bin` for SinYine's own goggles: on the
goggles' SD card (root directory) it shows up in their firmware update, which
takes `SinYine_F1_TX_<date>_*` files and the newest date (the fourth field)
first, so 99991231 wins over every stock release on the card. That update
checks the image's structure and segment hashes but no signature, writes the
slot not running, and rewrites all four SPL copies with the image's (stale
ones first, then the others one by one, each read back), so the unit ends up
with BetaFPV's SPL. Power-cycle the goggles before a second attempt (they
skip an air unit they have just updated). Afterwards SinYine's goggles cannot
talk to it: it speaks this build's link, not SinYine's.

That image differs from the P1 SKY one only in `/etc/default/ar8030-transport-tx`
(post-image.sh): both RF paths on (no `--rf-path-b-off`; the TX has both PAs
and antennas) and SinYine's stock power top, 25 dBm (stock `pwr_range`
[5, 25], BetaFPV's 22): `--power-levels 300,200,100,25` (25/23/20/14 dBm)
instead of the P1's `150,100,25`, the top level the default. A level saved
from the menu earlier stays while it is still offered (200 mW, now 23 dBm)
until 300 mW is picked. And `--standby-default off`: SinYine's stock firmware
keeps full power while the FC is disarmed, so the 10 dBm low-power mode starts
switched off and only the overheat pause lowers the power, until it is switched
on in the goggles' menu (Drone Settings -> Artosyn -> Low Power When Disarmed).
With it on, a tester's walk with a disarmed FC (no RC link) ran the downlink at
10 dBm. And in
`/lib/firmware/ar8030/ar8030.json`: the uplink
slot in STBC (`tx_mode` 2TX_STBC, `rx_mode` 2T2R_STBC) as SinYine's own
firmware runs it, so the goggles send on both PAs and the TX receives on both
antennas. With the P1's 1TX the goggles drive only RF path A, which on a
tester's SinYine goggles reached the TX ~18 dB below path B; STBC gave
12-16 dB more uplink SNR at range. A unit updated over an older install keeps
its old `ar8030.json` (sysupgrade carries `/lib/firmware/ar8030`): factory
reset after the update, then bind again.

Back to SinYine's firmware: `sysupgrade --image=/tmp/SinYine_F1_TX_<date>_V<x>.bin
--set-password=PASS` on the unit (the stock image's SDK-release product and
its air-unit dtb identify it; the installed SPL stays).

## P1 SKY AIO (`ar9311_artosyn_artlynk-p1-aio`)

BetaFPV's `P1_SKY_AIO_v2.1.2_20260817_1c34cf1.img` shows the same board as
the P1 SKY with a SPI-NOR in place of the SPI-NAND: its dtb differs from the
SKY's only in the flash node and command line; baseband firmware, RF
calibration, ISP tuning and the vendor (DDR) partition are the SKY's (the
codec firmware is a "lowmem" build; this target keeps the SKY's, which the
wave5 driver is run with). romcode, SPL and U-Boot are its own. So the AIO is
a second defconfig in this directory, sharing everything; what the NOR
changes is keyed to it:

| | P1 SKY (NAND) | P1 SKY AIO (NOR) |
|---|---|---|
| Layout | gpt0/gpt1 partitions, slots of 6 MiB kernel, 45 MiB userapp | romcode, spl0/spl1, `gpt` at 0x90000 (the GPT's disk starts there; update images count offsets from it), backup GPT in the chip's last 33 sectors; slots of 3.6 MiB kernel, 8.2 MiB userapp (`board/ar9311/artlynk-p1-aio.dts`) |
| Rootfs | UBIFS in a UBI userapp, per-slot `rootfs_data` volume | squashfs written raw to userapp (`rootfs.squashfs`, post-image.sh from `rootfs.tar`); one jffs2 `rootfs_data` for both slots, in what stock leaves unused behind userapp1 (4 MiB) |
| Slot on the command line | SPL rewrites `ubi.mtd=` (17/18) | SPL rewrites `root=/dev/mtdblockN` (16/17); it also appends its own `mtdparts=artosyn_qspi:...`, which mainline's spi-nor (named `spi0.0`) does not match, so the dtb's partitions stand, numbered as the SPL counts |
| Kernel | ml-kernel's config + `openipc.config` | the same + `board/ar9311/artlynk-p1-aio.config`, which trims it to fit the slot (Image 12.7 -> 7.6 MB, LZ4 3.67 MB of the slot's 3.80 MB; `CONFIG_RELOCATABLE` stays, the SPL loads at 0x200a0000) |
| Update image | `P1_SKY_<release>_OpenIPC_<sha>.img` | `P1_SKY_AIO_<release>_OpenIPC_<sha>.img`, on the AIO stock image (`BR2_PACKAGE_ARTLYNK_P1_VENDOR_FIRMWARE_AIO`, Drive copy from BetaFPV's "Firmware for Matrix 1S AIO P1 HD VTX") |

`sysupgrade`, `S01fwenv` and `openipc-bsel` tell the flashes apart by the
partitions (`gpt` vs `gpt0`); `sysupgrade` refuses an image for the other
flash. On the AIO the overlay is shared, so an OpenIPC upgrade keeps every
setting, as on any OpenIPC NOR camera; `-n` stages an empty settings blob
(`OPENIPC-OVL1`) that `/init` turns into an erased overlay on the first boot.

USB: stock runs the AR9311 as the SKY does, a device (the RNDIS + serial
gadget 1d6b:0101 on dwc2, `dr_mode = "otg"`), and talks to the flight
controller over UART (MSP on ttyS1/ttyS2), never as a USB host; this
kernel's dwc2 is device-only. The board's USB hub (seen on photos) then puts
the FC's VCP and the air unit side by side behind the AIO's one USB-C port
-- an inference, not seen on a unit.

Install, with no serial adapter and no mask-ROM trick, while the unit still
boots stock (done this way on an AIO with stock 2.1.2):

1. `ar9311-usbboot.py linux --via stock-uboot --reboot-ssh` RAM-boots
   OpenIPC through stock's own U-Boot USB loader (below); nothing is written.
2. In that RAM boot, `sysupgrade --no_switch P1_SKY_AIO_..._OpenIPC_<sha>.img`
   writes bank 1 and reads it back; stock in bank 0 stays active.
3. Optional: `ar9311-usbboot.py linux --via stock-uboot --reboot-ssh
   --flash-root` boots the RAM kernel on bank 1's squashfs and the shared
   jffs2 overlay, as the flash boot will have them.
4. `openipc-bsel set 1` (in step 3's boot), or `sysupgrade <img>` again from
   a plain RAM boot (it skips what is already written), makes bank 1
   active. The AIO SPL then takes the GPT copy at the chip's end and boots
   OpenIPC from the NOR.

Updates after that: the goggles' OTA menu (`p1-ota`, which checks the air
unit's flash type first) or `sysupgrade` over SSH write the other bank and
switch to it. Back to stock: `sysupgrade` with BetaFPV's
`P1_SKY_AIO_*.img` (it takes stock images when their loader, romcode and
vendor parts are the unit's), or BetaFPV's USB flasher.

RAM boot, two ways. `--via stock-uboot` (AIO only): stock's SPL trains DDR
and starts its U-Boot as the USB download loader when the boot-request word
0x0a106138 is 3 (`--reboot-ssh` sets it over SSH: stock's
`/etc/fb_reboot 9311`, or `devmem` on OpenIPC), and the script loads kernel, dtb
and initramfs through the loader's memory-write and command ports, after
fingerprinting the loader's code (stock 2.1.2). Both banks keep stock's
U-Boot, so a unit on OpenIPC keeps that loader. The mask-ROM way, as on the
SKY (hold the SPI-NOR's CLK, pin 6, to ground at power-up): the SKY's
patched SPL trains the AIO's DDR, but the U-Boot transfer stalled half-way
on the one unit tried, unexplained so far. In a RAM boot the kernel reads
the NOR (mainline `spi-nor` through `spi-ar9301`) byte for byte as a stock
dump has it.

Hardware-tested on one AIO (stock 2.1.2, hardware V1.3): the stock-uboot
RAM boot, the bank-1 install and switch, flash boots of both banks, an
update from the goggles' OTA menu with a warm reboot, and the air stack
(camera with AE and AWB, wave5, AR8030 link, msposd). Not tried: the stock
goggles' update or `ar9311-usbburn.py flash --aio` with an OpenIPC image,
`sysupgrade` back to stock, the reboot into the loader from OpenIPC. There
is no boot guard, and the way back from a flash boot that hangs is unproven:
the SPL's serial console ('c' at SPL time, untried) or the mask ROM, whose
RAM boot does not get through on the AIO yet.

## Status

Working (hardware-tested, RAM boot):

- boot to OpenIPC login, SSH over the USB RNDIS gadget
- AR8030 bring-up: reset via gpiolib, firmware upload, RTOS (`4152:8031`),
  `ar8030d` + `ar8030-lifecycled` with events, ioctls answered, `ar_net0`
- **pairing and link with a Caddx Ascent ground unit** (`ar8030-pair` on
  both, slot 0 `CONNECT`)
- video: 1080p60 H.265 from the P1 camera over the link to an Ascent ground
  unit (waybeam's `ar9311` backend: auto-exposure, cyclic intra refresh,
  picture controls on `/api/v1/iq`; restarts within a boot stream clean
  video since waybeam 0.86.1)
- air-side latency: camera hand-back to the frame-shm ring 10 ms median,
  12 ms p99 at ~22 Mbit/s (was 29 / 52 ms), with the camera handing frames
  over one frame earlier as well. The CVISP holds a finished frame for
  `depth` frame ticks; `ml-kernel-patches/0003` makes 2 the default
  (3 cost 16.7 ms, 1 tears; measurements in the patch). Since waybeam
  0.90.1 each access unit is copied out of wave5's uncached bitstream
  buffer before it is parsed (66 % -> 4 % CPU)
- sub-frame sync (waybeam 0.93.0 `video0.subFrameSync`, on by default): the
  encoder follows the camera's write 64 lines at a time instead of waiting
  for the whole frame, ~6 ms less (ar8030-transport-tx capture -> write
  start 8.8-9.4 -> 2.5-3.0 ms). `ml-kernel-patches/0004` drives the wave5
  firmware's register-mode sub-frame sync, releasing bands on a schedule
  from the buffer timestamp (no line counter exists on this SoC); `0005`
  lets waybeam pick the CVISP depth per stream (1 with it, 2 without)
- strips (waybeam 0.94.0 `video0.strips`, 2 by default, 0 = off): the frame
  is encoded as horizontal strips on separate wave5 instances, each queued
  as soon as the camera has written it, and joined into one picture of as
  many slices; each slice goes out while the rest is still being encoded.
  P1 -> VRX Pro at ~22 Mbit/s: capture -> ground receiver 28.7 -> 23.4 ms,
  vsync-locked display 47.8 -> 37.5 ms (3/4 strips lower the median
  further, not the displayed latency). Needs sub-frame sync. The seams are
  not bit-exact: a motion vector past a seam reads padding while encoding
  and the other strip while decoding, which a tilt across the seam spreads
  over the picture until the intra refresh passes
- strip overlap (waybeam 0.95.0 `video0.stripOverlap`, 1 by default, 0 =
  off): each strip also encodes one 64-line row past its seam, sliced off
  and dropped, and the loop filter runs across slice edges. Hand-tilted P1:
  pixels off by 8 levels or more ~28k -> 0.3-2.9k a frame, the worst frames
  29 -> 36-43 dB from what the encoders meant; costs the first part +1.4
  ms, the whole picture +1.8 ms
- strip balance (waybeam 0.100.0 `video0.stripBalance`, 0..100, 100 by
  default since 0.101.1; 0 = the bitrate split by lines): the share of the
  quality gap between the strips the bitrate closes, for a seam that does
  not show as a step in sharpness. It moves bits into the strip sent last,
  so it costs latency: bench at 22 Mbit/s, busy bottom, capture -> goggles
  22.4 / 23.6 / 26.2 ms at 0 / 50 / 100; in a flight (11-27) the median
  23.9 / 23.5 / 24.2 ms, while at 0 the strips ran 5-10 QP apart and the
  seam showed plainly. A developer row on the goggles' Drone -> Camera ->
  Video page
- refresh style (waybeam 0.102.0 `video0.refreshStyle`, `auto` by default:
  `scattered` with racing, `classic` otherwise): `rows` drives the intra refresh through wave5's per-picture
  custom map (`ml-kernel-patches/0013`) instead of the firmware's band of
  intra rows. Refreshed CTUs are coded 6 QP finer, the rest 1 QP coarser,
  with constrained intra prediction, over the resilience preset's heal
  window (racing 9 pictures, endurance 30, both strips in step). Bench,
  flight footage, 12 Mbit/s: a refreshed block loses 2.5 % of its detail
  instead of 10.5 % (the visible "wave"), and a decoder that joined late is
  clean after 15-19 pictures instead of 69 in the top strip (live: 7-10
  against 45-56). `scattered` spreads the CTUs over the picture. In a flight
  (12-02, racing) a refreshed block lost 0.5-1.5 % of its detail with
  `scattered`, spread out, against 1.4-2.6 % in a band with `rows` and
  5-9.5 % with `classic`; a decoder that joined late was clean after a
  median of 39 pictures (`rows` 15.5, `classic` ~78). The pilot picked
  `scattered`. A developer row on the goggles' Drone -> Camera -> Video page
- focus mode below 3 Mbit/s (tx `-F 3000`, waybeam 0.103.0 `fpv.roi*`), as
  on the Ascent: the same centre band, as QP offsets per 32-pixel column in
  the refresh map (`ml-kernel-patches/0014`). wave5's rate control does not
  make up for the offsets, so waybeam shifts them until their bits average
  out (`roiQp -20`: edges +14, ring +4, centre -6) and trims the bitrate
  while focus is on. Bench, flight footage, `scattered`: 63 / 31 / 20 %
  more detail in the centre at 1 / 2 / 3 Mbit/s. Live, it settled within
  ~3 s at 2.00 +- 0.02 Mbit/s against a 2 Mbit/s target. Needs a map
  refresh style, so racing (refresh style `auto`). On by default; a
  developer switch on the goggles' Drone -> Camera -> Video page (Focus
  Mode) turns it off (`fpv.roiQp` 0, saved) and on again (-20)
- bind button and status LED; msposd OSD forwarding with the SoC temperature

- `S65ar8030-transport-tx stop`/`restart`: lifecycled and ar8030d are
  waited for before `rmmod`, the module load waits for the old RTOS SDIO
  card to go after the gpiolib reset, and the link is back ~18 s later
  with the persisted peer
- PI bitrate controller (`ar8030-transport-tx -C pi -n 500 -D 4`: 500 kbps
  -> ~22 Mbit/s at MCS 12, link-side delay 8-14 ms), stock link policy
  (`--link-policy 2`), RF path B off (`--rf-path-b-off`)
- frame-rate stages (waybeam 0.101.0 `video0.fpsDivisor`, driven by the
  tx's `-D 4`): where the link cannot carry the 500 kbps floor, waybeam
  encodes every 2nd, then every 4th camera frame, each the size it has at
  60 fps: 250 kbps at 30 fps, 125 at 15. Bench, 5 MHz and the lowest MCS
  (471 kbps): settled at 15 fps, ~260 kbps, ~60 ms capture -> goggles, and
  back to 60 fps once the link was restored. The floor was 1000 kbps
  before, and what the link could not carry queued on the air
- heat protection, see "Heat" below
- `sysupgrade` both ways: OpenIPC into the other slot with the settings
  carried over, and BetaFPV's `P1_SKY_v2.0.5_20260330_a22d901.img` back
  with `--set-password` (stock 2.0.5 then answers ssh at 192.168.3.99, not
  .100); from stock, a static `openipc-bsel set` switches back
- **NAND install and boot from flash** (slot B): the stock SPL loads
  `kernel1`/`dtb1` itself, the kernel mounts `userapp1`'s rootfs read-only
  with the `rootfs_data` overlay and boots to the login prompt with RNDIS
  up; root mounted 1.1 s after the kernel starts

Taken over from the Ascent, not yet tested on the P1 (no FC on the bench):
10 dBm standby while the FC is disarmed (msposd -> `armed.sh` ->
lifecycled `--standby-dbm 10`). The goggles' menu switches it off and on
(Drone Settings -> Artosyn -> Low Power When Disarmed); the overheat pause
lowers the power either way.

### Video from a computer

The P1 can send the screen of a computer on its USB port in place of its
camera's picture (`ar8030-netfeed`, in the `ar8030-transport-tx` package;
its README has the senders and the figures). `/usr/sbin/netfeed-video
on|off` swaps waybeam and the feeder; the goggles have a developer switch
for it, Drone Settings -> Camera -> Video -> PC Video Input. Nothing is
saved, a reboot brings the camera back.

The USB gadget carries an empty removable drive next to the network adapter
(`usb-gadget`, kernel `CONFIG_USB_CONFIGFS_MASS_STORAGE`). While the feeder
is on it holds a 1 MiB read-only image with the sender scripts for Windows
and Linux, so the computer has them at hand; `off` takes it out again. The
network connection is not touched by either.

Bench only (2026-12-06, RAM boot, the files copied in by hand and
`usb_f_mass_storage.ko` loaded by hand): 60 frames/s to a VRX Pro, none
dropped. No image has been built with it yet, and `usb-gadget restart` on a
running unit leaves `usb0` down (the hotplug script takes the new interface
down for the old one's removal); at boot the gadget is set up once.

### Heat

Without airflow the P1 overheats fast: from 63 to over 100 degC SoC in
about two minutes on the bench (MissingLynk's notes say the same). With a
fan on, settled SoC temperatures by what is running: 53 degC streaming,
47 with waybeam stopped, 40 with the camera chain unloaded too, 34 with
the AR8030 held in reset as well -- waybeam, the camera chain (clocked as
long as its modules are loaded) and the AR8030 are about a third each.
wave5 idle costs nothing measurable.

Two stages, both hardware-tested without airflow:

- lifecycled `--overheat-c 105` (`p1-temp`): `video-pause` stops waybeam,
  unloads the camera chain and puts ar8030-still's "VTX OVERHEAT" frame on
  the link; the radio drops to 10 dBm. Back at 95. Without airflow that
  takes the SoC from 106 to ~100 degC, after which it creeps up again
  (+1 degC / 30 s).
- `heat-guard` (S96, `/etc/default/heat-guard`) at 110: the AR8030 goes off
  too (S65 stop, held in reset), the link drops; back at 90. Without
  airflow: 112 -> 89 degC in 80 s.

### Radio link

The stock P1 baseband firmware (2026-03, unchanged up to P1 v2.1.2) cannot
link with Ascent ground units: its MAC frame header is an older format
(`0x58`, 8-bit checksum, ...) that the Ascent firmware rejects as
`bb_mac_rx_proc: version <n>`. It also frames SDIO transfers with a
`{ flags, type, len }` trailer, which artosyn_drv does not speak (a
`link_trailer=1` mode for it was package/ar8030-transport-tx
`0002-kmod-link-trailer-mode-for-sdio-framed-firmware.patch`, dropped once
the P1 ran the Ascent firmware; see git history), and has no project dispatch layer
(`BB_SET_PRJ_DISPATCH` -> -4; package/ar8030 `0036-*.patch` falls back to
the standard pair API).

The Ascent air firmware runs on the P1 radio as is, so this target uses it,
with its own config, generated as `p1_ascent_air.json` and installed as
`/lib/firmware/ar8030/ar8030.json` (the name every tool defaults to, so
`ar8030-pair` persists the peer into the config the chip loads): the Ascent
air config (AP, full 42-entry channel table) plus the P1's power section and
PA calibration. Things that matter:

- broadcast `tx_mode` must stay `2TX_STBC`: the P1 has only RF port A
  fitted (FEM GSR5755, port B unpopulated) and under the Ascent firmware
  `1TX` transmits on port B. Path B is switched off at runtime instead
  (`ar8030-lifecycled --rf-path-b-off`, the firmware's RF path control),
  exactly as on the Ascent Lite, which has the same single path
- the channel table must match the ground's (42 entries), or the ground
  logs `chan tab: X not match Y` and never pairs
- the stock P1 `bb_config_air.json` does not boot the Ascent firmware
- the power levels are 150/100/25 mW (`--power-levels`, 22/20/14 dBm: a
  level's dBm is 10*log10(mW)), the stock P1 configs top out at 22 dBm
- the P1's front end (GSR5755) is switched from the AR8030's GPIO port 2,
  which only BetaFPV's baseband sets up (its config's `"board":
  "fpv_air_1t"`): the Ascent air baseband never enables port 2's pads
  (0x0A10A000 bit 1) and puts the Ascent board's pin functions on the P1's
  FEM lines. PA and LNA then barely work and the link ends a few metres
  away, while stock firmware does the same walk easily. `/usr/sbin/p1-fem`
  does BetaFPV's setup after every chip start (lifecycled hooks `idle` and
  `connected`): the pad bit through the chip console, pin 2.4 to the FEM
  control function 73 and the other pins as stock through PRJ 0x0e. Bench at
  200 mW: ground SNR 1 -> 19.5 dB, downlink MCS 1 -> 12, ground AGC gain
  99 -> 40. Basement walk: as expected, the link drops out a little before
  an Ascent Lite's
- the PA calibration is converted to the Ascent firmware's layout
  (artlynk-p1-vendor-firmware `ascent_power_calibration()`): one sub-band
  over the whole channel table and every row 9..39 dBm. Taken as is (one
  band, no `sub_bands`, rows 5..32) the Ascent parser leaves the sub-band
  count and bounds and the unread columns and rows to heap leftovers, which
  differ from one chip start to the next: with the PA working, three starts
  in a row ran a distorted TX (bench ground SNR flat at 8-9 dB, MCS 5),
  converted three in a row ran clean (18-19.5 dB, MCS 12). Bench power steps
  with the conversion: 25 and 100 mW about 5 ground AGC steps apart, SNR
  ~24 / 23 dB; 200 mW (22 dBm) ~19 dB, the PA's limit showing -- BetaFPV
  caps QAM256 at 20 and QAM64 at 22 dBm. lifecycled's default air top level,
  400 mW (26 dBm), is past anything stock uses: `--power-levels 150,100,25`
  leaves it out (a persisted level not among them falls back to 150)

Warm reboots: the dw-wdt restart handler armed the reset with its shortest
timeout, 2^16 cycles (2.7 ms), and from that the SoC nearly never came back
(the SPL stopped after `spi_load_image_os 114`, or nothing ran at all) until
a power cycle. Stock reboots the same way. `ml-kernel-patches/0006` arms it
with the shortest timeout of at least a second (1.4 s), which comes back
every time, also with every CPU stopped as in the restart path. An image
without the patch still hangs on its own reboot, so the first update from
one needs a power cycle.

### Open8030 (switchable radio firmware)

The image also carries Open8030 (an open AR8030 radio firmware, MIT, built from
source: package/open8030-firmware) as `/lib/firmware/ar8030/open8030.img`.
`AR8030_FIRMWARE="open8030"` in `/etc/default/ar8030-transport-tx` selects it
at the next start of `S65ar8030-transport-tx` (or a reboot); `stock` goes back.
Set the goggles the same way (their `/etc/default/ar8030`). Under Open8030:

- the goggles set the video bandwidth (5-40 MHz) and the frame structure (0 or
  2; no mode 1). The air unit's lifecycled sets neither and answers 409 for
  them; the goggles' menu rows go to the goggles
- the chip loads `open8030.json`, which S65 writes from `ar8030.json` before
  every start (`ar8030-lifecycled --write-open8030-cfg`: the values Open8030's
  parser requires). Pairing stays in `ar8030.json`, for both firmwares
- ar_net0 runs on a plain stream socket (Open8030 has no datagram sockets) with
  4/8 KiB buffers, the size of its small ports
- bench, P1 + VR04 (ar8030-transport `tools/open8030-trial`): video and channel
  changes as on stock; MCS 12 carries 25.9 Mbit/s in frame mode 0 and 31.4 in
  mode 2, against 36.7 on stock (mode 1); capture -> goggles ~2 ms slower;
  ar_net0 slower for large packets. Not flown yet

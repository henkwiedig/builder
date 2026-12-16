#!/usr/bin/env python3
"""
RAM-boot a BetaFPV P1 / Artosyn PROXIMA 9311 (AR9311) over USB -- no flash
needed. Nothing is written to the board's NAND.

  ar9311-usbboot.py linux  [--images DIR] [--serial TTY [--root-password PW]]
      patched stock SPL + U-Boot, then the ar9311_artosyn_artlynk-p1 build's
      kernel/initramfs/dtb; U-Boot autoboots them (no UART needed), --serial
      shows the boot log. The ar9311_artosyn_artlynk-p1-aio build's too (P1
      SKY AIO, SPI-NOR): nothing here reads the board's flash, and its
      vendor blob is the SKY's; its dtb (artlynk-p1-aio.dtb) is picked when
      the images have no proxima-9311-air.dtb
  ar9311-usbboot.py linux --via stock-uboot [--reboot-ssh [HOST]] ...
      (P1 SKY AIO only) no mask ROM and no CLK bridge: while the AIO still
      boots stock, let stock's own SPL train DDR and start U-Boot, then drive
      its USB download loader (1d6b:0100) to load the kernel/initramfs/dtb
      into RAM and bootm them. --reboot-ssh SSHes into the AIO and reboots it
      into that loader (stock: `fb_reboot 9311`; OpenIPC: the same boot-request
      word by devmem), printing (--save-cmdline: saving) its /proc/cmdline
      first. This avoids the fragile mask-ROM DDR path; the loader's code is
      fingerprinted (stock 2.1.2) before use. A command line U-Boot's parser
      would mangle (the SPL's mtdparts=...(name)...) goes in through the dtb.
  ar9311-usbboot.py linux --nand-root ...
      kernel/dtb only, root on the rootfs flashed to userapp1 (slot B), with
      the dtb's own (flash boot) command line: proves a slot-B install boots
      before it is made the active slot. On the AIO (--via stock-uboot) the
      same as --flash-root: the squashfs on the NOR, with the overlay in
      rootfs_data, as the flash boot has them
  ar9311-usbboot.py uboot  [--images DIR]      stop at the stock U-Boot
  ar9311-usbboot.py spl    <loader.bin>        just run an IMGI loader

The board has to be in its mask-ROM USB mode (enumerates as 5343:0200
"SCA200 usb gadget"): with no bootable flash it lands there on power-up --
on a board with flash, hold the flash's CLK line to ground while it powers
up (SPI-NAND on the SKY, SPI-NOR on the AIO).
Host needs pyusb (+ pyserial for --serial / the uboot command) and access to
the USB device (udev rule for 5343:0200, e.g. MODE="0660", GROUP="plugdev").
The serial console is /dev/ttyUSB0 at 1152000 baud; nothing else may hold it.

Windows: Python 3 with `pip install pyusb pyserial libusb-package` (the last
brings the libusb DLL), and WinUSB bound to 5343:0200 once with Zadig
(https://zadig.akeo.ie -- Options > List All Devices, "SCA200 usb gadget"
or 5343 0200, while the board sits in the mask ROM; it drops off and comes
back every few seconds, the driver sticks to the ID). The serial console is
a COM port: --serial COMn.

The stock blobs (loader.bin, vendor.img, uboot0.img) come from the build's
output/images/artlynk-p1/, extracted from the stock P1 image by
package/artlynk-p1-vendor-firmware.


Mask-ROM USB download protocol (reversed from the bootrom)
----------------------------------------------------------
One request only: vendor control OUT, bmRequestType 0x40, bRequest 0x0C,
wLength <= 0x1000. Payload "US" | u16 len | u64 addr | data[len] is a plain
memcpy(addr, data) (len 4 on an aligned address: one 32-bit store). len 0 or
addr 0 leaves the download loop; the ROM then checks the IMGI header at
0x100040 (magic 0x494d4711, header size <= 0x200, u32 word-sum header
checksum at +0x08, load address/size at +0x18/+0x1c inside 0x110000..0x200000,
u64 word-sum payload checksum at +0x34), stores the boot source at 0x100054
(0x40 = USB) and jumps to the load address. After power-on and after being
re-entered the ROM enumerates, drops off and enumerates again, so a session
is retried on the next instance if the device vanishes mid-transfer.

Getting DDR up without flash
----------------------------
The stock SPL (loader.bin, the same from v2.0.5 to v2.1.2) has a USB path:
booted from USB it copies an OTRA+uImage U-Boot from DDR (address in reg
0x0a10613c) to its entry and jumps -- but never trains DDR, and training
needs PHY firmware read from the SPI-NAND "vendor" partition. So the SPL is
patched:

  0x110720  bl stub ; b 0x1104f0   (USB path) run the stub, then copy+jump
  0x111478  mov x0,#FAKE_DEV ; ret  get-spinand-device -> fake struct in SRAM
  0x111918  b vread                 spinand_flash_read -> memcpy from SRAM
  stub (appended at 0x131960): snapshot 0x101000..0x102120 (the ROM's state,
  which overlaps the SPL's BSS), zero it, dram_init() -- DDR training from
  a virtual flash (GPT + vendor.img at 0x180000) --, restore the snapshot,
  call the ROM's own usb_download(0) at 0x52f8 (x18 = gd saved around it)
  for a second session straight into DDR, return into the USB path.

The stock U-Boot rejects a raw `booti`; the kernel goes as the build's
uImage.ar9311 (OTRA + LZ4 legacy uImage, see board/ar9311/post-image.sh) and
boots with `bootm kernel initrd:size dtb`. Load map (MissingLynk's air unit
device.mk): kernel 0x21800000, initrd 0x23000000, dtb 0x24800000, all below
U-Boot's HID upgrade buffer at 0x24900000; initrd_high/fdt_high keep U-Boot
from moving them into the kernel's isp-cma region.

Autoboot without a console
--------------------------
For `linux` the U-Boot image is patched before it is sent (the SPL's USB path
checks no CRC; the uImage CRCs and the OTRA sum are fixed up anyway):

  0x2001a790  nop     booted from USB (0x100056 == 0x40) U-Boot calls
                      usb_booting() (HID upgrade loop) -- skip it, as a
                      Ctrl-C on the console would
  default env         bootcmd = setenv initrd_high/fdt_high; bootm ...,
                      bootargs, bootdelay=0 -- rewritten in place (no flash:
                      U-Boot runs on its default env)
"""
import argparse
import hashlib
import os
import struct
import subprocess
import sys
import time
import uuid
import zlib

import usb.core
import usb.util

BUILDER = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../.."))
DEFAULT_IMAGES = os.path.join(BUILDER, "openipc/output/images")

# ---------------------------------------------------------------- ROM protocol

ROM_VID, ROM_PID = 0x5343, 0x0200
MAX_XFER = 0x1000
HDR_ADDR = 0x100040


_backend = []


def usb_backend():
    """pyusb's libusb backend: the system's, else the libusb-package wheel's (Windows)."""
    if not _backend:
        import usb.backend.libusb1
        backend = usb.backend.libusb1.get_backend()
        if backend is None:
            try:
                import libusb_package
            except ImportError:
                sys.exit("no libusb found: pip install libusb-package (Windows), or the system's libusb-1.0")
            backend = libusb_package.get_libusb1_backend()
        _backend.append(backend)
    return _backend[0]


_watch = {"t0": None, "present": None}


def _rom():
    dev = usb.core.find(idVendor=ROM_VID, idProduct=ROM_PID, backend=usb_backend())
    w = _watch
    if w["t0"] is not None and (dev is not None) != w["present"]:
        w["present"], w["quiet"] = dev is not None, False
        t = time.time() - w["t0"]
        if dev is None:
            print(f"  t+{t:5.1f} s  ROM device gone")
        else:
            speed = {1: "low", 2: "full", 3: "high", 4: "super"}.get(getattr(dev, "speed", None), "?")
            print(f"  t+{t:5.1f} s  ROM device present (bus {dev.bus} address {dev.address}, "
                  f"rev {dev.bcdDevice:04x}, {speed} speed)")
    return dev


def watch_usb():
    """From now on, print each time the ROM device comes or goes (time since this call)."""
    _watch.update(t0=time.time(), present=None, quiet=False)


# Windows only: how long a device at the stale instance's address may stay
# without ever having gone before it is taken anyway (see find_rom).
STALE_GRACE = 5.0


def find_rom(timeout=10.0, not_addr=None, settle=0.5, grace=STALE_GRACE):
    """Wait for a stable ROM device; not_addr=(bus, address) skips a stale instance.

    The stale instance is the one a session was just fed, which the ROM
    leaves for good (it jumps); the next one is the ROM back after the
    re-entry or a drop-off. Linux gives a re-enumerated device a new
    address, so the address tells them apart. libusb on Windows reports the
    hub port as the address, the same for every instance: there the
    device's absence in between does, watched every 50 ms -- and should it
    come back too fast to be seen gone, a device at that address is taken
    after STALE_GRACE seconds all the same (a dead instance fails its first
    transfer, and run_session waits for the next).
    """
    end = time.time() + timeout
    gone = not_addr is None
    since = None
    while time.time() < end:
        dev = _rom()
        if dev is None:
            gone = True
            time.sleep(0.05)
            continue
        if settle:
            stable, t_end = True, time.time() + settle
            while stable and time.time() < t_end:
                time.sleep(0.05)
                again = _rom()
                if again is None:
                    gone, stable = True, False
                elif (again.bus, again.address) != (dev.bus, dev.address):
                    stable = False
            if not stable:
                continue
        if not gone and (dev.bus, dev.address) == not_addr:
            since = since or time.time()
            if os.name != "nt" or time.time() - since < grace:
                time.sleep(0.05)
                continue
        try:
            if dev.is_kernel_driver_active(0):
                dev.detach_kernel_driver(0)
        except Exception:
            pass
        try:
            dev.set_configuration()
        except (usb.core.USBError, NotImplementedError):
            pass
        return dev
    return None


def _pkt(addr, data):
    return b"US" + struct.pack("<HQ", len(data), addr) + data


def write_mem(dev, addr, data, label):
    step = MAX_XFER - 12
    t0 = time.time()
    for off in range(0, len(data), step):
        try:
            dev.ctrl_transfer(0x40, 0x0C, 0, 0, _pkt(addr + off, data[off:off + step]), timeout=5000)
        except usb.core.USBError:
            print(f"  {label:10s} {addr:#010x} stopped at +{off:#x} of {len(data)} B "
                  f"({off // step} transfers went in, {time.time() - t0:.2f} s)")
            raise
    rate = len(data) / max(time.time() - t0, 1e-3) / 1024
    print(f"  {label:10s} {addr:#010x} {len(data):8d} B  {rate:6.0f} KiB/s")


def run_session(writes, timeout, not_addr=None, regs=(), probe=None):
    """Feed one ROM download session and start it; returns the device's (bus, addr).

    probe=(addr, data): a small write each instance must take before the
    session goes in. An instance the ROM has left (the CPU runs the SPL)
    stays on the bus but answers nothing, so the probe times out there; on
    Windows, where every instance has the same address, that is what tells
    the stale one from the ROM back after DDR training.
    """
    skip = not_addr
    end = time.time() + timeout
    answered = gone_seen = False
    tries = 0
    while time.time() < end and tries < 25:
        dev = find_rom(timeout=max(end - time.time(), 0.1), not_addr=skip,
                       grace=1.0 if probe else STALE_GRACE)
        if dev is None:
            break
        tries += 1
        where = (dev.bus, dev.address)
        try:
            if probe:
                try:
                    dev.ctrl_transfer(0x40, 0x0C, 0, 0, _pkt(*probe), timeout=1000)
                except usb.core.USBError as e:
                    if not _watch.get("quiet"):
                        t = time.time() - _watch["t0"] if _watch["t0"] else 0
                        print(f"  t+{t:5.1f} s  no answer from it ({e}), still waiting")
                        _watch["quiet"] = True
                    usb.util.dispose_resources(dev)
                    skip = where
                    continue
                if not answered:
                    t = time.time() - _watch["t0"] if _watch["t0"] else 0
                    print(f"  t+{t:5.1f} s  it answers: session 2, U-Boot into DDR")
                answered = True
            for addr, data, label in writes:
                write_mem(dev, addr, data, label)
            for addr, value in regs:
                dev.ctrl_transfer(0x40, 0x0C, 0, 0, _pkt(addr, struct.pack("<I", value)), timeout=5000)
        except NotImplementedError as e:
            sys.exit(f"libusb cannot drive 5343:0200 ({e}): bind WinUSB to it with Zadig (see --help)")
        except usb.core.USBError as e:
            print(f"  ROM device dropped off ({e}), retrying on its next enumeration")
            usb.util.dispose_resources(dev)
            skip = where
            continue
        try:
            dev.ctrl_transfer(0x40, 0x0C, 0, 0, _pkt(0, b""), timeout=2000)
        except usb.core.USBError:
            pass  # the ROM may jump before completing the status stage
        usb.util.dispose_resources(dev)
        return where
    if probe and not answered:
        sys.exit("no ROM session after DDR training: the device never answered.\n"
                 "If the lines above never say 'gone', the board did not come back -- it\n"
                 "stopped in the SPL (DDR training, or on its way back into the ROM).\n"
                 "Power-cycle the board before the next try.")
    if tries == 0:
        sys.exit("ROM device 5343:0200 not found - power-cycle the board / check the serial log")
    if probe:
        sys.exit("the board stopped answering in the middle of the session (see 'stopped at'\n"
                 "above) and did not come back. Power-cycle it before the next try.")
    sys.exit("ROM device kept dropping off")

# ------------------------------------------------ stock U-Boot loader (no CLK bridge)
#
# A second way onto the board that needs no mask-ROM trick, as long as it still
# boots stock: stock's own SPL trains DDR and starts U-Boot, which on the
# boot-request word (0x0a106138 == 3, what `/etc/fb_reboot 9311` writes over
# SSH) comes up as the "Artosyn Artousb Uboot HID" download gadget
# (1d6b:0100). That gadget speaks the OTRA framing our usbburn.py uses, but
# besides the port-0 image upgrade it also serves:
#   port 5 "ufgt"  memory read     port 4 "uftr"  memory write
# and -- the key that makes a RAM boot possible with no serial console -- a
# RAM command callback: once the address of U-Boot's run_command is written
# into a known slot, a port-6 frame runs its payload as a U-Boot command line
# and reports $? back through a scratch word. So we load the kernel, dtb and
# initramfs into RAM over USB, set the environment, and drive `bootm` stage by
# stage, all without a UART.
#
# The layout below (slot addresses + four code fingerprints of the relocated
# stock 2.1.2 U-Boot, plus the exact frame/command sequence) is the fpvOS
# Flasher Companion's AIO RAM kit (src/loader.rs `AIO`, src/aio_ram.rs
# `start_from_ram`), which has run on a P1 AIO. verify() refuses to touch a
# loader whose code does not match, so a different build stops safely here.
# Run from this script on a P1 AIO (stock 2.1.2): RAM boot and --flash-root.

UBOOT_VID, UBOOT_PID = 0x1D6B, 0x0100
EP_OUT, EP_IN = 0x02, 0x81
OTRA_MAGIC = bytes([0xFF, 0x55, 0xFF, 0xAA, 0x41, 0x52, 0x54, 0x4F])  # first byte = report
SCRATCH = 0x24BFF000                      # a spare RAM word results are read through
# RAM load map for the stock-U-Boot path. Kernel and dtb are the AIO kit's
# (proven on a unit; the kit boots without an initrd). The initramfs sits
# between them: our uImage unpacks to 0x200a0000 (~7.5 MiB), and our dtb
# keeps 0x25000000-0x28000000 (mmz) no-map, which a ramdisk must stay out of
# -- the first try, at 0x26000000, was inside it. check_load_map() refuses
# any map that overlaps the dtb's reserved memory.
SK_KADDR, SK_RDADDR, SK_DTADDR = 0x24400000, 0x23000000, 0x22080000

_AIO_BASE = 0x2FE6E000                     # where the AIO's stock 2.1.2 U-Boot relocates
AIO_LAYOUT = {
    "family": "P1 AIO stock 2.1.2",
    "magic": _AIO_BASE + 444336,
    "table": _AIO_BASE + 444104,
    "callback": _AIO_BASE + 444264,
    "command": _AIO_BASE + 132912,         # run_command, written into the callback slot
    "callbacks": [_AIO_BASE + 248296, 0, 0, 0, _AIO_BASE + 249128, _AIO_BASE + 249584, 0],
    "fingerprints": [
        (_AIO_BASE + 249128, "4424c6e18b88cd4f4ca7f8165df6b8f5ebe0785ace4a8503b35f4f57e6fc70ec"),
        (_AIO_BASE + 249584, "3814e960cd09ae28c8068889bd13c5c4a75cac9a5dff409164a9921168d90fdb"),
        (_AIO_BASE + 132912, "d5e7caa635ba5af4b785d0e665f8ddeccadd6c2f7e3afaa483725954a328992e"),
        (_AIO_BASE + 246000, "fa1863401a64e73cb609ac67db1e64163a8998c6d83c7672557afcec67709910"),
    ],
}
FRAME = 15          # the loader takes 15 data bytes / 15 command characters per frame
BOOT_WORD_ADDR = "a106138"   # the boot-request word; 0x202 traps a crash back to the loader


class StockUBoot:
    """The stock Artosyn U-Boot HID download gadget (1d6b:0100), driven over libusb."""

    def __init__(self, layout, timeout=60):
        self.layout = layout
        deadline = time.time() + timeout
        self.dev = None
        while self.dev is None:
            dev = usb.core.find(idVendor=UBOOT_VID, idProduct=UBOOT_PID, backend=usb_backend())
            if dev is not None:
                try:
                    try:
                        if dev.is_kernel_driver_active(0):
                            dev.detach_kernel_driver(0)
                    except NotImplementedError:
                        pass   # Windows: WinUSB is bound (Zadig), nothing to detach
                    usb.util.claim_interface(dev, 0)
                    self.dev = dev
                    speed = {1: "low", 2: "full", 3: "high", 4: "super"}.get(
                        getattr(dev, "speed", None), "?")
                    print(f"  U-Boot download gadget on bus {dev.bus} address {dev.address} "
                          f"({speed} speed)")
                    # a tester's first transfer, right after enumeration, failed
                    # with an I/O error once; give the gadget a moment
                    time.sleep(1.0)
                    break
                except NotImplementedError as e:
                    sys.exit(f"libusb cannot drive 1d6b:0100 ({e}): on Windows bind WinUSB to it "
                             "with Zadig (see ar9311-usbburn.py --help), then run this again.")
                except usb.core.USBError as e:
                    if os.name == "nt":
                        sys.exit(f"libusb: {e}: bind WinUSB to 1d6b:0100 with Zadig "
                                 "(see ar9311-usbburn.py --help), then run this again.")
            if time.time() > deadline:
                sys.exit(f"the stock U-Boot download gadget (1d6b:0100) never appeared within {timeout:.0f} s: "
                         "the AIO did not reboot into its USB loader (on stock: did `/etc/fb_reboot 9311` "
                         "run? from OpenIPC: the request did not survive the reboot, and it boots "
                         "from its flash as usual).")
            time.sleep(0.3)

    def _frame(self, kind, body):
        p = bytearray(48 + len(body))
        p[0:8] = OTRA_MAGIC
        struct.pack_into("<I", p, 16, 48 + len(body))
        struct.pack_into("<I", p, 20, 1)
        p[28] = 1
        struct.pack_into("<H", p, 36, kind)
        struct.pack_into("<H", p, 38, 12)
        struct.pack_into("<I", p, 40, len(body))
        p[48:] = body
        return bytes(p)

    @staticmethod
    def _setup(tag, count, addr):
        return tag + struct.pack("<IQ", count, addr)

    def _out(self, kind, body):
        p = self._frame(kind, body)
        if self.dev.write(EP_OUT, p, timeout=5000) != len(p):
            raise usb.core.USBError("short USB write to the loader")

    def read(self, addr, size):
        out = bytearray()
        while len(out) < size:
            n = min(FRAME, size - len(out))
            self._out(5, self._setup(b"ufgt", n, addr + len(out)))
            buf = bytes(self.dev.read(EP_IN, 48 + n, timeout=2000))
            if (len(buf) != 48 + n or buf[1:8] != OTRA_MAGIC[1:]
                    or struct.unpack_from("<H", buf, 36)[0] != 2
                    or struct.unpack_from("<I", buf, 40)[0] != n):
                raise usb.core.USBError(f"malformed loader reply at {addr + len(out):#x}")
            out += buf[48:48 + n]
        return bytes(out)

    def read_u32(self, addr):
        return struct.unpack("<I", self.read(addr, 4))[0]

    def read_u64(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def write(self, addr, data):
        self._out(4, self._setup(b"uftr", len(data), addr))
        off = 0
        while off < len(data):
            self._out(4, data[off:off + FRAME])
            off += FRAME

    def command(self, text):
        if len(text) > 15:
            sys.exit(f"internal: U-Boot command over 15 characters: {text!r}")
        self._out(6, text.encode())
        time.sleep(0.2)

    # --- verify (refuses anything but the fingerprinted stock loader) ---

    def verify(self):
        l = self.layout
        for attempt in range(4):
            try:
                m = self.read(l["magic"], 8)
                break
            except usb.core.USBError as e:
                # reads change nothing on the board; the first transfer after
                # enumeration has failed once (Errno 5) and worked on a retry
                if attempt == 3:
                    sys.exit(f"the download gadget does not answer ({e}). Unplug the AIO for "
                             "five seconds (it starts stock) and run this again.")
                print(f"  first contact failed ({e}); retrying ...")
                time.sleep(1.0)
        if m[0] != 0xFF or m[1:] != OTRA_MAGIC[1:]:
            sys.exit("the download gadget did not answer at the AIO loader's magic. "
                     "Only a P1 AIO on stock 2.1.2 is driven here; power-cycle and retry.")
        for addr, want in l["fingerprints"]:
            if hashlib.sha256(self.read(addr, 64)).hexdigest() != want:
                sys.exit("the loader answers like the P1 AIO's but its code does not match this "
                         "build of stock U-Boot; nothing was written. Report the stock version. "
                         "Power-cycle the board.")
        table = self.read(l["table"], 168)
        for i in range(7):
            kind, zero, ptr = struct.unpack_from("<QQQ", table, i * 24)
            expect = i if i >= 4 else 0
            ok_ptr = ptr == l["callbacks"][i] or (i == 6 and ptr == l["command"])
            if kind != expect or zero != 0 or not ok_ptr:
                sys.exit("unrecognised loader dispatch table; nothing was written. Power-cycle.")
        # arm the RAM command callback: a port-6 frame now runs its text as a command
        self.write(l["callback"], struct.pack("<Q", l["command"]))
        if self.read_u64(l["callback"]) != l["command"]:
            sys.exit("could not arm the loader's command callback; nothing was written.")
        print(f"  loader verified: the {l['family']} one (4 fingerprints + dispatch table)")

    # --- command helpers (all 15-char frames; results fetched through SCRATCH) ---

    def poke(self, word):
        self.write(SCRATCH, word)

    def status(self):
        self.poke(b"\xee\xee\xee\xee")
        self.command(f"mw {SCRATCH:x} $?")
        return self.read_u32(SCRATCH)

    def checked(self, cmd, what):
        print(f"  U-Boot: {what}")
        self.command(cmd)
        rc = self.status()
        if rc != 0:
            extra = " (the command channel did not answer)" if rc == 0xEEEEEEEE else ""
            sys.exit(f'"{what}" failed in U-Boot (return code {rc:#x}){extra}. Nothing was '
                     "written to the flash. Unplug the AIO for five seconds: it starts stock.")

    def crc32_at(self, var, length):
        self.poke(b"\0\0\0\0")
        for c in (f"set s {length:x}", f"set c {SCRATCH:x}", f"crc32 ${var} $s $c"):
            self.command(c)
        return struct.unpack(">I", self.read(SCRATCH, 4))[0]   # U-Boot stores crc32 big-endian

    def boot_word(self):
        self.poke(b"\xee\xee\xee\xee")
        for c in (f"set b {BOOT_WORD_ADDR}", f"set c {SCRATCH:x}", "cp.l $b $c 1"):
            self.command(c)
        return self.read_u32(SCRATCH)

    def load(self, name, addr, data):
        print(f"  loading the {name} into RAM at {addr:#x} ({len(data)} bytes) ...", flush=True)
        self.write(addr, data)
        self.command(f"set d {addr:x}")
        got = self.crc32_at("d", len(data))
        if got != zlib.crc32(data) & 0xFFFFFFFF:
            sys.exit(f"the {name} did not land in RAM correctly (checksum {got:08x}, expected "
                     f"{zlib.crc32(data) & 0xFFFFFFFF:08x}). Nothing was started; power-cycle.")
        print(f"  {name} verified on-device (crc32 {got:08x})")


def legacy_ramdisk(data, load):
    """Wrap an initramfs as a legacy U-Boot ramdisk image (mkimage -A arm64 -O linux
    -T ramdisk -C none). The AIO's U-Boot 2020.10 rejects `bootm start` with a bare
    address ("Wrong Ramdisk Image Format", $? = 1, seen on a unit); a legacy image
    needs no addr:size syntax, and the command fits the 15-character frames."""
    h = bytearray(struct.pack(">IIIIIIIBBBB32s", 0x27051956, 0, 0, len(data), load + 64,
                              load + 64, zlib.crc32(data) & 0xFFFFFFFF,
                              5, 22, 3, 0, b"initramfs"))   # Linux, arm64, ramdisk, none
    struct.pack_into(">I", h, 4, zlib.crc32(h) & 0xFFFFFFFF)
    return bytes(h) + data


def fdt_props(dtb):
    """(node path list, property name, value) of every property in a flattened device tree."""
    off_struct, off_strings = struct.unpack_from(">II", dtb, 8)
    path, pos = [], off_struct
    while True:
        tag = struct.unpack_from(">I", dtb, pos)[0]
        pos += 4
        if tag == 1:                                   # FDT_BEGIN_NODE
            end = dtb.index(b"\0", pos)
            path.append(dtb[pos:end].decode())
            pos = (end + 4) & ~3
        elif tag == 2:                                 # FDT_END_NODE
            path.pop()
        elif tag == 3:                                 # FDT_PROP
            size, name_off = struct.unpack_from(">II", dtb, pos)
            name = dtb[off_strings + name_off:dtb.index(b"\0", off_strings + name_off)]
            yield path, name, dtb[pos + 8:pos + 8 + size]
            pos = (pos + 8 + size + 3) & ~3
        elif tag == 9:                                 # FDT_END
            return


def reserved_memory(dtb):
    """(start, end) of every /reserved-memory child's reg in a flattened device tree."""
    out = []
    for path, name, val in fdt_props(dtb):
        if name == b"reg" and len(path) == 3 and path[1] == "reserved-memory":
            for i in range(0, len(val), 16):           # 2 address + 2 size cells
                a, s = struct.unpack_from(">QQ", val, i)
                out.append((a, a + s))
    return out


def dtb_bootargs(dtb):
    """/chosen/bootargs of a flattened device tree, or None."""
    for path, name, val in fdt_props(dtb):
        if name == b"bootargs" and path[1:] == ["chosen"]:
            return val.rstrip(b"\0").decode()
    return None


def fdt_set_bootargs(dtb, text):
    """The flattened device tree with /chosen/bootargs replaced by text (the
    property must exist). Header layout as dtc writes it: memory reservations,
    structure block, strings block; the structure block's growth moves the
    strings block up."""
    magic, total, off_struct, off_strings, off_rsv, ver, lcv, boot_cpu, sz_strings, sz_struct = \
        struct.unpack_from(">10I", dtb, 0)
    if magic != 0xD00DFEED or not off_rsv < off_struct < off_strings:
        sys.exit("internal: unexpected device tree layout")
    path, pos = [], off_struct
    while True:
        tag = struct.unpack_from(">I", dtb, pos)[0]
        pos += 4
        if tag == 1:
            end = dtb.index(b"\0", pos)
            path.append(dtb[pos:end].decode())
            pos = (end + 4) & ~3
        elif tag == 2:
            path.pop()
        elif tag == 3:
            size, name_off = struct.unpack_from(">II", dtb, pos)
            name = dtb[off_strings + name_off:dtb.index(b"\0", off_strings + name_off)]
            if name == b"bootargs" and path[1:] == ["chosen"]:
                old_end = (pos + 8 + size + 3) & ~3
                val = text.encode() + b"\0"
                new = struct.pack(">II", len(val), name_off) + val
                new += b"\0" * (-len(new) % 4)
                grow = len(new) - (old_end - pos)
                out = bytearray(dtb[:pos] + new + dtb[old_end:])
                struct.pack_into(">I", out, 4, total + grow)
                struct.pack_into(">I", out, 12, off_strings + grow)
                struct.pack_into(">I", out, 36, sz_struct + grow)
                return bytes(out)
            pos = (pos + 8 + size + 3) & ~3
        elif tag == 9:
            sys.exit("internal: the device tree has no /chosen/bootargs")


# What the AIO's stock SPL appends to the dtb's bootargs when it boots bank 1
# from flash (its set_bootargs, 0x1122e0: "mtdparts=" built from the GPT, then
# part_info = the bitmask of GPT entries marked active -- 5463 = bank 1). Taken
# from the SPL run in an emulator on the unit's own flash after `openipc-bsel
# set 1`; that run reproduced the unit's real stock command line byte for byte
# on its untouched flash. A --flash-root RAM boot passes the same line, so the
# kernel sees exactly what a flash boot will give it.
AIO_SPL_BANK1_SUFFIX = (
    " mtdparts=artosyn_qspi:64k@0(romcode),256k(spl0),256k(spl1),64k(gpt),384K(vendor),"
    "512K(factory),512K(usr_data),256K(env0),256K(env1),640K(uboot0),640K(uboot1),"
    "3712K(kernel0),3712K(kernel1),256K(dtb0),256K(dtb1),8384K(userapp0),8384K(userapp1)"
    " part_info=5463")

# U-Boot's command parser takes these as plain characters; anything else in a
# command line goes in through the device tree instead (fdt_set_bootargs).
_PLAIN_BOOTARGS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789=,./_-: ")


def check_load_map(regions, dtb):
    """Stop if two RAM images overlap, or one lands in memory the dtb reserves."""
    spans = [(a, a + len(d), n) for a, d, n in regions]
    for i, (a, e, n) in enumerate(spans):
        for b, f, m in spans[i + 1:]:
            if a < f and b < e:
                sys.exit(f"internal: the {n} and the {m} overlap in RAM")
        for b, f in reserved_memory(dtb):
            if a < f and b < e:
                sys.exit(f"internal: the {n} at {a:#x}-{e:#x} lies in memory the device tree "
                         f"reserves ({b:#x}-{f:#x}); the kernel would not see it")


def _set_words(u, var, text):
    """Build a long value into $<var> with 15-character `set` commands (the kit's way)."""
    first = True
    for word in text.split():
        pieces = [word[:6]]
        i = 6
        while i < len(word):
            pieces.append(word[i:i + 5])
            i += 5
        for n, piece in enumerate(pieces):
            if first:
                u.command(f"set {var} {piece}")
                first = False
            elif n == 0:
                u.command(f"set {var} ${var} {piece}")
            else:
                u.command(f"set {var} ${{{var}}}{piece}")


def stock_regions(kernel, dtb, initrd):
    """The images as they go into RAM, checked against each other and the dtb."""
    regions = [(SK_KADDR, kernel, "kernel"), (SK_DTADDR, dtb, "device tree")]
    if initrd is not None:
        regions.append((SK_RDADDR, legacy_ramdisk(initrd, SK_RDADDR), "initramfs"))
    check_load_map(regions, dtb)
    return regions


def stock_start_from_ram(u, kernel, dtb, initrd, bootargs, trap=True):
    """Load the images, set the env, and run `bootm` stage by stage, then `bootm go`.

    initrd None mounts a flash root (U-Boot's '-'); else it is loaded and used.
    bootargs None: the dtb carries the command line (fdt_set_bootargs) and
    U-Boot's own bootargs are cleared, so `bootm` leaves /chosen/bootargs alone.
    """
    for addr, data, name in stock_regions(kernel, dtb, initrd):
        u.load(name, addr, data)
    if bootargs is None:
        u.command("set bootargs")          # cleared: the dtb's /chosen/bootargs stands
    else:
        _set_words(u, "x", bootargs)
        u.command("set bootargs $x")
    for c in ("set H ffffffff", "set H $H$H", "set fdt_high $H",
              "set A setenv", "set i initrd_hi", "set c $A $i", "set c ${c}gh $H", "run c",
              "set B bootm_", "set C boot_", "set D mode", "set E nosec",
              "set c $A $B$C", "set c $c$D $E", "run c",
              f"set a {SK_KADDR:x}", f"set r {SK_RDADDR:x}" if initrd is not None else "set r -",
              f"set f {SK_DTADDR:x}"):
        u.command(c)
    print(f"  boot-request word before bootm: {u.boot_word():#x}")
    for c in ("set k bootm", "set k $k start", "set k $k $a $r", "set k $k $f"):
        u.command(c)
    u.checked("run k", "bootm start $a $r $f")
    u.checked("bootm loados $a", "bootm loados $a")
    for c in ("set i ramdisk", "set j bootm $i", "set j $j $a"):
        u.command(c)
    u.checked("run j", "bootm ramdisk $a")
    u.checked("bootm fdt $a", "bootm fdt $a")
    u.checked("bootm prep $a", "bootm prep $a")
    if u.read(SK_DTADDR, 4) != bytes([0xD0, 0x0D, 0xFE, 0xED]):
        sys.exit("no device tree at its address after \"bootm prep\"; nothing was started. "
                 "Unplug the AIO for five seconds: it starts stock.")
    print(f"  boot-request word after prep: {u.boot_word():#x}")
    if trap:
        u.command(f"mw {BOOT_WORD_ADDR} 202")
        print(f"  crash trap set; boot-request word now {u.boot_word():#x} (0x202 expected)")
    print("  starting the kernel (bootm go) ...")
    u.command("bootm go $a")


# Over SSH: print the running system's command line, then ask the SPL for its USB
# loader. Stock has /etc/fb_reboot; OpenIPC writes the boot-request word itself
# (fb_reboot does no more: devmem 0x0a106138 32 3; sync; reboot).
REBOOT_TO_LOADER = ("echo \"cmdline: $(cat /proc/cmdline)\"; sync; "
                    "if [ -x /etc/fb_reboot ]; then PATH=/sbin:/usr/sbin:/bin:/usr/bin /etc/fb_reboot 9311; "
                    f"else devmem 0x{BOOT_WORD_ADDR} 32 3 && reboot; fi")


def ssh_reboot_to_loader(host, save_cmdline=None):
    """SSH into the AIO (stock, or OpenIPC) and ask the SPL for its USB loader."""
    cmd = ["ssh", "-o", "HostKeyAlgorithms=+ssh-rsa", "-o", "StrictHostKeyChecking=no",
           "-o", "UserKnownHostsFile=" + os.devnull, "-o", "LogLevel=ERROR",
           f"root@{host}", REBOOT_TO_LOADER]
    if host in ("192.168.3.99", "192.168.3.100"):
        print(f"sending the USB-loader request to the stock AIO at {host} "
              "(root password: welcome2fpv, older units artosyn) ...")
    else:
        print(f"sending the USB-loader request to the AIO at {host} "
              "(OpenIPC: its root password) ...")
    out = b""
    try:
        out = subprocess.run(cmd, stdout=subprocess.PIPE, timeout=30).stdout
    except FileNotFoundError:
        sys.exit("no ssh client found. Reboot the stock AIO into its USB loader yourself "
                 "(SSH in and run: PATH=/sbin:/usr/sbin:/bin:/usr/bin /etc/fb_reboot 9311).")
    except subprocess.TimeoutExpired as e:
        out = e.output or b""   # the unit reboots and drops the connection: expected
    text = out.decode("utf-8", "replace")
    line = next((l[len("cmdline: "):].strip() for l in text.splitlines()
                 if l.startswith("cmdline: ")), None)
    if line is None:
        print("  (no answer: wrong password, or the unit is not reachable?)")
    else:
        print(f"  its command line: {line}")
        pi = next((w for w in line.split() if w.startswith("part_info=")), None)
        if pi:
            print(f"  {pi}")
        if save_cmdline:
            with open(save_cmdline, "w", encoding="utf-8", newline="\n") as f:
                f.write(f"host {host} {time.strftime('%Y-%m-%d %H:%M:%S')}\n{line}\n")
            print(f"  (saved to {save_cmdline})")
    print("  (the SSH connection drops as the unit reboots -- that is expected)")


def boot_via_stock_uboot(a, kernel, dtb, initrd, bootargs):
    """RAM-boot through stock's own U-Boot loader -- no mask ROM, no CLK bridge."""
    stock_regions(kernel, dtb, initrd)     # a bad load map stops before the reboot
    if a.reboot_ssh:
        ssh_reboot_to_loader(a.reboot_ssh, a.save_cmdline)
    print("waiting for the stock U-Boot download gadget (1d6b:0100) ...")
    u = StockUBoot(AIO_LAYOUT, timeout=a.loader_timeout)
    u.verify()
    stock_start_from_ram(u, kernel, dtb, initrd, bootargs, trap=not a.no_trap)
    usb.util.dispose_resources(u.dev)
    print("kernel started. On the PC a new USB device should appear within a minute or two "
          "(fpvOS/OpenIPC gadget). If nothing comes up, the kernel did not reach USB; "
          "power-cycle the AIO to return to stock.")

# ---------------------------------------------------------------- IMGI loader header

IMGI_MAGIC = 0x494D4711


def imgi_header(load_addr, payload, hdr_size=0x40, version=1):
    if len(payload) % 8:
        payload += b"\0" * (8 - len(payload) % 8)
    h = bytearray(hdr_size)
    struct.pack_into("<IHH", h, 0, IMGI_MAGIC, version, hdr_size)
    struct.pack_into("<II", h, 0x18, load_addr, len(payload))
    struct.pack_into("<Q", h, 0x34, sum(struct.unpack(f"<{len(payload) // 8}Q", payload)) & (2**64 - 1))
    struct.pack_into("<I", h, 0x08, sum(struct.unpack(f"<{hdr_size // 4}I", h)) & 0xFFFFFFFF)
    return bytes(h), payload


def parse_loader(path):
    """(header, payload, load_addr) of a stock loader.bin (payload at file offset 0x200)."""
    d = open(path, "rb").read()
    magic, _ver, hs = struct.unpack_from("<IHH", d, 0)
    if magic != IMGI_MAGIC:
        sys.exit(f"{path}: not an IMGI loader")
    load, size = struct.unpack_from("<II", d, 0x18)
    poff = (hs + 0x1FF) & ~0x1FF
    return d[:hs], d[poff:poff + size], load

# ---------------------------------------------------------------- SPL patch + virtual flash

SPL_LOAD, SPL_SIZE = 0x110000, 0x21960
VFLASH_BASE, VFLASH_SIZE = 0x180000, 0x7E000
FAKE_DEV = 0x1FF800
ERASE_SIZE = 0x20000
VENDOR_OFF = 0x10000          # LBA 0x80
UBOOT_PTR_REG = 0x0A10613C

# appended at 0x131960; assembled with keystone, checked with capstone
SPL_STUB = bytes.fromhex(
    "fd7bbea9fd030091000082d20002a0f201009cd2e103a0f2022482d2038440f8238400f8422000f1"
    "a1ffff54000082d20002a0f2022482d21f8400f8422000f1c1ffff54dd79ff9700009cd2e003a0f2"
    "010082d20102a0f2022482d2038440f8238400f8422000f1a1ffff54f20b00f900008052494efb97"
    "f20b40f9fd7bc2a8c0035fd6e103012ae203022a2400028b05009cd2e500a0f29f0005eb68010054"
    "050080d20503a0f22100058ba20000b42614403866140038420400d1fcffff1700008052c0035fd6"
    "80008012c0035fd6")

SPL_PATCHES = {  # addr: (original, patched)
    0x110720: ("2e1e00940400a8d2", "9084009473ffff17"),
    0x111478: ("fd7bbfa9fd0300914e350094", "00009fd2e003a0f2c0035fd6"),
    0x111918: ("fd7bbba9", "33800014"),
}


# The P1 SKY AIO (SPI-NOR): the SKY SPL's own device tree is the AIO SPL's --
# the same DDR node (PHY config and timings) -- but for the pad setup of
# pins 0x53-0x56, 0x5b, 0x5c (pinctrl-cfgs, the flash's, it seems): 0x0a on
# the SKY, 0xca on the AIO. An AIO RAM boot gets the AIO's.
SPL_PADS_SKY = b"".join(struct.pack(">I", pin << 16 | 0x010a) for pin in (0x53, 0x54, 0x55, 0x56, 0x5b, 0x5c))
SPL_PADS_AIO = b"".join(struct.pack(">I", pin << 16 | 0x01ca) for pin in (0x53, 0x54, 0x55, 0x56, 0x5b, 0x5c))


def patch_spl(payload, aio=False):
    if len(payload) != SPL_SIZE:
        sys.exit(f"SPL size {len(payload):#x}, the patch is for the v2.0.5-v2.1.2 SPL ({SPL_SIZE:#x})")
    p = bytearray(payload)
    for addr, (orig, new) in SPL_PATCHES.items():
        o, orig, new = addr - SPL_LOAD, bytes.fromhex(orig), bytes.fromhex(new)
        if p[o:o + len(orig)] != orig:
            sys.exit(f"SPL bytes at {addr:#x} differ: not the v2.0.5-v2.1.2 SPL")
        p[o:o + len(new)] = new
    if aio:
        if p.count(SPL_PADS_SKY) != 1:
            sys.exit("SPL: the flash pad setup is not where the v2.1.2 SPL has it")
        o = p.find(SPL_PADS_SKY)
        p[o:o + len(SPL_PADS_AIO)] = SPL_PADS_AIO
    return bytes(p) + SPL_STUB


def build_gpt(name, first_lba, n_lbas):
    """LBA0 protective MBR, LBA1 header, LBA2.. entries; one partition, attribute bit 47."""
    ent = bytearray(128 * 128)
    e = bytearray(128)
    e[0:16] = uuid.UUID("0fc63daf-8483-4772-8e79-3d69d8477de4").bytes_le
    e[16:32] = uuid.uuid4().bytes_le
    struct.pack_into("<QQQ", e, 32, first_lba, first_lba + n_lbas - 1, 1 << 47)
    e[56:56 + 72] = name.encode("utf-16-le").ljust(72, b"\0")
    ent[0:128] = e
    last = 0x3FF
    h = bytearray(0x5C)
    struct.pack_into("<8sII", h, 0, b"EFI PART", 0x10000, 0x5C)
    struct.pack_into("<QQQQ", h, 0x18, 1, last, 34, last - 33)
    h[0x38:0x48] = uuid.uuid4().bytes_le
    struct.pack_into("<QIII", h, 0x48, 2, 128, 128, zlib.crc32(ent))
    struct.pack_into("<I", h, 0x10, zlib.crc32(h))
    mbr = bytearray(512)
    mbr[446 + 4] = 0xEE
    struct.pack_into("<II", mbr, 446 + 8, 1, last)
    mbr[510:512] = b"\x55\xaa"
    return bytes(mbr) + bytes(h).ljust(512, b"\0") + bytes(ent)


def build_vflash(vendor):
    """GPT @0, vendor.img @VENDOR_OFF, zeros where the SPL looks for GPT copy 1."""
    v = bytearray(max(VENDOR_OFF + len(vendor), 2 * ERASE_SIZE + 0x4400))
    gpt = build_gpt("vendor", VENDOR_OFF // 512, (len(vendor) + 511) // 512)
    v[0:len(gpt)] = gpt
    v[VENDOR_OFF:VENDOR_OFF + len(vendor)] = vendor
    assert len(v) <= VFLASH_SIZE
    return bytes(v)


def fake_dev():
    """The two fields the SPL's GPT code reads: +0x10 erase size, +0x14 GPT start LBA."""
    d = bytearray(0x40)
    struct.pack_into("<II", d, 0x10, ERASE_SIZE, 0)
    return bytes(d)

# ---------------------------------------------------------------- U-Boot serial console

class UBoot:
    PROMPT = b"=> "

    def __init__(self, port, baud=1152000):
        import serial
        self.ser = serial.Serial(port, baud, timeout=0.05)

    def read_until(self, token, timeout):
        buf = b""
        end = time.time() + timeout
        while time.time() < end:
            d = self.ser.read(4096)
            if d:
                sys.stdout.write(d.decode(errors="replace").replace("\r", ""))
                sys.stdout.flush()
                buf += d
                if token in buf:
                    return buf
        return None

    def break_in(self, timeout=30):
        """Ctrl-C out of the HID upgrade mode and the autoboot countdown."""
        end = time.time() + timeout
        while time.time() < end:
            self.ser.write(b"\x03")
            if self.read_until(self.PROMPT, 0.3) is not None:
                self.ser.write(b"\r")
                if self.read_until(self.PROMPT, 1) is not None:
                    return True
        return False

    def cmd(self, line, timeout=10):
        self.ser.reset_input_buffer()
        self.ser.write(line.encode() + b"\r")
        return self.read_until(self.PROMPT, timeout)

    def stream(self, seconds):
        self.read_until(b"\0never\0", seconds)

# ---------------------------------------------------------------- commands

KADDR, RDADDR, DTADDR = 0x21800000, 0x23000000, 0x24800000
RAM_BOOTARGS = "earlycon keep_bootcon console=ttyS0,1152000 root=/dev/ram0 rdinit=/init"

# ---------------------------------------------------------------- U-Boot autoboot patch

UBOOT_TEXT = 0x20001000       # uboot0.img: OTRA 0x40 + uImage header 0x40, payload linked here
UBOOT_PAYLOAD = 0x80
UBOOT_PATCHES = {  # addr: (original, patched)
    0x2001a790: ("eaad0094", "1f2003d5"),   # bl usb_booting -> nop
}
ENV_FIRST = b"bootargs=console=ttyS0,115200"


def patch_uboot(img, env):
    """Skip the HID upgrade trap and replace entries of the built-in default env."""
    u = bytearray(img)
    for addr, (orig, new) in UBOOT_PATCHES.items():
        o, orig, new = addr - UBOOT_TEXT + UBOOT_PAYLOAD, bytes.fromhex(orig), bytes.fromhex(new)
        if u[o:o + len(orig)] != orig:
            sys.exit(f"U-Boot bytes at {addr:#x} differ: not the P1 v2.0.5-v2.1.2 U-Boot")
        u[o:o + len(new)] = new
    start = u.find(ENV_FIRST)
    end = u.find(b"\0\0", start)
    if start < 0 or end < 0:
        sys.exit("U-Boot default environment not found")
    old = [e.split(b"=", 1) for e in bytes(u[start:end]).split(b"\0")]
    new = dict(old)
    for k, v in env.items():  # None removes the entry
        if v is None:
            new.pop(k.encode(), None)
        else:
            new[k.encode()] = v.encode()
    blob = b"\0".join(k + b"=" + v for k, v in new.items())
    if len(blob) > end - start:
        sys.exit(f"patched U-Boot env too long ({len(blob)} > {end - start} B)")
    u[start:end] = blob.ljust(end - start, b"\0")
    # legacy uImage header at 0x40: data CRC over the payload, then header CRC
    size = struct.unpack_from(">I", u, 0x40 + 12)[0]
    struct.pack_into(">I", u, 0x40 + 24, zlib.crc32(u[UBOOT_PAYLOAD:UBOOT_PAYLOAD + size]))
    struct.pack_into(">I", u, 0x40 + 4, 0)
    struct.pack_into(">I", u, 0x40 + 4, zlib.crc32(u[0x40:0x80]))
    # OTRA header: +0x10 uImage size, +0x20 byte sum over it
    n = struct.unpack_from("<I", u, 0x10)[0]
    struct.pack_into("<I", u, 0x20, sum(u[0x40:0x40 + n]) & 0xFFFFFFFF)
    return bytes(u)


def read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError as e:
        sys.exit(f"{path}: {e.strerror} (built ar9311_artosyn_artlynk-p1 with the stock image?)")


def cmd_spl(a):
    hdr, payload, load = parse_loader(a.loader)
    run_session([(load, payload, "spl"), (HDR_ADDR, hdr, "imgi hdr")], timeout=10)
    print("started - watch the serial console")


def aio_build(images):
    """The images are an ar9311_artosyn_artlynk-p1-aio build's (P1 SKY AIO)."""
    return (os.path.exists(os.path.join(images, "artlynk-p1-aio.dtb")) and
            not os.path.exists(os.path.join(images, "proxima-9311-air.dtb")))


def boot_uboot(a, extra=(), env=None):
    """Session 1: patched SPL + virtual flash; session 2: U-Boot (+ extra) into DDR."""
    blobs = os.path.join(a.images, "artlynk-p1")
    _, payload, load = parse_loader(os.path.join(blobs, "loader.bin"))
    aio = aio_build(a.images)
    if aio:
        print("P1 SKY AIO build: the AIO's flash pad setup in the SPL")
    hdr, spl = imgi_header(load, patch_spl(payload, aio))
    vflash = build_vflash(read(os.path.join(blobs, "vendor.img")))
    uboot = read(os.path.join(blobs, "uboot0.img"))
    if env:
        uboot = patch_uboot(uboot, env)

    print("session 1: patched SPL + virtual flash")
    d = _rom()
    if d is not None:
        print(f"  ROM device: {({1: 'low', 2: 'full', 3: 'high'}).get(getattr(d, 'speed', None), '?')} speed")
    old = run_session([(VFLASH_BASE, vflash, "vflash"), (FAKE_DEV, fake_dev(), "fake dev"),
                       (load, spl, "spl"), (HDR_ADDR, hdr, "imgi hdr")], timeout=10)
    watch_usb()
    print("DDR training, waiting for the ROM to come back ...")
    # sram test: the virtual flash again, the same bytes -- shows the ROM's
    # second session takes a long write at all, before any goes to DDR
    run_session([(VFLASH_BASE, vflash, "sram test"), (a.uboot_addr, uboot, "u-boot"), *extra],
                timeout=40, not_addr=old,
                regs=[(UBOOT_PTR_REG, a.uboot_addr)], probe=(a.uboot_addr, uboot[:4]))
    _watch["t0"] = None
    print("U-Boot started")


def cmd_uboot(a):
    boot_uboot(a)
    print(f"started - U-Boot on {a.serial or 'the serial console (--serial)'} at 1152000 baud "
          "(Ctrl-C twice for the prompt)")


def cmd_linux(a):
    kernel = read(os.path.join(a.images, "uImage.ar9311"))
    if a.dtb is None:
        # the P1 SKY build's, else the AIO build's
        a.dtb = next((d for d in ("proxima-9311-air.dtb", "artlynk-p1-aio.dtb")
                      if os.path.exists(os.path.join(a.images, d))), "proxima-9311-air.dtb")
    if a.nand_root and a.dtb == "artlynk-p1-aio.dtb" and a.via != "stock-uboot":
        sys.exit("--flash-root on the AIO: only with --via stock-uboot (the mask-ROM path's "
                 "U-Boot is set up for the SKY's NAND)")
    dtb = read(os.path.join(a.images, a.dtb))
    if kernel[:4] != b"OTRA":
        sys.exit("uImage.ar9311: not the OTRA kernel container")

    if a.via == "stock-uboot":
        # No mask ROM: stock's SPL trains DDR and starts U-Boot, and we drive
        # its USB loader. The fingerprints below are the AIO's stock 2.1.2
        # U-Boot, so this path is for the AIO build only.
        if a.dtb != "artlynk-p1-aio.dtb":
            sys.exit("--via stock-uboot is for the P1 SKY AIO build (its stock 2.1.2 U-Boot is "
                     "the one fingerprinted here); build ar9311_artosyn_artlynk-p1-aio.")
        initrd = None if a.nand_root else read(os.path.join(a.images, "rootfs.cpio.gz"))
        if a.nand_root:
            # The flash boot's command line: the dtb's (post-image.sh:
            # root=/dev/mtdblock17 = userapp1, init=/init for the overlay in
            # rootfs_data) plus what the SPL appends when bank 1 boots
            # (mtdparts=artosyn_qspi:..., which this kernel's spi0.0 ignores,
            # and part_info=). U-Boot would put its own environment's
            # bootargs (stock: mem=512m, mtdblock14) in their place if none
            # were set.
            bootargs = a.bootargs or dtb_bootargs(dtb)
            if not bootargs or "root=/dev/mtdblock17" not in bootargs.split():
                sys.exit(f"--flash-root: {a.dtb}'s command line does not mount userapp1 "
                         f"(root=/dev/mtdblock17): {bootargs!r}")
            if not a.bootargs and not a.no_spl_suffix:
                bootargs += AIO_SPL_BANK1_SUFFIX
        else:
            bootargs = a.bootargs or ("console=ttyS0,1152000 earlycon loglevel=7 mem=128M "
                                      "clk_ignore_unused root=/dev/ram0 rdinit=/init")
        print(f"  kernel command line: {bootargs}")
        if not set(bootargs) <= _PLAIN_BOOTARGS:
            # not through U-Boot's command parser: in the dtb, U-Boot's cleared
            dtb, bootargs = fdt_set_bootargs(dtb, bootargs), None
            print("  (it goes in through the device tree's /chosen/bootargs)")
        boot_via_stock_uboot(a, kernel, dtb, initrd, bootargs)
        if a.serial:
            console = UBoot(a.serial)
            console.stream(a.follow)
        return

    extra = [(KADDR, kernel, "kernel"), (DTADDR, dtb, "dtb")]
    if a.nand_root:
        # With "ubi.mtd=" in its bootargs this U-Boot takes the boot for a
        # flash boot: it rewrites the number to the active slot's userapp and
        # replaces bootcmd with one loading that slot's kernelN/dtbN from the
        # NAND ("Regenerate: ..."). So U-Boot gets no bootargs at all, and the
        # kernel the dtb's own: the flash boot's (board/ar9311/post-image.sh),
        # with ubi.mtd=18 = userapp1 whatever slot is active.
        if a.bootargs and "ubi.mtd=" in a.bootargs:
            sys.exit("--nand-root: U-Boot would boot the active slot from flash for bootargs "
                     "with ubi.mtd=; the dtb's command line has it")
        # Without bootargs U-Boot also skips its own GPT read ("part info"), and
        # then never sets up the SPI-NAND: the kernel reads a garbage chip ID
        # ("unknown raw ID", probe -95), finds no MTD and no userapp1. A read
        # of gpt0's first page does it instead (into DDR the kernel reserves).
        assert KADDR + len(kernel) < DTADDR
        rd = "-"
        nand_init = "mtd read spi-nand0 0x26000000 0x100000 0x800; "
        bootargs = a.bootargs
    else:
        initrd = read(os.path.join(a.images, "rootfs.cpio.gz"))
        assert KADDR + len(kernel) < RDADDR and RDADDR + len(initrd) < DTADDR
        extra.insert(1, (RDADDR, initrd, "initrd"))
        rd = f"{RDADDR:#x}:{len(initrd):#x}"
        nand_init = ""
        bootargs = a.bootargs or RAM_BOOTARGS

    bootcmd = ("setenv initrd_high 0xffffffffffffffff; setenv fdt_high 0xffffffffffffffff; "
               f"{nand_init}bootm {KADDR:#x} {rd} {DTADDR:#x}")
    boot_uboot(a, extra=extra, env={"bootcmd": bootcmd, "bootargs": bootargs, "bootdelay": "0"})
    if not a.serial:
        print("started - U-Boot autoboots the kernel (--serial TTY to watch)")
        return
    # Opened only now: opening the serial port toggles DTR/RTS.
    console = UBoot(a.serial)
    if not a.root_password:
        console.stream(a.follow)
        return
    # A fresh OpenIPC is unclaimed: root has no password and its login shell
    # (openipc-claim) runs `passwd root`. An image that ships the Majestic
    # EULA asks for acceptance first -- that is for the owner to type, so
    # stop there instead.
    if console.read_until(b"login:", a.follow) is None:
        sys.exit("\nno login prompt")
    console.ser.write(b"root\r")
    if console.read_until(b"New password:", 20) is None:
        sys.exit("\nno password prompt (already claimed, or the EULA question: answer it yourself)")
    console.ser.write(a.root_password.encode() + b"\r")
    if console.read_until(b"Retype password:", 10) is None:
        sys.exit("\npasswd did not ask again")
    console.ser.write(a.root_password.encode() + b"\r")
    console.stream(5)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("spl", help="load and start an IMGI loader")
    p.add_argument("loader")
    p.set_defaults(fn=cmd_spl)

    for name, fn, help_ in (("uboot", cmd_uboot, "patched SPL, then the stock U-Boot"),
                            ("linux", cmd_linux, "as uboot, plus the build's kernel/initramfs/dtb")):
        p = sub.add_parser(name, help=help_)
        p.add_argument("--images", default=DEFAULT_IMAGES, help=f"build output/images (default {DEFAULT_IMAGES})")
        p.add_argument("--uboot-addr", type=lambda v: int(v, 0), default=0x21000000)
        p.add_argument("--serial", default="/dev/ttyUSB0" if name == "uboot" and os.name == "posix" else None,
                       help="serial console" + (" (optional: boot log, --root-password)" if name == "linux" else ""))
        p.set_defaults(fn=fn)
        if name == "linux":
            p.add_argument("--dtb", default=None,
                           help="dtb in --images (default: proxima-9311-air.dtb, else artlynk-p1-aio.dtb)")
            p.add_argument("--nand-root", "--flash-root", dest="nand_root", action="store_true",
                           help="no initramfs: mount the rootfs flashed to userapp1 (slot B), whatever "
                                "slot is active (AIO: --via stock-uboot, the dtb's flash-boot command line)")
            p.add_argument("--bootargs",
                           help="kernel command line (default: initramfs, or with --nand-root the dtb's)")
            p.add_argument("--follow", type=float, default=90, help="seconds of boot log to show")
            p.add_argument("--root-password", help="claim the booted system with this root password")
            p.add_argument("--via", choices=("maskrom", "stock-uboot"), default="maskrom",
                           help="maskrom (default): the CLK-bridge mask-ROM path; stock-uboot: "
                                "no bridge -- drive the AIO's stock U-Boot USB loader (on stock "
                                "and on our AIO images; use --reboot-ssh to get it there)")
            p.add_argument("--reboot-ssh", nargs="?", const="192.168.3.99", metavar="HOST",
                           help="SSH into the AIO (default 192.168.3.99 = stock, else .100; "
                                "OpenIPC: 192.168.3.104) and reboot it into its USB loader "
                                "(stock: fb_reboot 9311; OpenIPC: devmem 0xa106138 32 3 + "
                                "reboot); for --via stock-uboot")
            p.add_argument("--save-cmdline", metavar="FILE",
                           help="--reboot-ssh: save the unit's /proc/cmdline (taken just before "
                                "the reboot) to FILE")
            p.add_argument("--no-spl-suffix", action="store_true",
                           help="--flash-root on the AIO: the dtb's command line only, without "
                                "the mtdparts=/part_info= the SPL appends on a flash boot")
            p.add_argument("--loader-timeout", type=float, default=60,
                           help="seconds to wait for the stock U-Boot gadget (--via stock-uboot)")
            p.add_argument("--no-trap", action="store_true",
                           help="--via stock-uboot: do not preset the crash-trap boot word (0x202)")

    a = ap.parse_args()
    if getattr(a, "root_password", None) and not a.serial:
        ap.error("--root-password needs --serial")
    if getattr(a, "reboot_ssh", None) and a.via != "stock-uboot":
        ap.error("--reboot-ssh is for --via stock-uboot")
    if getattr(a, "save_cmdline", None) and not a.reboot_ssh:
        ap.error("--save-cmdline needs --reboot-ssh")
    a.fn(a)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
BUILD_CMDS for artlynk-p1-vendor-firmware (see the sibling .mk).

Extracts the proprietary blobs ar9311_artosyn_artlynk-p1 needs from BetaFPV's
stock P1 SKY OTA image (P1_SKY_*.img, Artosyn "ARTO" container) into
BINARIES_DIR/artlynk-p1/:

  ar8030.img            the stock P1 AR8030 baseband firmware (bb_demo_air.img),
                        for reference only: the target runs the Ascent air
                        firmware (package/ascent-vendor-firmware)
  bb_config_air.json    the stock P1 AR8030 RF config (air unit as DEV)
  p1_ascent_air.json    the P1 as AP with the Ascent link settings, built from
                        the ar8030 package's config (see make_ap_config());
                        the ar8030 package installs it as ar8030.json
  wave521c_k3_codec_fw.bin
                        Wave521C codec firmware (stock /usr/bin/chagall.bin.gz),
                        requested by the wave5 V4L2 driver as cnm/...
  nt99235-tuning-preview-fpv.bin, sc231ai-tuning-preview-fpv.bin
                        ISP tuning for the P1's two cameras, the NT99235 and
                        the SC231AI (stock usr/usrdata/tunning/), requested by
                        the Artosyn ISP drivers as artosyn/...
  loader.bin, uboot0.img, vendor.img, p1.dtb
                        stock SPL, U-Boot, DDR training firmware and DT, for
                        booting a board over USB (devices/ar9311_artosyn_artlynk-p1/
                        scripts/ar9311-usbboot.py)
  stock-image           the stock image's path and release name, one per line,
                        for the OpenIPC image post-image.sh builds in its layout:
                        the P1 SKY image, or for ar9311_artosyn_artlynk-p1-aio
                        the P1 SKY AIO one (argv[5]/[6], below)

Nothing is committed. The stock image is the release the .mk pins (argv[4]):
$ARTLYNK_P1_VENDOR_IMG if set, else <builder>/cache/vendor-images/
<release>.img; if that is missing, devices/ar9311_artosyn_artlynk-p1/scripts/
fetch-vendor-img.sh downloads BetaFPV's Google Drive copy (file id from the
.mk, argv[3]) to that name, and only if that fails the newest
cache/vendor-images/P1_SKY_v*.img stands in. The image names the release
(its file name). It has to be a P1 SKY image: header product "P1_SKY" (up to
2.0.x) or "HM" (2.1.x), on NAND (flash type 2); the P1 SKY AIO's images say
"HM" too, but are NOR ones (flash type 0, another partition layout).

The P1 SKY AIO (BetaFPV's "Matrix 1S AIO P1 HD VTX", ar9311_artosyn_artlynk-
p1-aio) is the same board on a SPI-NOR. Its blobs are the SKY image's (the
same baseband, RF calibration and ISP tuning; its codec firmware is a "lowmem"
build of the one the wave5 driver here is run with), so they still come from
the SKY image. Only its update images' layout differs: given the AIO release
and file id (argv[5], argv[6]), the AIO image is found the same way
($ARTLYNK_P1_AIO_VENDOR_IMG, cache/vendor-images/<release>.img, BetaFPV's
Google Drive copy, the newest cache/vendor-images/P1_SKY_AIO_v*.img) and
stock-image names it instead; without it there is no stock-image, never the
SKY one (a NAND image for a NOR board).

Fails the build, like ascent-vendor-firmware, when a stock image or host tool
is missing or a blob the image needs can't be extracted: an image without
them has no video or no working radio. Only the stock baseband image
(reference only) and the USB-boot files are optional. Host prerequisites
(not Buildroot packages):
python-lzo (pip install python-lzo), ubi_reader (pip install ubi_reader);
unsquashfs comes from $HOST_DIR (host-squashfs).
"""
import glob
import gzip
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FDT_MAGIC = b"\xd0\x0d\xfe\xed"
ARTO_MAGIC = b"OTRA"  # 0x4152544f little-endian
# header product: P1_SKY up to 2.0.x, HM since 2.1.x (the AIO's too, but NOR)
SKY_PRODUCTS = (b"P1_SKY", b"HM")
FLASH_NAND = 2
FLASH_NOR = 0

# stock rootfs path -> output name; all required but OPTIONAL_ROOTFS_FILES
ROOTFS_FILES = {
    "usr/usrdata/ar813x/bb_demo_air.img": "ar8030.img",
    "usr/usrdata/ar813x/bb_config_air.json": "bb_config_air.json",
    "usr/bin/chagall.bin.gz": "chagall.bin.gz",
    "usr/usrdata/tunning/nt99235_tuning_preview_fpv.bin": "nt99235-tuning-preview-fpv.bin",
    "usr/usrdata/tunning/sc231_tuning_preview_fpv.bin": "sc231ai-tuning-preview-fpv.bin",
}
# the stock P1 baseband image, kept for reference only (the target runs the Ascent one)
OPTIONAL_ROOTFS_FILES = {"usr/usrdata/ar813x/bb_demo_air.img"}


def warn(msg):
    print(f"artlynk-p1-vendor-firmware: WARNING: {msg}", file=sys.stderr)


class VendorFirmwareError(Exception):
    pass


def fail(msg):
    raise VendorFirmwareError(msg)


def sky_image(img):
    """None if img is a stock P1 SKY image, else why not."""
    with open(img, "rb") as f:
        hdr = f.read(0x100)
    if hdr[:4] != ARTO_MAGIC:
        return "not an ARTO image"
    product = hdr[0x80:0xc0].split(b"\0")[0]
    if product not in SKY_PRODUCTS or hdr[6] != FLASH_NAND:
        return f"product {product.decode(errors='replace')!r}, flash type {hdr[6]}: not a P1 SKY image"
    return None


def aio_image(img):
    """None if img is a stock P1 SKY AIO image (NOR), else why not."""
    with open(img, "rb") as f:
        hdr = f.read(0x100)
    if hdr[:4] != ARTO_MAGIC:
        return "not an ARTO image"
    product = hdr[0x80:0xc0].split(b"\0")[0]
    if product != b"HM" or hdr[6] != FLASH_NOR:
        return f"product {product.decode(errors='replace')!r}, flash type {hdr[6]}: not a P1 SKY AIO image"
    return None


def find_image(binaries_dir, file_id, release, env_name="ARTLYNK_P1_VENDOR_IMG",
               fallback="P1_SKY_v[0-9]*.img"):
    env = os.environ.get(env_name)
    if env:
        return Path(env) if Path(env).is_file() else None
    # BINARIES_DIR = <builder>/openipc/output/images
    builder = Path(binaries_dir).resolve().parents[2]
    if release:
        pinned = builder / f"cache/vendor-images/{release}.img"
        if pinned.is_file():
            return pinned
        fetch = builder / "devices/ar9311_artosyn_artlynk-p1/scripts/fetch-vendor-img.sh"
        env = dict(os.environ, **({"FILE_ID": file_id} if file_id else {}))
        if fetch.is_file() and subprocess.run([str(fetch), str(pinned)], env=env).returncode == 0:
            return pinned
        warn(f"could not fetch {release}")
    hits = sorted(glob.glob(str(builder / "cache/vendor-images" / fallback)), key=os.path.getmtime)
    if hits:
        warn(f"using {hits[-1]} instead")
        return Path(hits[-1])
    return None


def extract_rootfs_files(userapp_img, out, tmp, host_dir):
    if not shutil.which("ubireader_extract_images"):
        fail("ubireader_extract_images not found (pip install ubi_reader)")
    unsquashfs = Path(host_dir, "bin/unsquashfs") if host_dir else None
    unsquashfs = str(unsquashfs) if unsquashfs and unsquashfs.exists() else shutil.which("unsquashfs")
    if not unsquashfs:
        fail("unsquashfs not found")
    ubi_out = tmp / "ubi"
    subprocess.run(["ubireader_extract_images", "-o", str(ubi_out), str(userapp_img)],
                   check=True, stdout=subprocess.DEVNULL)
    vols = [p for p in ubi_out.rglob("*") if p.is_file() and p.read_bytes()[:4] == b"hsqs"]
    if not vols:
        fail("no squashfs volume in the stock userapp UBI image")
    root = tmp / "root"
    subprocess.run([unsquashfs, "-no-xattrs", "-d", str(root), str(vols[0]), *ROOTFS_FILES],
                   check=True, stdout=subprocess.DEVNULL)
    for src, name in ROOTFS_FILES.items():
        if (root / src).is_file():
            shutil.copy(root / src, out / name)
        elif src in OPTIONAL_ROOTFS_FILES:
            warn(f"stock rootfs has no {src}")
        else:
            fail(f"stock rootfs has no {src}")
    gz = out / "chagall.bin.gz"
    if gz.is_file():
        (out / "wave521c_k3_codec_fw.bin").write_bytes(gzip.decompress(gz.read_bytes()))
        gz.unlink()


# One power sub-band above the whole channel table (top entry 6395 MHz), in kHz.
P1_CALI_SUB_BAND_KHZ = 7000000


def ascent_power_calibration(p1_cali):
    """The stock P1 PA calibration in the layout the Ascent air firmware parses.

    The P1's table ("default", "closeloop" rows "5dbm".."32dbm") has one band:
    {A gain, A fine, B gain, B fine} per row. The Ascent air firmware reads
    "sub_bands" (kHz bounds) and rows "9dbm".."39dbm" of {gain, fine} per
    sub-band and path into a buffer it never zeroes: without "sub_bands" the
    sub-band count and bounds are heap leftovers (a P1 once ran with 89), and
    every missing row or column is too. One sub-band covering every channel
    makes the P1's four values columns 0 and 1, the only ones read; rows above
    the P1's top one repeat it (the table is flat from 26 dBm up).
    """
    rows = p1_cali["default"]["closeloop"]
    have = sorted(int(k[:-3]) for k in rows if k.endswith("dbm") and k[:-3].isdigit())
    closeloop = {}
    for dbm in range(9, 40):
        below = [k for k in have if k <= dbm]
        row = rows["%ddbm" % (below[-1] if below else have[0])]
        if len(row) != 4:
            warn("P1 power calibration row %ddbm has %d values, not 4" % (dbm, len(row)))
        closeloop["%ddbm" % dbm] = row
    return {"default": {"sub_bands": [P1_CALI_SUB_BAND_KHZ], "closeloop": closeloop}}


def make_ap_config(out):
    """p1_ascent_air.json: the Ascent air config with the P1's own power setup.

    The P1 runs the Ascent air firmware (as AP, like an Ascent air unit), so
    the ar8030 package's (Ascent) air config is the base: link parameters,
    the full 42-entry channel table (a shorter table shifts the channel
    indices against the ground's) and 2TX_STBC broadcast. Only the P1's
    own PA setup comes from the stock P1 config: the power section and the
    PA calibration (converted, see ascent_power_calibration()). Keep
    2TX_STBC even though the P1 has one TX chain: the P1 only has RF port A
    fitted, and under the Ascent firmware 1TX goes out on port B. The stock
    "board" key is not carried over; the Ascent firmware has no board
    profiles, the P1's board setup is the device's /usr/sbin/p1-fem.
    """
    import json

    ascent = HERE.parent / "ar8030/files/lib/firmware/ar8030/ar8030.json"
    stock = out / "bb_config_air.json"
    if not (ascent.is_file() and stock.is_file()):
        fail("no Ascent ar8030.json or stock bb_config_air.json - no p1_ascent_air.json")
    p1, cfg = json.loads(stock.read_text()), json.loads(ascent.read_text())
    cfg["baseband"]["power_calibration"] = ascent_power_calibration(p1["baseband"]["power_calibration"])
    cfg["baseband"]["basic"]["power"] = p1["baseband"]["basic"]["power"]
    (out / "p1_ascent_air.json").write_text(json.dumps(cfg, indent=1))


def main():
    binaries_dir = sys.argv[1]
    host_dir = sys.argv[2] if len(sys.argv) > 2 else None
    file_id = sys.argv[3] if len(sys.argv) > 3 else None
    release = sys.argv[4] if len(sys.argv) > 4 else None
    aio_file_id = sys.argv[5] if len(sys.argv) > 5 else None
    aio_release = sys.argv[6] if len(sys.argv) > 6 else None
    out = Path(binaries_dir, "artlynk-p1")
    out.mkdir(parents=True, exist_ok=True)
    (out / "stock-image").unlink(missing_ok=True)

    if aio_release:
        aio = find_image(binaries_dir, aio_file_id, aio_release, "ARTLYNK_P1_AIO_VENDOR_IMG",
                         "P1_SKY_AIO_v[0-9]*.img")
        why = aio_image(aio) if aio else f"{aio_release}.img not found"
        if why:
            fail(f"{why} - no OpenIPC update image for the P1 SKY AIO")
        else:
            print(f"artlynk-p1-vendor-firmware: update image layout from {aio}")
            (out / "stock-image").write_text(f"{aio.resolve()}\n{aio.stem}\n")

    img = find_image(binaries_dir, file_id, release)
    if img is None:
        fail(f"stock P1 SKY image not found (set ARTLYNK_P1_VENDOR_IMG or put {release}.img in "
             "cache/vendor-images/)")
    why = sky_image(img)
    if why:
        fail(f"{img}: {why}")
    print(f"artlynk-p1-vendor-firmware: using {img}")
    if not aio_release:
        (out / "stock-image").write_text(f"{img.resolve()}\n{img.stem}\n")

    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        parts = tmp / "parts"
        r = subprocess.run([sys.executable, str(HERE / "p1_ota_extract.py"), str(img), str(parts)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if r.returncode != 0 or not parts.is_dir():
            fail(f"OTA extraction failed (python-lzo installed?): {r.stderr.strip()[-300:]}")

        for name in ("loader.bin", "uboot0.img", "vendor.img"):
            if (parts / name).is_file():
                shutil.copy(parts / name, out / name)
        if (parts / "dtb0.img").is_file():
            d = (parts / "dtb0.img").read_bytes()
            i = d.find(FDT_MAGIC)
            if i >= 0:
                (out / "p1.dtb").write_bytes(d[i:i + struct.unpack_from(">I", d, i + 4)[0]])
        if not (parts / "userapp0.img").is_file():
            fail("no userapp0.img in the stock image")
        try:
            extract_rootfs_files(parts / "userapp0.img", out, tmp, host_dir)
        except subprocess.CalledProcessError as e:
            fail(f"stock rootfs extraction failed: {e}")

    make_ap_config(out)
    for f in sorted(out.iterdir()):
        print(f"  {f.name}: {f.stat().st_size} B")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VendorFirmwareError as e:
        print(f"artlynk-p1-vendor-firmware: ERROR: {e}", file=sys.stderr)
        sys.exit(1)

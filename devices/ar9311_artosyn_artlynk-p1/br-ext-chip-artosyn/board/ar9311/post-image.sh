#!/bin/sh
#
# ar9311_artosyn_artlynk-p1 / ar9311_artosyn_artlynk-p1-aio post-image.
#
# uImage.ar9311: the arm64 Image in the container the stock SPL/U-Boot boot
# (it rejects a raw `booti`), same layout as the stock kernel0/kernel1
# partitions (see MissingLynk's glue/flash/mkkernel.py):
#   64 B OTRA header: "OTRA", +0x0c load address, +0x10 size of what
#        follows padded to 256 B, +0x20 byte sum over it (bootm ignores the
#        sum; it is filled in as in the stock kernel0, for the SPL's flash boot)
#   legacy uImage, comp=lz4, load/entry 0x200a0000
#   LZ4 frame with independent 4 MiB blocks and a content checksum -- the
#        lz4 CLI's defaults with -B7; U-Boot rejects linked blocks
#
# The install image: <stock release>_OpenIPC_<builder sha>.img, BetaFPV's
# update image layout (scripts/ar9311-image.py) with this build's kernel,
# dtb and rootfs in it, which /usr/sbin/sysupgrade flashes into the slot not
# running. SinYine_F1_TX_99991231_OpenIPC_<sha>.bin (NAND builds only) is the
# image for SinYine's F1 TX (the same board with both RF paths fitted): the
# same image with rootfs-sinyine.ubi, see below. Its stock goggles' update
# takes SinYine_F1_TX_<date>_* from the card's root, the newest date (the
# fourth field) first, so 99991231 wins over every stock release on the card.
# The stock SPL boots the active slot itself (Falcon): it loads kernelN and
# dtbN and takes the kernel command line from the dtb, rewriting in place the
# number that names the slot's userapp, so it must stay numeric.
# init=/init runs OpenIPC's /init, which puts the rootfs_data overlay over the
# read-only rootfs before /sbin/init.
#
# Two flashes, told apart by the rootfs the defconfig builds:
#
# - P1 SKY, SPI-NAND (BR2_TARGET_ROOTFS_UBIFS): rootfs.ubi (ubinize.cfg),
#   the rootfs as UBIFS plus its rootfs_data volume, for userapp0/1; the SPL
#   rewrites ubi.mtd= (17 for userapp0, 18 for userapp1). RAM boot is
#   unaffected: U-Boot's bootargs replace the dtb's.
# - P1 SKY AIO, SPI-NOR: rootfs.squashfs, made here from rootfs.tar, written
#   raw to userapp0/1; the SPL rewrites root=/dev/mtdblockN (16 for userapp0,
#   17 for userapp1, see artlynk-p1-aio.dts). The overlay is one jffs2
#   partition for both slots (rootfs_data, behind userapp1). The kernel slot
#   is 0x3a0000 bytes, hence -12 and the kernel config the AIO trims it with
#   (artlynk-p1-aio.config).
#
# No firmware.bin: firmware's repack takes one for a NOR split image
# (uImage + squashfs) now. Neither BR2_TARGET_ROOTFS_UBI nor
# BR2_TARGET_ROOTFS_SQUASHFS is set for the same reason (their repack wants a
# uImage of at most 4 MiB / 2 MiB); the images are built here instead.

set -e
LOAD=0x200a0000
BOARD_DIR=$(dirname "$0")
SOC=ar9311

if grep -q '^BR2_TARGET_ROOTFS_UBIFS=y' "${BR2_CONFIG}"; then
	FLASH=nand
	DTB=proxima-9311-air.dtb
	BOOTARGS="earlycon console=ttyS0,1152000 ubi.mtd=18 root=ubi0:rootfs rootfstype=ubifs ro init=/init"
	LZ4_LEVEL=-9
else
	FLASH=nor
	DTB=artlynk-p1-aio.dtb
	BOOTARGS="earlycon console=ttyS0,1152000 root=/dev/mtdblock17 rootfstype=squashfs ro init=/init"
	LZ4_LEVEL=-12
fi

cd "${BINARIES_DIR}"

"${HOST_DIR}/bin/lz4" -B7 ${LZ4_LEVEL} -f -q Image Image.lz4
"${HOST_DIR}/bin/mkimage" -A arm64 -O linux -T kernel -C lz4 \
	-a ${LOAD} -e ${LOAD} -n Sirius -d Image.lz4 uImage.lz4 >/dev/null

size=$(stat -c %s uImage.lz4)
padded=$(( (size + 255) / 256 * 256 ))
head -c $((padded - size)) /dev/zero >> uImage.lz4
python3 - ${LOAD} uImage.lz4 <<'PY' > uImage.${SOC}
import struct, sys
load, body = int(sys.argv[1], 0), open(sys.argv[2], "rb").read()
h = bytearray(0x40)
h[0:4] = b"OTRA"
struct.pack_into("<II", h, 0x0c, load, len(body))
struct.pack_into("<I", h, 0x20, sum(body) & 0xFFFFFFFF)
sys.stdout.buffer.write(bytes(h) + body)
PY
rm -f Image.lz4 uImage.lz4

"${HOST_DIR}/bin/fdtput" -t s ${DTB} /chosen bootargs "${BOOTARGS}"

if [ ${FLASH} = nand ]; then
	"${HOST_DIR}/sbin/ubinize" -o rootfs.ubi -p 0x20000 -m 2048 -s 2048 \
		"${BOARD_DIR}/ubinize.cfg"
	ROOTFS=rootfs.ubi
else
	# From Buildroot's rootfs.tar, which keeps owners, modes and the
	# setuid bits. xz and 128 KiB blocks, as stock's AIO squashfs.
	rm -f rootfs.squashfs
	"${HOST_DIR}/bin/sqfstar" -comp xz -b 131072 -no-xattrs -quiet rootfs.squashfs \
		< rootfs.tar
	ROOTFS=rootfs.squashfs
fi

# Against the slot-B partitions.
check() {
	file=$1 limit=$2
	size=$(stat -c %s "$file")
	echo "- $file: [$((size / 1024))KB/$((limit / 1024))KB]"
	if [ "$size" -gt "$limit" ]; then
		echo "-- does not fit its partition by $((size - limit)) bytes"
		exit 1
	fi
	if [ $((limit - size)) -lt 65536 ]; then
		echo "-- headroom warning: $(((limit - size) / 1024))KB left"
	fi
}
if [ ${FLASH} = nand ]; then
	# userapp1 holds 360 PEBs; UBI keeps 24 of them (see ubinize.cfg),
	# and a bad block takes one more.
	check uImage.${SOC} $((0x600000))
	check ${DTB} $((0x60000))
	check rootfs.ubi $((336 * 0x20000))
else
	check uImage.${SOC} $((0x3a0000))
	check ${DTB} $((0x40000))
	check rootfs.squashfs $((0x830000))
fi

# rootfs-sinyine.ubi (NAND builds): this rootfs for the SinYine F1 TX, two files changed.
# /etc/default/ar8030-transport-tx: both RF paths on (--rf-path-b-off taken
# out) and SinYine's stock power top, 25 dBm (stock pwr_range [5, 25];
# BetaFPV's is 22): --power-levels 300,200,100,25 (25/23/20/14 dBm) instead of
# 150,100,25, the top level the default as stock starts at its 25. And
# --standby-default off: SinYine's stock firmware keeps full power while the
# FC is disarmed, so the low-power mode (--standby-dbm 10) is off until it is
# switched on from the goggles' menu (Drone Settings -> Artosyn -> Low Power When
# Disarmed); the overheat pause still lowers the power. With it on, a
# tester's walk with the FC disarmed (no RC link) ran the downlink at 10 dBm,
# ~14 dB below his armed walk.
# /lib/firmware/ar8030/ar8030.json: the uplink slot in STBC, as SinYine's own
# firmware runs it -- the goggles send on both PAs (they follow the drone's
# slot rx_mode), the drone receives on both antennas. With 1TX the goggles
# drive only path A, which on a tester's SinYine goggles reached the drone
# ~18 dB below path B; STBC gave 12-16 dB more uplink SNR at range.
# Made the way Buildroot made rootfs.ubifs: its own fakeroot script (owners,
# device nodes, mkfs.ubifs) run on a copy of the target.
if [ ${FLASH} = nand ]; then
	FS=${BUILD_DIR}/buildroot-fs/ubifs
	SY=${BUILD_DIR}/buildroot-fs/ubifs-sinyine
	rm -rf "${SY}"
	mkdir -p "${SY}"
	rsync -auH --exclude=/THIS_IS_NOT_YOUR_ROOT_FILESYSTEM "${TARGET_DIR}/" "${SY}/target/"
	defaults=${SY}/target/etc/default/ar8030-transport-tx
	for flag in ' --rf-path-b-off' ' --power-levels 150,100,25' ' --standby-dbm 10'; do
		if ! grep -q -- "^AR8030_LIFECYCLED_ARGS=.*${flag}" "${defaults}"; then
			echo "post-image: no${flag} in /etc/default/ar8030-transport-tx to change for the SinYine image"
			exit 1
		fi
	done
	sed -i -e '/^AR8030_LIFECYCLED_ARGS=/{s/ --rf-path-b-off//;s/ --power-levels 150,100,25/ --power-levels 300,200,100,25/;s/ --standby-dbm 10/ --standby-dbm 10 --standby-default off/}' \
		-e '1i # SinYine F1 TX: the P1 SKY file with both RF paths on (no --rf-path-b-off), SinYine'"'"'s\
# stock power top, 25 dBm: --power-levels 300,200,100,25 (25/23/20/14 dBm), and\
# --standby-default off: full power while disarmed, as stock, until switched on in\
# the goggles'"'"' menu. The notes below are the P1'"'"'s.' \
		"${defaults}"
	cfg=${SY}/target/lib/firmware/ar8030/ar8030.json
	if [ "$(grep -c '"tx_mode":[[:space:]]*"1TX"' "${cfg}")" != 1 ] ||
		[ "$(grep -c '"rx_mode":[[:space:]]*"1T1R"' "${cfg}")" != 1 ]; then
		echo "post-image: lib/firmware/ar8030/ar8030.json has not one 1TX / 1T1R uplink slot to change for the SinYine image"
		exit 1
	fi
	sed -i -e 's/"tx_mode":\([[:space:]]*\)"1TX"/"tx_mode":\1"2TX_STBC"/' \
		-e 's/"rx_mode":\([[:space:]]*\)"1T1R"/"rx_mode":\1"2T2R_STBC"/' "${cfg}"
	sed -e "s#${FS}/target#${SY}/target#g" -e "s#${BINARIES_DIR}/rootfs.ubifs#${BINARIES_DIR}/rootfs-sinyine.ubifs#" \
		"${FS}/fakeroot" > "${SY}/fakeroot"
	if grep -q -e "${FS}/target" -e "${BINARIES_DIR}/rootfs.ubifs" "${SY}/fakeroot"; then
		echo "post-image: Buildroot's ubifs fakeroot script changed shape, no SinYine image"
		exit 1
	fi
	"${HOST_DIR}/bin/fakeroot" -- sh "${SY}/fakeroot"
	sed 's/^image=rootfs.ubifs$/image=rootfs-sinyine.ubifs/' "${BOARD_DIR}/ubinize.cfg" > "${SY}/ubinize.cfg"
	"${HOST_DIR}/sbin/ubinize" -o rootfs-sinyine.ubi -p 0x20000 -m 2048 -s 2048 "${SY}/ubinize.cfg"
	check rootfs-sinyine.ubi $((336 * 0x20000))
fi

# On the stock image package/artlynk-p1-vendor-firmware used (its path and
# release name in artlynk-p1/stock-image). Best-effort like those blobs:
# without the stock image or python-lzo there is no update image.
BUILDER_DIR=$(cd "${BINARIES_DIR}/../../.." && pwd)
rm -f P1_SKY_*_OpenIPC_*.img SinYine_F1_TX_*_OpenIPC_*.bin
if [ -f artlynk-p1/stock-image ]; then
	sha=$(git -C "${BUILDER_DIR}" rev-parse --short HEAD 2>/dev/null || echo unknown)
	git -C "${BUILDER_DIR}" diff --quiet HEAD 2>/dev/null || sha=${sha}-dirty
	pack() {
		python3 "${BUILDER_DIR}/devices/ar9311_artosyn_artlynk-p1/scripts/ar9311-image.py" pack \
			--base "$(sed -n 1p artlynk-p1/stock-image)" --kernel uImage.${SOC} --dtb ${DTB} \
			--userapp "$1" --out "$2"
	}
	if ! pack ${ROOTFS} "$(sed -n 2p artlynk-p1/stock-image)_OpenIPC_${sha}.img" ||
		{ [ ${FLASH} = nand ] && ! pack rootfs-sinyine.ubi "SinYine_F1_TX_99991231_OpenIPC_${sha}.bin"; }; then
		echo "post-image: WARNING: no OpenIPC update image (python-lzo installed?)"
	fi
else
	echo "post-image: WARNING: no stock P1 image to build the OpenIPC update image on"
fi

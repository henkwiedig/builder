#!/bin/sh
#
# BetaFPV P1 SKY and P1 SKY AIO (Artosyn AR9311) -- first-boot settings
#

#
# Set custom upgrade url: the AIO (SPI-NOR) keeps its GPT in "gpt", the SKY
# (SPI-NAND) in gpt0/gpt1
#
if grep -q '"gpt"' /proc/mtd; then
	fw_setenv upgrade 'https://github.com/OpenIPC/builder/releases/download/latest/ar9311_artosyn_artlynk-p1-aio-nor.tgz'
else
	fw_setenv upgrade 'https://github.com/OpenIPC/builder/releases/download/latest/ar9311_artosyn_artlynk-p1-nand.tgz'
fi

#
# No wlandev: the downlink is the AR8030 baseband on SDIO, driven by
# ar8030-transport-tx's artosyn_drv.ko + ar8030d from
# /etc/init.d/S65ar8030-transport-tx, not a WiFi dongle.
#
# No majestic: waybeam's ar9311 backend drives the NT99235 or SC231AI camera and the
# Wave521C encoder, both V4L2 devices on this kernel (/etc/waybeam.json).
#

#
# Set root password
#
echo root:12345 | chpasswd

exit 0

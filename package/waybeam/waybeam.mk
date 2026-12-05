################################################################################
#
# waybeam
#
################################################################################

# The fork's `artosyn` branch, which carries both backends: cv610 (Caddx
# Ascent) and ar9311 (BetaFPV P1, SinYine F1 TX). One pin for both, as in the
# other repos, so a bump moves both images.
#
# To build against a working tree instead, point buildroot at it (no push
# needed, picks up uncommitted edits):
#
#   echo 'WAYBEAM_OVERRIDE_SRCDIR = /home/henk/Dokumente/fpv/OpenIPC/waybeam_venc' \
#       >> $(O)/local.mk
#
# Passing WAYBEAM_OVERRIDE_SRCDIR as a plain environment variable to
# builder.sh/make also works (buildroot picks up any <PKG>_OVERRIDE_SRCDIR
# it finds in its variable space, env included) and does not require
# local.mk. Either way: the rsync from OVERRIDE_SRCDIR only runs once per
# `output/build/waybeam-custom/.stamp_rsynced` — standard buildroot
# behaviour, not specific to this package. Local edits made *after* the
# first sync are invisible to subsequent builds until you force a fresh
# sync with `make waybeam-dirclean` (or `make waybeam-rsync`) first.
#
WAYBEAM_VERSION = c16b6099904ae22afefa522972de41be59cf0f07
WAYBEAM_SITE = https://github.com/henkwiedig/waybeam_venc.git
WAYBEAM_SITE_METHOD = git
# libbin.so (fetched at build time on Hisilicon boards, see near the end
# of this file) is a third-party proprietary Hisilicon binary, not ours
# and not MIT -- named here rather than quietly widening MIT to cover it.
WAYBEAM_LICENSE = MIT, PROPRIETARY (libbin.so)
WAYBEAM_LICENSE_FILES = LICENSE

# The working tree carries ~1.7 GB of downloaded cross-toolchains and a build
# output dir. Neither is wanted (buildroot supplies the compiler) and rsyncing
# them on every OVERRIDE_SRCDIR build would dwarf the 21 MB of actual source.
#
# Also exclude the sensor plugins' own generated .o/.d/.so: sensors/cv610/*
# builds in-tree (Makefile writes objects next to the sources, not to an
# isolated build dir) with -MMD, so its .d files hardcode absolute paths to
# hisilicon-opensdk's checkout at generation time. hisilicon-opensdk tracks a
# moving ref (see general/openipc.fragment's own moving-ref cache handling)
# and its resolved commit can change between builds; when it does, a synced
# stale .d survives and points `-include`d rules at a directory that no
# longer exists ("No rule to make target ... needed by sensor_common.o").
# Bit us in practice: both this build tree's own output/build/waybeam-custom
# *and* the WAYBEAM_OVERRIDE_SRCDIR working tree itself had picked up stale
# ones from building locally against an older opensdk checkout.
#
# Scoped to sensors/*/*/ specifically, NOT a bare "*.d": rsync's exclude glob
# matches directories too, and a bare "*.d" also matches the init.d/
# directory itself (anything ending in ".d", file or dir) — excluded the
# whole init.d/ tree, S95waybeam included, the first time this was tried.
WAYBEAM_OVERRIDE_SRCDIR_RSYNC_EXCLUSIONS = \
	--exclude toolchain --exclude out \
	--exclude 'sensors/*/*/*.o' --exclude 'sensors/*/*/*.d' --exclude 'sensors/*/*/*.so'

ifeq ($(BR2_PACKAGE_WAYBEAM_BACKEND_AR9311),y)
WAYBEAM_SOC_BUILD = ar9311
else
WAYBEAM_SOC_BUILD = cv610
endif

# waybeam's own Makefile defaults CV610_SDK_INC/CV610_SDK_LIB to sibling
# `../openhisilicon` and `../firmware/...` checkouts, which do not exist
# inside a buildroot build tree -- that default is for building waybeam_venc
# standalone. Point CV610_SDK_INC at this build's hisilicon-opensdk package
# dir (headers) and CV610_SDK_LIB at the osdrv package's files/lib (the
# closed-source MPP .so blobs, the same files the install hook below copies
# to the target), and depend on both so they exist before waybeam's build
# step runs. Confirmed on the bench: without this, every cv610_*.c TU fails
# at `#include "ot_common.h"`.
#
# Not the target dir's /usr/lib: waybeam (upstream 0.91.1 on) refuses a
# binary that NEEDs libopus.so.0, and the target's libopus is opus-openipc's,
# SONAME libopus.so.0. Linked against the vendor libopus.so (no SONAME) it
# NEEDs "libopus.so", which the image resolves to opus-openipc through its
# libopus.so symlink (Ascent, bench 2026-12-05).
ifeq ($(WAYBEAM_SOC_BUILD),cv610)
WAYBEAM_DEPENDENCIES = hisilicon-opensdk hisilicon-osdrv-hi3516cv6xx \
	$(call qstrip,$(BR2_PACKAGE_WAYBEAM_SENSOR_FETCH_DEPENDENCY))
endif

# The vendor MPP userspace libraries waybeam links against (-lss_mpi ...) and
# loads at runtime. hisilicon-osdrv-hi3516cv6xx stopped installing them in
# firmware b34d2aa (#2734, 2026-10-31): majestic now links the SDK's static
# archives, so upstream ships no vendor .so. The files are still in that
# package's files/lib/, so install the set it used to, from there: the NEEDED
# closure of the vendor majestic, which covers waybeam's -l list, minus
# libopus.so (opus-openipc builds it). One install command on purpose: a
# missing file fails the build, because an image without these streams
# nothing. cv610 only: the ar9311 backend needs no vendor libraries.
ifeq ($(WAYBEAM_SOC_BUILD),cv610)
WAYBEAM_CV610_MPP_LIBS = \
	libaac_comm.so libaac_dec.so libaac_enc.so \
	libaac_sbr_dec.so libaac_sbr_enc.so \
	libacs.so libaiisp.so libbnr.so libcalcflicker.so \
	libdehaze.so libdnvqe.so libdrc.so \
	libextend_stats.so libir_auto.so libldci.so \
	libmp3_dec.so libmp3_enc.so libmp3_lame.so \
	libot_mpi_isp.so libot_osal.so libsecurec.so \
	libss_ivs_md.so \
	libss_mpi.so libss_mpi_ae.so libss_mpi_audio.so libss_mpi_audio_adp.so \
	libss_mpi_awb.so libss_mpi_isp.so libss_mpi_ive.so \
	libss_mpi_sysbind.so libss_mpi_sysmem.so \
	libsvp_acl.so libupvqe.so libvoice_engine.so \
	libvqe_aec.so libvqe_agc.so libvqe_anr.so libvqe_eq.so \
	libvqe_hpf.so libvqe_hs.so libvqe_record.so libvqe_res.so libvqe_talkv2.so

define WAYBEAM_INSTALL_CV610_MPP_LIBS
	$(INSTALL) -m 755 -d $(TARGET_DIR)/usr/lib
	$(INSTALL) -m 644 -t $(TARGET_DIR)/usr/lib \
		$(addprefix $(HISILICON_OSDRV_HI3516CV6XX_PKGDIR)/files/lib/,$(WAYBEAM_CV610_MPP_LIBS))
endef
WAYBEAM_PRE_BUILD_HOOKS += WAYBEAM_INSTALL_CV610_MPP_LIBS
endif

WAYBEAM_SENSOR_FETCH_SCRIPT = $(call qstrip,$(BR2_PACKAGE_WAYBEAM_SENSOR_FETCH_SCRIPT))
ifneq ($(WAYBEAM_SENSOR_FETCH_SCRIPT),)
# Runs the device-configured fetch script (BR2_PACKAGE_WAYBEAM_SENSOR_
# FETCH_SCRIPT, set in the device's own defconfig -- see this package's
# Config.in) before the package builds, so it can populate $(@D)/
# vendor-sensors/ with this board's sensor tuning presets -- see that
# Config.in entry for the full contract and devices/hi3516cv6xx_artosyn_caddx-
# ascent-lite/general/scripts/fetch-vendor-sensors.py for a worked
# example (CADDX's vendor image, shared with package/ar8030's own
# baseband-firmware fetch via the same pattern). Deliberately not this
# package's own concern: a different board/sensor sources tuning presets
# from a different vendor in a different format, and $(BINARIES_DIR) is
# the one stable way such a script finds the long-lived builder checkout
# from inside a build recipe -- see package/ar8030/ar8030.mk's own
# comment on why $(TOPDIR) is NOT stable enough for this.
#
# BR2_PACKAGE_WAYBEAM_SENSOR_FETCH_DEPENDENCY above (also device-set,
# also optional) is what actually gets this fetch script's own
# dependencies built before this hook runs, with a genuine Buildroot-
# scheduler guarantee. The fetch script can still legitimately produce
# nothing (no network, an upstream format change), in which case
# WAYBEAM_INSTALL_TARGET_CMDS below just installs without any sensor
# tuning rather than failing the build -- the sensor plugin degrades to
# whatever default tuning it carries built in.
define WAYBEAM_FETCH_VENDOR_SENSORS
	$(BR2_EXTERNAL)/$(WAYBEAM_SENSOR_FETCH_SCRIPT) $(BINARIES_DIR) $(@D)/vendor-sensors
endef
WAYBEAM_PRE_BUILD_HOOKS += WAYBEAM_FETCH_VENDOR_SENSORS
endif

# CFLAGS/LDFLAGS have to arrive through the *environment*, not as command-line
# variables. Upstream's Makefile does `CFLAGS += $(COMMON_CFLAGS) ...`, and a
# command-line assignment beats `+=` outright — that would silently drop
# -Iinclude, the forced include of ssc338q_compat.h and -DVENC_VERSION. From
# the environment, `+=` appends the way it is meant to.
WAYBEAM_MAKE_ENV = \
	$(TARGET_MAKE_ENV) \
	CFLAGS="$(TARGET_CFLAGS)" \
	LDFLAGS="$(TARGET_LDFLAGS)"

# HI3516CV610_CC is the compiler the cv610 branch of the Makefile picks up.
# CC_CV610_BIN is separate: it is what the `toolchain-hi3516cv610` prerequisite
# probes with `test -x` before wget'ing OpenIPC's toolchain tarball. Point both
# at buildroot's cross gcc so nothing is downloaded and the build uses the same
# toolchain as the rest of the image.
ifeq ($(WAYBEAM_SOC_BUILD),cv610)
WAYBEAM_MAKE_OPTS = \
	SOC_BUILD=$(WAYBEAM_SOC_BUILD) \
	HI3516CV610_CC=$(TARGET_CC) \
	CC_CV610_BIN=$(TARGET_CC) \
	CV610_SENSOR_PLUGIN=os02k10 \
	CV610_SDK_INC=$(HISILICON_OPENSDK_DIR) \
	CV610_SDK_LIB=$(HISILICON_OSDRV_HI3516CV6XX_PKGDIR)/files/lib
else
# AR9311: plain V4L2 on the kernel's own headers, nothing but the compiler.
WAYBEAM_MAKE_OPTS = \
	SOC_BUILD=$(WAYBEAM_SOC_BUILD) \
	AR9311_CC=$(TARGET_CC)

# WAYBEAM_VERSION above predates the ar9311 backend; until a commit carrying
# it is pinned, the build has to come from WAYBEAM_OVERRIDE_SRCDIR (see the
# top of this file). Fail with that, not with a missing-target error.
define WAYBEAM_CHECK_AR9311_SOURCE
	@test -f $(@D)/src/ar9311_runtime.c || { \
		echo "waybeam: this source has no ar9311 backend -- build with"; \
		echo "  WAYBEAM_OVERRIDE_SRCDIR=/path/to/waybeam_venc (branch ar9311)"; \
		exit 1; }
endef
WAYBEAM_PRE_BUILD_HOOKS += WAYBEAM_CHECK_AR9311_SOURCE
endif

ifeq ($(BR2_PACKAGE_WAYBEAM_JSON_CLI),y)
define WAYBEAM_BUILD_JSON_CLI
	$(WAYBEAM_MAKE_ENV) $(MAKE) -C $(@D) $(WAYBEAM_MAKE_OPTS) json_cli
endef
define WAYBEAM_INSTALL_JSON_CLI
	$(INSTALL) -D -m 0755 $(@D)/out/$(WAYBEAM_SOC_BUILD)/json_cli \
		$(TARGET_DIR)/usr/bin/json_cli
endef
endif

# `stage` (not a manual `build` + `sensor-cv610`) is upstream's own cv610
# packaging target — `stage: build qr-decode` already pulls in `build`, then
# for SOC_BUILD=cv610 stages the sensor .so, the cv610-flavored init script
# and json default, and two files no prior version of this .mk installed at
# all (load-cv610-online, waybeam-cv610.conf) — see the Makefile's own
# `stage` recipe. Building `sensor-cv610` by hand only produced the .so
# in-place under sensors/cv610/os02k10/, never staged into out/cv610/ where
# the install step below reads from — that gap is what the "no rule to make
# .../libsns_os02k10.so" failure downstream of the .d-file fix above traced
# back to.
define WAYBEAM_BUILD_CMDS
	$(WAYBEAM_MAKE_ENV) $(MAKE) -C $(@D) $(WAYBEAM_MAKE_OPTS) stage
	$(WAYBEAM_BUILD_JSON_CLI)
endef

# Most of these come from out/cv610/ (populated by `stage`, not scattered
# source-tree paths): S95waybeam here is init.d/S95waybeam.cv610 (NOT the
# generic init.d/S95waybeam — that one has no PLATFORM_CONFIG or
# CV610_SENSOR_PROFILE handling). waybeam.json is the exception: it's this
# package's own files/waybeam.json below, not upstream's staged
# config/waybeam.default.cv610.json — this repo's copy is what's actually
# live at /etc/waybeam.json, so board-specific defaults (fps, isp.sensorBin,
# etc.) belong there, not in a comment claiming it's unused.
#
# qr_decode: star6e_luma_tap.c execl()s /usr/bin/qr_decode for the (optional,
# degrades gracefully if absent) QR-pairing scan — install it so the feature
# actually works instead of silently degrading on every camera.
#
# load-cv610-online / waybeam-cv610.conf: S95waybeam.cv610 hard-depends on
# both — LOADER=/usr/bin/load-cv610-online (execed to bring the MPP modules
# up before the daemon starts) and PLATFORM_CONFIG=/etc/waybeam-cv610.conf
# (sourced for the sensor profile / audio knobs). Neither was installed by
# any prior version of this .mk; the service would have failed at boot.
ifeq ($(WAYBEAM_SOC_BUILD),ar9311)
# Everything comes from out/ar9311/ as `stage` leaves it: the init script is
# init.d/S95waybeam.ar9311 (loads the camera + wave5 modules through
# load-ar9311-camera, then starts the daemon) and waybeam.json is
# config/waybeam.default.ar9311.json (1080p60 into frame-shm://venc_frames,
# the ring ar8030-transport-tx reads).
define WAYBEAM_INSTALL_TARGET_CMDS
	$(INSTALL) -D -m 0755 $(@D)/out/ar9311/waybeam $(TARGET_DIR)/usr/bin/waybeam
	$(INSTALL) -D -m 0755 $(@D)/out/ar9311/qr_decode $(TARGET_DIR)/usr/bin/qr_decode
	$(INSTALL) -D -m 0755 $(@D)/out/ar9311/load-ar9311-camera \
		$(TARGET_DIR)/usr/bin/load-ar9311-camera
	$(INSTALL) -D -m 0755 $(@D)/out/ar9311/S95waybeam \
		$(TARGET_DIR)/etc/init.d/S95waybeam
	$(INSTALL) -D -m 0644 $(@D)/out/ar9311/waybeam.json \
		$(TARGET_DIR)/etc/waybeam.json
	$(WAYBEAM_INSTALL_JSON_CLI)
endef
else
define WAYBEAM_INSTALL_TARGET_CMDS
	$(INSTALL) -D -m 0755 $(@D)/out/$(WAYBEAM_SOC_BUILD)/waybeam \
		$(TARGET_DIR)/usr/bin/waybeam
	$(INSTALL) -D -m 0755 $(@D)/out/$(WAYBEAM_SOC_BUILD)/qr_decode \
		$(TARGET_DIR)/usr/bin/qr_decode
	$(INSTALL) -D -m 0755 $(@D)/out/$(WAYBEAM_SOC_BUILD)/load-cv610-online \
		$(TARGET_DIR)/usr/bin/load-cv610-online
	$(INSTALL) -D -m 0755 $(@D)/out/$(WAYBEAM_SOC_BUILD)/S95waybeam \
		$(TARGET_DIR)/etc/init.d/S95waybeam
	$(INSTALL) -D -m 0644 $(WAYBEAM_PKGDIR)files/waybeam.json \
		$(TARGET_DIR)/etc/waybeam.json
	$(INSTALL) -D -m 0644 $(WAYBEAM_PKGDIR)config/waybeam-cv610.conf \
		$(TARGET_DIR)/etc/waybeam-cv610.conf
	$(INSTALL) -D -m 0755 $(@D)/out/$(WAYBEAM_SOC_BUILD)/sensors/libsns_os02k10.so \
		$(TARGET_DIR)/usr/lib/sensors/libsns_os02k10.so
	if [ -d $(@D)/vendor-sensors ] && [ -n "$$(ls -A $(@D)/vendor-sensors 2>/dev/null)" ]; then \
		$(INSTALL) -d -m 0755 $(TARGET_DIR)/etc/sensors $(BINARIES_DIR)/sensors; \
		$(INSTALL) -m 0644 -t $(TARGET_DIR)/etc/sensors $(@D)/vendor-sensors/*.bin; \
		$(INSTALL) -m 0644 -t $(BINARIES_DIR)/sensors $(@D)/vendor-sensors/*.bin; \
	else \
		echo "waybeam: no vendor sensor tuning fetched this build -- /etc/sensors will be empty" >&2; \
	fi
	$(WAYBEAM_INSTALL_JSON_CLI)
endef
endif

ifeq ($(OPENIPC_SOC_VENDOR),hisilicon)
# libbin.so: Hisilicon's proprietary PQ (picture-quality) ISP tuning bin
# import/export library (OT_PQ_BIN_Import/ExportBinData et al, linked
# against hisilicon-opensdk's ss_mpi_isp_*/ss_mpi_vi_* symbols) -- without
# it, waybeam's isp.sensorBin config path and /api/v1/iq/export_bin API
# just warn and no-op; the rest of the image still boots and streams
# fine. Not committed here (proprietary Hisilicon binary, this repo is
# public) -- fetched at build time from a pinned commit of a fork that
# already carries it (upstream OpenIPC/waybeam_venc doesn't ship it),
# same spirit as package/ascent-vendor-firmware's CADDX fetches. SHA256-
# pinned since, unlike the CADDX flow, there's no magic-byte format to
# sanity-check the download against.
#
# Gated on the SoC vendor, not folded into WAYBEAM_INSTALL_TARGET_CMDS
# above: that whole block is already Hisilicon-cv610-specific in this
# package as currently written, but this guard keeps the fetch correctly
# scoped if a non-Hisilicon backend (SigmaStar, say) is ever added here.
WAYBEAM_LIBBIN_SO_URL = https://raw.githubusercontent.com/snokvist/firmware/f293f585006b15397f17b31753c233a20e2726c7/general/package/waybeam/files/libbin.so
WAYBEAM_LIBBIN_SO_SHA256 = 71eada7288dabef2dc8bf07ae94b8693f02c13281171a362defb101feeb4cd75

define WAYBEAM_FETCH_LIBBIN_SO
	if curl -sL --fail -o $(@D)/libbin.so.tmp "$(WAYBEAM_LIBBIN_SO_URL)" && \
	   echo "$(WAYBEAM_LIBBIN_SO_SHA256)  $(@D)/libbin.so.tmp" | sha256sum -c - >/dev/null 2>&1; then \
		$(INSTALL) -D -m 0755 $(@D)/libbin.so.tmp $(TARGET_DIR)/usr/lib/libbin.so; \
	else \
		echo "waybeam: could not fetch libbin.so -- ISP tuning bin import/export will no-op" >&2; \
	fi
	rm -f $(@D)/libbin.so.tmp
endef
WAYBEAM_POST_INSTALL_TARGET_HOOKS += WAYBEAM_FETCH_LIBBIN_SO
endif

$(eval $(generic-package))

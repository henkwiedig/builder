/*
 * openipc-bsel - A/B bank selector for the Caddx Ascent Lite+ (hi3516cv6xx)
 * and the BetaFPV P1 and P1 AIO (Artosyn PROXIMA 9311). Two record formats,
 * picked by the partition the board has: "sel" (BSEL record, below) or
 * "gpt0"/"gpt" (GPT active bit, see "GPT backend" further down).
 *
 * The stock bootloader's "fpvboot" u-boot command picks which of two banks
 * (kernel0/rootfs0 vs kernel1/rootfs1, exposed to Linux as fpvbsel=0/1) to
 * boot by reading a small magic record out of the "sel" MTD partition. This
 * tool reimplements that same record format so an OpenIPC image running on
 * either bank can flip which bank boots next, without needing the stock
 * bootloader's own userspace tool (ar_bsel) or its rootfs.
 *
 * Record format (reverse-engineered from the stock ar_bsel binary via
 * Ghidra): 10 bytes, written to the first writesize bytes of every good
 * eraseblock in the "sel" partition (the rest of each eraseblock left
 * erased):
 *
 *   offset 0..3  "BSEL"
 *   offset 4     bank id, 0x00 or 0x01
 *   offset 5     bitwise NOT of the bank id (0xFF or 0xFE) - simple check
 *   offset 6..9  fixed magic trailer: EE 98 0C 53
 *
 * Usage matches the stock tool: openipc-bsel {check_flash|check_cmdline|set 0|set 1}
 *   check_flash    - read the bank recorded in the "sel" partition, print it
 *   check_cmdline  - read fpvbsel=N from /proc/cmdline, print it (P1: the
 *                    bank of the userapp partition ubi.mtd= or, on the
 *                    NOR P1 AIO, root=/dev/mtdblockN names)
 *   set 0|1        - erase and rewrite every good eraseblock of "sel" with
 *                    the record for the given bank
 *   switch         - set the other bank
 * All print the result to stdout; check_flash/check_cmdline exit with
 * the bank number (0/1) as the process exit status, or 1 if it could not be
 * determined; set exits 0 on success, 1 on failure. -f <file> -g <file>
 * (first) work on gpt0 and gpt1 images instead of the partitions, e.g. dumps;
 * -F <file> on an image of a whole NOR chip (P1 AIO layout).
 *
 * Built by the "openipc-bsel" Buildroot package (../openipc-bsel.mk) --
 * not device-specific in itself (it looks for an MTD partition named "sel",
 * "gpt0" or "gpt" and speaks that partition's format); enabled by
 * hi3516cv6xx_artosyn_caddx-ascent-lite's, ar9311_artosyn_artlynk-p1's and
 * ar9311_artosyn_artlynk-p1-aio's defconfigs.
 */

#include <ctype.h>
#include <fcntl.h>
#include <mtd/mtd-abi.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

#define SEL_RECORD_LEN 10

static const unsigned char sel_magic_trailer[4] = { 0xEE, 0x98, 0x0C, 0x53 };

static void build_sel_record(unsigned char bank, unsigned char *out)
{
	out[0] = 'B';
	out[1] = 'S';
	out[2] = 'E';
	out[3] = 'L';
	out[4] = bank;
	out[5] = (unsigned char)~bank;
	memcpy(out + 6, sel_magic_trailer, sizeof(sel_magic_trailer));
}

/* Returns the bank encoded in a valid record, or -1 if it doesn't match. */
static int decode_sel_record(const unsigned char *buf)
{
	unsigned char rec[SEL_RECORD_LEN];

	build_sel_record(0, rec);
	if (memcmp(buf, rec, SEL_RECORD_LEN) == 0)
		return 0;
	build_sel_record(1, rec);
	if (memcmp(buf, rec, SEL_RECORD_LEN) == 0)
		return 1;
	return -1;
}

/* Finds the mtd device number whose /proc/mtd name contains "sel". */
static int find_sel_mtd_num(void)
{
	FILE *fp;
	char line[256];
	int mtdnum = -1;

	fp = fopen("/proc/mtd", "r");
	if (!fp)
		return -1;

	while (fgets(line, sizeof(line), fp)) {
		char *nl;
		int num;

		if (!strstr(line, "sel"))
			continue;
		if (sscanf(line, "mtd%d:", &num) == 1) {
			mtdnum = num;
			(void)nl;
			break;
		}
	}
	fclose(fp);
	return mtdnum;
}

static int find_bsel_from_cmdline(void)
{
	FILE *fp;
	char buf[2048];
	size_t n;
	char *p;
	int bsel;

	fp = fopen("/proc/cmdline", "r");
	if (!fp)
		return -1;
	n = fread(buf, 1, sizeof(buf) - 1, fp);
	fclose(fp);
	if (n == 0)
		return -1;
	buf[n] = '\0';

	p = strstr(buf, "fpvbsel=");
	if (!p)
		return -1;
	p += strlen("fpvbsel=");
	if (sscanf(p, "%d", &bsel) != 1)
		return -1;
	return bsel;
}

/*
 * Reads the first good eraseblock's record from the "sel" partition.
 * Returns the decoded bank (0/1), or -1 on any failure (no "sel" partition,
 * no good eraseblocks, or none of them hold a recognised record).
 */
static int bsel_check(const char *mtddev)
{
	int fd, ret = -1;
	struct mtd_info_user info;
	unsigned char *buf = NULL;
	int eb, eb_count;

	fd = open(mtddev, O_RDONLY);
	if (fd < 0) {
		fprintf(stderr, "openipc-bsel: cannot open %s\n", mtddev);
		return -1;
	}

	if (ioctl(fd, MEMGETINFO, &info) != 0) {
		fprintf(stderr, "openipc-bsel: MEMGETINFO failed on %s\n", mtddev);
		goto out;
	}

	buf = malloc(info.writesize);
	if (!buf) {
		fprintf(stderr, "openipc-bsel: out of memory\n");
		goto out;
	}

	eb_count = info.size / info.erasesize;
	for (eb = 0; eb < eb_count; eb++) {
		off_t seek = (off_t)eb * info.erasesize;

		if (ioctl(fd, MEMGETBADBLOCK, &seek) != 0)
			continue; /* bad block, skip it like the stock tool does */

		if (lseek(fd, seek, SEEK_SET) != seek)
			continue;
		if (read(fd, buf, info.writesize) != (ssize_t)info.writesize)
			continue;

		ret = decode_sel_record(buf);
		if (ret >= 0)
			break;

		fprintf(stderr, "openipc-bsel: eb=%d has no valid record\n", eb);
		ret = -1;
	}

out:
	free(buf);
	close(fd);
	return ret;
}

/*
 * Erases and rewrites every good eraseblock of the "sel" partition with the
 * record for bank_new. Matches the stock tool's redundancy: every good
 * eraseblock in the whole partition carries the same record, not just the
 * first one, so a handful of failing blocks over the device's life don't
 * lose the setting.
 */
static int bsel_update(const char *mtddev, int bank_new)
{
	int fd, ok_count = 0;
	struct mtd_info_user info;
	unsigned char *buf = NULL;
	unsigned char rec[SEL_RECORD_LEN];
	int eb, eb_count;

	build_sel_record((unsigned char)bank_new, rec);

	fd = open(mtddev, O_RDWR);
	if (fd < 0) {
		fprintf(stderr, "openipc-bsel: cannot open %s\n", mtddev);
		return -1;
	}

	if (ioctl(fd, MEMGETINFO, &info) != 0) {
		fprintf(stderr, "openipc-bsel: MEMGETINFO failed on %s\n", mtddev);
		close(fd);
		return -1;
	}

	buf = malloc(info.writesize);
	if (!buf) {
		fprintf(stderr, "openipc-bsel: out of memory\n");
		close(fd);
		return -1;
	}

	eb_count = info.size / info.erasesize;
	for (eb = 0; eb < eb_count; eb++) {
		struct erase_info_user ei;
		off_t seek = (off_t)eb * info.erasesize;

		if (ioctl(fd, MEMGETBADBLOCK, &seek) != 0) {
			fprintf(stderr, "openipc-bsel: eb=%d bad, skipping\n", eb);
			continue;
		}

		ei.start = (uint32_t)seek;
		ei.length = info.erasesize;
		if (ioctl(fd, MEMERASE, &ei) != 0) {
			fprintf(stderr, "openipc-bsel: eb=%d erase failed, marking bad\n", eb);
			ioctl(fd, MEMSETBADBLOCK, &seek);
			continue;
		}

		memset(buf, 0xFF, info.writesize);
		memcpy(buf, rec, SEL_RECORD_LEN);

		if (lseek(fd, seek, SEEK_SET) != seek ||
		    write(fd, buf, info.writesize) != (ssize_t)info.writesize) {
			fprintf(stderr, "openipc-bsel: eb=%d write failed, marking bad\n", eb);
			ioctl(fd, MEMSETBADBLOCK, &seek);
			continue;
		}

		ok_count++;
	}

	free(buf);
	close(fd);

	if (ok_count == 0) {
		fprintf(stderr, "openipc-bsel: failed to write any eraseblock\n");
		return -1;
	}
	printf("openipc-bsel: wrote bank %d to %d/%d eraseblocks\n", bank_new, ok_count, eb_count);
	return 0;
}

/*
 * GPT backend (BetaFPV P1 and P1 AIO / Artosyn PROXIMA 9311). The partition
 * table is a GPT (512-byte sectors) kept in one of two copies.
 *
 * NAND (P1): "gpt0" holds it as a primary GPT (my_lba 1), "gpt1" as a backup
 * GPT (my_lba the last sector, the entries 32 sectors before it), both with
 * the header at sector 1 and the 128 entries of 128 bytes from sector 2 of
 * their partition.
 *
 * NOR (P1 AIO): the GPT's disk starts at the "gpt" partition, 0x90000, after
 * the boot ROM's romcode and the two SPL copies, which the GPT does not list.
 * The primary copy is LBA 0-33 of that disk, the start of "gpt"; the backup is
 * where a GPT keeps it, in the chip's last 33 sectors (the entries, then the
 * header in the very last sector), which the SPL finds from the chip's size.
 * Linux reaches it through the whole-chip mtd (CONFIG_MTD_PARTITIONED_MASTER).
 *
 * The stock U-Boot's USB upgrade writes the table into the copy that does not
 * hold it, then erases the other, so one is valid at a time; the SPL boots
 * from either.
 *
 * Five partitions come in pairs -- env, uboot, kernel, dtb, userapp, suffixed
 * 0 and 1 -- and the stock SPL boots the member of each pair whose entry has
 * attribute bit 47 set. The singletons (vendor, factory, usr_data, usr_log)
 * always have it set and are left alone. The SPL also points the kernel at the
 * active userapp by rewriting the command line in place -- ubi.mtd= on NAND,
 * root=/dev/mtdblockN on NOR -- which is how check_cmdline tells the running
 * bank.
 *
 * set does as the upgrade does: the new table goes into the other copy, in
 * that copy's form, is read back, and only then is the old one erased, so a
 * power cut leaves the old table or the new one, never none.
 *
 * gpt0 also needs its protective MBR in sector 0. The SPL boots without it,
 * but stock's own updater (libar_gpt, the goggles' "update air unit" OTA)
 * takes a gpt0 without it for no GPT at all and fails ("Parameter Error").
 * Stock writes gpt1 with sector 0 zeroed, so a table moved from there into
 * gpt0 gets the MBR rebuilt, as stock's gpt0 has it.
 */
#define GPT_SECTOR 512
#define GPT_ACTIVE (1ULL << 47)
/* What the NOR SPL reads: 128 entries of 128 bytes, and before them the
 * protective MBR and the header (primary) or after them the header (backup). */
#define GPT_ENTRIES_LEN 0x4000
#define GPT_CANON (2 * GPT_SECTOR + GPT_ENTRIES_LEN)
#define NOR_GPT_DISK 0x90000

static const char *const gpt_pairs[] = { "env", "uboot", "kernel", "dtb", "userapp" };
#define GPT_NPAIRS (sizeof(gpt_pairs) / sizeof(gpt_pairs[0]))

static uint32_t crc32_buf(const unsigned char *p, size_t n)
{
	uint32_t crc = 0xFFFFFFFF;
	int k;

	while (n--) {
		crc ^= *p++;
		for (k = 0; k < 8; k++)
			crc = (crc >> 1) ^ (0xEDB88320 & -(crc & 1));
	}
	return ~crc;
}

static uint32_t get_le32(const unsigned char *p)
{
	return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24;
}

static uint64_t get_le64(const unsigned char *p)
{
	return get_le32(p) | (uint64_t)get_le32(p + 4) << 32;
}

static void put_le32(unsigned char *p, uint32_t v)
{
	p[0] = v;
	p[1] = v >> 8;
	p[2] = v >> 16;
	p[3] = v >> 24;
}

static void put_le64(unsigned char *p, uint64_t v)
{
	put_le32(p, (uint32_t)v);
	put_le32(p + 4, (uint32_t)(v >> 32));
}

struct gpt {
	unsigned char *buf;
	size_t hdr, arr;
	uint32_t hdr_size, n, esz;
};

static uint32_t gpt_hdr_crc(const struct gpt *g)
{
	unsigned char h[GPT_SECTOR];

	memcpy(h, g->buf + g->hdr, g->hdr_size);
	memset(h + 16, 0, 4);
	return crc32_buf(h, g->hdr_size);
}

/* The GPT in buf (header at sector 1, entries from sector 2): 0 if sound. */
static int gpt_parse(unsigned char *buf, size_t len, struct gpt *g)
{
	g->buf = buf;
	g->hdr = GPT_SECTOR;
	g->arr = 2 * GPT_SECTOR;
	if (len < 2 * GPT_SECTOR || memcmp(buf + g->hdr, "EFI PART", 8) != 0)
		return -1;
	g->hdr_size = get_le32(buf + g->hdr + 12);
	g->n = get_le32(buf + g->hdr + 80);
	g->esz = get_le32(buf + g->hdr + 84);
	if (g->hdr_size < 92 || g->hdr_size > GPT_SECTOR || g->esz < 128 || g->n == 0 ||
	    g->n > 1024 || g->arr + (size_t)g->n * g->esz > len)
		return -1;
	if (gpt_hdr_crc(g) != get_le32(buf + g->hdr + 16) ||
	    crc32_buf(buf + g->arr, (size_t)g->n * g->esz) != get_le32(buf + g->hdr + 88))
		return -1;
	return 0;
}

/* The entry of the partition called name (UTF-16LE in the GPT), or NULL. */
static unsigned char *gpt_find(const struct gpt *g, const char *name)
{
	static const unsigned char unused[16];
	uint32_t i;
	size_t j;

	for (i = 0; i < g->n; i++) {
		unsigned char *e = g->buf + g->arr + (size_t)i * g->esz;

		if (memcmp(e, unused, sizeof(unused)) == 0)
			continue;
		for (j = 0; j < 36; j++) {
			unsigned c = e[56 + 2 * j] | e[57 + 2 * j] << 8;

			if (c != (unsigned char)name[j])
				break;
			if (c == 0)
				return e;
		}
	}
	return NULL;
}

/*
 * The bank (0/1) every pair has active, or -1: a pair missing, or the bits
 * not one per pair and the same bank throughout ("mixed", said on stderr).
 */
static int gpt_bank(const struct gpt *g)
{
	int bank = -1;
	size_t i;

	for (i = 0; i < GPT_NPAIRS; i++) {
		char n0[16], n1[16];
		unsigned char *e0, *e1;
		int a0, a1, b;

		snprintf(n0, sizeof(n0), "%s0", gpt_pairs[i]);
		snprintf(n1, sizeof(n1), "%s1", gpt_pairs[i]);
		e0 = gpt_find(g, n0);
		e1 = gpt_find(g, n1);
		if (!e0 || !e1) {
			fprintf(stderr, "openipc-bsel: GPT: no %s/%s pair\n", n0, n1);
			return -1;
		}
		a0 = !!(get_le64(e0 + 48) & GPT_ACTIVE);
		a1 = !!(get_le64(e1 + 48) & GPT_ACTIVE);
		b = a0 && !a1 ? 0 : a1 && !a0 ? 1 : -1;
		if (b < 0 || (bank >= 0 && b != bank)) {
			fprintf(stderr, "openipc-bsel: GPT: mixed banks (%s active=%d, %s active=%d)\n",
				n0, a0, n1, a1);
			return -1;
		}
		bank = b;
	}
	return bank;
}

/* Moves the active bit of every pair to bank; returns the entries changed, or -1. */
static int gpt_set(struct gpt *g, int bank)
{
	int changed = 0;
	size_t i;
	int m;

	for (i = 0; i < GPT_NPAIRS; i++) {
		for (m = 0; m < 2; m++) {
			char name[16];
			unsigned char *e;
			uint64_t attr, want;

			snprintf(name, sizeof(name), "%s%d", gpt_pairs[i], m);
			e = gpt_find(g, name);
			if (!e) {
				fprintf(stderr, "openipc-bsel: GPT: no %s\n", name);
				return -1;
			}
			attr = get_le64(e + 48);
			want = m == bank ? attr | GPT_ACTIVE : attr & ~GPT_ACTIVE;
			if (want != attr) {
				put_le64(e + 48, want);
				changed++;
			}
		}
	}
	return changed;
}

/*
 * Makes the header of g the form copy `to` keeps (0: primary in gpt0, 1:
 * backup in gpt1), given the disk's last sector, and recomputes both CRCs.
 */
static void gpt_reform(struct gpt *g, int to, uint64_t last)
{
	unsigned char *h = g->buf + g->hdr;
	uint64_t entry_sectors = ((uint64_t)g->n * g->esz + GPT_SECTOR - 1) / GPT_SECTOR;

	put_le64(h + 24, to ? last : 1);                  /* my_lba */
	put_le64(h + 32, to ? 1 : last);                  /* alternate_lba */
	put_le64(h + 72, to ? last - entry_sectors : 2);  /* partition entries */
	put_le32(h + 88, crc32_buf(g->buf + g->arr, (size_t)g->n * g->esz));
	put_le32(h + 16, gpt_hdr_crc(g));
}

/* Sector 0 of gpt0: a protective MBR, one 0xEE partition from LBA 1 to last. */
static void gpt_pmbr(unsigned char *s, uint64_t last)
{
	memset(s, 0, GPT_SECTOR);
	s[450] = 0xEE;
	put_le32(s + 454, 1);
	put_le32(s + 458, last > 0xFFFFFFFF ? 0xFFFFFFFF : (uint32_t)last);
	s[510] = 0x55;
	s[511] = 0xAA;
}

/* Finds the mtd device number whose /proc/mtd name is exactly name. */
static int find_mtd_by_name(const char *name)
{
	FILE *fp;
	char line[256], quoted[64];
	int mtdnum = -1;

	snprintf(quoted, sizeof(quoted), "\"%s\"", name);
	fp = fopen("/proc/mtd", "r");
	if (!fp)
		return -1;
	while (fgets(line, sizeof(line), fp)) {
		int num;

		if (strstr(line, quoted) && sscanf(line, "mtd%d:", &num) == 1) {
			mtdnum = num;
			break;
		}
	}
	fclose(fp);
	return mtdnum;
}

/* The whole chip: the largest mtd (the partitioned master), or -1. */
static int find_mtd_master(void)
{
	FILE *fp;
	char line[256];
	unsigned long long best = 0;
	int mtdnum = -1;

	fp = fopen("/proc/mtd", "r");
	if (!fp)
		return -1;
	while (fgets(line, sizeof(line), fp)) {
		unsigned long long size;
		int num;

		if (sscanf(line, "mtd%d: %llx", &num, &size) == 2 && size > best) {
			best = size;
			mtdnum = num;
		}
	}
	fclose(fp);
	return mtdnum;
}

/*
 * One copy of the table: where it lives (an mtd, or a file standing in for
 * one) and what it holds. raw is the region as read, whole eraseblocks; buf
 * is the copy in the form gpt_parse() takes (sector 0 MBR, header at sector
 * 1, entries from sector 2) -- the region itself, except for the NOR backup,
 * whose entries and header sit at the region's end.
 */
struct gpt_copy {
	char path[256];
	int is_file;
	int tail;           /* NOR backup: entries, then the header, at the region's end */
	off_t off;          /* region start in path */
	size_t rlen;        /* region length */
	size_t elen;        /* what erasing the copy erases, from off */
	uint32_t erasesize, writesize;
	unsigned char *raw;
	unsigned char *buf;
	ssize_t len;        /* buf's length */
	struct gpt g;
	int valid;
};

/* -f/-g: gpt0/gpt1 image files (NAND form); -F: a whole NOR chip image. */
static const char *gpt_image[2];
static const char *nor_image;

/* NOR when the board has "gpt" (or -F names a chip image), NAND for gpt0/gpt1. */
static int gpt_is_nor(void)
{
	if (nor_image)
		return 1;
	if (gpt_image[0] || gpt_image[1])
		return 0;
	return find_mtd_by_name("gpt0") < 0 && find_mtd_by_name("gpt") >= 0;
}

static size_t round_up(size_t n, size_t to)
{
	return (n + to - 1) / to * to;
}

/* Where copy n lives: path, region, erase geometry. */
static int gpt_locate(int n, struct gpt_copy *c)
{
	struct mtd_info_user info;
	int nor = gpt_is_nor(), mtdnum, fd;
	off_t size;

	if (gpt_image[n] || nor_image) {
		snprintf(c->path, sizeof(c->path), "%s", nor_image ? nor_image : gpt_image[n]);
		c->is_file = 1;
		fd = open(c->path, O_RDONLY);
		size = fd < 0 ? -1 : lseek(fd, 0, SEEK_END);
		if (fd >= 0)
			close(fd);
		if (size <= 0) {
			fprintf(stderr, "openipc-bsel: cannot read %s\n", c->path);
			return -1;
		}
		if (!nor) {
			if (size > 16 << 20)
				return -1;
			c->rlen = c->elen = size;
			c->erasesize = c->writesize = size;
			return 0;
		}
		/* a chip image: 4 KiB sectors, as the kernel erases this NOR */
		c->erasesize = c->writesize = 0x1000;
		c->rlen = c->elen = round_up(n ? GPT_CANON - GPT_SECTOR : GPT_CANON, c->erasesize);
		c->off = n ? size - (off_t)c->rlen : NOR_GPT_DISK;
		c->tail = n;
		return size < NOR_GPT_DISK + 2 * (off_t)c->rlen ? -1 : 0;
	}

	if (nor) {
		mtdnum = n ? find_mtd_master() : find_mtd_by_name("gpt");
		if (mtdnum < 0) {
			fprintf(stderr, "openipc-bsel: no %s in /proc/mtd\n", n ? "whole-chip mtd" : "\"gpt\" partition");
			return -1;
		}
	} else {
		char name[8];

		snprintf(name, sizeof(name), "gpt%d", n);
		mtdnum = find_mtd_by_name(name);
		if (mtdnum < 0) {
			fprintf(stderr, "openipc-bsel: no %s partition in /proc/mtd\n", name);
			return -1;
		}
	}
	snprintf(c->path, sizeof(c->path), "/dev/mtd%d", mtdnum);
	fd = open(c->path, O_RDONLY);
	if (fd < 0) {
		fprintf(stderr, "openipc-bsel: cannot open %s\n", c->path);
		return -1;
	}
	if (ioctl(fd, MEMGETINFO, &info) != 0) {
		fprintf(stderr, "openipc-bsel: MEMGETINFO failed on %s\n", c->path);
		close(fd);
		return -1;
	}
	close(fd);
	c->erasesize = info.erasesize;
	/* NOR programs bytes; write it in sectors, skipping erased ones */
	c->writesize = info.writesize > 1 ? info.writesize : GPT_SECTOR;
	if (!nor) {
		/* the copy is the partition's first eraseblock; erasing it erases all */
		c->rlen = info.erasesize;
		c->elen = info.size;
		return 0;
	}
	c->rlen = c->elen = round_up(n ? GPT_CANON - GPT_SECTOR : GPT_CANON, info.erasesize);
	c->tail = n;
	if (c->rlen > info.size)
		return -1;
	c->off = n ? (off_t)(info.size - c->rlen) : 0;
	return 0;
}

/* Reads copy n's region; valid if it holds a sound GPT. */
static int gpt_load(int n, struct gpt_copy *c)
{
	int fd;

	memset(c, 0, sizeof(*c));
	if (gpt_locate(n, c) < 0)
		return -1;
	fd = open(c->path, O_RDONLY);
	if (fd < 0) {
		fprintf(stderr, "openipc-bsel: cannot open %s\n", c->path);
		return -1;
	}
	if (!c->is_file && !c->tail) {
		long long start = c->off;

		if (ioctl(fd, MEMGETBADBLOCK, &start) != 0) {
			fprintf(stderr, "openipc-bsel: %s: first eraseblock is bad\n", c->path);
			close(fd);
			return -1;
		}
	}
	c->raw = malloc(c->rlen);
	if (!c->raw || pread(fd, c->raw, c->rlen, c->off) != (ssize_t)c->rlen) {
		fprintf(stderr, "openipc-bsel: cannot read %s\n", c->path);
		close(fd);
		free(c->raw);
		c->raw = NULL;
		return -1;
	}
	close(fd);
	if (c->tail) {
		c->buf = calloc(1, GPT_CANON);
		if (!c->buf)
			return -1;
		memcpy(c->buf + GPT_SECTOR, c->raw + c->rlen - GPT_SECTOR, GPT_SECTOR);
		memcpy(c->buf + 2 * GPT_SECTOR, c->raw + c->rlen - GPT_SECTOR - GPT_ENTRIES_LEN,
		       GPT_ENTRIES_LEN);
		c->len = GPT_CANON;
	} else {
		c->buf = c->raw;
		c->len = c->rlen;
	}
	c->valid = gpt_parse(c->buf, c->len, &c->g) == 0;
	/* the NOR SPL reads exactly 128 entries of 128 bytes */
	if (c->valid && gpt_is_nor() && (size_t)c->g.n * c->g.esz != GPT_ENTRIES_LEN)
		c->valid = 0;
	return 0;
}

static void gpt_free(struct gpt_copy *c)
{
	if (c->buf != c->raw)
		free(c->buf);
	free(c->raw);
	c->buf = c->raw = NULL;
}

static int erased(const unsigned char *p, size_t n)
{
	while (n--)
		if (*p++ != 0xFF)
			return 0;
	return 1;
}

/*
 * Writes copy c: canon (c->len bytes, gpt_parse() form) into its region and
 * reads it back. With canon NULL the copy is erased: the whole partition on
 * NAND, the region otherwise -- for the NOR backup, the table's own bytes; the
 * rest of the region keeps what it held. A file is overwritten instead.
 */
static int gpt_store(struct gpt_copy *c, const unsigned char *canon)
{
	unsigned char *img = malloc(c->rlen), *check = malloc(c->rlen);
	size_t off;
	int fd, ret = -1;

	if (!img || !check)
		goto out_nofd;
	if (c->tail) {
		memcpy(img, c->raw, c->rlen);
		if (canon) {
			memcpy(img + c->rlen - GPT_SECTOR, canon + GPT_SECTOR, GPT_SECTOR);
			memcpy(img + c->rlen - GPT_SECTOR - GPT_ENTRIES_LEN, canon + 2 * GPT_SECTOR,
			       GPT_ENTRIES_LEN);
		} else {
			memset(img + c->rlen - GPT_SECTOR - GPT_ENTRIES_LEN, 0xFF,
			       GPT_SECTOR + GPT_ENTRIES_LEN);
		}
	} else {
		memset(img, 0xFF, c->rlen);
		if (canon)
			memcpy(img, canon, c->len);
	}

	fd = open(c->path, c->is_file ? O_WRONLY : O_RDWR);
	if (fd < 0) {
		fprintf(stderr, "openipc-bsel: cannot open %s\n", c->path);
		goto out_nofd;
	}
	if (c->is_file) {
		if (pwrite(fd, img, c->rlen, c->off) == (ssize_t)c->rlen)
			ret = 0;
		else
			fprintf(stderr, "openipc-bsel: cannot write %s\n", c->path);
		goto out;
	}
	for (off = 0; off < (canon || c->tail ? c->rlen : c->elen); off += c->erasesize) {
		struct erase_info_user ei = { .start = c->off + off, .length = c->erasesize };
		long long bad = c->off + off;

		if (off && ioctl(fd, MEMGETBADBLOCK, &bad) != 0)
			continue;
		if (ioctl(fd, MEMERASE, &ei) != 0) {
			fprintf(stderr, "openipc-bsel: %s: erase failed at 0x%llx\n", c->path,
				(unsigned long long)(c->off + off));
			goto out;
		}
	}
	for (off = 0; off < c->rlen; off += c->writesize) {
		if (erased(img + off, c->writesize))
			continue; /* erased already; programming 0xFF would only spend a write */
		if (pwrite(fd, img + off, c->writesize, c->off + off) != (ssize_t)c->writesize) {
			fprintf(stderr, "openipc-bsel: %s: write failed at 0x%llx\n", c->path,
				(unsigned long long)(c->off + off));
			goto out;
		}
	}
	if (pread(fd, check, c->rlen, c->off) != (ssize_t)c->rlen || memcmp(check, img, c->rlen) != 0) {
		fprintf(stderr, "openipc-bsel: %s: readback differs\n", c->path);
		goto out;
	}
	ret = 0;
out:
	close(fd);
out_nofd:
	free(img);
	free(check);
	return ret;
}

/*
 * Both copies read; returns the one to go by (gpt0 if both are valid and
 * agree), or -1 with the reason on stderr.
 */
static int gpt_open(struct gpt_copy c[2])
{
	int b0, b1;

	memset(c, 0, 2 * sizeof(*c));
	if (gpt_load(0, &c[0]) < 0 || gpt_load(1, &c[1]) < 0)
		return -1;
	if (!c[0].valid && !c[1].valid) {
		fprintf(stderr, "openipc-bsel: neither gpt0 nor gpt1 holds a sound GPT\n");
		return -1;
	}
	if (c[0].valid && c[1].valid) {
		b0 = gpt_bank(&c[0].g);
		b1 = gpt_bank(&c[1].g);
		if (b0 != b1) {
			fprintf(stderr, "openipc-bsel: gpt0 and gpt1 are both valid and disagree (bank %d/%d)\n",
				b0, b1);
			return -1;
		}
	}
	return c[0].valid ? 0 : 1;
}

/* The active bank, or -1. */
static int gpt_check(void)
{
	struct gpt_copy c[2];
	int src, bank = -1;

	src = gpt_open(c);
	if (src >= 0)
		bank = gpt_bank(&c[src].g);
	gpt_free(&c[0]);
	gpt_free(&c[1]);
	return bank;
}

static int gpt_update(int bank)
{
	struct gpt_copy c[2];
	struct gpt ng;
	unsigned char *nbuf = NULL;
	int src, dst, changed, ret = -1;
	uint64_t last;

	src = gpt_open(c);
	if (src < 0)
		goto out;
	dst = !src;
	nbuf = malloc(c[dst].len);
	if (!nbuf || (size_t)c[dst].len < c[src].g.arr + (size_t)c[src].g.n * c[src].g.esz)
		goto out;
	/* Protective MBR, header and entries, as the valid copy has them. */
	memset(nbuf, 0xFF, c[dst].len);
	memcpy(nbuf, c[src].buf, c[src].g.arr + (size_t)c[src].g.n * c[src].g.esz);
	if (gpt_parse(nbuf, c[dst].len, &ng) < 0)
		goto out;
	changed = gpt_set(&ng, bank);
	if (changed < 0)
		goto out;
	if (changed == 0 && !c[dst].valid) {
		printf("openipc-bsel: bank %d already active (gpt%d)\n", bank, src);
		ret = 0;
		goto out;
	}
	last = src ? get_le64(c[src].buf + GPT_SECTOR + 24) : get_le64(c[src].buf + GPT_SECTOR + 32);
	/* On NOR the backup's place is fixed by the chip's end: the disk must end there too. */
	if (c[1].tail && NOR_GPT_DISK + (last + 1) * GPT_SECTOR != (uint64_t)c[1].off + c[1].rlen) {
		fprintf(stderr, "openipc-bsel: the GPT's last sector (%llu) is not the chip's: not written\n",
			(unsigned long long)last);
		goto out;
	}
	gpt_reform(&ng, dst, last);
	if (dst == 0)
		gpt_pmbr(nbuf, last);
	if (gpt_parse(nbuf, c[dst].len, &ng) < 0)
		goto out;
	if (gpt_store(&c[dst], nbuf) < 0) {
		fprintf(stderr, "openipc-bsel: gpt%d still holds the old table, unchanged\n", src);
		goto out;
	}
	if (gpt_store(&c[src], NULL) < 0)
		fprintf(stderr, "openipc-bsel: gpt%d (old table) not erased: both valid and they disagree\n", src);
	else
		ret = 0;
	if (ret == 0)
		printf("openipc-bsel: bank %d active (%d entries changed, gpt%d -> gpt%d)\n",
		       bank, changed, src, dst);
out:
	free(nbuf);
	gpt_free(&c[0]);
	gpt_free(&c[1]);
	return ret;
}

/*
 * The bank the running kernel's root came from, by the userapp partition the
 * SPL put on the command line: ubi.mtd= (NAND; a number or a name) or
 * root=/dev/mtdblockN (NOR). -1 if there is none, e.g. on a RAM boot.
 */
static int find_bank_from_cmdline_userapp(void)
{
	FILE *fp;
	char buf[2048], arg[64], line[256], name[64];
	size_t n;
	char *p;
	int num = -1, len;

	fp = fopen("/proc/cmdline", "r");
	if (!fp)
		return -1;
	n = fread(buf, 1, sizeof(buf) - 1, fp);
	fclose(fp);
	buf[n] = '\0';
	if ((p = strstr(buf, "ubi.mtd=")) != NULL) {
		if (sscanf(p + strlen("ubi.mtd="), "%63[^, \n]", arg) != 1)
			return -1;
	} else if ((p = strstr(buf, "root=/dev/mtdblock")) != NULL) {
		if (sscanf(p + strlen("root=/dev/mtdblock"), "%63[0-9]", arg) != 1)
			return -1;
	} else {
		return -1;
	}
	if (isdigit((unsigned char)arg[0])) {
		num = atoi(arg);
		arg[0] = '\0';
		fp = fopen("/proc/mtd", "r");
		if (!fp)
			return -1;
		while (fgets(line, sizeof(line), fp)) {
			int m;

			if (sscanf(line, "mtd%d: %*x %*x \"%63[^\"]\"", &m, name) == 2 && m == num) {
				snprintf(arg, sizeof(arg), "%s", name);
				break;
			}
		}
		fclose(fp);
	}
	len = strlen(arg);
	if (strncmp(arg, "userapp", 7) != 0 || len != 8 || (arg[7] != '0' && arg[7] != '1'))
		return -1;
	return arg[7] - '0';
}

static void usage(void)
{
	fprintf(stderr, "usage: openipc-bsel [-f gpt0-image -g gpt1-image | -F nor-chip-image] {check_flash | check_cmdline | set 0 | set 1 | switch}\n");
}

static int parse_bank_arg(const char *arg)
{
	if (strcmp(arg, "0") == 0)
		return 0;
	if (strcmp(arg, "1") == 0)
		return 1;
	return -1;
}

/* The board keeps its bank in a GPT (gpt0/gpt1, "gpt", or -f/-g/-F images), not in "sel". */
static int uses_gpt(void)
{
	return gpt_image[0] || gpt_image[1] || nor_image ||
	       (find_sel_mtd_num() < 0 && (find_mtd_by_name("gpt0") >= 0 || find_mtd_by_name("gpt") >= 0));
}

/* The running bank: fpvbsel= (Ascent), or the userapp the SPL put on the command line (P1). */
static int find_running_bank(void)
{
	int bank = find_bsel_from_cmdline();

	return bank >= 0 ? bank : find_bank_from_cmdline_userapp();
}

static int read_current_bank(void)
{
	char mtddev[64];
	int mtdnum;
	int bank;

	if (uses_gpt()) {
		bank = gpt_check();
		if (bank >= 0)
			return bank;
		return find_running_bank();
	}

	mtdnum = find_sel_mtd_num();
	if (mtdnum >= 0) {
		snprintf(mtddev, sizeof(mtddev), "/dev/mtd%d", mtdnum);
		bank = bsel_check(mtddev);
		if (bank >= 0)
			return bank;
	}

	return find_bsel_from_cmdline();
}

static int do_set_bank(const char *bank_arg)
{
	char mtddev[64];
	int bank;
	int mtdnum;

	bank = parse_bank_arg(bank_arg);
	if (bank < 0) {
		usage();
		return 1;
	}

	if (uses_gpt())
		return gpt_update(bank) == 0 ? 0 : 1;

	mtdnum = find_sel_mtd_num();
	if (mtdnum < 0) {
		fprintf(stderr, "openipc-bsel: no \"sel\", \"gpt0\" or \"gpt\" partition in /proc/mtd\n");
		return 1;
	}
	snprintf(mtddev, sizeof(mtddev), "/dev/mtd%d", mtdnum);
	return bsel_update(mtddev, bank) == 0 ? 0 : 1;
}

static int do_switch_bank(void)
{
	int bank = read_current_bank();
	int target;
	char arg[2];

	if (bank < 0) {
		fprintf(stderr, "openipc-bsel: cannot determine current bank to toggle\n");
		return 1;
	}

	target = bank == 0 ? 1 : 0;
	snprintf(arg, sizeof(arg), "%d", target);
	return do_set_bank(arg);
}

int main(int argc, char **argv)
{
	char mtddev[64];
	int mtdnum;

	while (argc >= 3 && (strcmp(argv[1], "-f") == 0 || strcmp(argv[1], "-g") == 0 ||
			     strcmp(argv[1], "-F") == 0)) {
		if (argv[1][1] == 'F')
			nor_image = argv[2];
		else
			gpt_image[argv[1][1] == 'g'] = argv[2];
		argv += 2;
		argc -= 2;
	}
	if (!gpt_image[0] != !gpt_image[1] || (nor_image && gpt_image[0])) {
		fprintf(stderr, "openipc-bsel: -f (gpt0) and -g (gpt1) go together, -F alone\n");
		return 1;
	}

	if (argc < 2) {
		usage();
		return 1;
	}

	if (strcmp(argv[1], "check_flash") == 0) {
		int bank;

		if (uses_gpt()) {
			bank = gpt_check();
		} else {
			mtdnum = find_sel_mtd_num();
			if (mtdnum < 0) {
				fprintf(stderr, "openipc-bsel: no \"sel\", \"gpt0\" or \"gpt\" partition in /proc/mtd\n");
				return 1;
			}
			snprintf(mtddev, sizeof(mtddev), "/dev/mtd%d", mtdnum);
			bank = bsel_check(mtddev);
		}
		if (bank < 0) {
			printf("check_flash: no valid record found\n");
			return 1;
		}
		printf("check_flash: bank=%d\n", bank);
		return bank;
	} else if (strcmp(argv[1], "check_cmdline") == 0) {
		int bank = find_running_bank();

		if (bank < 0) {
			printf("check_cmdline: no bank on the command line\n");
			return 1;
		}
		printf("check_cmdline: bank=%d\n", bank);
		return bank;
	} else if (strcmp(argv[1], "set") == 0) {
		if (argc < 3) {
			usage();
			return 1;
		}
		return do_set_bank(argv[2]);
	} else if (strcmp(argv[1], "switch") == 0) {
		if (argc != 2) {
			usage();
			return 1;
		}
		return do_switch_bank();
	}

	usage();
	return 1;
}

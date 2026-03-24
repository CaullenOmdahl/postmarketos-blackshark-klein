/*
 * mhi-sahara - Minimal SAHARA firmware download client for MHI WWAN chardev
 *
 * Downloads modem firmware (AMSS) via Qualcomm SAHARA protocol over
 * MHI WWAN character device (/dev/wwan0p*FIREHOSE).
 *
 * Usage: mhi-sahara /dev/wwan0p0FIREHOSE /path/to/firmware/dir
 *
 * The firmware directory should contain .mbn files. The tool reads
 * MBN headers to determine image IDs and maps them to SAHARA requests.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <stdarg.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <dirent.h>
#include <sys/stat.h>
#include <sys/mman.h>
#include <time.h>

/* SAHARA protocol commands */
#define SAHARA_HELLO_CMD		0x01
#define SAHARA_HELLO_RESP_CMD		0x02
#define SAHARA_READ_DATA_CMD		0x03
#define SAHARA_END_OF_IMAGE_CMD		0x04
#define SAHARA_DONE_CMD			0x05
#define SAHARA_DONE_RESP_CMD		0x06
#define SAHARA_RESET_CMD		0x07
#define SAHARA_RESET_RESP_CMD		0x08
#define SAHARA_READ_DATA64_CMD		0x12

#define SAHARA_VERSION			2
#define SAHARA_SUCCESS			0

#define SAHARA_HELLO_LENGTH		0x30
#define SAHARA_READ_DATA_LENGTH		0x14
#define SAHARA_READ_DATA64_LENGTH	0x20
#define SAHARA_END_OF_IMAGE_LENGTH	0x10
#define SAHARA_DONE_LENGTH		0x08
#define SAHARA_DONE_RESP_LENGTH		0x0c
#define SAHARA_RESET_LENGTH		0x08

#define MAX_IMAGES	128
#define READ_BUF_SIZE	(256 * 1024)

struct sahara_pkt {
	uint32_t cmd;
	uint32_t length;
	union {
		struct {
			uint32_t version;
			uint32_t compatible;
			uint32_t max_len;
			uint32_t mode;
			uint32_t reserved[6];
		} hello_req;
		struct {
			uint32_t version;
			uint32_t compatible;
			uint32_t status;
			uint32_t mode;
			uint32_t reserved[6];
		} hello_resp;
		struct {
			uint32_t image;
			uint32_t offset;
			uint32_t length;
		} read_req;
		struct {
			uint64_t image;
			uint64_t offset;
			uint64_t length;
		} read64_req;
		struct {
			uint32_t image;
			uint32_t status;
		} eoi;
		struct {
			uint32_t status;
		} done_resp;
	};
} __attribute__((packed));

/* Qualcomm MBN header (80-byte format) */
struct mbn_header {
	uint32_t image_id;
	uint32_t header_version;
	uint32_t image_src;
	uint32_t image_dest_ptr;
	uint32_t image_size;
	uint32_t code_size;
	uint32_t sig_ptr;
	uint32_t sig_size;
	uint32_t cert_chain_ptr;
	uint32_t cert_chain_size;
};

struct fw_image {
	uint8_t *data;
	size_t size;
	char name[256];
};

static struct fw_image images[MAX_IMAGES];
static int fd_dev = -1;

static void log_msg(const char *fmt, ...)
{
	struct timespec ts;
	va_list ap;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	fprintf(stderr, "[%5ld.%03ld] mhi-sahara: ",
		(long)ts.tv_sec, ts.tv_nsec / 1000000);
	va_start(ap, fmt);
	vfprintf(stderr, fmt, ap);
	va_end(ap);
}

static int dev_read(void *buf, size_t len)
{
	ssize_t n;

	n = read(fd_dev, buf, len);
	if (n < 0) {
		log_msg("read error: %s\n", strerror(errno));
		return -1;
	}
	return (int)n;
}

static int dev_write(const void *buf, size_t len)
{
	const uint8_t *p = buf;
	size_t remaining = len;

	while (remaining > 0) {
		ssize_t n = write(fd_dev, p, remaining);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			log_msg("write error: %s\n", strerror(errno));
			return -1;
		}
		p += n;
		remaining -= n;
	}
	return (int)len;
}

static int load_firmware_file(const char *path, const char *name)
{
	struct stat st;
	struct mbn_header hdr;
	uint32_t image_id;
	int fd;
	uint8_t *data;

	fd = open(path, O_RDONLY);
	if (fd < 0)
		return -1;

	if (fstat(fd, &st) < 0 || st.st_size < (off_t)sizeof(hdr)) {
		close(fd);
		return -1;
	}

	/* Read MBN header to get image_id */
	if (read(fd, &hdr, sizeof(hdr)) != sizeof(hdr)) {
		close(fd);
		return -1;
	}

	/* Check if it's an ELF file (0x7F 'E' 'L' 'F') */
	if (hdr.image_id == 0x464C457F) {
		/* ELF file - image_id is in the ELF program header flags
		 * For now, skip ELF files and use explicit mapping */
		close(fd);
		return -1;
	}

	image_id = hdr.image_id;
	if (image_id >= MAX_IMAGES) {
		close(fd);
		return -1;
	}

	/* Memory-map the entire file */
	data = mmap(NULL, st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
	close(fd);
	if (data == MAP_FAILED)
		return -1;

	if (images[image_id].data) {
		log_msg("WARNING: duplicate image_id %u (%s vs %s)\n",
			image_id, images[image_id].name, name);
		munmap(data, st.st_size);
		return -1;
	}

	images[image_id].data = data;
	images[image_id].size = st.st_size;
	strncpy(images[image_id].name, name, sizeof(images[image_id].name) - 1);

	log_msg("loaded image %u: %s (%zu bytes)\n", image_id, name, (size_t)st.st_size);
	return 0;
}

/* Known Qualcomm image IDs for SDX55M */
struct image_map {
	uint32_t id;
	const char *filename;
};

static const struct image_map known_images[] = {
	{ 0x06, "sbl1.mbn" },
	{ 0x07, "apps.mbn" },
	{ 0x08, "qdsp6sw.mbn" },    /* AMSS / modem DSP */
	{ 0x0D, "aop.mbn" },
	{ 0x0E, "tz.mbn" },
	{ 0x11, "hyp.mbn" },
	{ 0x12, "devcfg.mbn" },
	{ 0x15, "multi_image.mbn" },
	{ 0x16, "multi_image_qti.mbn" },
	{ 0x1A, "xbl_cfg.elf" },
	{ 0, NULL },
};

static int load_firmware_dir(const char *dir)
{
	char path[512];
	int count = 0;

	/* First try MBN header-based loading */
	DIR *d = opendir(dir);
	if (!d) {
		log_msg("cannot open firmware dir %s: %s\n", dir, strerror(errno));
		return -1;
	}

	struct dirent *ent;
	while ((ent = readdir(d)) != NULL) {
		if (ent->d_name[0] == '.')
			continue;
		snprintf(path, sizeof(path), "%s/%s", dir, ent->d_name);
		if (load_firmware_file(path, ent->d_name) == 0)
			count++;
	}
	closedir(d);

	/* Also try known image mappings for files that weren't loaded
	 * (e.g., ELF files where we can't read image_id from header) */
	for (const struct image_map *m = known_images; m->filename; m++) {
		if (images[m->id].data)
			continue;
		snprintf(path, sizeof(path), "%s/%s", dir, m->filename);
		struct stat st;
		if (stat(path, &st) < 0)
			continue;

		int fd = open(path, O_RDONLY);
		if (fd < 0)
			continue;
		uint8_t *data = mmap(NULL, st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
		close(fd);
		if (data == MAP_FAILED)
			continue;

		images[m->id].data = data;
		images[m->id].size = st.st_size;
		strncpy(images[m->id].name, m->filename, sizeof(images[m->id].name) - 1);
		log_msg("loaded image %u (known): %s (%zu bytes)\n",
			m->id, m->filename, (size_t)st.st_size);
		count++;
	}

	log_msg("loaded %d firmware images from %s\n", count, dir);
	return count > 0 ? 0 : -1;
}

static void handle_hello(struct sahara_pkt *pkt)
{
	struct sahara_pkt resp = {};

	log_msg("HELLO: version=%u compatible=%u max_len=%u mode=%u\n",
		pkt->hello_req.version, pkt->hello_req.compatible,
		pkt->hello_req.max_len, pkt->hello_req.mode);

	resp.cmd = SAHARA_HELLO_RESP_CMD;
	resp.length = SAHARA_HELLO_LENGTH;
	resp.hello_resp.version = SAHARA_VERSION;
	resp.hello_resp.compatible = 1;
	resp.hello_resp.status = SAHARA_SUCCESS;
	resp.hello_resp.mode = pkt->hello_req.mode;

	dev_write(&resp, resp.length);
}

static void handle_read(struct sahara_pkt *pkt)
{
	uint32_t image_id = pkt->read_req.image;
	uint32_t offset = pkt->read_req.offset;
	uint32_t length = pkt->read_req.length;

	log_msg("READ_DATA: image=%u offset=0x%x length=0x%x\n",
		image_id, offset, length);

	if (image_id >= MAX_IMAGES || !images[image_id].data) {
		log_msg("ERROR: unknown image %u requested\n", image_id);
		struct sahara_pkt reset = { .cmd = SAHARA_RESET_CMD, .length = SAHARA_RESET_LENGTH };
		dev_write(&reset, reset.length);
		return;
	}

	if (offset + length > images[image_id].size) {
		log_msg("ERROR: request out of bounds (offset=%u len=%u size=%zu)\n",
			offset, length, images[image_id].size);
		struct sahara_pkt reset = { .cmd = SAHARA_RESET_CMD, .length = SAHARA_RESET_LENGTH };
		dev_write(&reset, reset.length);
		return;
	}

	dev_write(images[image_id].data + offset, length);
}

static void handle_read64(struct sahara_pkt *pkt)
{
	uint64_t image_id = pkt->read64_req.image;
	uint64_t offset = pkt->read64_req.offset;
	uint64_t length = pkt->read64_req.length;

	log_msg("READ_DATA64: image=%lu offset=0x%lx length=0x%lx\n",
		(unsigned long)image_id, (unsigned long)offset, (unsigned long)length);

	if (image_id >= MAX_IMAGES || !images[image_id].data) {
		log_msg("ERROR: unknown image %lu requested\n", (unsigned long)image_id);
		struct sahara_pkt reset = { .cmd = SAHARA_RESET_CMD, .length = SAHARA_RESET_LENGTH };
		dev_write(&reset, reset.length);
		return;
	}

	if (offset + length > images[image_id].size) {
		log_msg("ERROR: request out of bounds\n");
		struct sahara_pkt reset = { .cmd = SAHARA_RESET_CMD, .length = SAHARA_RESET_LENGTH };
		dev_write(&reset, reset.length);
		return;
	}

	dev_write(images[image_id].data + offset, (size_t)length);
}

static void handle_eoi(struct sahara_pkt *pkt)
{
	log_msg("END_OF_IMAGE: image=%u status=%u\n", pkt->eoi.image, pkt->eoi.status);

	struct sahara_pkt done = {};
	done.cmd = SAHARA_DONE_CMD;
	done.length = SAHARA_DONE_LENGTH;
	dev_write(&done, done.length);
}

int main(int argc, char **argv)
{
	uint8_t buf[READ_BUF_SIZE];
	struct sahara_pkt *pkt = (struct sahara_pkt *)buf;
	int n;

	if (argc < 3) {
		fprintf(stderr, "Usage: %s <chardev> <firmware_dir> [--blind]\n", argv[0]);
		fprintf(stderr, "  chardev:      /dev/wwan0p0FIREHOSE (MHI SAHARA channel)\n");
		fprintf(stderr, "  firmware_dir: /tmp/modem/image/sdx55m\n");
		fprintf(stderr, "  --blind:      send HELLO_RESP immediately (SBL already sent HELLO)\n");
		return 1;
	}

	log_msg("starting: dev=%s fw=%s\n", argv[1], argv[2]);

	/* Load firmware images */
	if (load_firmware_dir(argv[2]) < 0) {
		log_msg("FATAL: no firmware images loaded\n");
		return 1;
	}

	/* Open MHI WWAN chardev */
	fd_dev = open(argv[1], O_RDWR);
	if (fd_dev < 0) {
		log_msg("FATAL: cannot open %s: %s\n", argv[1], strerror(errno));
		return 1;
	}

	/*
	 * Blind HELLO_RESP mode: SBL sent SAHARA HELLO to XBL's old rings
	 * before Linux booted. SBL is stuck waiting for HELLO_RESP.
	 * Send HELLO_RESP immediately without reading HELLO first.
	 * The SBL monitors the UL channel doorbell and will pick up
	 * our response from the current (Linux) ring addresses.
	 */
	if (argc > 3 && strcmp(argv[3], "--blind") == 0) {
		struct sahara_pkt resp = {};
		resp.cmd = SAHARA_HELLO_RESP_CMD;
		resp.length = SAHARA_HELLO_LENGTH;
		resp.hello_resp.version = SAHARA_VERSION;
		resp.hello_resp.compatible = 1;
		resp.hello_resp.status = SAHARA_SUCCESS;
		resp.hello_resp.mode = 0; /* image transfer mode */
		log_msg("BLIND MODE: sending HELLO_RESP without waiting for HELLO\n");
		if (dev_write(&resp, resp.length) < 0) {
			log_msg("FATAL: blind HELLO_RESP write failed\n");
			close(fd_dev);
			return 1;
		}
		log_msg("BLIND HELLO_RESP sent, now waiting for device response...\n");
	} else {
		log_msg("device opened, waiting for SAHARA HELLO...\n");
	}

	/* Main SAHARA protocol loop */
	while (1) {
		n = dev_read(buf, sizeof(buf));
		if (n < 0) {
			log_msg("read failed, exiting\n");
			break;
		}
		if (n < 8) {
			log_msg("short read (%d bytes), retrying\n", n);
			continue;
		}

		switch (pkt->cmd) {
		case SAHARA_HELLO_CMD:
			handle_hello(pkt);
			break;

		case SAHARA_READ_DATA_CMD:
			handle_read(pkt);
			break;

		case SAHARA_READ_DATA64_CMD:
			handle_read64(pkt);
			break;

		case SAHARA_END_OF_IMAGE_CMD:
			handle_eoi(pkt);
			break;

		case SAHARA_DONE_RESP_CMD:
			log_msg("DONE_RESP: status=%u\n", pkt->done_resp.status);
			if (pkt->done_resp.status == SAHARA_SUCCESS) {
				log_msg("firmware download complete!\n");
				close(fd_dev);
				return 0;
			}
			log_msg("done with non-zero status, continuing...\n");
			break;

		case SAHARA_RESET_RESP_CMD:
			log_msg("RESET_RESP received\n");
			close(fd_dev);
			return 1;

		default:
			log_msg("unknown command 0x%x (len=%u), hex dump:\n", pkt->cmd, pkt->length);
			for (int i = 0; i < n && i < 64; i++)
				fprintf(stderr, "%02x ", buf[i]);
			fprintf(stderr, "\n");
			break;
		}
	}

	close(fd_dev);
	return 1;
}

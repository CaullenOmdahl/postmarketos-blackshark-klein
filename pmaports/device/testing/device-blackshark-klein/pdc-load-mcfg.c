/*
 * pdc-load-mcfg: Load MCFG configuration into modem via QMI PDC over QRTR
 *
 * Usage: pdc-load-mcfg <config_type> <mcfg_file> [qrtr_node]
 *   config_type: 0=platform(hardware), 1=software
 *   mcfg_file: path to mcfg_hw.mbn or mcfg_sw.mbn
 *   qrtr_node: QRTR node of modem (default: 3)
 *
 * --dry-run: compute SHA1 of file and exit without QRTR
 *
 * Workaround for qmicli 1.38.0 --pdc-load-config segfault.
 */

#include <errno.h>
#include <fcntl.h>
#include <linux/qrtr.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <unistd.h>

#define PDC_SERVICE_ID       36
#define PDC_LOAD_CONFIG      0x0026
#define PDC_SET_SELECTED     0x0023
#define PDC_ACTIVATE_CONFIG  0x0027
#define PDC_LIST_CONFIGS     0x0024
#define PDC_REGISTER         0x0020

#define CHUNK_SIZE           900  /* modem PDC rejects larger chunks */

struct qmi_header {
	uint8_t  type;
	uint16_t txn_id;
	uint16_t msg_id;
	uint16_t msg_len;
} __attribute__((packed));

struct qmi_tlv {
	uint8_t  type;
	uint16_t len;
} __attribute__((packed));

static int qrtr_send_to(int sock, int node, int port,
			 const void *data, size_t len)
{
	struct sockaddr_qrtr sq = {
		.sq_family = AF_QIPCRTR,
		.sq_node = node,
		.sq_port = port,
	};
	return sendto(sock, data, len, 0,
		      (struct sockaddr *)&sq, sizeof(sq));
}

static int qrtr_recv(int sock, void *buf, size_t len, int timeout_sec)
{
	struct timeval tv = { .tv_sec = timeout_sec, .tv_usec = 0 };
	setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
	return recv(sock, buf, len, 0);
}

/* Find PDC service on a specific QRTR node, retrying until found.
 * Returns the socket fd (caller must close) or -1 on failure.
 * The returned socket has established QRTR routing to the modem node.
 */
static int find_pdc_service(int target_node, int max_wait,
			     int *out_port)
{
	int elapsed = 0;

	while (elapsed < max_wait) {
		int sock;
		struct sockaddr_qrtr sq;
		socklen_t sl = sizeof(sq);
		struct qrtr_ctrl_pkt pkt;

		sock = socket(AF_QIPCRTR, SOCK_DGRAM, 0);
		if (sock < 0) {
			sleep(1);
			elapsed++;
			continue;
		}

		if (getsockname(sock, (struct sockaddr *)&sq, &sl) < 0) {
			close(sock);
			sleep(1);
			elapsed++;
			continue;
		}

		memset(&pkt, 0, sizeof(pkt));
		pkt.cmd = QRTR_TYPE_NEW_LOOKUP;
		pkt.server.service = PDC_SERVICE_ID;
		pkt.server.instance = 0;

		sq.sq_port = QRTR_PORT_CTRL;
		if (sendto(sock, &pkt, sizeof(pkt), 0,
			   (struct sockaddr *)&sq, sizeof(sq)) < 0) {
			close(sock);
			sleep(1);
			elapsed++;
			continue;
		}

		struct timeval tv = { .tv_sec = 2, .tv_usec = 0 };
		setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));

		while (1) {
			struct qrtr_ctrl_pkt resp;
			struct sockaddr_qrtr from;
			socklen_t fromlen = sizeof(from);

			ssize_t n = recvfrom(sock, &resp, sizeof(resp), 0,
					     (struct sockaddr *)&from,
					     &fromlen);
			if (n < 0)
				break;

			if (resp.cmd == QRTR_TYPE_NEW_SERVER &&
			    resp.server.service == PDC_SERVICE_ID &&
			    (int)resp.server.node == target_node) {
				*out_port = resp.server.port;
				printf("PDC service at node %d port %d "
				       "(after %ds)\n",
				       target_node, *out_port, elapsed);
				/* Return socket fd — caller reuses it
				 * for QMI communication. This preserves
				 * QRTR routing without needing qrtr-ns.
				 */
				return sock;
			} else if (resp.cmd == QRTR_TYPE_DEL_SERVER) {
				break;
			}
		}

		close(sock);
		sleep(2);
		elapsed += 2;

		if (elapsed % 10 == 0)
			printf("Waiting for PDC on node %d... (%ds/%ds)\n",
			       target_node, elapsed, max_wait);
	}

	return -1;
}

/* Check QMI response for success */
static int check_qmi_result(const uint8_t *buf, int len)
{
	struct qmi_header *hdr = (struct qmi_header *)buf;
	int pos = sizeof(*hdr);

	if (hdr->type != 0x02) /* not a response */
		return -1;

	while (pos + 3 <= len) {
		struct qmi_tlv *tlv = (struct qmi_tlv *)(buf + pos);
		if (tlv->type == 0x02 && tlv->len >= 4) {
			uint16_t result, error;
			memcpy(&result, buf + pos + sizeof(*tlv), 2);
			memcpy(&error, buf + pos + sizeof(*tlv) + 2, 2);
			if (result != 0) {
				fprintf(stderr, "QMI error: result=%d error=%d\n",
					result, error);
				return -1;
			}
			return 0;
		}
		pos += sizeof(*tlv) + tlv->len;
	}
	return -1;
}

/*
 * Minimal SHA1 implementation for config ID generation.
 * libqmi uses SHA1 of file contents as config_id.
 */
static void sha1_compute(const uint8_t *data, size_t len, uint8_t out[20])
{
	uint32_t h0 = 0x67452301, h1 = 0xEFCDAB89;
	uint32_t h2 = 0x98BADCFE, h3 = 0x10325476, h4 = 0xC3D2E1F0;
	size_t padded_len = ((len + 8) / 64 + 1) * 64;
	uint8_t *msg = calloc(padded_len, 1);

	memcpy(msg, data, len);
	msg[len] = 0x80;
	uint64_t bits = (uint64_t)len * 8;
	for (int i = 0; i < 8; i++)
		msg[padded_len - 1 - i] = (uint8_t)(bits >> (i * 8));

	for (size_t offset = 0; offset < padded_len; offset += 64) {
		uint32_t w[80];
		for (int i = 0; i < 16; i++)
			w[i] = ((uint32_t)msg[offset+i*4] << 24) |
				((uint32_t)msg[offset+i*4+1] << 16) |
				((uint32_t)msg[offset+i*4+2] << 8) |
				(uint32_t)msg[offset+i*4+3];
		for (int i = 16; i < 80; i++) {
			uint32_t t = w[i-3] ^ w[i-8] ^ w[i-14] ^ w[i-16];
			w[i] = (t << 1) | (t >> 31);
		}
		uint32_t a = h0, b = h1, c = h2, d = h3, e = h4;
		for (int i = 0; i < 80; i++) {
			uint32_t f, k;
			if (i < 20) {
				f = (b & c) | (~b & d);
				k = 0x5A827999;
			} else if (i < 40) {
				f = b ^ c ^ d;
				k = 0x6ED9EBA1;
			} else if (i < 60) {
				f = (b & c) | (b & d) | (c & d);
				k = 0x8F1BBCDC;
			} else {
				f = b ^ c ^ d;
				k = 0xCA62C1D6;
			}
			uint32_t t = ((a << 5) | (a >> 27)) + f + e + k + w[i];
			e = d; d = c;
			c = (b << 30) | (b >> 2);
			b = a; a = t;
		}
		h0 += a; h1 += b; h2 += c; h3 += d; h4 += e;
	}
	free(msg);

	uint32_t h[5] = { h0, h1, h2, h3, h4 };
	for (int i = 0; i < 5; i++) {
		out[i*4]   = (uint8_t)(h[i] >> 24);
		out[i*4+1] = (uint8_t)(h[i] >> 16);
		out[i*4+2] = (uint8_t)(h[i] >> 8);
		out[i*4+3] = (uint8_t)(h[i]);
	}
}

static void hex_dump(const char *label, const uint8_t *data, int len,
		     int max)
{
	printf("%s (%d bytes): ", label, len);
	int show = len < max ? len : max;
	for (int i = 0; i < show; i++)
		printf("%02x ", data[i]);
	if (show < len)
		printf("...");
	printf("\n");
}

static int pdc_register_indications(int sock, int node, int port)
{
	uint8_t buf[32];
	uint8_t resp[256];
	struct qmi_header *hdr = (struct qmi_header *)buf;
	int pos = sizeof(*hdr);

	/* TLV 0x10: Enable Reporting (mandatory per spec) */
	struct qmi_tlv *tlv = (struct qmi_tlv *)(buf + pos);
	tlv->type = 0x10;
	tlv->len = 1;
	pos += sizeof(*tlv);
	buf[pos++] = 1; /* enable */

	hdr->type = 0x00;
	hdr->txn_id = 1;
	hdr->msg_id = PDC_REGISTER;
	hdr->msg_len = pos - sizeof(*hdr);

	if (qrtr_send_to(sock, node, port, buf, pos) < 0)
		return -1;

	int ret = qrtr_recv(sock, resp, sizeof(resp), 5);
	if (ret > 0 && check_qmi_result(resp, ret) == 0) {
		printf("PDC indications registered\n");
		return 0;
	}
	fprintf(stderr, "PDC register failed (non-fatal)\n");
	return 0; /* Continue anyway — may work without registration */
}

static int pdc_load_config(int sock, int node, int port,
			    uint32_t config_type,
			    const uint8_t *config_id, size_t id_len,
			    const uint8_t *file_data, size_t file_size)
{
	uint8_t buf[2048];
	uint8_t resp[512];
	int ret;
	uint16_t txn = 10;
	uint32_t token = 1;
	size_t offset = 0;
	uint32_t frame_idx = 0;

	/* Drain stale messages before starting upload */
	{
		struct timeval tv = { .tv_sec = 0, .tv_usec = 200000 };
		setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
		int drained = 0;
		while (recv(sock, resp, sizeof(resp), 0) > 0)
			drained++;
		if (drained)
			printf("Drained %d stale messages before LOAD\n",
			       drained);
	}

	while (offset < file_size) {
		size_t chunk = file_size - offset;
		if (chunk > CHUNK_SIZE)
			chunk = CHUNK_SIZE;

		struct qmi_header *hdr = (struct qmi_header *)buf;
		int pos = sizeof(*hdr);
		struct qmi_tlv *tlv;

		/*
		 * TLV 0x01: Config Chunk (per QMI PDC spec)
		 * sequence: type(u32) + id(u8-prefix array) +
		 *           total_size(u32) + chunk(u16-prefix array)
		 */
		tlv = (struct qmi_tlv *)(buf + pos);
		tlv->type = 0x01;
		tlv->len = 4 + 1 + id_len + 4 + 2 + chunk;
		pos += sizeof(*tlv);
		memcpy(buf + pos, &config_type, 4); pos += 4;
		buf[pos++] = (uint8_t)id_len;
		memcpy(buf + pos, config_id, id_len);
		pos += id_len;
		uint32_t total = (uint32_t)file_size;
		memcpy(buf + pos, &total, 4); pos += 4;
		uint16_t chunk16 = (uint16_t)chunk;
		memcpy(buf + pos, &chunk16, 2); pos += 2;
		memcpy(buf + pos, file_data + offset, chunk); pos += chunk;

		/* TLV 0x10: Token */
		tlv = (struct qmi_tlv *)(buf + pos);
		tlv->type = 0x10;
		tlv->len = 4;
		pos += sizeof(*tlv);
		memcpy(buf + pos, &token, 4); pos += 4;

		hdr->type = 0x00;
		hdr->txn_id = txn++;
		hdr->msg_id = PDC_LOAD_CONFIG;
		hdr->msg_len = pos - sizeof(*hdr);

		if (frame_idx == 0 || offset + chunk >= file_size)
			hex_dump("Frame", buf, pos, 80);
		else if (frame_idx < 3)
			printf("Frame %d: chunk@%zu (%zu bytes)\n",
			       frame_idx, offset, chunk);
		else if (frame_idx % 20 == 0)
			printf("Frame %d: %zu/%zu\n",
			       frame_idx, offset, file_size);

		ret = qrtr_send_to(sock, node, port, buf, pos);
		if (ret < 0) {
			perror("send PDC_LOAD_CONFIG");
			return -1;
		}

		/*
		 * Wait for sync response AND indication per frame.
		 * Last frame indication may take longer (NV commit).
		 */
		int got_resp = 0, got_ind = 0;
		uint32_t remaining = 0xFFFFFFFF;
		int is_last = (offset + chunk >= file_size);
		/*
		 * Last frame: don't wait for indication at all.
		 * Modem can't commit to NV (RMTEFS unavailable)
		 * so indication never comes. Config is in RAM —
		 * proceed to SET_SELECTED immediately.
		 */
		int ind_timeout = is_last ? 1 : 3;

		for (int msg = 0; msg < (is_last ? 2 : 10) &&
		     (!got_resp || !got_ind); msg++) {
			ret = qrtr_recv(sock, resp, sizeof(resp),
					got_resp ? ind_timeout : 5);
			if (ret < 0) {
				if (got_resp && !got_ind && !is_last)
					continue; /* retry for indication */
				break;
			}

			struct qmi_header *rhdr = (struct qmi_header *)resp;

			/* Skip messages not for LOAD_CONFIG */
			if (rhdr->msg_id != PDC_LOAD_CONFIG) {
				msg--; /* don't count stale msgs */
				continue;
			}

			if (rhdr->type == 0x02 && !got_resp) {
				/* Sync response */
				if (check_qmi_result(resp, ret) < 0) {
					hex_dump("FAIL resp", resp, ret, 60);
					return -1;
				}
				got_resp = 1;
			} else if (rhdr->type == 0x04) {
				/* Indication — parse TLVs */
				int ipos = sizeof(*rhdr);
				while (ipos + 3 <= ret) {
					struct qmi_tlv *itlv =
						(struct qmi_tlv *)
						(resp + ipos);
					if (itlv->type == 0x01 &&
					    itlv->len >= 2) {
						uint16_t ierr;
						memcpy(&ierr,
						       resp + ipos +
						       sizeof(*itlv), 2);
						if (ierr != 0) {
							fprintf(stderr,
								"Ind err %d "
								"frame %d\n",
								ierr,
								frame_idx);
							hex_dump("Ind",
								 resp, ret,
								 60);
							return -1;
						}
					}
					if (itlv->type == 0x12 &&
					    itlv->len >= 4)
						memcpy(&remaining,
						       resp + ipos +
						       sizeof(*itlv), 4);
					if (itlv->type == 0x13 &&
					    itlv->len >= 1 &&
					    resp[ipos + sizeof(*itlv)]) {
						fprintf(stderr,
							"Frame reset!\n");
						return -1;
					}
					ipos += sizeof(*itlv) + itlv->len;
				}
				got_ind = 1;
				if (is_last)
					hex_dump("Last ind", resp, ret, 60);
			}
		}

		if (!got_resp) {
			fprintf(stderr, "No response to frame %d\n",
				frame_idx);
			return -1;
		}

		if (is_last && !got_ind) {
			printf("LAST FRAME: no indication after 3s "
			       "(continuing anyway)\n");
		}

		offset += chunk;
		frame_idx++;
		token++;

		if (got_ind || is_last)
			printf("Progress: %zu/%zu (frame %d, "
			       "remaining=%u)\n",
			       offset, file_size, frame_idx, remaining);

		fflush(stdout);
		usleep(100000); /* 100ms delay between frames */
	}

	printf("\nUpload complete (%d frames)\n", frame_idx);
	return 0;
}

static int pdc_list_configs(int sock, int node, int port,
			     uint32_t config_type)
{
	uint8_t buf[32];
	uint8_t resp[512];
	struct qmi_header *hdr = (struct qmi_header *)buf;
	int pos = sizeof(*hdr);

	/* TLV 0x11: config type */
	struct qmi_tlv *tlv = (struct qmi_tlv *)(buf + pos);
	tlv->type = 0x11;
	tlv->len = 4;
	pos += sizeof(*tlv);
	memcpy(buf + pos, &config_type, 4); pos += 4;

	/* TLV 0x10: token */
	tlv = (struct qmi_tlv *)(buf + pos);
	tlv->type = 0x10;
	tlv->len = 4;
	pos += sizeof(*tlv);
	uint32_t tok = 400;
	memcpy(buf + pos, &tok, 4); pos += 4;

	hdr->type = 0x00;
	hdr->txn_id = 50;
	hdr->msg_id = PDC_LIST_CONFIGS;
	hdr->msg_len = pos - sizeof(*hdr);

	if (qrtr_send_to(sock, node, port, buf, pos) < 0)
		return -1;

	/* Sync response */
	int ret = qrtr_recv(sock, resp, sizeof(resp), 3);
	if (ret > 0) {
		hex_dump("LIST resp", resp, ret, 40);
		if (check_qmi_result(resp, ret) < 0) {
			fprintf(stderr, "LIST_CONFIGS sync failed\n");
			return -1;
		}
	} else {
		fprintf(stderr, "LIST_CONFIGS: no response\n");
		return -1;
	}

	/* Indication with config list */
	ret = qrtr_recv(sock, resp, sizeof(resp), 3);
	if (ret > 0) {
		hex_dump("LIST ind", resp, ret, 80);
		/* Parse config count from TLV 0x11 */
		int ipos = sizeof(struct qmi_header);
		while (ipos + 3 <= ret) {
			struct qmi_tlv *itlv =
				(struct qmi_tlv *)(resp + ipos);
			if (itlv->type == 0x11 && itlv->len >= 1) {
				uint8_t count = resp[ipos + sizeof(*itlv)];
				printf("Configs found: %d\n", count);
				if (count > 0) {
					/* Print first config ID */
					int dpos = ipos + sizeof(*itlv) + 1;
					/* skip config_type(4) */
					dpos += 4;
					if (dpos < ret) {
						uint8_t idlen = resp[dpos++];
						printf("Config ID: ");
						for (int i = 0;
						     i < idlen && dpos+i < ret;
						     i++)
							printf("%02x",
							       resp[dpos+i]);
						printf("\n");
					}
				}
				return count;
			}
			ipos += sizeof(*itlv) + itlv->len;
		}
	} else {
		fprintf(stderr, "LIST_CONFIGS: no indication\n");
	}
	return -1;
}

static int pdc_set_selected(int sock, int node, int port,
			     uint32_t config_type,
			     const uint8_t *config_id, size_t id_len)
{
	uint8_t buf[256];
	uint8_t resp[256];
	struct qmi_header *hdr = (struct qmi_header *)buf;
	int pos = sizeof(*hdr);

	/* TLV 0x01: config type + id */
	struct qmi_tlv *tlv = (struct qmi_tlv *)(buf + pos);
	tlv->type = 0x01;
	tlv->len = 4 + 1 + id_len;
	pos += sizeof(*tlv);
	memcpy(buf + pos, &config_type, 4); pos += 4;
	buf[pos++] = (uint8_t)id_len;
	memcpy(buf + pos, config_id, id_len); pos += id_len;

	/* TLV 0x10: token */
	tlv = (struct qmi_tlv *)(buf + pos);
	tlv->type = 0x10;
	tlv->len = 4;
	pos += sizeof(*tlv);
	uint32_t token = 500;
	memcpy(buf + pos, &token, 4); pos += 4;

	/* TLV 0x11: subscription_id (0 = default) */
	tlv = (struct qmi_tlv *)(buf + pos);
	tlv->type = 0x11;
	tlv->len = 4;
	pos += sizeof(*tlv);
	uint32_t sub_id = 0;
	memcpy(buf + pos, &sub_id, 4); pos += 4;

	/* TLV 0x12: slot_id (1 = slot 1) */
	tlv = (struct qmi_tlv *)(buf + pos);
	tlv->type = 0x12;
	tlv->len = 4;
	pos += sizeof(*tlv);
	uint32_t slot_id = 1;
	memcpy(buf + pos, &slot_id, 4); pos += 4;

	hdr->type = 0x00;
	hdr->txn_id = 100;
	hdr->msg_id = PDC_SET_SELECTED;
	hdr->msg_len = pos - sizeof(*hdr);

	hex_dump("SET_SELECTED", buf, pos, 60);

	/* Drain stale messages */
	{
		struct timeval tv = { .tv_sec = 0, .tv_usec = 200000 };
		setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
		int drained = 0;
		while (recv(sock, resp, sizeof(resp), 0) > 0)
			drained++;
		if (drained)
			printf("Drained %d stale messages\n", drained);
	}

	if (qrtr_send_to(sock, node, port, buf, pos) < 0) {
		perror("send SET_SELECTED");
		return -1;
	}

	/* Read messages until we get SET_SELECTED response */
	int got_sync = 0;
	for (int attempt = 0; attempt < 10 && !got_sync; attempt++) {
		int ret = qrtr_recv(sock, resp, sizeof(resp), 5);
		if (ret < 0)
			break;

		struct qmi_header *rhdr = (struct qmi_header *)resp;

		if (rhdr->msg_id != PDC_SET_SELECTED) {
			printf("Skipping stale msg: type=0x%02x "
			       "msg_id=0x%04x\n",
			       rhdr->type, rhdr->msg_id);
			continue;
		}

		hex_dump("SET_SELECTED resp", resp, ret, 60);

		if (rhdr->type == 0x02) {
			if (check_qmi_result(resp, ret) < 0) {
				fprintf(stderr, "SET_SELECTED failed\n");
				return -1;
			}
			got_sync = 1;
			printf("Config selected (sync OK)\n");
		} else if (rhdr->type == 0x04) {
			printf("Set selected indication received\n");
		}
	}

	if (!got_sync) {
		fprintf(stderr, "SET_SELECTED: no matching response\n");
		return -1;
	}

	return 0;
}

static int pdc_activate(int sock, int node, int port,
			 uint32_t config_type)
{
	uint8_t buf[64];
	uint8_t resp[256];
	struct qmi_header *hdr = (struct qmi_header *)buf;
	int pos = sizeof(*hdr);

	/* Drain stale messages before sending ACTIVATE */
	{
		struct timeval tv = { .tv_sec = 0, .tv_usec = 200000 };
		setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
		int drained = 0;
		while (recv(sock, resp, sizeof(resp), 0) > 0)
			drained++;
		if (drained)
			printf("Drained %d stale messages before ACTIVATE\n",
			       drained);
	}

	/* TLV 0x01: config type */
	struct qmi_tlv *tlv = (struct qmi_tlv *)(buf + pos);
	tlv->type = 0x01;
	tlv->len = 4;
	pos += sizeof(*tlv);
	memcpy(buf + pos, &config_type, 4); pos += 4;

	/* TLV 0x10: token */
	tlv = (struct qmi_tlv *)(buf + pos);
	tlv->type = 0x10;
	tlv->len = 4;
	pos += sizeof(*tlv);
	uint32_t token = 600;
	memcpy(buf + pos, &token, 4); pos += 4;

	hdr->type = 0x00;
	hdr->txn_id = 200;
	hdr->msg_id = PDC_ACTIVATE_CONFIG;
	hdr->msg_len = pos - sizeof(*hdr);

	if (qrtr_send_to(sock, node, port, buf, pos) < 0) {
		perror("send ACTIVATE");
		return -1;
	}

	/*
	 * Read messages until we get the ACTIVATE response (msg_id=0x0027)
	 * or indication, skipping stale messages from previous commands.
	 */
	int got_resp = 0, got_ind = 0;
	for (int attempt = 0; attempt < 10 && !got_resp; attempt++) {
		int ret = qrtr_recv(sock, resp, sizeof(resp),
				     got_resp ? 3 : 5);
		if (ret < 0)
			break;

		struct qmi_header *rhdr = (struct qmi_header *)resp;

		if (rhdr->msg_id != PDC_ACTIVATE_CONFIG) {
			printf("Skipping stale msg: type=0x%02x "
			       "msg_id=0x%04x txn=%d\n",
			       rhdr->type, rhdr->msg_id, rhdr->txn_id);
			continue;
		}

		hex_dump("ACTIVATE msg", resp, ret, 60);

		if (rhdr->type == 0x02) {
			/* Sync response */
			if (check_qmi_result(resp, ret) < 0) {
				fprintf(stderr, "ACTIVATE sync failed\n");
				return -1;
			}
			got_resp = 1;
			printf("ACTIVATE sync OK\n");
		} else if (rhdr->type == 0x04) {
			/* Indication — parse result TLV 0x01 */
			int ipos = sizeof(*rhdr);
			while (ipos + 3 <= ret) {
				struct qmi_tlv *itlv =
					(struct qmi_tlv *)(resp + ipos);
				if (itlv->type == 0x01 && itlv->len >= 2) {
					uint16_t ierr;
					memcpy(&ierr,
					       resp + ipos + sizeof(*itlv), 2);
					if (ierr != 0) {
						fprintf(stderr,
							"ACTIVATE ind err %d\n",
							ierr);
						return -1;
					}
				}
				ipos += sizeof(*itlv) + itlv->len;
			}
			got_ind = 1;
			printf("ACTIVATE indication received\n");
			/* Keep reading for sync response */
		}
	}

	if (!got_resp && !got_ind) {
		fprintf(stderr, "ACTIVATE: no matching response\n");
		return -1;
	}

	printf("Activation requested (modem may restart)\n");
	return 0;
}

int main(int argc, char **argv)
{
	int dry_run = 0;
	int no_activate = 0;

	/* Check for flags */
	for (int i = 1; i < argc; i++) {
		int matched = 0;
		if (strcmp(argv[i], "--dry-run") == 0) {
			dry_run = 1;
			matched = 1;
		} else if (strcmp(argv[i], "--no-activate") == 0) {
			no_activate = 1;
			matched = 1;
		}
		if (matched) {
			/* Shift remaining args */
			for (int j = i; j < argc - 1; j++)
				argv[j] = argv[j + 1];
			argc--;
			i--; /* re-check this position */
		}
	}

	if (argc < 3) {
		fprintf(stderr,
			"Usage: %s [--dry-run] [--no-activate] <config_type> "
			"<mcfg_file> [qrtr_node]\n"
			"  config_type: 0=hardware, 1=software\n"
			"  mcfg_file: path to mcfg_hw.mbn or mcfg_sw.mbn\n"
			"  qrtr_node: QRTR node (default: 3)\n"
			"  --no-activate: upload and select only, "
			"skip activation\n", argv[0]);
		return 1;
	}

	uint32_t config_type = atoi(argv[1]);
	const char *mcfg_path = argv[2];
	int target_node = argc > 3 ? atoi(argv[3]) : 3;

	/* Read MCFG file */
	int fd = open(mcfg_path, O_RDONLY);
	if (fd < 0) {
		perror(mcfg_path);
		return 1;
	}

	struct stat st;
	fstat(fd, &st);
	size_t file_size = st.st_size;

	uint8_t *file_data = malloc(file_size);
	if (!file_data) {
		fprintf(stderr, "malloc failed\n");
		close(fd);
		return 1;
	}

	ssize_t n = read(fd, file_data, file_size);
	close(fd);
	if (n != (ssize_t)file_size) {
		fprintf(stderr, "Short read: %zd/%zu\n", n, file_size);
		free(file_data);
		return 1;
	}

	/* Compute config ID (SHA1 of file, matching libqmi) */
	uint8_t config_id[20];
	sha1_compute(file_data, file_size, config_id);

	printf("File: %s (%zu bytes)\n", mcfg_path, file_size);
	printf("Type: %s (%d)\n",
	       config_type == 0 ? "hardware" : "software", config_type);
	printf("SHA1: ");
	for (int i = 0; i < 20; i++)
		printf("%02x", config_id[i]);
	printf("\n");
	printf("Chunks: %zu (%zu per frame + %zu last)\n",
	       (file_size + CHUNK_SIZE - 1) / CHUNK_SIZE,
	       (size_t)CHUNK_SIZE,
	       file_size % CHUNK_SIZE ? file_size % CHUNK_SIZE :
	       (size_t)CHUNK_SIZE);

	if (dry_run) {
		printf("--dry-run: exiting without QRTR\n");
		free(file_data);
		return 0;
	}

	/* Disable stdout buffering for real-time output in journal */
	setlinebuf(stdout);
	setlinebuf(stderr);

	/*
	 * Open a FRESH QRTR socket for QMI communication.
	 * Skip QRTR service lookup — it doesn't see remote node
	 * services (only local node 1) without qrtr-ns running.
	 * PDC service is at a well-known port on the modem node.
	 * Try lookup first, fall back to port 17 (observed default).
	 */
	int pdc_port;
	int sock = find_pdc_service(target_node, 5, &pdc_port);
	if (sock < 0) {
		/* Lookup failed — use direct socket with default port */
		pdc_port = 17;
		sock = socket(AF_QIPCRTR, SOCK_DGRAM, 0);
		if (sock < 0) {
			perror("socket");
			free(file_data);
			return 1;
		}
		printf("PDC lookup failed, using direct port %d on "
		       "node %d\n", pdc_port, target_node);
	}

	/* Register for indications */
	pdc_register_indications(sock, target_node, pdc_port);

	/*
	 * Check if config already exists (persists across modem
	 * restarts in non-volatile PDC storage). Skip upload if so.
	 */
	printf("\n=== Checking existing configs ===\n");
	int existing = pdc_list_configs(sock, target_node, pdc_port,
					 config_type);

	int ret;
	if (existing > 0) {
		printf("Config already loaded (%d found), "
		       "skipping upload\n", existing);
	} else {
		printf("\n=== Loading config ===\n");
		ret = pdc_load_config(sock, target_node, pdc_port,
				       config_type, config_id, 20,
				       file_data, file_size);
		if (ret < 0) {
			close(sock);
			free(file_data);
			return 1;
		}

		/*
		 * Brief drain of stale indications from upload.
		 * No sleep — modem alive window is tight (~20s).
		 */
		{
			uint8_t drain[512];
			int drained = 0;
			struct timeval tv = {
				.tv_sec = 0, .tv_usec = 200000
			};
			setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO,
				   &tv, sizeof(tv));
			while (recv(sock, drain, sizeof(drain), 0) > 0)
				drained++;
			if (drained)
				printf("Drained %d stale messages\n",
				       drained);
			tv.tv_sec = 10; tv.tv_usec = 0;
			setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO,
				   &tv, sizeof(tv));
		}
	}

	/* Check if config was stored */
	printf("\n=== List after upload ===\n");
	pdc_list_configs(sock, target_node, pdc_port, config_type);

	/* Set selected — go immediately, no delay */
	printf("\n=== SET_SELECTED ===\n");
	ret = pdc_set_selected(sock, target_node, pdc_port,
				config_type, config_id, 20);
	if (ret < 0) {
		fprintf(stderr, "SET_SELECTED failed, retrying in 1s...\n");
		sleep(1);
		ret = pdc_set_selected(sock, target_node, pdc_port,
					config_type, config_id, 20);
	}

	/* Activate (unless --no-activate) */
	if (no_activate) {
		printf("\n=== SKIPPING ACTIVATE (--no-activate) ===\n");
		printf("Config uploaded and selected but NOT activated.\n");
		printf("Modem will auto-activate on next boot.\n");
		ret = 0;
	} else {
		printf("\n=== ACTIVATE ===\n");
		ret = pdc_activate(sock, target_node, pdc_port, config_type);
		if (ret < 0) {
			fprintf(stderr,
				"ACTIVATE failed, retrying in 1s...\n");
			sleep(1);
			ret = pdc_activate(sock, target_node, pdc_port,
					    config_type);
		}

		if (ret == 0)
			printf("SUCCESS: config activated\n");
	}

	close(sock);
	free(file_data);
	return ret < 0 ? 1 : 0;
}

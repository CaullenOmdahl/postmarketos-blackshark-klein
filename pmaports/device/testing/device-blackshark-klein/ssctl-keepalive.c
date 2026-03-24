/*
 * ssctl-keepalive: Minimal SSCTL responder for external SDX55M modem
 *
 * The external modem expects the AP to register as an SSCTL client and send
 * SUBSYS_EVENT notifications. Without this, the modem's internal watchdog
 * fires after ~130s. This program sends a single "AFTER_POWERUP" event
 * for the "apss" subsystem to the modem's SSCTL service.
 *
 * The modem's SSCTL service only appears after MISSION MODE, so we retry
 * the service lookup until it appears or we timeout.
 *
 * Based on qcom_sysmon.c from the Linux kernel.
 */

#include <errno.h>
#include <linux/qrtr.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

/* SSCTL QMI definitions from qcom_sysmon.c */
#define SSCTL_SUBSYS_EVENT_REQ 0x23
#define SSCTL_QMI_SERVICE_ID   43

/* SSR events from qcom_sysmon.c */
#define SSCTL_SSR_EVENT_BEFORE_POWERUP   0
#define SSCTL_SSR_EVENT_AFTER_POWERUP    1
#define SSCTL_SSR_EVENT_BEFORE_SHUTDOWN  2
#define SSCTL_SSR_EVENT_AFTER_SHUTDOWN   3

/* QMI message header */
struct qmi_header {
	uint8_t  type;       /* 0=req, 2=resp, 4=ind */
	uint16_t txn_id;
	uint16_t msg_id;
	uint16_t msg_len;
} __attribute__((packed));

/* QMI TLV */
struct qmi_tlv {
	uint8_t  type;
	uint16_t len;
} __attribute__((packed));

/*
 * Build SSCTL_SUBSYS_EVENT_REQ QMI message.
 *
 * From qcom_sysmon.c ssctl_subsys_event_req structure:
 *   TLV 0x01: subsys_name (string, mandatory)
 *   TLV 0x02: event (uint32, mandatory) - SSR event enum
 *   TLV 0x10: evt_driven (uint32, optional)
 */
static int build_subsys_event_req(uint8_t *buf, size_t buflen,
				  const char *subsys_name, uint32_t event)
{
	struct qmi_header *hdr;
	struct qmi_tlv *tlv;
	size_t name_len = strlen(subsys_name);
	size_t pos = 0;
	size_t payload_len;

	/* QMI header */
	hdr = (struct qmi_header *)buf;
	hdr->type = 0x00; /* request */
	hdr->txn_id = 1;
	hdr->msg_id = SSCTL_SUBSYS_EVENT_REQ;
	pos = sizeof(*hdr);

	/* TLV 0x01: subsys_name_len (uint8) + subsys_name (string) */
	tlv = (struct qmi_tlv *)(buf + pos);
	tlv->type = 0x01;
	tlv->len = 1 + name_len;  /* length byte + string */
	pos += sizeof(*tlv);
	buf[pos++] = (uint8_t)name_len;
	memcpy(buf + pos, subsys_name, name_len);
	pos += name_len;

	/* TLV 0x02: event (uint32) */
	tlv = (struct qmi_tlv *)(buf + pos);
	tlv->type = 0x02;
	tlv->len = 4;
	pos += sizeof(*tlv);
	memcpy(buf + pos, &event, 4);
	pos += 4;

	/* TLV 0x10: evt_driven (uint32, optional) - set to 0 (graceful) */
	tlv = (struct qmi_tlv *)(buf + pos);
	tlv->type = 0x10;
	tlv->len = 4;
	pos += sizeof(*tlv);
	uint32_t driven = 0;
	memcpy(buf + pos, &driven, 4);
	pos += 4;

	/* Update header length (payload only, excludes header) */
	payload_len = pos - sizeof(*hdr);
	hdr->msg_len = (uint16_t)payload_len;

	return (int)pos;
}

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

/*
 * Find SSCTL service by instance ID on any QRTR node.
 * Retries until found or max_wait seconds elapsed.
 * Returns 0 on success, fills out_node and out_port.
 */
static int find_ssctl_service(int target_instance, int max_wait,
			      int *out_node, int *out_port)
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

		/* Send NEW_LOOKUP for service 43 */
		memset(&pkt, 0, sizeof(pkt));
		pkt.cmd = QRTR_TYPE_NEW_LOOKUP;
		pkt.server.service = SSCTL_QMI_SERVICE_ID;
		pkt.server.instance = 0; /* any instance */

		sq.sq_port = QRTR_PORT_CTRL;

		if (sendto(sock, &pkt, sizeof(pkt), 0,
			   (struct sockaddr *)&sq, sizeof(sq)) < 0) {
			close(sock);
			sleep(1);
			elapsed++;
			continue;
		}

		/* Read responses with short timeout */
		struct timeval tv = { .tv_sec = 2, .tv_usec = 0 };
		setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));

		while (1) {
			struct qrtr_ctrl_pkt resp;
			struct sockaddr_qrtr from;
			socklen_t fromlen = sizeof(from);

			ssize_t n = recvfrom(sock, &resp, sizeof(resp), 0,
					     (struct sockaddr *)&from, &fromlen);
			if (n < 0)
				break;

			if (resp.cmd == QRTR_TYPE_NEW_SERVER) {
				uint32_t inst = resp.server.instance & 0xFF;
				if (resp.server.service == SSCTL_QMI_SERVICE_ID &&
				    inst == (uint32_t)target_instance) {
					*out_node = resp.server.node;
					*out_port = resp.server.port;
					printf("Found SSCTL on node %d port %d "
					       "(instance 0x%x) after %ds\n",
					       *out_node, *out_port,
					       resp.server.instance, elapsed);
					close(sock);
					return 0;
				}
			} else if (resp.cmd == QRTR_TYPE_DEL_SERVER) {
				/* End of listing */
				break;
			}
		}

		close(sock);
		sleep(2);
		elapsed += 2;

		if (elapsed % 10 == 0)
			printf("Still waiting for SSCTL instance %d... "
			       "(%ds/%ds)\n", target_instance,
			       elapsed, max_wait);
	}

	return -1;
}

static int send_event_and_wait(int sock, int node, int port,
			       const char *subsys, uint32_t event,
			       uint16_t txn_id)
{
	uint8_t buf[256];
	uint8_t resp[256];
	int msg_len, ret;
	struct qmi_header *hdr;

	msg_len = build_subsys_event_req(buf, sizeof(buf), subsys, event);
	if (msg_len < 0)
		return -1;

	/* Patch txn_id so responses don't collide */
	hdr = (struct qmi_header *)buf;
	hdr->txn_id = txn_id;

	printf("  Sending %s AFTER_POWERUP (txn=%d) to node %d port %d\n",
	       subsys, txn_id, node, port);

	ret = qrtr_send_to(sock, node, port, buf, msg_len);
	if (ret < 0) {
		perror("sendto");
		return -1;
	}

	struct timeval tv = { .tv_sec = 5, .tv_usec = 0 };
	setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));

	ret = recv(sock, resp, sizeof(resp), 0);
	if (ret > 0) {
		struct qmi_header *rhdr = (struct qmi_header *)resp;
		if (rhdr->msg_len >= 7) {
			struct qmi_tlv *rtlv =
				(struct qmi_tlv *)(resp + sizeof(*rhdr));
			if (rtlv->type == 0x02 && rtlv->len >= 4) {
				uint16_t result, error;
				memcpy(&result,
				       resp + sizeof(*rhdr) + sizeof(*rtlv),
				       2);
				memcpy(&error,
				       resp + sizeof(*rhdr) + sizeof(*rtlv) + 2,
				       2);
				printf("  -> %s (error=%d)\n",
				       result == 0 ? "SUCCESS" : "FAILURE",
				       error);
				return result == 0 ? 0 : -1;
			}
		}
	} else {
		printf("  -> No response (timeout)\n");
	}
	return -1;
}

int main(int argc, char **argv)
{
	int target_instance = 16;  /* 0x10 = MDM ESOC instance */
	int max_wait = 120;        /* seconds to wait for service */
	int sock, ret;
	int found_node, found_port;

	/*
	 * The kernel's qcom_sysmon sends AFTER_POWERUP for ALL already-booted
	 * subsystems when a new subsystem comes online. The modem expects to
	 * hear that the AP and all DSPs are up. Without these, its internal
	 * watchdog fires.
	 */
	const char *subsystems[] = {
		"apss",    /* AP subsystem */
		"adsp",    /* Audio DSP */
		"cdsp",    /* Compute DSP */
		"slpi",    /* Sensor Low-Power Island */
		NULL
	};

	if (argc > 1)
		target_instance = atoi(argv[1]);
	if (argc > 2)
		max_wait = atoi(argv[2]);

	printf("SSCTL keepalive: waiting for SSCTL instance %d "
	       "(max %ds)\n", target_instance, max_wait);

	ret = find_ssctl_service(target_instance, max_wait,
				 &found_node, &found_port);
	if (ret < 0) {
		fprintf(stderr, "SSCTL service instance %d not found "
			"after %ds\n", target_instance, max_wait);
		return 1;
	}

	sock = socket(AF_QIPCRTR, SOCK_DGRAM, 0);
	if (sock < 0) {
		perror("socket");
		return 1;
	}

	printf("Sending AFTER_POWERUP for all subsystems:\n");
	uint16_t txn = 1;
	int failures = 0;
	for (int i = 0; subsystems[i] != NULL; i++) {
		ret = send_event_and_wait(sock, found_node, found_port,
					  subsystems[i],
					  SSCTL_SSR_EVENT_AFTER_POWERUP,
					  txn++);
		if (ret < 0)
			failures++;
	}

	printf("Initial SSCTL done (%d/%d succeeded). "
	       "Starting periodic keepalive...\n",
	       (int)(txn - 1) - failures, (int)(txn - 1));

	/*
	 * Send periodic AFTER_POWERUP to keep the modem alive.
	 * The modem's internal watchdog may need repeated notification.
	 */
	int cycle = 0;
	while (1) {
		sleep(30);
		cycle++;

		ret = send_event_and_wait(sock, found_node, found_port,
					  "apss",
					  SSCTL_SSR_EVENT_AFTER_POWERUP,
					  txn++);
		if (ret < 0) {
			printf("Periodic keepalive failed at cycle %d "
			       "(modem may have crashed)\n", cycle);
			break;
		}
		if (cycle % 4 == 0)
			printf("Keepalive cycle %d OK\n", cycle);
	}

	close(sock);
	return 0;
}

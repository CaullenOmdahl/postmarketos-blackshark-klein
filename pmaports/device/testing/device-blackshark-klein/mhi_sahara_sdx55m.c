// SPDX-License-Identifier: GPL-2.0-only
/*
 * SAHARA firmware download driver for SDX55M embedded modem over MHI
 *
 * Adapted from drivers/accel/qaic/sahara.c
 * Copyright (c) 2024 Qualcomm Innovation Center, Inc. All rights reserved.
 *
 * This standalone module handles the Qualcomm SAHARA protocol for uploading
 * modem firmware (AMSS) after the SBL stage on embedded SDX55M modems
 * connected via PCIe/MHI. The MHI bus probes this driver when the SAHARA
 * channel becomes available in MHI_EE_SBL.
 *
 * Flow: MHI PCI generic probes modem → BHI loads sbl1.mbn → modem enters
 * SBL → MHI creates SAHARA channel → this driver probes → SAHARA protocol
 * uploads qdsp6sw.mbn etc. → modem enters AMSS → QRTR/QMI channels appear.
 */

#include <linux/firmware.h>
#include <linux/fs.h>
#include <linux/mhi.h>
#include <linux/minmax.h>
#include <linux/mod_devicetable.h>
#include <linux/module.h>
#include <linux/overflow.h>
#include <linux/types.h>
#include <linux/vmalloc.h>
#include <linux/workqueue.h>

/* Access MHI internals for event ring polling (MSI workaround) */
#include "internal.h"

#define SAHARA_HELLO_CMD		0x1
#define SAHARA_HELLO_RESP_CMD		0x2
#define SAHARA_READ_DATA_CMD		0x3
#define SAHARA_END_OF_IMAGE_CMD		0x4
#define SAHARA_DONE_CMD			0x5
#define SAHARA_DONE_RESP_CMD		0x6
#define SAHARA_RESET_CMD		0x7
#define SAHARA_RESET_RESP_CMD		0x8
#define SAHARA_MEMORY_DEBUG_CMD		0x9
#define SAHARA_MEMORY_READ_CMD		0x0A
#define SAHARA_CMD_READY_CMD		0xb
#define SAHARA_READ_DATA64_CMD		0x12

#define SAHARA_PACKET_MAX_SIZE		0xffffU
#define SAHARA_TRANSFER_MAX_SIZE	0x80000
#define SAHARA_NUM_TX_BUF		DIV_ROUND_UP(SAHARA_TRANSFER_MAX_SIZE,\
						     SAHARA_PACKET_MAX_SIZE)
#define SAHARA_IMAGE_ID_NONE		U32_MAX

#define SAHARA_VERSION			2
#define SAHARA_SUCCESS			0

#define SAHARA_HELLO_LENGTH		0x30
#define SAHARA_READ_DATA_LENGTH		0x14
#define SAHARA_END_OF_IMAGE_LENGTH	0x10
#define SAHARA_DONE_LENGTH		0x8
#define SAHARA_RESET_LENGTH		0x8
#define SAHARA_CMD_READY_LENGTH		0x8
#define SAHARA_MEMORY_READ_LENGTH	0x10

struct sahara_packet {
	__le32 cmd;
	__le32 length;

	union {
		struct {
			__le32 version;
			__le32 version_compat;
			__le32 max_length;
			__le32 mode;
		} hello;
		struct {
			__le32 version;
			__le32 version_compat;
			__le32 status;
			__le32 mode;
		} hello_resp;
		struct {
			__le32 image;
			__le32 offset;
			__le32 length;
		} read_data;
		struct {
			__le64 image;
			__le64 offset;
			__le64 length;
		} read_data64;
		struct {
			__le32 image;
			__le32 status;
		} end_of_image;
		struct {
			__le32 mem_table_addr;
			__le32 mem_table_len;
		} memory_debug;
		struct {
			__le32 addr;
			__le32 size;
		} memory_read;
	};
};

#define SAHARA_FW_RETRY_DELAY_MS	1000
#define SAHARA_FW_RETRY_MAX		30

/* Memory debug (dump) state machine for EFS runtime sync */
enum sahara_dump_state {
	SAHARA_DUMP_IDLE = 0,
	SAHARA_DUMP_WAITING_TABLE,
	SAHARA_DUMP_WAITING_REGION,
};

/* SAHARA v2 (32-bit) dump table entry — 52 bytes */
struct sahara_dump_table_entry {
	__le32 save_pref;
	__le32 addr;
	__le32 length;
	u8     filename[20];
	u8     desc[20];
};

#define SAHARA_DUMP_ENTRY_SIZE		52
#define SAHARA_DUMP_MAX_ENTRIES		16
#define EFS_DUMP_MAX_SIZE		0x400000	/* 4MB max */
#define EFS_DUMP_DIR			"/lib/firmware/qcom/sdx55m/"
#define EFS_DUMP_MAX_FILES		8

struct sahara_context {
	struct sahara_packet		*tx[SAHARA_NUM_TX_BUF];
	struct sahara_packet		*rx;
	struct work_struct		fw_work;
	struct delayed_work		retry_work;
	struct mhi_device		*mhi_dev;
	const char * const		*image_table;
	u32				table_size;
	u32				active_image_id;
	const struct firmware		*firmware;
	/* Pending READ_DATA request saved for firmware retry */
	bool				pending_64bit;
	u32				pending_image;
	u32				pending_offset;
	u32				pending_len;
	u32				retry_count;
	/* Chunked transfer state for large firmware images */
	u32				xfer_offset;
	u32				xfer_remaining;
	int				xfer_bufs_pending;
	/* EFS channel: uses SAHARA mode=2 (Memory Debug) for runtime sync */
	bool				is_efs;
	bool				is_bl;
	bool				is_dump_mode;
	/* Memory debug dump protocol state */
	enum sahara_dump_state		dump_state;
	struct sahara_dump_table_entry	dump_entries[SAHARA_DUMP_MAX_ENTRIES];
	u32				dump_num_entries;
	u32				dump_cur_entry;
	u32				dump_region_received;
	u32				last_rx_len;
	/* Dump data accumulation buffer for EFS persistence */
	u8				*dump_buf;
	u32				dump_buf_size;
	u32				dump_buf_offset;
	u32				dump_file_counter;
	/* Event ring polling (MSI workaround for embedded modems) */
	struct delayed_work		poll_work;
	int				poll_count;
	enum mhi_ee_type		last_ee;
};

/*
 * SDX55M image ID to firmware path mapping.
 * IDs from stock libmdmimgload.so (confirmed by SAHARA protocol traces).
 * firmware_request_nowarn() prepends /lib/firmware/ automatically.
 *
 * Observed SAHARA request sequence: 37 → 34 → 40 → 36 → 41 → 25 → ...
 */
static const char * const sdx55m_image_table[] = {
	[6]  = "qcom/sdx55m/apps.mbn",
	[8]  = "qcom/sdx55m/qdsp6sw.mbn",
	[9]  = "qcom/sdx55m/mdmddr.mbn",
	[16] = "qcom/sdx55m/efs1.bin",
	[17] = "qcom/sdx55m/efs2.bin",
	[20] = "qcom/sdx55m/efs3.bin",
	[23] = "qcom/sdx55m/aop.mbn",
	[25] = "qcom/sdx55m/tz.mbn",
	[29] = "qcom/sdx55m/acdb.mbn",
	[33] = "qcom/sdx55m/hyp.mbn",
	[34] = "qcom/sdx55m/mdmddr.mbn",
	[36] = "qcom/sdx55m/multi_image_qti.mbn",
	[37] = "qcom/sdx55m/multi_image.mbn",
	[38] = "qcom/sdx55m/xbl_cfg.elf",
	[40] = "qcom/sdx55m/apdp.mbn",
	[41] = "qcom/sdx55m/devcfg.mbn",
	[42] = "qcom/sdx55m/sec.elf",
};

#define SDX55M_TABLE_SIZE	ARRAY_SIZE(sdx55m_image_table)

static int sahara_find_image(struct sahara_context *context, u32 image_id)
{
	int ret;

	if (image_id == context->active_image_id)
		return 0;

	if (context->active_image_id != SAHARA_IMAGE_ID_NONE) {
		dev_err(&context->mhi_dev->dev,
			"image id %d is not valid as %d is active\n",
			image_id, context->active_image_id);
		return -EINVAL;
	}

	if (image_id >= context->table_size || !context->image_table[image_id]) {
		dev_err(&context->mhi_dev->dev,
			"request for unknown image: %d\n", image_id);
		return -EINVAL;
	}

	ret = firmware_request_nowarn(&context->firmware,
				     context->image_table[image_id],
				     &context->mhi_dev->dev);
	if (ret) {
		dev_dbg(&context->mhi_dev->dev,
			"request for image id %d / file %s failed %d\n",
			image_id, context->image_table[image_id], ret);
		return ret;
	}

	context->active_image_id = image_id;
	dev_info(&context->mhi_dev->dev, "loaded firmware image %d: %s (%zu bytes)\n",
		 image_id, context->image_table[image_id], context->firmware->size);

	return 0;
}

static void sahara_release_image(struct sahara_context *context)
{
	if (context->active_image_id != SAHARA_IMAGE_ID_NONE)
		release_firmware(context->firmware);
	context->active_image_id = SAHARA_IMAGE_ID_NONE;
}

static void sahara_send_reset(struct sahara_context *context)
{
	int ret;

	context->tx[0]->cmd = cpu_to_le32(SAHARA_RESET_CMD);
	context->tx[0]->length = cpu_to_le32(SAHARA_RESET_LENGTH);

	ret = mhi_queue_buf(context->mhi_dev, DMA_TO_DEVICE, context->tx[0],
			    SAHARA_RESET_LENGTH, MHI_EOT);
	if (ret)
		dev_err(&context->mhi_dev->dev,
			"Unable to send reset %d\n", ret);
}

static int sahara_send_memory_read(struct sahara_context *context,
				   u32 addr, u32 size)
{
	int ret;

	context->tx[0]->cmd = cpu_to_le32(SAHARA_MEMORY_READ_CMD);
	context->tx[0]->length = cpu_to_le32(SAHARA_MEMORY_READ_LENGTH);
	context->tx[0]->memory_read.addr = cpu_to_le32(addr);
	context->tx[0]->memory_read.size = cpu_to_le32(size);

	ret = mhi_queue_buf(context->mhi_dev, DMA_TO_DEVICE, context->tx[0],
			    SAHARA_MEMORY_READ_LENGTH, MHI_EOT);
	if (ret)
		dev_err(&context->mhi_dev->dev,
			"Failed to send MEMORY_READ addr=0x%x size=0x%x: %d\n",
			addr, size, ret);
	return ret;
}

static void sahara_hello(struct sahara_context *context)
{
	int ret;

	dev_info(&context->mhi_dev->dev,
		 "HELLO: version=%d compat=%d max_len=%d mode=%d\n",
		 le32_to_cpu(context->rx->hello.version),
		 le32_to_cpu(context->rx->hello.version_compat),
		 le32_to_cpu(context->rx->hello.max_length),
		 le32_to_cpu(context->rx->hello.mode));

	if (le32_to_cpu(context->rx->length) != SAHARA_HELLO_LENGTH) {
		dev_err(&context->mhi_dev->dev,
			"Malformed hello packet - length %d\n",
			le32_to_cpu(context->rx->length));
		return;
	}

	if (le32_to_cpu(context->rx->hello.version) != SAHARA_VERSION) {
		dev_err(&context->mhi_dev->dev,
			"Unsupported hello version %d\n",
			le32_to_cpu(context->rx->hello.version));
		return;
	}

	context->tx[0]->cmd = cpu_to_le32(SAHARA_HELLO_RESP_CMD);
	context->tx[0]->length = cpu_to_le32(SAHARA_HELLO_LENGTH);
	context->tx[0]->hello_resp.version = cpu_to_le32(SAHARA_VERSION);
	context->tx[0]->hello_resp.version_compat = cpu_to_le32(SAHARA_VERSION);
	context->tx[0]->hello_resp.status = cpu_to_le32(SAHARA_SUCCESS);

	if (le32_to_cpu(context->rx->hello.mode) == 2) {
		/*
		 * Mode=2 (Memory Debug) can appear on ANY channel.
		 * On EFS channels it's routine sync; on SAHARA channel
		 * it means the modem has crashed. Accept mode=2 and
		 * handle the dump protocol (read table + regions + RESET)
		 * to allow the modem to recover.
		 */
		context->tx[0]->hello_resp.mode = cpu_to_le32(2);
		context->is_dump_mode = true;
		if (!context->is_efs)
			dev_warn(&context->mhi_dev->dev,
				 "Modem CRASHED — entering crash dump mode\n");
	} else {
		/*
		 * Request Image Transfer mode (0). The SBL sends
		 * mode=3 (Command Mode) between image sets but we
		 * need it to continue loading firmware images.
		 */
		context->tx[0]->hello_resp.mode = cpu_to_le32(0);
		context->is_dump_mode = false;
	}

	ret = mhi_queue_buf(context->mhi_dev, DMA_TO_DEVICE, context->tx[0],
			    SAHARA_HELLO_LENGTH, MHI_EOT);
	if (ret)
		dev_err(&context->mhi_dev->dev,
			"Unable to send hello response %d\n", ret);
}

static int sahara_send_batch(struct sahara_context *context)
{
	u32 pkt_data_len;
	bool is_last;
	int ret;
	int i;

	for (i = 0; i < SAHARA_NUM_TX_BUF && context->xfer_remaining; ++i) {
		pkt_data_len = min(context->xfer_remaining,
				   (u32)SAHARA_PACKET_MAX_SIZE);

		memcpy(context->tx[i],
		       &context->firmware->data[context->xfer_offset],
		       pkt_data_len);

		context->xfer_offset += pkt_data_len;
		context->xfer_remaining -= pkt_data_len;
		context->xfer_bufs_pending++;

		is_last = (i == SAHARA_NUM_TX_BUF - 1) ||
			  !context->xfer_remaining;

		ret = mhi_queue_buf(context->mhi_dev, DMA_TO_DEVICE,
				    context->tx[i], pkt_data_len,
				    is_last ? MHI_EOT : MHI_CHAIN);
		if (ret) {
			dev_err(&context->mhi_dev->dev,
				"Unable to send data response %d\n", ret);
			return ret;
		}
	}

	return 0;
}

static int sahara_send_data(struct sahara_context *context,
			    u32 data_offset, u32 data_len)
{
	context->xfer_offset = data_offset;
	context->xfer_remaining = data_len;
	context->xfer_bufs_pending = 0;
	return sahara_send_batch(context);
}

static void sahara_retry_worker(struct work_struct *work)
{
	struct sahara_context *context =
		container_of(work, struct sahara_context, retry_work.work);
	int ret;

	ret = sahara_find_image(context, context->pending_image);
	if (ret) {
		context->retry_count++;
		if (context->retry_count >= SAHARA_FW_RETRY_MAX) {
			dev_err(&context->mhi_dev->dev,
				"Firmware retry exhausted after %u attempts for image %u\n",
				context->retry_count, context->pending_image);
			sahara_send_reset(context);
			return;
		}
		dev_info(&context->mhi_dev->dev,
			 "Firmware not available yet (attempt %u/%u), retrying in %dms\n",
			 context->retry_count, SAHARA_FW_RETRY_MAX,
			 SAHARA_FW_RETRY_DELAY_MS);
		schedule_delayed_work(&context->retry_work,
				      msecs_to_jiffies(SAHARA_FW_RETRY_DELAY_MS));
		return;
	}

	dev_info(&context->mhi_dev->dev,
		 "Firmware loaded on retry %u for image %u\n",
		 context->retry_count, context->pending_image);
	context->retry_count = 0;

	if (context->pending_offset >= context->firmware->size ||
	    size_add(context->pending_offset, context->pending_len) >
		    context->firmware->size) {
		dev_err(&context->mhi_dev->dev,
			"read_data out of bounds after retry: offset=%u len=%u size=%zu\n",
			context->pending_offset, context->pending_len,
			context->firmware->size);
		sahara_send_reset(context);
		return;
	}

	sahara_send_data(context, context->pending_offset, context->pending_len);
}

static void sahara_read_data(struct sahara_context *context)
{
	u32 image_id, data_offset, data_len;
	int ret;

	if (le32_to_cpu(context->rx->length) != SAHARA_READ_DATA_LENGTH) {
		dev_err(&context->mhi_dev->dev,
			"Malformed read_data packet - length %d\n",
			le32_to_cpu(context->rx->length));
		return;
	}

	image_id = le32_to_cpu(context->rx->read_data.image);
	data_offset = le32_to_cpu(context->rx->read_data.offset);
	data_len = le32_to_cpu(context->rx->read_data.length);

	dev_dbg(&context->mhi_dev->dev,
		"READ_DATA: image=%d offset=0x%x length=0x%x\n",
		image_id, data_offset, data_len);

	ret = sahara_find_image(context, image_id);
	if (ret) {
		/* Firmware not available yet — save request and retry later */
		context->pending_64bit = false;
		context->pending_image = image_id;
		context->pending_offset = data_offset;
		context->pending_len = data_len;
		context->retry_count = 0;
		dev_info(&context->mhi_dev->dev,
			 "Firmware unavailable for image %u, scheduling retry\n",
			 image_id);
		schedule_delayed_work(&context->retry_work,
				      msecs_to_jiffies(SAHARA_FW_RETRY_DELAY_MS));
		return;
	}

	if (data_offset >= context->firmware->size ||
	    size_add(data_offset, data_len) > context->firmware->size) {
		dev_err(&context->mhi_dev->dev,
			"read_data out of bounds: offset=%d len=%d size=%zu\n",
			data_offset, data_len, context->firmware->size);
		sahara_send_reset(context);
		return;
	}

	sahara_send_data(context, data_offset, data_len);
}

static void sahara_read_data64(struct sahara_context *context)
{
	u64 image_id64, data_offset64, data_len64;
	u32 image_id, data_offset, data_len;
	int ret;

	image_id64 = le64_to_cpu(context->rx->read_data64.image);
	data_offset64 = le64_to_cpu(context->rx->read_data64.offset);
	data_len64 = le64_to_cpu(context->rx->read_data64.length);

	image_id = (u32)image_id64;
	data_offset = (u32)data_offset64;
	data_len = (u32)data_len64;

	dev_dbg(&context->mhi_dev->dev,
		"READ_DATA64: image=%d offset=0x%x length=0x%x\n",
		image_id, data_offset, data_len);

	ret = sahara_find_image(context, image_id);
	if (ret) {
		context->pending_64bit = true;
		context->pending_image = image_id;
		context->pending_offset = data_offset;
		context->pending_len = data_len;
		context->retry_count = 0;
		dev_info(&context->mhi_dev->dev,
			 "Firmware unavailable for image %u, scheduling retry\n",
			 image_id);
		schedule_delayed_work(&context->retry_work,
				      msecs_to_jiffies(SAHARA_FW_RETRY_DELAY_MS));
		return;
	}

	if (data_offset >= context->firmware->size ||
	    size_add(data_offset, data_len) > context->firmware->size) {
		dev_err(&context->mhi_dev->dev,
			"read_data64 out of bounds: offset=%d len=%d size=%zu\n",
			data_offset, data_len, context->firmware->size);
		sahara_send_reset(context);
		return;
	}

	sahara_send_data(context, data_offset, data_len);
}

static void sahara_end_of_image(struct sahara_context *context)
{
	int ret;

	dev_info(&context->mhi_dev->dev,
		 "END_OF_IMAGE: image=%d status=%d\n",
		 le32_to_cpu(context->rx->end_of_image.image),
		 le32_to_cpu(context->rx->end_of_image.status));

	if (le32_to_cpu(context->rx->length) != SAHARA_END_OF_IMAGE_LENGTH) {
		dev_err(&context->mhi_dev->dev,
			"Malformed end_of_image - length %d\n",
			le32_to_cpu(context->rx->length));
		return;
	}

	sahara_release_image(context);

	if (le32_to_cpu(context->rx->end_of_image.status)) {
		dev_warn(&context->mhi_dev->dev,
			 "END_OF_IMAGE status=%d (non-zero), sending RESET to restart session\n",
			 le32_to_cpu(context->rx->end_of_image.status));
		sahara_send_reset(context);
		return;
	}

	context->tx[0]->cmd = cpu_to_le32(SAHARA_DONE_CMD);
	context->tx[0]->length = cpu_to_le32(SAHARA_DONE_LENGTH);

	ret = mhi_queue_buf(context->mhi_dev, DMA_TO_DEVICE, context->tx[0],
			    SAHARA_DONE_LENGTH, MHI_EOT);
	if (ret)
		dev_err(&context->mhi_dev->dev,
			"Unable to send done %d\n", ret);
}

static void sahara_memory_debug(struct sahara_context *context)
{
	u32 table_addr = le32_to_cpu(context->rx->memory_debug.mem_table_addr);
	u32 table_len = le32_to_cpu(context->rx->memory_debug.mem_table_len);

	dev_info(&context->mhi_dev->dev,
		 "MEMORY_DEBUG: table_addr=0x%x table_len=0x%x\n",
		 table_addr, table_len);

	if (!context->is_efs && !context->is_dump_mode) {
		/* Non-EFS, non-crash MEMORY_DEBUG — unexpected, ignore */
		dev_warn(&context->mhi_dev->dev,
			 "Unexpected MEMORY_DEBUG on non-EFS channel, ignoring\n");
		return;
	}

	if (table_len == 0) {
		dev_info(&context->mhi_dev->dev,
			 "EFS sync: empty dump table, going idle\n");
		context->is_dump_mode = false;
		return;
	}

	/* Clamp table to prevent overflow */
	if (table_len > SAHARA_DUMP_MAX_ENTRIES * SAHARA_DUMP_ENTRY_SIZE) {
		dev_warn(&context->mhi_dev->dev,
			 "EFS dump table too large (%u bytes), clamping\n",
			 table_len);
		table_len = SAHARA_DUMP_MAX_ENTRIES * SAHARA_DUMP_ENTRY_SIZE;
	}

	/*
	 * Request the dump table from modem memory. The modem responds
	 * with raw data (not a SAHARA packet). sahara_processing()
	 * checks dump_state before the command switch to handle this.
	 *
	 * Do NOT send SAHARA_RESET during the dump (while reading
	 * table or regions). Send RESET only after ALL regions are
	 * read — the modem expects it and times out (~18s) without it.
	 */
	context->dump_state = SAHARA_DUMP_WAITING_TABLE;
	context->dump_num_entries = 0;
	context->dump_cur_entry = 0;
	sahara_send_memory_read(context, table_addr, table_len);
}

/*
 * EFS writeback DISABLED.
 *
 * The 2MB SAHARA runtime dumps do NOT contain full EFS state — they are
 * partial snapshots that destroy the 8MB factory RF calibration data
 * (WCDMA Rx Cal, IMEI, band config) when written back to the partitions.
 * Stock Android's ks daemon uses MHI pipe_10 (UCI channel) for EFS sync,
 * NOT the SAHARA Memory Debug protocol. The SAHARA dumps are for crash
 * diagnostics only.
 *
 * Writing these back caused: WCDMA Rx Cal Data NULL crash (rf_wcdma_nv.c:3787),
 * QRTR death, IMEI loss, and band capability loss across 10+ sessions.
 */

static void sahara_save_dump(struct sahara_context *context)
{
	struct file *f;
	loff_t pos = 0;
	ssize_t written;
	char path[64];
	u32 idx;

	if (!context->dump_buf || context->dump_buf_offset == 0)
		return;

	idx = context->dump_file_counter % EFS_DUMP_MAX_FILES;
	snprintf(path, sizeof(path), "%sefs_dump_%u.bin", EFS_DUMP_DIR, idx);
	context->dump_file_counter++;

	f = filp_open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
	if (IS_ERR(f)) {
		dev_err(&context->mhi_dev->dev,
			"Failed to open %s: %ld\n",
			path, PTR_ERR(f));
		return;
	}

	written = kernel_write(f, context->dump_buf,
			       context->dump_buf_offset, &pos);
	filp_close(f, NULL);

	if (written == context->dump_buf_offset)
		dev_info(&context->mhi_dev->dev,
			 "EFS dump saved: %s (%u bytes)\n",
			 path, context->dump_buf_offset);
	else
		dev_err(&context->mhi_dev->dev,
			"EFS dump write incomplete: %zd/%u\n",
			written, context->dump_buf_offset);
}

static void sahara_start_region_read(struct sahara_context *context)
{
	u32 chunk;

	/* Skip empty regions */
	while (context->dump_cur_entry < context->dump_num_entries) {
		struct sahara_dump_table_entry *entry =
			&context->dump_entries[context->dump_cur_entry];
		u32 region_size = le32_to_cpu(entry->length);

		if (region_size > 0) {
			context->dump_region_received = 0;
			chunk = min(region_size, (u32)SAHARA_PACKET_MAX_SIZE);
			sahara_send_memory_read(context,
						le32_to_cpu(entry->addr),
						chunk);
			return;
		}
		context->dump_cur_entry++;
	}

	/* All entries done — save dump data and send RESET.
	 * The modem expects RESET after all regions are read. Without it,
	 * an internal ~18s timeout fires and crashes the modem.
	 */
	dev_info(&context->mhi_dev->dev,
		 "EFS dump complete: %u entries read (%u bytes), sending RESET\n",
		 context->dump_num_entries, context->dump_buf_offset);

	sahara_save_dump(context);
	vfree(context->dump_buf);
	context->dump_buf = NULL;
	context->dump_buf_size = 0;

	context->dump_state = SAHARA_DUMP_IDLE;
	context->is_dump_mode = false;
	sahara_send_reset(context);
}

static void sahara_handle_dump_table(struct sahara_context *context)
{
	u32 bytes = context->last_rx_len;
	u32 num_entries;
	u64 total_dump_size = 0;
	int i;

	if (bytes > SAHARA_PACKET_MAX_SIZE)
		bytes = SAHARA_PACKET_MAX_SIZE;

	if (bytes < SAHARA_DUMP_ENTRY_SIZE) {
		dev_warn(&context->mhi_dev->dev,
			 "EFS dump table too small (%u bytes), going idle\n",
			 bytes);
		context->dump_state = SAHARA_DUMP_IDLE;
		context->is_dump_mode = false;
		return;
	}

	num_entries = bytes / SAHARA_DUMP_ENTRY_SIZE;
	if (num_entries > SAHARA_DUMP_MAX_ENTRIES)
		num_entries = SAHARA_DUMP_MAX_ENTRIES;

	memcpy(context->dump_entries, context->rx,
	       num_entries * SAHARA_DUMP_ENTRY_SIZE);
	context->dump_num_entries = num_entries;
	context->dump_cur_entry = 0;

	for (i = 0; i < num_entries; i++) {
		struct sahara_dump_table_entry *e = &context->dump_entries[i];
		u32 region_len = le32_to_cpu(e->length);

		dev_info(&context->mhi_dev->dev,
			 "EFS dump[%d]: addr=0x%x len=0x%x pref=%u \"%.20s\"\n",
			 i, le32_to_cpu(e->addr), region_len,
			 le32_to_cpu(e->save_pref), e->filename);
		total_dump_size += region_len;
	}

	/* Free any previous dump buffer */
	vfree(context->dump_buf);
	context->dump_buf = NULL;
	context->dump_buf_size = 0;
	context->dump_buf_offset = 0;

	/* Allocate buffer for dump data persistence */
	if (total_dump_size > 0 && total_dump_size <= EFS_DUMP_MAX_SIZE) {
		context->dump_buf = vmalloc((u32)total_dump_size);
		if (context->dump_buf) {
			context->dump_buf_size = (u32)total_dump_size;
		} else {
			dev_warn(&context->mhi_dev->dev,
				 "Failed to alloc %llu byte dump buffer\n",
				 total_dump_size);
		}
	}

	/* Start reading the first region */
	context->dump_state = SAHARA_DUMP_WAITING_REGION;
	sahara_start_region_read(context);
}

static void sahara_handle_dump_region(struct sahara_context *context)
{
	struct sahara_dump_table_entry *entry =
		&context->dump_entries[context->dump_cur_entry];
	u32 total_size = le32_to_cpu(entry->length);
	u32 addr = le32_to_cpu(entry->addr);
	u32 rx_len = min(context->last_rx_len, (u32)SAHARA_PACKET_MAX_SIZE);

	/* Accumulate dump data for persistence */
	if (context->dump_buf &&
	    context->dump_buf_offset + rx_len <= context->dump_buf_size) {
		memcpy(context->dump_buf + context->dump_buf_offset,
		       context->rx, rx_len);
		context->dump_buf_offset += rx_len;
	}

	context->dump_region_received += rx_len;

	if (context->dump_region_received < total_size) {
		/* More data needed for this region */
		u32 remaining = total_size - context->dump_region_received;
		u32 chunk = min(remaining, (u32)SAHARA_PACKET_MAX_SIZE);

		sahara_send_memory_read(context,
					addr + context->dump_region_received,
					chunk);
		return;
	}

	dev_dbg(&context->mhi_dev->dev,
		"EFS dump[%u] complete (%u bytes)\n",
		context->dump_cur_entry, context->dump_region_received);

	context->dump_cur_entry++;
	sahara_start_region_read(context);
}

static void sahara_processing(struct work_struct *work)
{
	struct sahara_context *context =
		container_of(work, struct sahara_context, fw_work);
	int ret;

	/* BL channel has no TX buffers — must not process SAHARA commands */
	if (context->is_bl)
		goto requeue;

	/*
	 * Cancel any pending firmware retry before processing new commands.
	 * Prevents race where retry_work and fw_work both call
	 * sahara_send_data() concurrently, corrupting the transfer.
	 */
	cancel_delayed_work(&context->retry_work);

	/* Handle raw data responses for memory debug dump protocol.
	 * During dump, modem sends raw bytes (not SAHARA packets),
	 * so we must intercept before the command switch.
	 */
	if (context->dump_state == SAHARA_DUMP_WAITING_TABLE) {
		sahara_handle_dump_table(context);
		goto requeue;
	}
	if (context->dump_state == SAHARA_DUMP_WAITING_REGION) {
		sahara_handle_dump_region(context);
		goto requeue;
	}

	switch (le32_to_cpu(context->rx->cmd)) {
	case SAHARA_HELLO_CMD:
		sahara_hello(context);
		break;
	case SAHARA_READ_DATA_CMD:
		sahara_read_data(context);
		break;
	case SAHARA_READ_DATA64_CMD:
		sahara_read_data64(context);
		break;
	case SAHARA_END_OF_IMAGE_CMD:
		sahara_end_of_image(context);
		break;
	case SAHARA_MEMORY_DEBUG_CMD:
		sahara_memory_debug(context);
		break;
	case SAHARA_DONE_RESP_CMD:
		dev_info(&context->mhi_dev->dev,
			 "SAHARA firmware download complete\n");
		break;
	case SAHARA_RESET_RESP_CMD:
		dev_warn(&context->mhi_dev->dev,
			 "Device sent RESET_RESP\n");
		break;
	case SAHARA_CMD_READY_CMD:
		dev_info(&context->mhi_dev->dev,
			 "Device sent CMD_READY (unexpected direction)\n");
		break;
	default:
		dev_err(&context->mhi_dev->dev,
			"Unknown SAHARA command %d\n",
			le32_to_cpu(context->rx->cmd));
		break;
	}

requeue:
	/*
	 * Zero the rx buffer cmd field before re-queueing. Otherwise,
	 * the poll loop reads stale command data and re-triggers
	 * sahara_processing() for already-handled commands. This also
	 * prevents the retry mechanism from working because each
	 * re-trigger resets retry_count to 0.
	 */
	context->rx->cmd = 0;
	ret = mhi_queue_buf(context->mhi_dev, DMA_FROM_DEVICE, context->rx,
			    SAHARA_PACKET_MAX_SIZE, MHI_EOT);
	if (ret)
		dev_err(&context->mhi_dev->dev,
			"Unable to requeue rx buf %d\n", ret);
}

/*
 * Event ring polling workaround for embedded SDX55M modems.
 * The modem SBL doesn't fire MSI for event ring data — only BHI (vector 0)
 * works. Poll all SW event rings periodically to process pending events.
 */
#define SAHARA_POLL_INTERVAL_MS		200
#define SAHARA_POLL_MAX_COUNT		1000	/* 200 seconds */

static void sahara_poll_events(struct work_struct *work)
{
	struct sahara_context *context =
		container_of(work, struct sahara_context, poll_work.work);
	struct mhi_device *mhi_dev = context->mhi_dev;
	struct mhi_controller *mhi_cntrl = mhi_dev->mhi_cntrl;
	struct mhi_ctxt *mhi_ctxt = mhi_cntrl->mhi_ctxt;
	enum mhi_ee_type current_ee = mhi_get_exec_env(mhi_cntrl);
	int i;

	if (!mhi_ctxt)
		return;

	if (current_ee != context->last_ee) {
		dev_info(&mhi_dev->dev, "EE changed: %d -> %d\n",
			 context->last_ee, current_ee);
		context->last_ee = current_ee;
	}

	/*
	 * Poll all SW event rings for pending events. The modem SBL
	 * doesn't fire MSI properly — scheduling the event ring tasklet
	 * processes DMA completions through the proper MHI path, which
	 * then invokes the DL callback and triggers sahara_processing().
	 *
	 * IMPORTANT: Do NOT directly read the rx buffer here. Once
	 * requeued via mhi_queue_buf(DMA_FROM_DEVICE), the buffer is
	 * owned by the DMA engine. CPU reads would violate DMA coherency
	 * and cause stale data re-trigger bugs.
	 */
	for (i = 0; i < mhi_cntrl->total_ev_rings; i++) {
		struct mhi_event *mhi_event = &mhi_cntrl->mhi_event[i];
		struct mhi_event_ctxt *er_ctxt = &mhi_ctxt->er_ctxt[i];
		struct mhi_ring *ring = &mhi_event->ring;
		dma_addr_t dev_rp_iova;
		void *dev_rp;

		if (mhi_event->offload_ev)
			continue;

		dev_rp_iova = le64_to_cpu(er_ctxt->rp);

		/* Convert device rp IOVA to virtual for comparison */
		if (dev_rp_iova < ring->iommu_base ||
		    dev_rp_iova >= ring->iommu_base + ring->len)
			continue;

		dev_rp = (dev_rp_iova - ring->iommu_base) + ring->base;

		if (dev_rp != ring->rp) {
			if (context->poll_count <= 10)
				dev_info(&mhi_dev->dev,
					 "ER%d: PENDING events (poll %d)\n",
					 i, context->poll_count);
			tasklet_schedule(&mhi_event->task);
		}
	}

	if (++context->poll_count < SAHARA_POLL_MAX_COUNT)
		schedule_delayed_work(&context->poll_work,
				      msecs_to_jiffies(SAHARA_POLL_INTERVAL_MS));
}

static int sahara_mhi_probe(struct mhi_device *mhi_dev,
			    const struct mhi_device_id *id)
{
	struct sahara_context *context;
	bool is_bl = !strcmp(id->chan, "BL");
	int ret;
	int i;

	context = devm_kzalloc(&mhi_dev->dev, sizeof(*context), GFP_KERNEL);
	if (!context)
		return -ENOMEM;

	context->rx = devm_kzalloc(&mhi_dev->dev, SAHARA_PACKET_MAX_SIZE,
				   GFP_KERNEL);
	if (!context->rx)
		return -ENOMEM;

	if (!is_bl) {
		for (i = 0; i < SAHARA_NUM_TX_BUF; ++i) {
			context->tx[i] = devm_kzalloc(&mhi_dev->dev,
						      SAHARA_PACKET_MAX_SIZE,
						      GFP_KERNEL);
			if (!context->tx[i])
				return -ENOMEM;
		}
	}

	context->mhi_dev = mhi_dev;
	context->is_efs = !strcmp(id->chan, "EFS");
	context->is_bl = is_bl;
	context->image_table = sdx55m_image_table;
	context->table_size = SDX55M_TABLE_SIZE;
	context->active_image_id = SAHARA_IMAGE_ID_NONE;
	context->last_ee = MHI_EE_SBL;

	INIT_WORK(&context->fw_work, sahara_processing);
	INIT_DELAYED_WORK(&context->retry_work, sahara_retry_worker);
	INIT_DELAYED_WORK(&context->poll_work, sahara_poll_events);
	dev_set_drvdata(&mhi_dev->dev, context);

	/* Prevent M2 suspend during SAHARA transfer */
	ret = mhi_device_get_sync(mhi_dev);
	if (ret) {
		dev_err(&mhi_dev->dev, "Failed to wake device: %d\n", ret);
		return ret;
	}

	ret = mhi_prepare_for_transfer(mhi_dev);
	if (ret) {
		dev_err(&mhi_dev->dev,
			"Failed to prepare for transfer: %d\n", ret);
		mhi_device_put(mhi_dev);
		return ret;
	}

	ret = mhi_queue_buf(mhi_dev, DMA_FROM_DEVICE, context->rx,
			    SAHARA_PACKET_MAX_SIZE, MHI_EOT);
	if (ret) {
		dev_err(&mhi_dev->dev, "Failed to queue rx buf: %d\n", ret);
		mhi_unprepare_from_transfer(mhi_dev);
		mhi_device_put(mhi_dev);
		return ret;
	}

	dev_info(&mhi_dev->dev, "%s channel probed (ch DL=%d UL=%d)\n",
		 id->chan, mhi_dev->dl_chan_id, mhi_dev->ul_chan_id);

	/*
	 * No need to send RESET or CMD_READY — the modem SBL sends
	 * SAHARA HELLO as soon as the channel is up. Just wait for
	 * HELLO via the DL callback.
	 */

	/* Start event ring polling only for SAHARA device (SBL phase) */
	if (!is_bl && !context->is_efs) {
		struct mhi_controller *cntrl = mhi_dev->mhi_cntrl;
		u32 mhistatus = 0, bhiee = 0, bhioff = 0;

		if (cntrl->regs) {
			mhistatus = readl(cntrl->regs + 0x48);
			bhioff = readl(cntrl->regs + 0x28);
			if (bhioff && bhioff < 0xfff)
				bhiee = readl(cntrl->regs + bhioff + 0x28);
		}
		dev_info(&mhi_dev->dev,
			 "SAHARA probed: MHISTATUS=0x%08x EE=%u PM=%d\n",
			 mhistatus, bhiee, cntrl->pm_state);

		context->poll_count = 0;
		schedule_delayed_work(&context->poll_work,
				      msecs_to_jiffies(SAHARA_POLL_INTERVAL_MS));
	}

	return 0;
}

static void sahara_mhi_remove(struct mhi_device *mhi_dev)
{
	struct sahara_context *context = dev_get_drvdata(&mhi_dev->dev);

	cancel_delayed_work_sync(&context->poll_work);
	cancel_delayed_work_sync(&context->retry_work);
	cancel_work_sync(&context->fw_work);
	sahara_release_image(context);
	vfree(context->dump_buf);
	context->dump_buf = NULL;
	mhi_unprepare_from_transfer(mhi_dev);
	mhi_device_put(mhi_dev);
}

static void sahara_mhi_ul_xfer_cb(struct mhi_device *mhi_dev,
				   struct mhi_result *mhi_result)
{
	struct sahara_context *context = dev_get_drvdata(&mhi_dev->dev);

	if (context->xfer_bufs_pending > 0)
		context->xfer_bufs_pending--;

	if (context->xfer_bufs_pending == 0 && context->xfer_remaining > 0)
		sahara_send_batch(context);
}

static void sahara_mhi_dl_xfer_cb(struct mhi_device *mhi_dev,
				   struct mhi_result *mhi_result)
{
	struct sahara_context *context = dev_get_drvdata(&mhi_dev->dev);

	if (mhi_result->transaction_status) {
		dev_err(&mhi_dev->dev, "DL xfer error: %d\n",
			mhi_result->transaction_status);
		return;
	}

	/*
	 * BL channel (ch 25) receives modem SBL log output as ASCII text.
	 * Log it and re-queue the buffer; don't process as SAHARA.
	 */
	if (mhi_dev->dl_chan_id == 25) {
		size_t len = mhi_result->bytes_xferd;

		dev_info(&mhi_dev->dev, "SBL log (%zu bytes):\n", len);
		if (mhi_result->buf_addr && len > 0)
			print_hex_dump(KERN_INFO, "SBL: ", DUMP_PREFIX_NONE,
				       32, 1, mhi_result->buf_addr,
				       min_t(size_t, len, 2500), true);

		/* Re-queue RX buffer for more log data */
		mhi_queue_buf(mhi_dev, DMA_FROM_DEVICE, context->rx,
			      SAHARA_PACKET_MAX_SIZE, MHI_EOT);
		return;
	}

	context->last_rx_len = mhi_result->bytes_xferd;
	dev_info(&mhi_dev->dev, "DL xfer cb: bytes=%zu cmd=0x%x\n",
		 mhi_result->bytes_xferd,
		 mhi_result->buf_addr ?
		 le32_to_cpu(((struct sahara_packet *)mhi_result->buf_addr)->cmd) : 0);
	schedule_work(&context->fw_work);
}

static const struct mhi_device_id sahara_mhi_match_table[] = {
	{ .chan = "SAHARA", },
	{ .chan = "BL", },
	{ .chan = "EFS", },
	{},
};
MODULE_DEVICE_TABLE(mhi, sahara_mhi_match_table);

static struct mhi_driver sahara_mhi_driver = {
	.id_table = sahara_mhi_match_table,
	.remove = sahara_mhi_remove,
	.probe = sahara_mhi_probe,
	.ul_xfer_cb = sahara_mhi_ul_xfer_cb,
	.dl_xfer_cb = sahara_mhi_dl_xfer_cb,
	.driver = {
		.name = "mhi_sahara_sdx55m",
	},
};
module_mhi_driver(sahara_mhi_driver);

MODULE_DESCRIPTION("SAHARA firmware download driver for SDX55M modem over MHI");
MODULE_LICENSE("GPL");

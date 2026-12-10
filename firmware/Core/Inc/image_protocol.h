/*
 * image_protocol.h
 *
 *  Created on: Dec 1, 2026
 *      Author: moham
 */

#ifndef INC_IMAGE_PROTOCOL_H_
#define INC_IMAGE_PROTOCOL_H_

#include "image_transfer.h"
#include <stdint.h>
#define MAX_IMAGE_SIZE 16384
#define CHUNK_SIZE 1024
#define HEADER_SIZE 8
#ifdef __cplusplus
extern "C" {
#endif
typedef struct{
	uint16_t frame_id;
	uint16_t chnk_indx;
	uint16_t chnk_cnt;
	uint16_t payload_len;
}image_header_t;
void image_proto_send_chunk(image_header_t img_header, const uint8_t *img_data);
void image_proto_send_frame(uint16_t frame_id,uint32_t size, const uint8_t *img_data);

void image_proto_init(void);
//void image_proto_poll(void);
void image_proto_parser(const uint8_t *data,image_header_t *img_header);

#ifdef __cplusplus
}
#endif

#endif /* INC_IMAGE_PROTOCOL_H_ */

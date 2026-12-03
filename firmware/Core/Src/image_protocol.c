/*
 * image_protocol.c
 *
 *  Created on: Dec 1, 2026
 *      Author: moham
 */

#include "image_protocol.h"
#include "image_process.h"
#include  <string.h>
static uint8_t image_buffer[MAX_IMAGE_SIZE];
static uint8_t tx_chunk_buffer[CHUNK_SIZE+8];
static uint8_t processed_chunk_buffer[CHUNK_SIZE];
static uint32_t s_rejected_rx_chunk = 0;

void image_proto_parser(const uint8_t *data,image_header_t *img_header){
	img_header->frame_id = (data[0] << 8) | data[1];
	img_header->chnk_indx = (data[2] << 8) | data[3];
	img_header->chnk_cnt = (data[4] << 8) | data[5];
	img_header->payload_len = (data[6] << 8) | data[7];
}

static void image_store_chunk(const uint8_t *payload, const image_header_t *img_header){
	uint32_t offset = CHUNK_SIZE * img_header->chnk_indx;
	memcpy((image_buffer+offset), payload,img_header->payload_len);
}
static void on_image_chunk_received(const uint8_t *data, uint16_t len){
	image_header_t hdr;
	if(len < HEADER_SIZE){s_rejected_rx_chunk++; return;}
	image_proto_parser(data, &hdr);
	if(hdr.payload_len != (len - HEADER_SIZE)) {s_rejected_rx_chunk++; return;}
	if(hdr.chnk_indx >= hdr.chnk_cnt){s_rejected_rx_chunk++; return;}
	image_store_chunk((data+HEADER_SIZE),&hdr);
	/// Echo back the received image
	image_add_pixels(data+HEADER_SIZE,hdr.payload_len,ADD_PIXEL,processed_chunk_buffer);
	image_proto_send_chunk(hdr,processed_chunk_buffer);

}

void image_proto_init(void){
	img_set_rx_handler(on_image_chunk_received);
}

void image_proto_send_chunk(image_header_t img_header, const uint8_t *img_data){
	// TODO: header checks
	tx_chunk_buffer[0]=(uint8_t)(img_header.frame_id >> 8);
	tx_chunk_buffer[1]=(uint8_t)img_header.frame_id & 0xFF;
	tx_chunk_buffer[2]=(uint8_t)(img_header.chnk_indx >> 8);
	tx_chunk_buffer[3]=(uint8_t)img_header.chnk_indx & 0xFF;
	tx_chunk_buffer[4]=(uint8_t)(img_header.chnk_cnt >> 8);
	tx_chunk_buffer[5]=(uint8_t)img_header.chnk_cnt & 0xFF;
	tx_chunk_buffer[6]=(uint8_t)(img_header.payload_len >> 8);
	tx_chunk_buffer[7]=(uint8_t)img_header.payload_len & 0xFF;

	memcpy(tx_chunk_buffer + HEADER_SIZE, img_data,img_header.payload_len);
	udp_send_image(tx_chunk_buffer, (img_header.payload_len + HEADER_SIZE));
}
void image_proto_send_frame(uint16_t frame_id,uint32_t size, const uint8_t *img_data){
	image_header_t hdr;
	hdr.frame_id = frame_id;
	hdr.chnk_cnt = (size+CHUNK_SIZE-1)/CHUNK_SIZE;
	hdr.payload_len = CHUNK_SIZE;
	for(uint32_t i = 0; i < hdr.chnk_cnt; i ++){
		hdr.chnk_indx = i;
		if(i==hdr.chnk_cnt-1) hdr.payload_len = size - (CHUNK_SIZE * i);
		image_proto_send_chunk(hdr,img_data+(CHUNK_SIZE * i));
	}

}

//void image_proto_poll(void){
//
//}

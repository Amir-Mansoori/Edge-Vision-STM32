/*
 * image_transfer.h
 *
 *  Created on: Dec 1, 2026
 *      Author: moham
 */

#ifndef INC_IMAGE_TRANSFER_H_
#define INC_IMAGE_TRANSFER_H_
#include <stdint.h>
#include "ping.h"
#include "lwip/ip_addr.h"
#include "lwip/udp.h"

#define UDP_IMG_PORT 5020
#define UDP_DST_IMG_PORT 5021
#define UDP_IMG_RX_MAX 1400 // maximum of 1400 bytes for udp receive
#define UDP_IMG_TX_MAX 1400 // maximum of 1400 bytes for udp send

#ifdef __cplusplus
extern "C" {
#endif

/*
 * @brief
 * declaring a function pointer handler for handling received image data
 * 	@param data : input received image data chunk
 * 	@param len  : input length of received image data chunk
 */
typedef void (*udp_img_rx_handler_t)(const uint8_t *data, uint16_t len);
void img_set_rx_handler(udp_img_rx_handler_t handler);
void udp_send_image(u8_t *data, u16_t len);
void image_transfer_init(void);
#ifdef __cplusplus
}
#endif
#endif /* INC_IMAGE_TRANSFER_H_ */

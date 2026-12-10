/*
 * udp_transfer.h
 *
 *  Created on: Nov 23, 2026
 *      Author: moham
 */

#ifndef SRC_UDP_TRANSFER_H_
#define SRC_UDP_TRANSFER_H_

#include "ping.h"
#include "lwip/udp.h"
#define UDP_PORT 5006
#define UDP_DST_PORT 5005
#define UDP_RX_MAX 128 // maximum of 128 bytes for udp receive
#define UDP_TX_MAX 128 // maximum of 128 bytes for udp send
#ifdef __cplusplus
extern "C" {
#endif
/*
 * @brief
 * declaring a function pointer handler for handling received data
 * 	@param data : input received data
 * 	@param len  : input length of received data
 */
typedef void (*udp_rx_handler_t)(const uint8_t *data, uint16_t len);

void udp_set_rx_handler(udp_rx_handler_t handler);
void udp_transfer_init(void);
void udp_send_data(u8_t *data, u16_t len);
#ifdef __cplusplus
}
#endif
#endif /* SRC_UDP_TRANSFER_H_ */

/*
 * commands.h
 *
 *  Created on: Nov 27, 2026
 *      Author: moham
 */

#ifndef INC_COMMANDS_H_
#define INC_COMMANDS_H_

void commands_init(void);
void on_udp_received(uint8_t *data, uint16_t len);
void udp_send_ON(void);

#endif /* INC_COMMANDS_H_ */

/*
 * commands.h
 *
 *  Created on: Nov 27, 2026
 *      Author: moham
 */

#ifndef INC_COMMANDS_H_
#define INC_COMMANDS_H_
#include "uart_rx.h"
#ifdef __cplusplus
extern "C" {
#endif
typedef struct{
	const char *name;
	void (*handler)(const char *args);
} cmd_entry;

void commands_init(void);
void on_udp_received(const uint8_t *data, uint16_t len);
void udp_send_ON(void);
void commands_execute(const char *line);
void cmd_led_on(const char *args);
void cmd_udp_send(const char *args);
void cmd_led_off(const char *args);
void cmd_ping_start(const char *args);
void cmd_ping_stop(const char *args);
#ifdef __cplusplus
}
#endif
#endif /* INC_COMMANDS_H_ */

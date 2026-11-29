/*
 * commands.h
 *
 *  Created on: Nov 27, 2026
 *      Author: moham
 */

#ifndef INC_COMMANDS_H_
#define INC_COMMANDS_H_
#include "uart_rx.h"

typedef struct{
	const char *name;
	void (*handler)(const char *args);
} cmd_entry;

void commands_init(void);
static void reply(const char *text);
void on_udp_received(const uint8_t *data, uint16_t len);
void udp_send_ON(void);
void commands_execute(const char *line);
void cmd_led_on(const char *args);
void cmd_udp_send(const char *args);
void cmd_led_off(const char *args);
void cmd_ping_start(const char *args);
void cmd_ping_stop(const char *args);

#endif /* INC_COMMANDS_H_ */

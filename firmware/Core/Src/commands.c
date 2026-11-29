/*
 * commands.c
 *
 *  Created on: Nov 27, 2026
 *      Author: moham
 */
#include "udp_transfer.h"
#include "commands.h"
#include <stdio.h>
#include <string.h>
extern UART_HandleTypeDef huart3;
static cmd_entry cmd_entries[] = {
		{"LED ON", cmd_led_on},
		{"LED OFF", cmd_led_off},
		{"PING START", cmd_ping_start},
		{"PING STOP", cmd_ping_stop},
		{"UDP SEND", cmd_udp_send}
};

static void reply(const char *text){
	char endl[]="\r\n";
	HAL_UART_Transmit(&huart3, (uint8_t *)text, strlen(text), 20);
	HAL_UART_Transmit(&huart3, (uint8_t *)(endl), strlen(endl), 20);
}
void on_udp_received(const uint8_t *data, uint16_t len){
	char msg[60];
	for(int i=0; i < len; i++){
		snprintf(msg, sizeof(msg), "udp reply %d = %lu\r\n", i, (unsigned long)(data[i]));
		HAL_UART_Transmit(&huart3, (uint8_t *)msg, strlen(msg), 20);
	}
}

void commands_init(void){
	udp_set_rx_handler(on_udp_received);
}

void udp_send_ON(void){
	const u8_t data[2] = {1,1};
	udp_send_data(data,2);
}

void commands_execute(const char *line){
	int n = sizeof(cmd_entries) / sizeof(cmd_entries[0]);
	for(int i = 0;i<n; i++){
		if (strcmp(line, cmd_entries[i].name) == 0){
			cmd_entries[i].handler("");
		}

	}
}


void cmd_udp_send(const char *args){
	(void) args;
	udp_send_ON();
}

void cmd_led_on(const char *args){
	(void) args;
	char msg[64];
	HAL_GPIO_WritePin(GPIOB,LD1_Pin,GPIO_PIN_SET);
	reply("OK LED ON");
}

void cmd_led_off(const char *args){
	(void) args;
	char msg[64];
	HAL_GPIO_WritePin(GPIOB,LD1_Pin,GPIO_PIN_RESET);
	reply("OK LED OFF");

}

void cmd_ping_start(const char *args){
	(void) args;
	ping_start();
}
void cmd_ping_stop(const char *args){
	(void) args;
	ping_stop();
}


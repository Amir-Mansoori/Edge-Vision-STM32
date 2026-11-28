/*
 * commands.c
 *
 *  Created on: Nov 27, 2026
 *      Author: moham
 */
#include "udp_transfer.h"
#include <stdio.h>
#include <string.h>
extern UART_HandleTypeDef huart3;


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

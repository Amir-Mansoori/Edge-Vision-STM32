/*
 * uart_rx.c
 *
 *  Created on: Nov 29, 2026
 *      Author: moham
 */
#include "uart_rx.h"
#include <stdio.h>
#include <string.h>
#include "commands.h"
extern UART_HandleTypeDef huart3;
static ring_buf rx_rbuf;
static line_buf rx_lbuf;
static uint8_t rx_rbuf_data[RING_BUF_MAX];
static char rx_lbuf_data[LINE_BUF_MAX];
static uint8_t rx_byte;

/* Ring Buffer */
void ring_buf_init(ring_buf *buffer, uint8_t *data_buf, uint16_t len){
	buffer->buf = data_buf;
	buffer->head = 0;
	buffer->tail = 0;
	buffer->length = len;
	memset(data_buf, 0 , len);
}
ring_status ring_buf_push(ring_buf *buffer, uint8_t data){
	ring_status Rbuf_stat;
	uint16_t next = 0;
	next = buffer->head + 1;
	if(next == buffer->length) next=0;
	if(next == buffer->tail){
		Rbuf_stat = R_Full;
	} else{
		*(buffer->buf + buffer->head) = data;
		buffer->head = next;
		Rbuf_stat = R_OK;
	}
	return Rbuf_stat;
}
ring_status ring_buf_pop(ring_buf *buffer, uint8_t *out){
	ring_status Rbuf_stat;
	uint16_t next = 0;
	next = buffer->tail + 1;
	if(next == buffer->length) next = 0;
	if(buffer->tail == buffer->head){
		Rbuf_stat = R_Empty;
	} else{
		*out = *(buffer->buf + buffer->tail);
		buffer->tail = next;
		Rbuf_stat = R_OK;
	}
	return Rbuf_stat;
}

/* Line Buffer */
void line_buf_init(line_buf *buffer, char *lbuf_data, uint16_t len){
	buffer->lbuf = lbuf_data;
	buffer->length = len;
	buffer->count = 0;
	memset(lbuf_data, 0 , len);
}
line_status line_buf_insert(line_buf *buffer, char data){
	line_status Lstat;
	if(data=='\n' || data == '\r'){
		if(buffer->count == 0){
			Lstat = L_Line_Empty;
		} else{
			*(buffer->lbuf + buffer->count) = '\0';
			Lstat = L_Line_OK;
		}
	} else{
		*(buffer->lbuf + buffer->count) = data;
		buffer->count++;
		Lstat = L_char_OK;
	}

	return Lstat;
}
const char * line_buf_get(line_buf *buffer){
	return buffer->lbuf;
}
void line_buf_clear(line_buf *buffer){
	memset(buffer->lbuf,0, buffer->length);
	buffer->count = 0;
}

/* UART receive handling */
void uart_rx_init(void){
	   ring_buf_init(&rx_rbuf, rx_rbuf_data, sizeof(rx_rbuf_data));
	   line_buf_init(&rx_lbuf, rx_lbuf_data, sizeof(rx_lbuf_data));
	   HAL_StatusTypeDef init_status;
	   /* Arm the first 1-byte UART receive. The RX-complete callback re-arms it after each byte. */
	   init_status = HAL_UART_Receive_IT(&huart3,&rx_byte, 1);
		if (init_status == HAL_ERROR) {
		  Error_Handler();
}
}

void uart_rx_process(void){
	uint8_t rec_data;
	char msg[LINE_BUF_MAX + 8];
	const char *lbuf_rec;
	while(ring_buf_pop(&rx_rbuf,&rec_data) == R_OK){
		if(line_buf_insert(&rx_lbuf,rec_data) == L_Line_OK){
			lbuf_rec = line_buf_get(&rx_lbuf);
			snprintf(msg, sizeof(msg), "RX: %s\r\n",lbuf_rec);
			HAL_UART_Transmit(&huart3, (uint8_t *)msg, strlen(msg), 20);
			commands_execute(lbuf_rec);
			line_buf_clear(&rx_lbuf);
		}
	}

}
void HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart){
	HAL_StatusTypeDef rstatus;
	ring_status Rbuf_stat;
	Rbuf_stat = ring_buf_push(&rx_rbuf,rx_byte);
	rstatus = HAL_UART_Receive_IT(&huart3, &rx_byte,1);
	if (rstatus == HAL_ERROR) {
		Error_Handler();
	}
}

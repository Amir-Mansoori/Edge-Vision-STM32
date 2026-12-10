/*
 * uart_rx.h
 *
 *  Created on: Nov 29, 2026
 *      Author: moham
 */

#ifndef INC_UART_RX_H_
#define INC_UART_RX_H_
#include <stdint.h>
#include "main.h"
#define RING_BUF_MAX 128
#define LINE_BUF_MAX 128
#ifdef __cplusplus
extern "C" {
#endif
typedef enum {
	R_OK,
	R_Empty,
	R_Full
} ring_status;

typedef enum {
	L_char_OK,
	L_Line_OK,
	L_Line_Empty,
	L_Full
} line_status;

typedef struct {

	uint8_t *buf;
	uint16_t length;
	volatile uint16_t head;
	volatile uint16_t tail;

} ring_buf;

typedef struct {
	char *lbuf;
	uint16_t length;
	uint16_t count;
} line_buf;

void ring_buf_init(ring_buf *buffer, uint8_t *data_buf, uint16_t len);
ring_status ring_buf_push(ring_buf *buffer, uint8_t data);
ring_status ring_buf_pop(ring_buf *buffer, uint8_t *out);

void line_buf_init(line_buf *buffer, char *lbuf_data, uint16_t len);
line_status line_buf_insert(line_buf *buffer, char data);
const char * line_buf_get(line_buf *buffer);
void line_buf_clear(line_buf *buffer);

void uart_rx_init(void);
void uart_rx_process(void);
#ifdef __cplusplus
}
#endif
#endif /* INC_UART_RX_H_ */

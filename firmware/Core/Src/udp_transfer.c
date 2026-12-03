#include "udp_transfer.h"
#include <stdio.h>
#include <string.h>
/*
 * udp_transfer.c
 *
 *  Created on: Nov 23, 2026
 *      Author: moham
 */

extern UART_HandleTypeDef huart3;
static struct udp_pcb *s_udp_pcb;
static ip_addr_t ip_host;
static uint8_t udp_rx_buf[UDP_RX_MAX];
static int rx_udp_dropped = 0,  s_tx_errors = 0;
static udp_rx_handler_t s_rx_handler = NULL;
void udp_set_rx_handler(udp_rx_handler_t handler)
{
	s_rx_handler = handler;
}

//(void *arg, struct udp_pcb *pcb, struct pbuf *p, const ip_addr_t *addr, u16_t port);
void udp_receive_data(void *arg, struct udp_pcb *pcb, struct pbuf *p, const ip_addr_t *addr, u16_t port){
	(void)arg; (void)pcb; (void)port;  /* silence "unused parameter" warnings */
	char msg[64];
	u16_t len = 0;
	if(ip_addr_cmp(addr, &ip_host)){
		if(p->tot_len <= UDP_RX_MAX){
			len = pbuf_copy_partial(p, udp_rx_buf, p->tot_len,0);
			if(s_rx_handler != NULL){
				s_rx_handler(udp_rx_buf, len);
			}
		}
		else{
			rx_udp_dropped++;
		}
	}
	pbuf_free(p);
}

void udp_transfer_init(void)
{
	ipaddr_aton(HOST_IP, &ip_host);
	s_udp_pcb = udp_new();
	udp_bind(s_udp_pcb,IP_ANY_TYPE,UDP_PORT);
	udp_recv(s_udp_pcb, udp_receive_data, NULL);
}

void udp_send_data(u8_t *data, u16_t len)
{
	err_t error;
	struct pbuf *pbuf_data;
	pbuf_data = pbuf_alloc(PBUF_TRANSPORT,len,PBUF_RAM);
	if(pbuf_data != NULL){
		pbuf_take(pbuf_data, data, len);
		error = udp_sendto(s_udp_pcb, pbuf_data,&ip_host,UDP_DST_PORT);
		if(error != ERR_OK) s_tx_errors++;
	}
	pbuf_free(pbuf_data);
}

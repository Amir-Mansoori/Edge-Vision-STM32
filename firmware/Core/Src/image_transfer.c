/*
 * image_transfer.c
 *
 *  Created on: Dec 1, 2026
 *      Author: moham
 */
#include "image_transfer.h"
//#include "main.h"
//extern UART_HandleTypeDef huart3;
static struct udp_pcb *s_udp_img_pcb;
static ip_addr_t ip_host;
static uint8_t udp_img_rx_buf[UDP_IMG_RX_MAX];
static int rx_img_chnk_dropped = 0,  s_tx_img_errors = 0;
static udp_img_rx_handler_t s_img_rx_handler = NULL;

void img_set_rx_handler(udp_img_rx_handler_t handler)
{
	s_img_rx_handler = handler;
}

//(void *arg, struct udp_pcb *pcb, struct pbuf *p, const ip_addr_t *addr, u16_t port);
static void udp_receive_image(void *arg, struct udp_pcb *pcb, struct pbuf *p, const ip_addr_t *addr, u16_t port){
	(void)arg; (void)pcb; (void)port;  /* silence "unused parameter" warnings */
	u16_t len = 0;
	if(ip_addr_cmp(addr, &ip_host)){
		if(p->tot_len <= UDP_IMG_RX_MAX){
			len = pbuf_copy_partial(p, udp_img_rx_buf, p->tot_len,0);
			if(s_img_rx_handler != NULL){
				s_img_rx_handler(udp_img_rx_buf, len);
			}
		}
		else{
			rx_img_chnk_dropped++;
		}
	}
	pbuf_free(p);
}

void udp_send_image(u8_t *data, u16_t len)
{
	err_t error;
	struct pbuf *pbuf_data;
	pbuf_data = pbuf_alloc(PBUF_TRANSPORT,len,PBUF_RAM);
	if(pbuf_data != NULL){
		pbuf_take(pbuf_data, data, len);
		error = udp_sendto(s_udp_img_pcb, pbuf_data,&ip_host,UDP_DST_IMG_PORT);
		if(error != ERR_OK) s_tx_img_errors++;
	}
	pbuf_free(pbuf_data);
}
void image_transfer_init(void)
{
	ipaddr_aton(HOST_IP, &ip_host);
	s_udp_img_pcb = udp_new();
	udp_bind(s_udp_img_pcb,IP_ANY_TYPE,UDP_IMG_PORT);
	udp_recv(s_udp_img_pcb, udp_receive_image, NULL);
}

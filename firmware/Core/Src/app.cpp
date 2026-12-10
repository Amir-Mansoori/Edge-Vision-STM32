/*
 * app.cpp
 *
 *  Created on: Dec 6, 2026
 *      Author: moham
 */

#include "app.h"
#include "main.h"
#include "lwip.h"
#include "uart_rx.h"
#include "ping.h"
#include "udp_transfer.h"
#include "commands.h"
#include "image_transfer.h"
#include "image_protocol.h"

void app_init(void){
  /* Must come after MX_LWIP_Init(): it creates a PCB, which needs lwIP running. */
  ping_init();
  udp_transfer_init();
  commands_init();
  image_transfer_init();
  image_proto_init();
  uart_rx_init();
}
extern "C" void app_main(void){
  while (1)
  {
	  uart_rx_process();
	  MX_LWIP_Process();
	  ping_poll();

	}
}

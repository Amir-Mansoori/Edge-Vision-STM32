/*
 * image_process.c
 *
 *  Created on: Dec 2, 2026
 *      Author: moham
 */
#include "image_process.h"

void image_add_pixels(const uint8_t *data, uint16_t len, uint8_t add_val, uint8_t *dout){
	for(uint16_t i=0; i < len; i++){
		if((uint16_t)(data[i])+(uint16_t)(add_val) > 255){
			dout[i] = 255;
		} else{
			dout[i] = data[i] + add_val;
		}
	}
}

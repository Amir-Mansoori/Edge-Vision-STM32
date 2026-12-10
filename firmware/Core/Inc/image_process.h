/*
 * image_process.h
 *
 *  Created on: Dec 2, 2026
 *      Author: moham
 */

#ifndef INC_IMAGE_PROCESS_H_
#define INC_IMAGE_PROCESS_H_
#include <stdint.h>
#define ADD_PIXEL 80
#ifdef __cplusplus
extern "C" {
#endif

void image_add_pixels(const uint8_t *data, uint16_t len, uint8_t add_val, uint8_t *dout);

#ifdef __cplusplus
}
#endif
#endif /* INC_IMAGE_PROCESS_H_ */
